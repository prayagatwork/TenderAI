from __future__ import annotations

from typing import Annotated

from fastapi import Header, HTTPException, status

from app.core.config import get_settings


def _matches_api_key(provided: str | None, configured: list[str]) -> bool:
    from secrets import compare_digest

    supplied = (provided or "").strip()
    if not supplied:
        return False
    return any(compare_digest(supplied, candidate) for candidate in configured if candidate)


def require_admin_api_key(x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None) -> str:
    settings = get_settings()
    if not settings.api_key_auth_required:
        return "development-admin"
    if not settings.admin_api_key.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin API key is required in this environment but is not configured.",
        )
    if _matches_api_key(x_api_key, [settings.admin_api_key.strip()]):
        return "admin-api-key"
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid X-API-Key header required.",
        headers={"WWW-Authenticate": "ApiKey"},
    )


def require_partner_api_key(x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None) -> str:
    settings = get_settings()
    if not settings.api_key_auth_required:
        return "development-partner"
    configured_keys = settings.partner_api_key_list
    if not configured_keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Partner API key is required in this environment but is not configured.",
        )
    if _matches_api_key(x_api_key, configured_keys):
        return "partner-api-key"
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid X-API-Key header required.",
        headers={"WWW-Authenticate": "ApiKey"},
    )
