"""Tenant-scoped webhook endpoint registration and secret storage.

Signing secrets are generated once, returned only by the registration result,
and persisted as AES-256-GCM ciphertext.  The authenticated associated data
binds a ciphertext to both its tenant and endpoint identifier so ciphertexts
cannot be moved between rows without detection.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import PartnerAccount, Tenant, WebhookEndpoint
from app.services.webhook_delivery import Resolver, validate_webhook_url


_CIPHERTEXT_PREFIX = "ta-whsec-v1."
_EVENT_TYPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
_MAX_EVENT_TYPES = 100
DEFAULT_MAX_ACTIVE_ENDPOINTS_PER_OWNER = 10
DEFAULT_ENDPOINT_LIST_LIMIT = 100


class WebhookRegistryError(ValueError):
    """Base error for invalid or unavailable webhook registry operations."""


class WebhookRegistryConfigurationError(WebhookRegistryError):
    """Raised when required key or destination policy configuration is absent."""


class WebhookEndpointNotFound(WebhookRegistryError):
    """Raised without revealing whether an endpoint belongs to another tenant."""


class WebhookSecretIntegrityError(WebhookRegistryError):
    """Raised when encrypted signing-secret data cannot be authenticated."""


class WebhookEndpointConflict(WebhookRegistryError):
    """Raised when an active owner already has the same subscription."""


class WebhookEndpointQuotaExceeded(WebhookRegistryError):
    """Raised when an endpoint owner reaches its bounded active quota."""


@dataclass(frozen=True, slots=True)
class WebhookEndpointView:
    """Safe endpoint projection that deliberately omits all secret material."""

    public_id: str
    tenant_id: int
    partner_account_id: int | None
    target_url: str
    event_types: tuple[str, ...]
    status: str
    created_by: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RegisteredWebhookEndpoint:
    """One-time registration response containing a newly generated secret."""

    endpoint: WebhookEndpointView
    signing_secret: str = field(repr=False)


def _positive_identifier(value: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise WebhookRegistryError(f"{label} must be a positive integer")
    return value


def _bounded_limit(value: int, label: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise WebhookRegistryError(f"{label} must be between 1 and {maximum}")
    return value


def _bounded_offset(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1_000_000:
        raise WebhookRegistryError("offset must be between 0 and 1000000")
    return value


def _normalise_event_types(event_types: Iterable[str]) -> tuple[str, ...]:
    if isinstance(event_types, (str, bytes)) or not isinstance(event_types, Iterable):
        raise WebhookRegistryError("event_types must be an iterable of event type names")
    values = tuple(event_types)
    if not values or len(values) > _MAX_EVENT_TYPES:
        raise WebhookRegistryError(f"event_types must contain 1 to {_MAX_EVENT_TYPES} values")
    normalised: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str) or (value != "*" and not _EVENT_TYPE_RE.fullmatch(value)):
            raise WebhookRegistryError("event_types contains a malformed event type")
        if value not in seen:
            seen.add(value)
            normalised.append(value)
    return tuple(normalised)


def _decode_event_types(raw_value: str) -> tuple[str, ...]:
    try:
        value = json.loads(raw_value)
    except (json.JSONDecodeError, TypeError) as exc:
        raise WebhookRegistryError("Stored webhook event types are invalid") from exc
    if not isinstance(value, list):
        raise WebhookRegistryError("Stored webhook event types are invalid")
    return _normalise_event_types(value)


def _encryption_key(settings: Settings) -> bytes:
    try:
        key = settings.webhook_secret_key
    except (TypeError, ValueError) as exc:
        raise WebhookRegistryConfigurationError(
            "WEBHOOK_SECRET_KEY_B64 must contain one valid Base64-encoded 32-byte key"
        ) from exc
    if len(key) != 32:
        raise WebhookRegistryConfigurationError(
            "WEBHOOK_SECRET_KEY_B64 must contain one valid Base64-encoded 32-byte key"
        )
    return key


def _associated_data(*, tenant_id: int, endpoint_public_id: str) -> bytes:
    return (
        "TenderAI/webhook-secret/v1\x00"
        f"tenant={tenant_id}\x00endpoint={endpoint_public_id}"
    ).encode("utf-8")


def _encrypt_signing_secret(
    secret: bytes,
    *,
    settings: Settings,
    tenant_id: int,
    endpoint_public_id: str,
) -> str:
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_encryption_key(settings)).encrypt(
        nonce,
        secret,
        _associated_data(tenant_id=tenant_id, endpoint_public_id=endpoint_public_id),
    )
    token = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return _CIPHERTEXT_PREFIX + token


def _decrypt_endpoint_signing_secret(endpoint: WebhookEndpoint, *, settings: Settings) -> bytes:
    """Authenticate and decrypt one endpoint secret for internal delivery use."""

    envelope = endpoint.signing_secret_ciphertext
    if not isinstance(envelope, str) or not envelope.startswith(_CIPHERTEXT_PREFIX):
        raise WebhookSecretIntegrityError("Webhook signing-secret ciphertext is invalid")
    encoded = envelope[len(_CIPHERTEXT_PREFIX) :]
    try:
        packed = base64.b64decode(encoded, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebhookSecretIntegrityError("Webhook signing-secret ciphertext is invalid") from exc
    if len(packed) < 12 + 16 + 32:
        raise WebhookSecretIntegrityError("Webhook signing-secret ciphertext is invalid")
    nonce, ciphertext = packed[:12], packed[12:]
    try:
        secret = AESGCM(_encryption_key(settings)).decrypt(
            nonce,
            ciphertext,
            _associated_data(tenant_id=endpoint.tenant_id, endpoint_public_id=endpoint.public_id),
        )
    except (InvalidTag, ValueError) as exc:
        raise WebhookSecretIntegrityError(
            "Webhook signing-secret ciphertext failed authentication"
        ) from exc
    if len(secret) < 32:
        raise WebhookSecretIntegrityError("Webhook signing secret is invalid")
    return secret


def _view(endpoint: WebhookEndpoint) -> WebhookEndpointView:
    created_at = endpoint.created_at
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        created_at = created_at.replace(tzinfo=UTC)
    else:
        created_at = created_at.astimezone(UTC)
    return WebhookEndpointView(
        public_id=endpoint.public_id,
        tenant_id=endpoint.tenant_id,
        partner_account_id=endpoint.partner_account_id,
        target_url=endpoint.target_url,
        event_types=_decode_event_types(endpoint.event_types_json),
        status=endpoint.status,
        created_by=endpoint.created_by,
        created_at=created_at,
    )


def _allowed_hosts(settings: Settings) -> frozenset[str]:
    hosts = frozenset(settings.webhook_allowed_host_list)
    if not hosts:
        raise WebhookRegistryConfigurationError(
            "WEBHOOK_ALLOWED_HOSTS must contain at least one exact hostname"
        )
    if "*" in hosts:
        raise WebhookRegistryConfigurationError(
            "WEBHOOK_ALLOWED_HOSTS must contain exact hostnames, not wildcards"
        )
    return hosts


def register_webhook_endpoint(
    db: Session,
    *,
    settings: Settings,
    tenant_id: int,
    target_url: str,
    event_types: Iterable[str],
    created_by: str,
    partner_account_id: int | None = None,
    resolver: Resolver | None = None,
    max_active_endpoints: int = DEFAULT_MAX_ACTIVE_ENDPOINTS_PER_OWNER,
) -> RegisteredWebhookEndpoint:
    """Register one tenant/partner endpoint and return its secret exactly once.

    The caller owns the surrounding transaction.  This function flushes so the
    returned projection is complete, but does not commit.
    """

    tenant_id = _positive_identifier(tenant_id, "tenant_id")
    if not isinstance(created_by, str) or not created_by.strip() or len(created_by) > 200:
        raise WebhookRegistryError("created_by must contain 1 to 200 characters")
    selected_event_types = _normalise_event_types(event_types)
    max_active_endpoints = _bounded_limit(
        max_active_endpoints,
        "max_active_endpoints",
        maximum=100,
    )
    if partner_account_id is not None:
        partner_account_id = _positive_identifier(partner_account_id, "partner_account_id")

    # Validate key configuration before DNS so a misconfigured service fails
    # without making any outbound resolver call. DNS validation is completed
    # before taking the tenant registration lock so a slow resolver cannot
    # block unrelated tenant writes.
    _encryption_key(settings)
    allowed_hosts = _allowed_hosts(settings)
    if resolver is None:
        validated_target = validate_webhook_url(
            target_url,
            allowed_hosts=allowed_hosts,
        )
    else:
        validated_target = validate_webhook_url(
            target_url,
            resolver=resolver,
            allowed_hosts=allowed_hosts,
        )

    # Serialize quota and duplicate checks per tenant. PostgreSQL enforces the
    # row lock; SQLite remains a local/test backend with serialized writes.
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise WebhookRegistryError("Tenant does not exist")
    if partner_account_id is not None:
        account = db.scalar(
            select(PartnerAccount)
            .where(
                PartnerAccount.id == partner_account_id,
                PartnerAccount.tenant_id == tenant_id,
            )
            .with_for_update()
        )
        if account is None or account.status != "active":
            raise WebhookRegistryError("Partner account is not active in this tenant")

    owner_filter = (
        WebhookEndpoint.partner_account_id.is_(None)
        if partner_account_id is None
        else WebhookEndpoint.partner_account_id == partner_account_id
    )
    active_endpoints = tuple(
        db.scalars(
            select(WebhookEndpoint)
            .where(
                WebhookEndpoint.tenant_id == tenant_id,
                owner_filter,
                WebhookEndpoint.status == "active",
            )
            .order_by(WebhookEndpoint.id)
            .limit(max_active_endpoints + 1)
        ).all()
    )
    requested_events = frozenset(selected_event_types)
    for existing in active_endpoints:
        if (
            existing.target_url == validated_target.url
            and frozenset(_decode_event_types(existing.event_types_json)) == requested_events
        ):
            raise WebhookEndpointConflict("An identical active webhook subscription already exists")
    if len(active_endpoints) >= max_active_endpoints:
        raise WebhookEndpointQuotaExceeded("Active webhook endpoint quota has been reached")

    endpoint_public_id = f"whk_{uuid4().hex}"
    signing_secret = secrets.token_urlsafe(32)
    signing_secret_bytes = signing_secret.encode("ascii")
    if len(signing_secret_bytes) < 32:  # pragma: no cover - defensive invariant
        raise WebhookRegistryError("Secure signing-secret generation failed")
    endpoint = WebhookEndpoint(
        public_id=endpoint_public_id,
        tenant_id=tenant_id,
        partner_account_id=partner_account_id,
        target_url=validated_target.url,
        event_types_json=json.dumps(
            selected_event_types,
            separators=(",", ":"),
            ensure_ascii=True,
        ),
        signing_secret_ciphertext=_encrypt_signing_secret(
            signing_secret_bytes,
            settings=settings,
            tenant_id=tenant_id,
            endpoint_public_id=endpoint_public_id,
        ),
        status="active",
        created_by=created_by.strip(),
    )
    db.add(endpoint)
    db.flush()
    return RegisteredWebhookEndpoint(endpoint=_view(endpoint), signing_secret=signing_secret)


def list_webhook_endpoints(
    db: Session,
    *,
    tenant_id: int,
    partner_account_id: int | None = None,
    include_disabled: bool = True,
    limit: int = DEFAULT_ENDPOINT_LIST_LIMIT,
    offset: int = 0,
) -> tuple[WebhookEndpointView, ...]:
    """Return safe endpoint projections scoped to exactly one tenant."""

    tenant_id = _positive_identifier(tenant_id, "tenant_id")
    limit = _bounded_limit(limit, "limit", maximum=DEFAULT_ENDPOINT_LIST_LIMIT)
    offset = _bounded_offset(offset)
    statement = select(WebhookEndpoint).where(WebhookEndpoint.tenant_id == tenant_id)
    if partner_account_id is not None:
        statement = statement.where(
            WebhookEndpoint.partner_account_id
            == _positive_identifier(partner_account_id, "partner_account_id")
        )
    if not include_disabled:
        statement = statement.where(WebhookEndpoint.status == "active")
    endpoints = db.scalars(
        statement.order_by(WebhookEndpoint.id).offset(offset).limit(limit)
    ).all()
    return tuple(_view(endpoint) for endpoint in endpoints)


def disable_webhook_endpoint(
    db: Session,
    *,
    tenant_id: int,
    endpoint_public_id: str,
    partner_account_id: int | None = None,
) -> WebhookEndpointView:
    """Idempotently disable an endpoint, never returning its secret material."""

    tenant_id = _positive_identifier(tenant_id, "tenant_id")
    if not isinstance(endpoint_public_id, str) or not endpoint_public_id.startswith("whk_"):
        raise WebhookEndpointNotFound("Webhook endpoint was not found")
    statement = select(WebhookEndpoint).where(
        WebhookEndpoint.tenant_id == tenant_id,
        WebhookEndpoint.public_id == endpoint_public_id,
    )
    if partner_account_id is not None:
        statement = statement.where(
            WebhookEndpoint.partner_account_id
            == _positive_identifier(partner_account_id, "partner_account_id")
        )
    endpoint = db.scalar(statement)
    if endpoint is None:
        raise WebhookEndpointNotFound("Webhook endpoint was not found")
    endpoint.status = "disabled"
    db.flush()
    return _view(endpoint)


__all__ = [
    "DEFAULT_ENDPOINT_LIST_LIMIT",
    "DEFAULT_MAX_ACTIVE_ENDPOINTS_PER_OWNER",
    "RegisteredWebhookEndpoint",
    "WebhookEndpointConflict",
    "WebhookEndpointNotFound",
    "WebhookEndpointQuotaExceeded",
    "WebhookEndpointView",
    "WebhookRegistryConfigurationError",
    "WebhookRegistryError",
    "WebhookSecretIntegrityError",
    "disable_webhook_endpoint",
    "list_webhook_endpoints",
    "register_webhook_endpoint",
]
