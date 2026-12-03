"""Enterprise request authentication and tenant-bound authorization.

Partner service credentials are stored as peppered HMAC digests. Human users are
validated against an asymmetric OIDC issuer and a local active-user record. The
browser widget receives a separate, short-lived HS256 token with an origin and a
small fixed scope set; that key is never accepted as an OIDC key.
"""

from __future__ import annotations

import json
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated, Any, Iterable

import httpx
import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from jwt import InvalidTokenError, PyJWKClient, PyJWKClientError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.identity import (
    ApiKeyCredential,
    ApiKeyIdentityProvider,
    AuthenticationDenied,
    AuthorizationDenied,
    IdentityConfigurationError,
    PartnerIdentity,
    TenantContext,
)
from app.db.session import get_db
from app.models import PartnerAccount, Tenant, User
from app.services.tenancy import default_tenant


KNOWN_SCOPES = frozenset(
    {
        "analyses.read",
        "analyses.write",
        "audit.read",
        "benchmarks.read",
        "benchmarks.write",
        "documents.read",
        "documents.write",
        "outcomes.read",
        "outcomes.write",
        "snapshots.read",
        "usage.read",
        "webhooks.read",
        "webhooks.write",
        "widget.sessions.write",
        "workspaces.read",
        "workspaces.write",
        "reviews.write",
    }
)

ROLE_SCOPES: dict[str, frozenset[str]] = {
    "admin": KNOWN_SCOPES,
    "analyst": frozenset(
        {
            "analyses.read",
            "analyses.write",
            "documents.read",
            "documents.write",
            "snapshots.read",
            "workspaces.read",
            "workspaces.write",
            "reviews.write",
            "outcomes.write",
        }
    ),
    "reviewer": frozenset(
        {
            "analyses.read",
            "documents.read",
            "snapshots.read",
            "workspaces.read",
            "reviews.write",
        }
    ),
    "viewer": frozenset(
        {
            "analyses.read",
            "documents.read",
            "snapshots.read",
            "workspaces.read",
        }
    ),
}

WIDGET_MODE_SCOPES: dict[str, frozenset[str]] = {
    "snapshot_read": frozenset({"snapshots.read"}),
    "analysis_create": frozenset({"analyses.write"}),
}


@dataclass(frozen=True, slots=True)
class RequestPrincipal:
    context: TenantContext
    tenant_db_id: int
    authentication_scheme: str
    partner_account_id: int | None = None
    allowed_origin: str = ""
    tender_reference: str = ""
    company_reference: str = ""
    widget_access_mode: str = ""
    snapshot_id: str = ""

    @property
    def tenant_id(self) -> str:
        return self.context.tenant_id

    @property
    def partner_id(self) -> str:
        return self.context.partner_id

    @property
    def subject_id(self) -> str:
        return self.context.subject_id

    @property
    def roles(self) -> frozenset[str]:
        return self.context.identity.roles

    @property
    def scopes(self) -> frozenset[str]:
        return self.context.identity.scopes

    def require_scope(self, scope: str) -> "RequestPrincipal":
        try:
            self.context.require_scope(scope)
        except AuthorizationDenied as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permission.") from exc
        return self

    def require_any_role(self, roles: Iterable[str]) -> "RequestPrincipal":
        try:
            self.context.require_any_role(roles)
        except AuthorizationDenied as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role.") from exc
        return self


def _json_string_set(value: str, *, field: str, allowed: frozenset[str] | None = None) -> frozenset[str]:
    try:
        payload = json.loads(value or "[]")
    except json.JSONDecodeError as exc:
        raise IdentityConfigurationError(f"{field} must be valid JSON.") from exc
    if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
        raise IdentityConfigurationError(f"{field} must be a JSON string array.")
    normalized = frozenset(item.strip().lower() for item in payload if item.strip())
    if allowed is not None and not normalized.issubset(allowed):
        raise IdentityConfigurationError(f"{field} contains an unknown permission.")
    return normalized


def _claim_string_set(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        items = value.split()
    elif isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        items = list(value)
    else:
        raise AuthenticationDenied()
    return frozenset(item.strip().lower() for item in items if item.strip())


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication failed.",
        headers={"WWW-Authenticate": "Bearer, ApiKey"},
    )


