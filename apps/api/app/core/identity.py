"""Tenant-bound partner identity primitives.

This module deliberately has no FastAPI or database dependency.  Applications can
populate :class:`ApiKeyCredential` records from a secret manager/database and wrap
``ApiKeyIdentityProvider.authenticate`` in the framework-specific dependency.

Raw API keys are never retained.  Credentials contain a HMAC-SHA256 digest made
with a deployment pepper, and authentication compares every configured digest with
``secrets.compare_digest``.  Roles do not imply scopes: callers must grant and
check every capability explicitly.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from secrets import compare_digest


_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_PERMISSION_RE = re.compile(r"^[a-z][a-z0-9_.:-]{0,127}$")
_MIN_API_KEY_LENGTH = 32
_MAX_API_KEY_LENGTH = 512
_MIN_PEPPER_BYTES = 32
_DIGEST_CONTEXT = b"TenderAI partner API key v1\x00"


class IdentityError(Exception):
    """Base error for identity operations."""


class AuthenticationDenied(IdentityError):
    """Raised for every authentication failure without leaking its cause."""

    def __init__(self) -> None:
        super().__init__("Authentication failed.")


class AuthorizationDenied(IdentityError):
    """Raised when an authenticated identity lacks an explicit grant."""


class IdentityConfigurationError(ValueError):
    """Raised for an unsafe or ambiguous identity configuration."""


def _validate_identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER_RE.fullmatch(value):
        raise IdentityConfigurationError(
            f"{label} must be 1-128 characters using letters, numbers, '.', '_', ':', or '-'."
        )
    return value


def _validate_permission(value: str, label: str) -> str:
    if not isinstance(value, str) or not _PERMISSION_RE.fullmatch(value):
        raise IdentityConfigurationError(
            f"{label} must be a lowercase permission name of at most 128 characters."
        )
    return value


def _as_utc(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise IdentityConfigurationError(f"{label} must be timezone-aware.")
    return value.astimezone(timezone.utc)


def _validate_pepper(pepper: bytes) -> bytes:
    if not isinstance(pepper, bytes) or len(pepper) < _MIN_PEPPER_BYTES:
        raise IdentityConfigurationError(
            f"The API-key pepper must contain at least {_MIN_PEPPER_BYTES} bytes."
        )
    return bytes(pepper)


def _validate_api_key(api_key: str | None) -> bytes:
    if not isinstance(api_key, str):
        raise AuthenticationDenied()
    if not (_MIN_API_KEY_LENGTH <= len(api_key) <= _MAX_API_KEY_LENGTH):
        raise AuthenticationDenied()
    try:
        encoded = api_key.encode("ascii", errors="strict")
    except UnicodeEncodeError as exc:
        raise AuthenticationDenied() from exc
    if any(byte < 33 or byte > 126 for byte in encoded):
        raise AuthenticationDenied()
    return encoded


def derive_api_key_digest(api_key: str, pepper: bytes) -> bytes:
    """Derive the non-reversible credential digest stored by the identity provider."""

    encoded = _validate_api_key(api_key)
    validated_pepper = _validate_pepper(pepper)
    return hmac.new(validated_pepper, _DIGEST_CONTEXT + encoded, hashlib.sha256).digest()


@dataclass(frozen=True, slots=True)
class PartnerIdentity:
    """An explicitly tenant-bound service or human partner identity."""

    partner_id: str
    tenant_id: str
    subject_id: str
    roles: frozenset[str] = field(default_factory=frozenset)
    scopes: frozenset[str] = field(default_factory=frozenset)
    active: bool = True
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.partner_id, "partner_id")
        _validate_identifier(self.tenant_id, "tenant_id")
        _validate_identifier(self.subject_id, "subject_id")

        roles = frozenset(_validate_permission(role, "role") for role in self.roles)
        scopes = frozenset(_validate_permission(scope, "scope") for scope in self.scopes)
        object.__setattr__(self, "roles", roles)
        object.__setattr__(self, "scopes", scopes)
        if self.expires_at is not None:
            object.__setattr__(self, "expires_at", _as_utc(self.expires_at, "expires_at"))


@dataclass(frozen=True, slots=True)
class ApiKeyCredential:
    """A key identifier and digest bound to exactly one partner identity."""

    key_id: str
    key_digest: bytes = field(repr=False)
    identity: PartnerIdentity

    def __post_init__(self) -> None:
        _validate_identifier(self.key_id, "key_id")
        if not isinstance(self.key_digest, bytes) or len(self.key_digest) != hashlib.sha256().digest_size:
            raise IdentityConfigurationError("key_digest must be a 32-byte SHA-256 digest.")
        object.__setattr__(self, "key_digest", bytes(self.key_digest))

    @classmethod
    def bind(
        cls,
        *,
        key_id: str,
        api_key: str,
        identity: PartnerIdentity,
        pepper: bytes,
    ) -> "ApiKeyCredential":
        """Create a stored credential without retaining the supplied raw API key."""

        return cls(
            key_id=key_id,
            key_digest=derive_api_key_digest(api_key, pepper),
            identity=identity,
        )


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Authenticated request context with exact tenant and permission checks."""

    identity: PartnerIdentity
    credential_id: str
    authenticated_at: datetime

    def __post_init__(self) -> None:
        _validate_identifier(self.credential_id, "credential_id")
        object.__setattr__(
            self,
            "authenticated_at",
            _as_utc(self.authenticated_at, "authenticated_at"),
        )

    @property
    def tenant_id(self) -> str:
        return self.identity.tenant_id

    @property
    def partner_id(self) -> str:
        return self.identity.partner_id

    @property
    def subject_id(self) -> str:
        return self.identity.subject_id

    def require_tenant(self, tenant_id: str) -> "TenantContext":
        try:
            expected = _validate_identifier(tenant_id, "tenant_id")
        except IdentityConfigurationError as exc:
            raise AuthorizationDenied("Tenant access denied.") from exc
        if not compare_digest(self.tenant_id, expected):
            raise AuthorizationDenied("Tenant access denied.")
        return self

    def require_scope(self, scope: str) -> "TenantContext":
        return self.require_scopes((scope,))

    def require_scopes(self, scopes: Iterable[str]) -> "TenantContext":
        try:
            required = frozenset(_validate_permission(scope, "scope") for scope in scopes)
        except IdentityConfigurationError as exc:
            raise AuthorizationDenied("Scope access denied.") from exc
        if not required or not required.issubset(self.identity.scopes):
            raise AuthorizationDenied("Scope access denied.")
        return self

    def require_role(self, role: str) -> "TenantContext":
        try:
            required = _validate_permission(role, "role")
        except IdentityConfigurationError as exc:
            raise AuthorizationDenied("Role access denied.") from exc
        if required not in self.identity.roles:
            raise AuthorizationDenied("Role access denied.")
        return self

    def require_any_role(self, roles: Iterable[str]) -> "TenantContext":
        try:
            required = frozenset(_validate_permission(role, "role") for role in roles)
        except IdentityConfigurationError as exc:
            raise AuthorizationDenied("Role access denied.") from exc
        if not required or self.identity.roles.isdisjoint(required):
            raise AuthorizationDenied("Role access denied.")
        return self


