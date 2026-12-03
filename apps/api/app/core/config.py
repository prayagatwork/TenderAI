import base64
import binascii
import ipaddress
import json
from functools import lru_cache
from pathlib import Path
import shutil
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "TenderAI Enterprise"
    api_prefix: str = "/api"
    # Fail closed when deployments forget to set ENVIRONMENT. Local and test
    # execution opt in explicitly through .env, Compose, or the test fixture.
    environment: Literal["development", "test", "staging", "production"] = "production"
    database_url: str = "sqlite:///./tenderai.db"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    cors_allow_credentials: bool = False
    allowed_hosts: str = "localhost,127.0.0.1,0.0.0.0,testserver"
    enable_api_docs: bool | None = None
    seed_csv_path: str = "../../dryrun0/cppp_enriched_latest_tenders.csv"
    source_registry_path: str = "../../data/sources.yaml"
    upload_dir: str = "./storage/uploads"
    max_upload_mb: int = Field(default=25, ge=1, le=250)
    allowed_source_hosts: str = (
        "eprocure.gov.in,bidplus.gem.gov.in,gem.gov.in,ireps.gov.in,mstcecommerce.com,"
        "nprocure.com,mahatenders.gov.in,tntenders.gov.in,delhietenders.gov.in"
    )
    http_timeout_seconds: int = Field(default=30, ge=1, le=120)
    max_source_html_mb: int = Field(default=5, ge=1, le=25)
    max_document_download_mb: int = Field(default=50, ge=1, le=250)
    openai_api_key: str = ""
    openai_model: str = "gpt-5.4-nano"
    openai_timeout_seconds: int = Field(default=18, ge=3, le=60)
    api_key_auth_enabled: bool | None = None
    enable_legacy_api: bool | None = None
    admin_api_key: str = ""
    partner_api_keys: str = ""

    # Enterprise identity. Raw partner keys are never configured here; partner
    # accounts store only peppered HMAC digests. Keys and peppers belong in a
    # secret manager and are injected at runtime.
    identity_hmac_pepper_b64: str = ""
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    oidc_allowed_hosts: str = ""
    oidc_algorithms: str = "RS256"
    oidc_tenant_claim: str = "tenant_slug"
    oidc_roles_claim: str = "roles"
    oidc_scopes_claim: str = "scope"
    jwt_clock_skew_seconds: int = Field(default=30, ge=0, le=300)
    widget_signing_key_b64: str = ""
    widget_token_issuer: str = "tenderai-widget"
    widget_token_audience: str = "tenderai-api"

    # Enterprise data plane.
    storage_backend: str = "local"
    storage_encryption_key_b64: str = ""
    storage_encryption_key_id: str = ""
    s3_bucket: str = ""
    s3_region: str = ""
    s3_endpoint_url: str = ""
    s3_kms_key_id: str = ""
    malware_scanner: str = "disabled"
    clamav_host: str = ""
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: int = Field(default=15, ge=1, le=60)
    redis_url: str = ""
    default_requests_per_minute: int = Field(default=60, ge=1, le=100_000)
    webhook_secret_key_b64: str = ""
    webhook_allowed_hosts: str = ""
    audit_signing_key_b64: str = ""
    audit_signing_key_id: str = ""
    audit_verification_keys_json: str = "{}"
    allow_legacy_unkeyed_audit: bool = False
    retain_seed_data_in_production: bool = False

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.cors_allow_credentials and "*" in self.cors_origin_list:
            raise ValueError("CORS_ALLOW_CREDENTIALS cannot be enabled with wildcard CORS origins")
        if self.is_deployed and "*" in self.allowed_host_list:
            raise ValueError("ALLOWED_HOSTS cannot contain '*' in deployed environments")
        if self.storage_backend not in {"local", "s3"}:
            raise ValueError("STORAGE_BACKEND must be 'local' or 's3'")
        if self.malware_scanner not in {"disabled", "clamav"}:
            raise ValueError("MALWARE_SCANNER must be 'disabled' or 'clamav'")
        algorithms = self.oidc_algorithm_list
        if any(value.lower() == "none" or value.startswith("HS") for value in algorithms):
            raise ValueError("OIDC_ALGORITHMS must use asymmetric algorithms and cannot include 'none' or HMAC")
        for claim_name in (self.oidc_tenant_claim, self.oidc_roles_claim, self.oidc_scopes_claim):
            if not claim_name or len(claim_name) > 128 or not claim_name.replace("_", "").isalnum():
                raise ValueError("OIDC claim names must contain only letters, digits, and underscores")
        oidc_values = (self.oidc_issuer, self.oidc_audience, self.oidc_jwks_url)
        if any(oidc_values) and not all(oidc_values):
            raise ValueError("OIDC_ISSUER, OIDC_AUDIENCE, and OIDC_JWKS_URL must be configured together")
        for label, value in (("OIDC_ISSUER", self.oidc_issuer), ("OIDC_JWKS_URL", self.oidc_jwks_url)):
            if not value:
                continue
            try:
                parsed = urlsplit(value)
                hostname = parsed.hostname
                parsed_port = parsed.port
            except ValueError as exc:
                raise ValueError(f"{label} is not a valid HTTPS URL") from exc
            if (
                parsed.scheme != "https"
                or not hostname
                or hostname.endswith(".")
                or parsed.username is not None
                or parsed.password is not None
                or parsed.fragment
                or parsed.query
                or parsed_port not in {None, 443}
            ):
                raise ValueError(f"{label} must be a canonical HTTPS URL on port 443 without credentials, query, or fragment")
            normalized_host = hostname.lower().rstrip(".")
            if normalized_host == "localhost" or normalized_host.endswith(
                (".localhost", ".local", ".internal", ".home.arpa")
            ):
                raise ValueError(f"{label} cannot target a local or internal hostname")
            try:
                address = ipaddress.ip_address(normalized_host)
            except ValueError:
                pass
            else:
                if not address.is_global:
                    raise ValueError(f"{label} cannot target a private or reserved address")
            if self.oidc_allowed_host_list and hostname.lower() not in self.oidc_allowed_host_list:
                raise ValueError(f"{label} host is not present in OIDC_ALLOWED_HOSTS")
        if bool(self.audit_signing_key_b64) != bool(self.audit_signing_key_id):
            raise ValueError("AUDIT_SIGNING_KEY_B64 and AUDIT_SIGNING_KEY_ID must be configured together")
        if self.audit_signing_key_id and (
            len(self.audit_signing_key_id) > 100
            or not self.audit_signing_key_id.replace("-", "").replace("_", "").isalnum()
        ):
            raise ValueError("AUDIT_SIGNING_KEY_ID must contain only letters, digits, '-' or '_'")
        # Parse at configuration time so a malformed rotation ring cannot make
        # verification fail only after the service starts receiving traffic.
        self.audit_verification_keys
        return self

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def is_deployed(self) -> bool:
        return self.environment in {"staging", "production"}

    @property
    def api_docs_enabled(self) -> bool:
        if self.enable_api_docs is not None:
            return self.enable_api_docs
        return not self.is_deployed

    @property
    def api_key_auth_required(self) -> bool:
        return self.is_deployed or bool(self.api_key_auth_enabled)

    @property
    def legacy_api_enabled(self) -> bool:
        if self.enable_legacy_api is not None:
            return self.enable_legacy_api
        return not self.is_deployed

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def allowed_host_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @property
    def allowed_source_host_list(self) -> list[str]:
        return [host.strip().lower() for host in self.allowed_source_hosts.split(",") if host.strip()]

    @property
    def partner_api_key_list(self) -> list[str]:
        return [key.strip() for key in self.partner_api_keys.split(",") if key.strip()]

    @property
    def oidc_algorithm_list(self) -> list[str]:
        return [value.strip() for value in self.oidc_algorithms.split(",") if value.strip()]

    @property
    def oidc_allowed_host_list(self) -> list[str]:
        return [host.strip().lower().rstrip(".") for host in self.oidc_allowed_hosts.split(",") if host.strip()]

    @property
    def webhook_allowed_host_list(self) -> list[str]:
        return [host.strip().lower() for host in self.webhook_allowed_hosts.split(",") if host.strip()]

    @staticmethod
    def _decode_secret(value: str, label: str, *, exact_bytes: int | None = None) -> bytes:
        if not value:
            return b""
        try:
            decoded = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"{label} must be valid standard Base64") from exc
        if exact_bytes is not None and len(decoded) != exact_bytes:
            raise ValueError(f"{label} must decode to exactly {exact_bytes} bytes")
        return decoded

    @property
    def identity_hmac_pepper(self) -> bytes:
        return self._decode_secret(self.identity_hmac_pepper_b64, "IDENTITY_HMAC_PEPPER_B64")

    @property
    def widget_signing_key(self) -> bytes:
        return self._decode_secret(self.widget_signing_key_b64, "WIDGET_SIGNING_KEY_B64")

    @property
    def storage_encryption_key(self) -> bytes:
        return self._decode_secret(
            self.storage_encryption_key_b64,
            "STORAGE_ENCRYPTION_KEY_B64",
            exact_bytes=32 if self.storage_encryption_key_b64 else None,
        )

    @property
    def webhook_secret_key(self) -> bytes:
        return self._decode_secret(
            self.webhook_secret_key_b64,
            "WEBHOOK_SECRET_KEY_B64",
            exact_bytes=32 if self.webhook_secret_key_b64 else None,
        )

    @property
    def audit_signing_key(self) -> bytes:
        return self._decode_secret(
            self.audit_signing_key_b64,
            "AUDIT_SIGNING_KEY_B64",
            exact_bytes=32 if self.audit_signing_key_b64 else None,
        )

    @property
    def audit_verification_keys(self) -> dict[str, bytes]:
        try:
            payload = json.loads(self.audit_verification_keys_json or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError("AUDIT_VERIFICATION_KEYS_JSON must be a JSON object") from exc
        if not isinstance(payload, dict) or len(payload) > 20:
            raise ValueError("AUDIT_VERIFICATION_KEYS_JSON must contain at most 20 key entries")
        result: dict[str, bytes] = {}
        for key_id, encoded in payload.items():
            if (
                not isinstance(key_id, str)
                or not key_id
                or len(key_id) > 100
                or not key_id.replace("-", "").replace("_", "").isalnum()
                or not isinstance(encoded, str)
            ):
                raise ValueError("Audit verification key entries are invalid")
            result[key_id] = self._decode_secret(encoded, f"audit verification key {key_id}", exact_bytes=32)
        if self.audit_signing_key_id and self.audit_signing_key:
            existing = result.get(self.audit_signing_key_id)
            if existing is not None and existing != self.audit_signing_key:
                raise ValueError("Current audit signing key conflicts with the verification key ring")
            result[self.audit_signing_key_id] = self.audit_signing_key
        return result

    @property
    def oidc_enabled(self) -> bool:
        return bool(self.oidc_issuer and self.oidc_audience and self.oidc_jwks_url)

    def production_readiness(self) -> dict[str, Any]:
        """Return deterministic readiness checks without exposing secret values."""

        checks: dict[str, bool] = {
            "postgresql_database": self.database_url.lower().startswith(("postgresql://", "postgresql+")),
            "strict_allowed_hosts": bool(self.allowed_host_list) and "*" not in self.allowed_host_list,
            "https_cors_origins": bool(self.cors_origin_list)
            and all(origin.lower().startswith("https://") for origin in self.cors_origin_list),
            "api_docs_disabled": not self.api_docs_enabled,
            "legacy_api_disabled": not self.legacy_api_enabled,
            "identity_pepper": len(self.identity_hmac_pepper) >= 32,
            "sso_configured": self.oidc_enabled,
            "oidc_https_allowlist": self.oidc_enabled
            and bool(self.oidc_allowed_host_list)
            and urlsplit(self.oidc_issuer).hostname in self.oidc_allowed_host_list
            and urlsplit(self.oidc_jwks_url).hostname in self.oidc_allowed_host_list,
            "widget_signing_key": len(self.widget_signing_key) >= 32,
            "object_encryption_key": len(self.storage_encryption_key) == 32,
            "ocr_runtime": shutil.which("tesseract") is not None,
            "malware_scanner": self.malware_scanner == "clamav" and bool(self.clamav_host),
            "distributed_rate_limit": bool(self.redis_url),
            "webhook_secret_encryption": len(self.webhook_secret_key) == 32,
            "keyed_immutable_audit": len(self.audit_signing_key) == 32
            and bool(self.audit_signing_key_id),
            "legacy_unkeyed_audit_disabled": not self.allow_legacy_unkeyed_audit,
        }
        if self.storage_backend == "s3":
            checks["object_store"] = bool(self.s3_bucket and self.s3_region and self.s3_kms_key_id)
        else:
            checks["object_store"] = not self.is_deployed
        failed = sorted(name for name, passed in checks.items() if not passed)
        return {"ready": not failed, "checks": checks, "failed": failed}

    def assert_production_ready(self) -> None:
        if not self.is_deployed:
            return
        readiness = self.production_readiness()
        if not readiness["ready"]:
            raise RuntimeError(
                "Unsafe production configuration; failed controls: " + ", ".join(readiness["failed"])
            )

    @property
    def resolved_seed_csv_path(self) -> Path:
        api_root = Path(__file__).resolve().parents[2]
        return (api_root / self.seed_csv_path).resolve()

    @property
    def resolved_source_registry_path(self) -> Path:
        api_root = Path(__file__).resolve().parents[2]
        return (api_root / self.source_registry_path).resolve()

    @property
    def resolved_upload_dir(self) -> Path:
        path = Path(self.upload_dir)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path
        return path.resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