def _account_credentials(
    db: Session,
    settings: Settings,
    *,
    key_prefix: str,
) -> tuple[tuple[ApiKeyCredential, ...], dict[str, PartnerAccount]]:
    # The public random prefix is an indexed selector, not a secret. Bounding
    # candidates prevents unauthenticated invalid keys from turning auth into a
    # full partner-table scan. Provisioning enforces practical prefix uniqueness.
    accounts = list(
        db.scalars(
            select(PartnerAccount)
            .where(PartnerAccount.status == "active", PartnerAccount.key_prefix == key_prefix)
            .order_by(PartnerAccount.id)
            .limit(8)
        )
    )
    credentials: list[ApiKeyCredential] = []
    account_by_key_id: dict[str, PartnerAccount] = {}
    for account in accounts:
        try:
            digest = bytes.fromhex(account.key_digest)
            roles = _json_string_set(account.roles_json, field="roles_json")
            scopes = _json_string_set(account.scopes_json, field="scopes_json", allowed=KNOWN_SCOPES)
            identity = PartnerIdentity(
                partner_id=account.public_id,
                tenant_id=str(account.tenant_id),
                subject_id=f"partner:{account.public_id}",
                roles=roles,
                scopes=scopes,
            )
            credential = ApiKeyCredential(key_id=account.public_id, key_digest=digest, identity=identity)
        except (ValueError, IdentityConfigurationError):
            # A malformed credential is never made usable. Production readiness
            # and operator telemetry should surface the invalid account.
            continue
        credentials.append(credential)
        account_by_key_id[account.public_id] = account
    return tuple(credentials), account_by_key_id


def _authenticate_api_key(api_key: str, db: Session, settings: Settings) -> RequestPrincipal:
    if len(settings.identity_hmac_pepper) < 32:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Identity provider is unavailable.")
    credentials, accounts = _account_credentials(db, settings, key_prefix=api_key[:16])
    try:
        context = ApiKeyIdentityProvider(credentials, pepper=settings.identity_hmac_pepper).authenticate(api_key)
    except AuthenticationDenied as exc:
        raise _unauthorized() from exc
    except IdentityConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Identity provider is unavailable.") from exc
    account = accounts.get(context.credential_id)
    tenant = db.get(Tenant, account.tenant_id if account else 0)
    if account is None or tenant is None:
        raise _unauthorized()
    return RequestPrincipal(
        context=context,
        tenant_db_id=tenant.id,
        authentication_scheme="api_key",
        partner_account_id=account.id,
    )


class StrictPyJWKClient(PyJWKClient):
    """Bounded JWKS fetcher with redirects and ambient proxies disabled."""

    def fetch_data(self) -> Any:
        try:
            with httpx.Client(
                follow_redirects=False,
                trust_env=False,
                timeout=httpx.Timeout(5.0),
            ) as client:
                with client.stream(
                    "GET",
                    self.uri,
                    headers={"Accept": "application/json", **self.headers},
                ) as response:
                    declared_length = int(response.headers.get("Content-Length", "0") or 0)
                    if response.status_code != 200 or declared_length > 1024 * 1024:
                        raise PyJWKClientError("JWKS endpoint returned an unsafe response.")
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > 1024 * 1024:
                            raise PyJWKClientError("JWKS endpoint returned an unsafe response.")
            payload = json.loads(bytes(body))
            if not isinstance(payload, dict):
                raise PyJWKClientError("JWKS endpoint did not return a JSON object.")
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise PyJWKClientError("JWKS endpoint is unavailable.") from exc
        if self.jwk_set_cache is not None:
            self.jwk_set_cache.put(payload)
        return payload


@lru_cache(maxsize=8)
def _jwk_client(jwks_url: str) -> PyJWKClient:
    return StrictPyJWKClient(jwks_url, cache_keys=True, lifespan=300, timeout=5)