class ApiKeyIdentityProvider:
    """Authenticate API keys against a strict, immutable credential registry."""

    def __init__(
        self,
        credentials: Iterable[ApiKeyCredential],
        *,
        pepper: bytes,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._pepper = _validate_pepper(pepper)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._credentials = tuple(credentials)

        key_ids: set[str] = set()
        digests: set[bytes] = set()
        for credential in self._credentials:
            if not isinstance(credential, ApiKeyCredential):
                raise IdentityConfigurationError("credentials must contain ApiKeyCredential values.")
            if credential.key_id in key_ids:
                raise IdentityConfigurationError("Duplicate API-key identifiers are not allowed.")
            if credential.key_digest in digests:
                raise IdentityConfigurationError("One API key cannot map to multiple credentials.")
            key_ids.add(credential.key_id)
            digests.add(credential.key_digest)

    def authenticate(
        self,
        api_key: str | None,
        *,
        expected_tenant_id: str | None = None,
        required_scopes: Iterable[str] = (),
        required_roles: Iterable[str] = (),
    ) -> TenantContext:
        """Return a tenant context or fail with the same generic auth error.

        Empty credential registries, missing keys, inactive identities, expiry,
        tenant mismatch, and unknown keys all deny access.  Required roles/scopes
        are checked after authentication and raise :class:`AuthorizationDenied`.
        """

        try:
            candidate_digest = derive_api_key_digest(api_key or "", self._pepper)
        except (AuthenticationDenied, IdentityConfigurationError) as exc:
            raise AuthenticationDenied() from exc

        matched: ApiKeyCredential | None = None
        # Deliberately examine the entire registry so the match position does not
        # become an observable timing signal.
        for credential in self._credentials:
            if compare_digest(candidate_digest, credential.key_digest):
                matched = credential

        now = self._clock()
        try:
            now = _as_utc(now, "clock result")
        except IdentityConfigurationError as exc:
            raise IdentityConfigurationError("The identity clock must return an aware datetime.") from exc

        if matched is None or not matched.identity.active:
            raise AuthenticationDenied()
        if matched.identity.expires_at is not None and now >= matched.identity.expires_at:
            raise AuthenticationDenied()
        if expected_tenant_id is not None:
            try:
                expected = _validate_identifier(expected_tenant_id, "expected_tenant_id")
            except IdentityConfigurationError as exc:
                raise AuthenticationDenied() from exc
            if not compare_digest(matched.identity.tenant_id, expected):
                raise AuthenticationDenied()

        context = TenantContext(
            identity=matched.identity,
            credential_id=matched.key_id,
            authenticated_at=now,
        )
        required_scope_set = tuple(required_scopes)
        required_role_set = tuple(required_roles)
        if required_scope_set:
            context.require_scopes(required_scope_set)
        if required_role_set:
            for role in required_role_set:
                context.require_role(role)
        return context


__all__ = [
    "ApiKeyCredential",
    "ApiKeyIdentityProvider",
    "AuthenticationDenied",
    "AuthorizationDenied",
    "IdentityConfigurationError",
    "IdentityError",
    "PartnerIdentity",
    "TenantContext",
    "derive_api_key_digest",
]
