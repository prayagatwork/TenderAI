"""Database-backed claiming and delivery for webhook outbox events.

The worker claims a bounded batch in a short transaction, commits the
``processing`` state before any network await, and then records each terminal
or retryable outcome in its own short transaction.  PostgreSQL and other known
capable dialects use ``FOR UPDATE SKIP LOCKED``; SQLite deliberately omits it.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, TypeAlias
from uuid import uuid4

import httpx
from sqlalchemy import Select, and_, inspect, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import OutboxEvent, PartnerAccount, UsageEvent, WebhookEndpoint
from app.services.billing_catalog import meter_unit_price
from app.services.immutable_audit import canonical_json
from app.services.tenancy import ownership_scope
from app.services.webhook_delivery import (
    DEFAULT_WEBHOOK_POLICY,
    Resolver,
    WebhookDeliveryError,
    WebhookDeliveryPolicy,
    WebhookDeliveryResult,
    WebhookSignatureError,
    WebhookTargetError,
    deliver_webhook,
)
from app.services.webhook_registry import (
    WebhookRegistryConfigurationError,
    WebhookSecretIntegrityError,
    _decrypt_endpoint_signing_secret,
)


Delivery: TypeAlias = Callable[..., Awaitable[WebhookDeliveryResult]]
_EVENT_TYPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
_SKIP_LOCKED_DIALECTS = frozenset({"postgresql", "mysql", "mariadb", "oracle"})
DEFAULT_CLAIM_LEASE_SECONDS = 1800
DEFAULT_MAX_FANOUT = 20


class WebhookOutboxError(RuntimeError):
    """Base error for invalid or unavailable outbox processing."""


class WebhookOutboxConfigurationError(WebhookOutboxError):
    """Raised before claiming when delivery configuration is unsafe."""


class WebhookOutboxPayloadError(WebhookOutboxError):
    """Raised for malformed persisted payloads without echoing their values."""


class WebhookOutboxLeaseLost(WebhookOutboxError):
    """Raised when another worker owns a reclaimed delivery lease."""


class WebhookOutboxOwnershipError(WebhookOutboxError):
    """Raised when event and endpoint ownership are inconsistent."""


class WebhookFanoutLimitError(WebhookOutboxError):
    """Raised before an event can expand beyond its bounded endpoint fan-out."""


@dataclass(frozen=True, slots=True)
class ClaimedOutboxEvent:
    """Secret- and payload-free claim receipt."""

    database_id: int
    event_id: str
    tenant_id: int
    event_type: str
    attempts: int
    lease_token: str = field(repr=False)
    reclaimed: bool = False


@dataclass(frozen=True, slots=True)
class OutboxEventDelivery:
    """Safe processing result for one durable event."""

    event_id: str
    status: str
    attempts: int
    http_attempts: int
    endpoint_ids: tuple[str, ...]
    error: str = ""


@dataclass(frozen=True, slots=True)
class OutboxDeliveryBatch:
    """Summary of one bounded worker pass."""

    results: tuple[OutboxEventDelivery, ...]

    @property
    def claimed(self) -> int:
        return len(self.results)

    @property
    def delivered(self) -> int:
        return sum(result.status == "delivered" for result in self.results)

    @property
    def pending(self) -> int:
        return sum(result.status == "pending" for result in self.results)

    @property
    def failed(self) -> int:
        return sum(result.status == "failed" for result in self.results)


@dataclass(frozen=True, slots=True)
class _EndpointTarget:
    public_id: str
    target_url: str
    signing_secret: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class _DeliveryWork:
    database_id: int
    event_id: str
    event_type: str
    prior_attempts: int
    lease_token: str = field(repr=False)
    payload: Mapping[str, object] = field(repr=False)
    endpoints: tuple[_EndpointTarget, ...] = field(repr=False)


def _selected_now(now: datetime | None) -> datetime:
    value = datetime.now(UTC) if now is None else now
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise WebhookOutboxError("now must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _positive_int(value: int, label: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise WebhookOutboxError(f"{label} must be between 1 and {maximum}")
    return value


def _claim_lease_seconds(value: int) -> int:
    selected = _positive_int(value, "lease_seconds", maximum=86_400)
    if selected < 30:
        raise WebhookOutboxError("lease_seconds must be between 30 and 86400")
    return selected


def _minimum_delivery_lease_seconds(
    policy: WebhookDeliveryPolicy,
    *,
    max_fanout: int,
) -> int:
    # One initial DNS validation plus one per HTTP attempt, a bounded attempt,
    # and the maximum jittered retry backoff. Add 10% and 30 seconds for local
    # preparation/outcome work so configured bounds cannot routinely outlive
    # ownership of the row they are updating.
    endpoint_bound = (
        (policy.max_attempts + 1) * policy.dns_timeout_seconds
        + policy.max_attempts * policy.attempt_timeout_seconds
        + max(0, policy.max_attempts - 1) * policy.backoff_max_seconds * 2
    )
    return math.ceil(endpoint_bound * max_fanout * 1.1) + 30


def _retry_seconds(value: float, label: str, *, maximum: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 <= value <= maximum
    ):
        raise WebhookOutboxError(f"{label} must be finite and between 0 and {maximum:g}")
    return float(value)


def _event_filter(event_types: Iterable[str] | None) -> tuple[str, ...] | None:
    if event_types is None:
        return None
    if isinstance(event_types, (str, bytes)) or not isinstance(event_types, Iterable):
        raise WebhookOutboxError("event_types must be an iterable of event type names")
    supplied = tuple(event_types)
    if not supplied or len(supplied) > 100:
        raise WebhookOutboxError("event_types must contain 1 to 100 values")
    if any(
        not isinstance(value, str) or not _EVENT_TYPE_RE.fullmatch(value)
        for value in supplied
    ):
        raise WebhookOutboxError("event_types contains a malformed event type")
    return tuple(dict.fromkeys(supplied))


def _delivery_hosts_and_key(settings: Settings) -> frozenset[str]:
    hosts = frozenset(settings.webhook_allowed_host_list)
    if not hosts or "*" in hosts:
        raise WebhookOutboxConfigurationError(
            "WEBHOOK_ALLOWED_HOSTS must contain exact destination hostnames"
        )
    try:
        key = settings.webhook_secret_key
    except (TypeError, ValueError) as exc:
        raise WebhookOutboxConfigurationError(
            "WEBHOOK_SECRET_KEY_B64 must contain a Base64-encoded 32-byte key"
        ) from exc
    if len(key) != 32:
        raise WebhookOutboxConfigurationError(
            "WEBHOOK_SECRET_KEY_B64 must contain a Base64-encoded 32-byte key"
        )
    return hosts


def _supports_skip_locked(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name in _SKIP_LOCKED_DIALECTS


def _claim_eligibility(*, now: datetime, lease_cutoff: datetime):
    return or_(
        and_(
            OutboxEvent.status == "pending",
            OutboxEvent.available_at <= now,
        ),
        and_(
            OutboxEvent.status == "processing",
            or_(
                OutboxEvent.locked_at.is_(None),
                OutboxEvent.locked_at <= lease_cutoff,
            ),
        ),
    )


def _claim_statement(
    *,
    now: datetime,
    lease_cutoff: datetime,
    tenant_id: int | None,
    event_types: tuple[str, ...] | None,
    limit: int,
    use_skip_locked: bool,
) -> Select[tuple[OutboxEvent]]:
    statement = (
        select(OutboxEvent)
        .where(_claim_eligibility(now=now, lease_cutoff=lease_cutoff))
        .order_by(OutboxEvent.available_at, OutboxEvent.id)
        .limit(limit)
    )
    if tenant_id is not None:
        statement = statement.where(OutboxEvent.tenant_id == tenant_id)
    if event_types is not None:
        statement = statement.where(OutboxEvent.event_type.in_(event_types))
    if use_skip_locked:
        statement = statement.with_for_update(skip_locked=True)
    return statement


async def claim_pending_outbox_events(
    db: Session,
    *,
    tenant_id: int | None = None,
    event_types: Iterable[str] | None = None,
    limit: int = 25,
    now: datetime | None = None,
    lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
) -> tuple[ClaimedOutboxEvent, ...]:
    """Atomically claim ready or stale-leased events and release locks promptly.

    This coroutine works with the application's synchronous SQLAlchemy
    ``Session``.  The query is short and contains no network work; delivery is
    awaited only after this function commits the claim transaction. Conditional
    updates provide compare-and-set claim ownership even on SQLite, while
    capable production dialects additionally use ``SKIP LOCKED``.
    """

    selected_now = _selected_now(now)
    selected_limit = _positive_int(limit, "limit", maximum=100)
    selected_lease_seconds = _claim_lease_seconds(lease_seconds)
    lease_cutoff = selected_now - timedelta(seconds=selected_lease_seconds)
    selected_types = _event_filter(event_types)
    if tenant_id is not None:
        tenant_id = _positive_int(tenant_id, "tenant_id", maximum=2**63 - 1)
    statement = _claim_statement(
        now=selected_now,
        lease_cutoff=lease_cutoff,
        tenant_id=tenant_id,
        event_types=selected_types,
        limit=selected_limit,
        use_skip_locked=_supports_skip_locked(db),
    )
    try:
        events = tuple(db.scalars(statement).all())
        receipts: list[ClaimedOutboxEvent] = []
        for event in events:
            lease_token = f"lck_{uuid4().hex}"
            reclaimed = event.status == "processing"
            claimed = db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event.id,
                    _claim_eligibility(now=selected_now, lease_cutoff=lease_cutoff),
                )
                .values(
                    status="processing",
                    locked_at=selected_now,
                    lock_token=lease_token,
                )
                .execution_options(synchronize_session=False)
            )
            if claimed.rowcount != 1:
                continue
            receipts.append(
                ClaimedOutboxEvent(
                    database_id=event.id,
                    event_id=event.public_id,
                    tenant_id=event.tenant_id,
                    event_type=event.event_type,
                    attempts=event.attempts,
                    lease_token=lease_token,
                    reclaimed=reclaimed,
                )
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return tuple(receipts)


def _strict_json_object(raw_payload: str) -> dict[str, object]:
    def reject_constant(_value: str) -> Any:
        raise ValueError("non-finite number")

    try:
        payload = json.loads(raw_payload, parse_constant=reject_constant)
    except (json.JSONDecodeError, TypeError, ValueError, RecursionError) as exc:
        raise WebhookOutboxPayloadError("Stored outbox payload is not strict JSON") from exc
    if not isinstance(payload, dict) or any(not isinstance(key, str) for key in payload):
        raise WebhookOutboxPayloadError("Stored outbox payload must be a JSON object")
    return payload


def _utc_isoformat(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _endpoint_accepts(endpoint: WebhookEndpoint, event_type: str) -> bool:
    try:
        values = json.loads(endpoint.event_types_json)
    except (json.JSONDecodeError, TypeError) as exc:
        raise WebhookOutboxConfigurationError("Stored webhook event types are invalid") from exc
    if (
        not isinstance(values, list)
        or not values
        or len(values) > 100
        or any(
            not isinstance(value, str)
            or (value != "*" and not _EVENT_TYPE_RE.fullmatch(value))
            for value in values
        )
    ):
        raise WebhookOutboxConfigurationError("Stored webhook event types are invalid")
    return "*" in values or event_type in values


def _prepare_delivery_work(
    db: Session,
    *,
    claim: ClaimedOutboxEvent,
    settings: Settings,
    max_fanout: int,
) -> _DeliveryWork | None:
    event = db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.id == claim.database_id,
            OutboxEvent.status == "processing",
            OutboxEvent.lock_token == claim.lease_token,
        )
    )
    if event is None:
        return None

    # NULL is an explicit tenant-global owner. A tenant-global event may only
    # reach tenant-global endpoints. A partner event may additionally reach
    # endpoints owned by that exact partner, but never another partner.
    if event.partner_account_id is not None:
        owner = db.scalar(
            select(PartnerAccount.id).where(
                PartnerAccount.id == event.partner_account_id,
                PartnerAccount.tenant_id == event.tenant_id,
                PartnerAccount.status == "active",
            )
        )
        if owner is None:
            raise WebhookOutboxOwnershipError(
                "Outbox partner account does not belong to the event tenant"
            )

    if event.endpoint_id is not None:
        endpoint = db.get(WebhookEndpoint, event.endpoint_id)
        if endpoint is None or endpoint.status != "active":
            endpoints: tuple[WebhookEndpoint, ...] = ()
        else:
            allowed_owner = (
                endpoint.partner_account_id is None
                or (
                    event.partner_account_id is not None
                    and endpoint.partner_account_id == event.partner_account_id
                )
            )
            if endpoint.tenant_id != event.tenant_id or not allowed_owner:
                raise WebhookOutboxOwnershipError(
                    "Targeted webhook endpoint does not belong to the event owner"
                )
            endpoints = (endpoint,)
    else:
        owner_filter = WebhookEndpoint.partner_account_id.is_(None)
        if event.partner_account_id is not None:
            owner_filter = or_(
                owner_filter,
                WebhookEndpoint.partner_account_id == event.partner_account_id,
            )
        endpoints = tuple(
            db.scalars(
                select(WebhookEndpoint)
                .where(
                    WebhookEndpoint.tenant_id == event.tenant_id,
                    WebhookEndpoint.status == "active",
                    owner_filter,
                )
                .order_by(WebhookEndpoint.id)
                .limit(max_fanout + 1)
            ).all()
        )
        if len(endpoints) > max_fanout:
            raise WebhookFanoutLimitError(
                "Active webhook endpoints exceed the event fan-out limit"
            )

    targets = tuple(
        _EndpointTarget(
            public_id=endpoint.public_id,
            target_url=endpoint.target_url,
            signing_secret=_decrypt_endpoint_signing_secret(endpoint, settings=settings),
        )
        for endpoint in endpoints
        if _endpoint_accepts(endpoint, event.event_type)
    )
    envelope: dict[str, object] = {
        "id": event.public_id,
        "type": event.event_type,
        "created_at": _utc_isoformat(event.created_at),
        "data": _strict_json_object(event.payload_json),
    }
    return _DeliveryWork(
        database_id=event.id,
        event_id=event.public_id,
        event_type=event.event_type,
        prior_attempts=event.attempts,
        lease_token=claim.lease_token,
        payload=envelope,
        endpoints=targets,
    )


def _safe_error(error: Exception) -> str:
    """Map failures to fixed messages; never persist exception text."""

    if isinstance(error, WebhookDeliveryError):
        status = error.status_code
        return (
            f"Webhook delivery failed with HTTP {status}"
            if isinstance(status, int)
            else "Webhook delivery failed within its transport bounds"
        )
    if isinstance(error, WebhookTargetError):
        return "Webhook destination validation failed"
    if isinstance(error, WebhookSignatureError):
        return "Webhook signing failed"
    if isinstance(error, WebhookSecretIntegrityError):
        return "Webhook signing secret is unavailable"
    if isinstance(error, (WebhookRegistryConfigurationError, WebhookOutboxConfigurationError)):
        return "Webhook service configuration is invalid"
    if isinstance(error, WebhookOutboxPayloadError):
        return "Stored outbox payload is invalid"
    if isinstance(error, WebhookOutboxOwnershipError):
        return "Webhook endpoint ownership is invalid"
    if isinstance(error, WebhookFanoutLimitError):
        return "Webhook endpoint fan-out limit exceeded"
    return "Webhook delivery failed"


def _is_terminal_failure(error: Exception, policy: WebhookDeliveryPolicy) -> bool:
    if isinstance(
        error,
        (
            WebhookOutboxPayloadError,
            WebhookOutboxConfigurationError,
            WebhookOutboxOwnershipError,
            WebhookFanoutLimitError,
            WebhookRegistryConfigurationError,
            WebhookSecretIntegrityError,
            WebhookSignatureError,
        ),
    ):
        return True
    if isinstance(error, WebhookDeliveryError) and isinstance(error.status_code, int):
        return error.status_code not in policy.retry_statuses
    return isinstance(error, WebhookOutboxError) and not isinstance(
        error, WebhookOutboxPayloadError
    )


def _next_available_at(
    now: datetime,
    *,
    attempts: int,
    retry_base_seconds: float,
    retry_max_seconds: float,
) -> datetime:
    delay = min(retry_max_seconds, retry_base_seconds * (2 ** max(attempts - 1, 0)))
    return now + timedelta(seconds=delay)


def _record_outcome(
    db: Session,
    *,
    work: _DeliveryWork,
    now: datetime,
    max_event_attempts: int,
    retry_base_seconds: float,
    retry_max_seconds: float,
    http_attempts: int,
    endpoint_ids: tuple[str, ...],
    error: Exception | None,
    terminal_failure: bool,
) -> OutboxEventDelivery:
    event = db.scalar(
        select(OutboxEvent)
        .where(
            OutboxEvent.id == work.database_id,
            OutboxEvent.status == "processing",
            OutboxEvent.lock_token == work.lease_token,
        )
        .with_for_update()
    )
    if event is None:
        raise WebhookOutboxLeaseLost(
            "Claimed outbox event lease changed before its outcome was recorded"
        )
    event.attempts = min(work.prior_attempts + 1, max_event_attempts)
    event.locked_at = None
    event.lock_token = None
    if error is None:
        event.status = "delivered"
        event.last_error = ""
        event.delivered_at = now
        bind = db.get_bind()
        usage_table_available = bind is not None and inspect(bind).has_table(UsageEvent.__tablename__)
        if endpoint_ids and usage_table_available:
            endpoints = list(
                db.scalars(
                    select(WebhookEndpoint).where(
                        WebhookEndpoint.tenant_id == event.tenant_id,
                        WebhookEndpoint.public_id.in_(endpoint_ids),
                    )
                )
            )
            grouped: dict[int | None, int] = {}
            for endpoint in endpoints:
                grouped[endpoint.partner_account_id] = grouped.get(endpoint.partner_account_id, 0) + 1
            for partner_account_id, quantity in grouped.items():
                account = db.get(PartnerAccount, partner_account_id) if partner_account_id else None
                plan_code = account.plan_code if account is not None else "pilot"
                db.add(
                    UsageEvent(
                        tenant_id=event.tenant_id,
                        partner_account_id=partner_account_id,
                        ownership_scope=ownership_scope(partner_account_id),
                        request_id=event.public_id[:100],
                        meter="webhook_delivery",
                        quantity=quantity,
                        unit_price_paise=meter_unit_price(plan_code, "webhook_delivery"),
                        metadata_json=canonical_json({"event_type": event.event_type}),
                        occurred_at=now,
                    )
                )
    else:
        event.last_error = _safe_error(error)
        event.delivered_at = None
        if terminal_failure or event.attempts >= max_event_attempts:
            event.status = "failed"
        else:
            event.status = "pending"
            event.available_at = _next_available_at(
                now,
                attempts=event.attempts,
                retry_base_seconds=retry_base_seconds,
                retry_max_seconds=retry_max_seconds,
            )
    result = OutboxEventDelivery(
        event_id=event.public_id,
        status=event.status,
        attempts=event.attempts,
        http_attempts=http_attempts,
        endpoint_ids=endpoint_ids,
        error=event.last_error,
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return result


def _requeue_unfinished(db: Session, leases: Iterable[tuple[int, str]]) -> None:
    changed = False
    try:
        for database_id, lease_token in leases:
            result = db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == database_id,
                    OutboxEvent.status == "processing",
                    OutboxEvent.lock_token == lease_token,
                )
                .values(status="pending", locked_at=None, lock_token=None)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount == 1:
                changed = True
        if changed:
            db.commit()
        else:
            db.rollback()
    except Exception:
        db.rollback()
        raise


async def deliver_pending_outbox_events(
    db: Session,
    *,
    settings: Settings,
    tenant_id: int | None = None,
    event_types: Iterable[str] | None = None,
    limit: int = 25,
    now: datetime | None = None,
    max_event_attempts: int = 5,
    retry_base_seconds: float = 30.0,
    retry_max_seconds: float = 3600.0,
    lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    max_fanout: int = DEFAULT_MAX_FANOUT,
    policy: WebhookDeliveryPolicy = DEFAULT_WEBHOOK_POLICY,
    resolver: Resolver | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    delivery: Delivery = deliver_webhook,
) -> OutboxDeliveryBatch:
    """Claim and deliver a bounded batch using stable event IDs for retries.

    ``attempts`` on the outbox row counts durable worker passes.  The injected
    delivery policy independently bounds HTTP retries within each pass, while
    ``http_attempts`` in the returned result reports those transport attempts.
    Tenant-global events (a NULL partner owner) only fan out to tenant-global
    endpoints. Partner events also fan out to that exact partner's endpoints.
    """

    selected_now = _selected_now(now)
    selected_max_attempts = _positive_int(
        max_event_attempts, "max_event_attempts", maximum=20
    )
    selected_retry_base = _retry_seconds(
        retry_base_seconds, "retry_base_seconds", maximum=86_400
    )
    selected_retry_max = _retry_seconds(
        retry_max_seconds, "retry_max_seconds", maximum=604_800
    )
    selected_lease_seconds = _claim_lease_seconds(lease_seconds)
    selected_max_fanout = _positive_int(max_fanout, "max_fanout", maximum=100)
    if selected_retry_base > selected_retry_max:
        raise WebhookOutboxError("retry_base_seconds cannot exceed retry_max_seconds")
    if not isinstance(policy, WebhookDeliveryPolicy):
        raise WebhookOutboxError("policy must be a WebhookDeliveryPolicy")
    if not callable(delivery):
        raise WebhookOutboxError("delivery must be callable")
    minimum_lease = _minimum_delivery_lease_seconds(
        policy,
        max_fanout=selected_max_fanout,
    )
    if selected_lease_seconds < minimum_lease:
        raise WebhookOutboxError(
            f"lease_seconds must be at least {minimum_lease} for the configured "
            "delivery policy and fan-out"
        )
    allowed_hosts = _delivery_hosts_and_key(settings)
    claims = await claim_pending_outbox_events(
        db,
        tenant_id=tenant_id,
        event_types=event_types,
        limit=limit,
        now=selected_now,
        lease_seconds=selected_lease_seconds,
    )
    unfinished = {claim.database_id: claim.lease_token for claim in claims}
    results: list[OutboxEventDelivery] = []
    try:
        for claim in claims:
            work: _DeliveryWork | None = None
            preparation_error: Exception | None = None
            try:
                work = _prepare_delivery_work(
                    db,
                    claim=claim,
                    settings=settings,
                    max_fanout=selected_max_fanout,
                )
                # End the read transaction before any outbound await.
                db.commit()
            except Exception as exc:
                db.rollback()
                preparation_error = exc

            if work is None:
                if preparation_error is None:
                    unfinished.pop(claim.database_id, None)
                    continue
                work = _DeliveryWork(
                    database_id=claim.database_id,
                    event_id=claim.event_id,
                    event_type=claim.event_type,
                    prior_attempts=claim.attempts,
                    lease_token=claim.lease_token,
                    payload={},
                    endpoints=(),
                )

            delivered_endpoint_ids: list[str] = []
            http_attempts = 0
            delivery_error = preparation_error
            if delivery_error is None and work.prior_attempts >= selected_max_attempts:
                delivery_error = WebhookOutboxError("Webhook event retry budget is exhausted")
            if delivery_error is None:
                for endpoint in work.endpoints:
                    kwargs: dict[str, object] = {
                        "event_id": work.event_id,
                        "policy": policy,
                        "allowed_hosts": allowed_hosts,
                    }
                    if resolver is not None:
                        kwargs["resolver"] = resolver
                    if transport is not None:
                        kwargs["transport"] = transport
                    try:
                        result = await delivery(
                            endpoint.target_url,
                            work.payload,
                            endpoint.signing_secret,
                            **kwargs,
                        )
                    except Exception as exc:
                        if isinstance(exc, WebhookDeliveryError):
                            http_attempts += max(0, exc.attempts)
                        delivery_error = exc
                        break
                    http_attempts += max(0, result.attempts)
                    delivered_endpoint_ids.append(endpoint.public_id)

            outcome = _record_outcome(
                db,
                work=work,
                now=selected_now,
                max_event_attempts=selected_max_attempts,
                retry_base_seconds=selected_retry_base,
                retry_max_seconds=selected_retry_max,
                http_attempts=http_attempts,
                endpoint_ids=tuple(delivered_endpoint_ids),
                error=delivery_error,
                terminal_failure=(
                    delivery_error is not None
                    and _is_terminal_failure(delivery_error, policy)
                ),
            )
            results.append(outcome)
            unfinished.pop(claim.database_id, None)
    finally:
        if unfinished:
            _requeue_unfinished(db, unfinished.items())
    return OutboxDeliveryBatch(results=tuple(results))


__all__ = [
    "ClaimedOutboxEvent",
    "DEFAULT_CLAIM_LEASE_SECONDS",
    "DEFAULT_MAX_FANOUT",
    "OutboxDeliveryBatch",
    "OutboxEventDelivery",
    "WebhookOutboxConfigurationError",
    "WebhookOutboxError",
    "WebhookOutboxLeaseLost",
    "WebhookOutboxOwnershipError",
    "WebhookOutboxPayloadError",
    "WebhookFanoutLimitError",
    "claim_pending_outbox_events",
    "deliver_pending_outbox_events",
]