def _decode_oidc_token(token: str, settings: Settings) -> dict[str, Any]:
    if not settings.oidc_enabled or not settings.oidc_algorithm_list:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="SSO provider is unavailable.")
    if not isinstance(token, str) or not 1 <= len(token) <= 16_384:
        raise _unauthorized()
    try:
        header = jwt.get_unverified_header(token)
        algorithm = header.get("alg")
        if not isinstance(algorithm, str) or algorithm not in settings.oidc_algorithm_list:
            raise InvalidTokenError("Unexpected signing algorithm")
        signing_key = _jwk_client(settings.oidc_jwks_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=settings.oidc_algorithm_list,
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            leeway=settings.jwt_clock_skew_seconds,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except (InvalidTokenError, PyJWKClientError, ValueError, TypeError) as exc:
        raise _unauthorized() from exc
    if not isinstance(claims, dict):
        raise _unauthorized()
    return claims


def _resolve_claim_tenant(db: Session, raw_tenant: Any) -> Tenant:
    if isinstance(raw_tenant, int) and raw_tenant > 0:
        tenant = db.get(Tenant, raw_tenant)
    elif isinstance(raw_tenant, str) and raw_tenant.isdigit():
        tenant = db.get(Tenant, int(raw_tenant))
    elif isinstance(raw_tenant, str) and raw_tenant:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == raw_tenant))
    else:
        tenant = None
    if tenant is None:
        raise _unauthorized()
    return tenant


def _authenticate_oidc(token: str, db: Session, settings: Settings) -> RequestPrincipal:
    claims = _decode_oidc_token(token, settings)
    tenant = _resolve_claim_tenant(db, claims.get(settings.oidc_tenant_claim))
    subject = claims.get("sub")
    email = claims.get("email")
    if not isinstance(subject, str) or not subject or len(subject) > 200:
        raise _unauthorized()
    if not isinstance(email, str) or not email or len(email) > 255:
        raise _unauthorized()
    if claims.get("email_verified") is not True:
        raise _unauthorized()
    user = db.scalar(
        select(User).where(
            User.tenant_id == tenant.id,
            User.oidc_issuer == settings.oidc_issuer,
            User.oidc_subject == subject,
            User.is_active.is_(True),
        )
    )
    if user is None:
        raise _unauthorized()
    if not hmac.compare_digest(
        user.email.strip().casefold().encode("utf-8"),
        email.strip().casefold().encode("utf-8"),
    ):
        raise _unauthorized()
    local_role = (user.role or "viewer").strip().lower()
    role_scopes = ROLE_SCOPES.get(local_role)
    if role_scopes is None:
        raise _unauthorized()
    asserted_roles = _claim_string_set(claims.get(settings.oidc_roles_claim))
    if asserted_roles and local_role not in asserted_roles:
        raise _unauthorized()
    asserted_scopes = _claim_string_set(claims.get(settings.oidc_scopes_claim))
    effective_scopes = role_scopes if not asserted_scopes else role_scopes.intersection(asserted_scopes)
    safe_subject = "oidc:" + hashlib.sha256(subject.encode("utf-8")).hexdigest()[:40]
    identity = PartnerIdentity(
        partner_id="sso",
        tenant_id=str(tenant.id),
        subject_id=safe_subject,
        roles=frozenset({local_role}),
        scopes=effective_scopes,
    )
    context = TenantContext(identity=identity, credential_id="oidc", authenticated_at=datetime.now(UTC))
    return RequestPrincipal(context=context, tenant_db_id=tenant.id, authentication_scheme="oidc")


