from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import jwt
from fastapi import HTTPException, status

from app.core.config import Settings
from app.models import PartnerAccount
from app.schemas.enterprise import WidgetSessionCreate


WIDGET_READ_SCOPES = "snapshots.read"
WIDGET_ANALYSIS_SCOPES = "analyses.write"
SUPPORTED_LOCALES = frozenset({"en", "hi", "gu", "mr"})


def canonical_origin(value: str, *, allow_localhost: bool = False) -> str:
    try:
        parsed = urlsplit(value.strip())
        # ``urllib.parse`` validates an out-of-range or malformed port only
        # when ``port`` is accessed, so keep that access inside the guarded
        # block as well.
        parsed_port = parsed.port
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid widget origin.") from exc
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    allowed_scheme = parsed.scheme == "https" or (
        allow_localhost and parsed.scheme == "http" and parsed.hostname in local_hosts
    )
    if (
        not allowed_scheme
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(
            status_code=422,
            detail="Widget origins must be HTTPS origins without credentials, paths, queries, or fragments.",
        )
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    default_port = (parsed.scheme == "https" and parsed_port in {None, 443}) or (
        parsed.scheme == "http" and parsed_port in {None, 80}
    )
    port = "" if default_port else f":{parsed_port}"
    return f"{parsed.scheme}://{host}{port}"


def _json_origins(account: PartnerAccount, settings: Settings) -> frozenset[str]:
    try:
        payload = json.loads(account.allowed_origins_json or "[]")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=503, detail="Partner origin configuration is invalid.") from exc
    if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
        raise HTTPException(status_code=503, detail="Partner origin configuration is invalid.")
    return frozenset(canonical_origin(item, allow_localhost=not settings.is_deployed) for item in payload)


def _brand(account: PartnerAccount) -> dict[str, str]:
    try:
        payload = json.loads(account.brand_json or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=503, detail="Partner brand configuration is invalid.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=503, detail="Partner brand configuration is invalid.")
    clean: dict[str, str] = {}
    allowed = {"name", "logo_url", "primary_color", "accent_color", "font_family", "support_url"}
    for key, value in payload.items():
        if key in allowed and isinstance(value, str) and len(value) <= 500:
            clean[key] = value
    return clean


def mint_widget_session(
    *,
    account: PartnerAccount,
    payload: WidgetSessionCreate,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, object]:
    if len(settings.widget_signing_key) < 32:
        raise HTTPException(status_code=503, detail="Widget session signing is unavailable.")
    if payload.locale.split("-", 1)[0] not in SUPPORTED_LOCALES:
        raise HTTPException(status_code=422, detail="Unsupported widget locale.")
    origin = canonical_origin(payload.allowed_origin, allow_localhost=not settings.is_deployed)
    if origin not in _json_origins(account, settings):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Widget origin is not registered.")
    issued_at = (now or datetime.now(UTC)).astimezone(UTC)
    expires_at = issued_at + timedelta(seconds=payload.ttl_seconds)
    subject_digest = hashlib.sha256(
        f"{account.public_id}\x00{payload.external_user_id}".encode("utf-8")
    ).hexdigest()[:40]
    scopes = WIDGET_READ_SCOPES if payload.access_mode == "snapshot_read" else WIDGET_ANALYSIS_SCOPES
    claims = {
        "iss": settings.widget_token_issuer,
        "aud": settings.widget_token_audience,
        "sub": f"widget:{subject_digest}",
        "jti": f"wgt_{uuid4().hex}",
        "iat": int(issued_at.timestamp()),
        "nbf": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "token_use": "widget",
        "tid": str(account.tenant_id),
        "pid": account.public_id,
        "origin": origin,
        "scope": scopes,
        "access_mode": payload.access_mode,
        "snapshot_id": payload.snapshot_id,
        "tender_ref": payload.tender_reference,
        "company_ref": payload.company_reference,
        "locale": payload.locale,
    }
    token = jwt.encode(claims, settings.widget_signing_key, algorithm="HS256", headers={"typ": "JWT"})
    return {
        "token": token,
        "expires_at": expires_at,
        "allowed_origin": origin,
        "brand": _brand(account),
        "locale": payload.locale,
        "access_mode": payload.access_mode,
        "snapshot_id": payload.snapshot_id,
    }


__all__ = [
    "SUPPORTED_LOCALES",
    "WIDGET_ANALYSIS_SCOPES",
    "WIDGET_READ_SCOPES",
    "canonical_origin",
    "mint_widget_session",
]