def _decode_widget_token(token: str, db: Session, settings: Settings) -> RequestPrincipal | None:
    if len(settings.widget_signing_key) < 32:
        return None
    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError:
        return None
    if header.get("alg") != "HS256":
        return None
    try:
        claims = jwt.decode(
            token,
            settings.widget_signing_key,
            algorithms=["HS256"],
            audience=settings.widget_token_audience,
            issuer=settings.widget_token_issuer,
            leeway=settings.jwt_clock_skew_seconds,
            options={
                "require": [
                    "exp",
                    "iat",
                    "iss",
                    "aud",
                    "sub",
                    "jti",
                    "token_use",
                    "tid",
                    "pid",
                    "origin",
                    "access_mode",
                    "snapshot_id",
                ]
            },
        )
    except InvalidTokenError as exc:
        raise _unauthorized() from exc
    if claims.get("token_use") != "widget":
        raise _unauthorized()
    tenant = _resolve_claim_tenant(db, claims.get("tid"))
    partner_id = claims.get("pid")
    subject = claims.get("sub")
    origin = claims.get("origin")
    tender_reference = claims.get("tender_ref")
    company_reference = claims.get("company_ref")
    access_mode = claims.get("access_mode")
    snapshot_id = claims.get("snapshot_id")
    if not all(
        isinstance(value, str) and value
        for value in (partner_id, subject, origin, tender_reference, company_reference)
    ) or not isinstance(access_mode, str) or not isinstance(snapshot_id, str):
        raise _unauthorized()
    account = db.scalar(
        select(PartnerAccount).where(
            PartnerAccount.public_id == partner_id,
            PartnerAccount.tenant_id == tenant.id,
            PartnerAccount.status == "active",
        )
    )
    if account is None:
        raise _unauthorized()
    scopes = _claim_string_set(claims.get("scope"))
    expected_scopes = WIDGET_MODE_SCOPES.get(access_mode)
    if expected_scopes is None or scopes != expected_scopes:
        raise _unauthorized()
    if access_mode == "snapshot_read" and not snapshot_id:
        raise _unauthorized()
    if access_mode == "analysis_create" and snapshot_id:
        raise _unauthorized()
    identity = PartnerIdentity(
        partner_id=account.public_id,
        tenant_id=str(tenant.id),
        subject_id=subject[:128],
        roles=frozenset({"widget"}),
        scopes=scopes,
        expires_at=datetime.fromtimestamp(int(claims["exp"]), tz=UTC),
    )
    context = TenantContext(identity=identity, credential_id=str(claims["jti"])[:128], authenticated_at=datetime.now(UTC))
    return RequestPrincipal(
        context=context,
        tenant_db_id=tenant.id,
        authentication_scheme="widget",
        partner_account_id=account.id,
        allowed_origin=origin,
        tender_reference=tender_reference[:220],
        company_reference=company_reference[:220],
        widget_access_mode=access_mode,
        snapshot_id=snapshot_id[:80],
    )


def _development_principal(db: Session) -> RequestPrincipal:
    tenant = default_tenant(db)
    identity = PartnerIdentity(
        partner_id="development",
        tenant_id=str(tenant.id),
        subject_id="development-user",
        roles=frozenset({"admin"}),
        scopes=KNOWN_SCOPES,
    )
    return RequestPrincipal(
        context=TenantContext(identity=identity, credential_id="development", authenticated_at=datetime.now(UTC)),
        tenant_db_id=tenant.id,
        authentication_scheme="development",
    )


def authenticate_request(
    request: Request,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    db: Session = Depends(get_db),
) -> RequestPrincipal:
    settings = get_settings()
    bearer = ""
    if authorization:
        scheme, separator, value = authorization.partition(" ")
        if separator != " " or scheme.lower() != "bearer" or not value.strip():
            raise _unauthorized()
        bearer = value.strip()
    supplied_api_key = (x_api_key or "").strip()
    if bearer and supplied_api_key:
        raise _unauthorized()
    if supplied_api_key:
        principal = _authenticate_api_key(supplied_api_key, db, settings)
    elif bearer:
        principal = _decode_widget_token(bearer, db, settings)
        if principal is None:
            principal = _authenticate_oidc(bearer, db, settings)
    elif not settings.api_key_auth_required:
        principal = _development_principal(db)
    else:
        raise _unauthorized()
    request.state.principal = principal
    return principal


def require_scope(scope: str):
    if scope not in KNOWN_SCOPES:
        raise ValueError(f"Unknown scope: {scope}")

    def dependency(principal: RequestPrincipal = Depends(authenticate_request)) -> RequestPrincipal:
        return principal.require_scope(scope)

    return dependency


def enforce_widget_origin(request: Request, principal: RequestPrincipal) -> None:
    if principal.authentication_scheme != "widget":
        return
    origin = (request.headers.get("Origin") or "").rstrip("/")
    if not origin or origin != principal.allowed_origin.rstrip("/"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Widget origin is not allowed.")


__all__ = [
    "KNOWN_SCOPES",
    "ROLE_SCOPES",
    "RequestPrincipal",
    "authenticate_request",
    "enforce_widget_origin",
    "require_scope",
]
