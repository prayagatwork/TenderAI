from __future__ import annotations

import io
import json
import math
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone

import pytest

from app.core.identity import (
    ApiKeyCredential,
    ApiKeyIdentityProvider,
    AuthenticationDenied,
    AuthorizationDenied,
    IdentityConfigurationError,
    PartnerIdentity,
)
from app.core.rate_limit import InMemoryRateLimitBackend, RateLimitPolicy
from app.services.immutable_audit import AuditPayloadError, ImmutableAuditLog, verify_audit_chain
from app.services.secure_storage import (
    AESGCMEncryptor,
    DOCX_MIME,
    PDF_MIME,
    XLSX_MIME,
    ContentValidationError,
    EncryptionUnavailableError,
    MalwareScanResult,
    ObjectDisposition,
    ObjectIntegrityError,
    ObjectQuarantinedError,
    ScanVerdict,
    SecureStorageService,
    StorageConfigurationError,
    StoragePolicy,
)


PEPPER = b"p" * 32
API_KEY = "tai_live_" + "A" * 40
NOW = datetime(2026, 7, 10, 12, 0, tzinfo=timezone.utc)


def make_identity(*, expires_at: datetime | None = None, active: bool = True) -> PartnerIdentity:
    return PartnerIdentity(
        partner_id="partner-acme",
        tenant_id="tenant-acme",
        subject_id="integration-main",
        roles=frozenset({"partner_admin"}),
        scopes=frozenset({"documents.read", "documents.write"}),
        expires_at=expires_at,
        active=active,
    )


def make_provider(identity: PartnerIdentity | None = None) -> ApiKeyIdentityProvider:
    credential = ApiKeyCredential.bind(
        key_id="key-primary",
        api_key=API_KEY,
        identity=identity or make_identity(),
        pepper=PEPPER,
    )
    return ApiKeyIdentityProvider([credential], pepper=PEPPER, clock=lambda: NOW)


def test_partner_api_key_maps_to_one_tenant_without_retaining_raw_secret():
    identity = make_identity()
    credential = ApiKeyCredential.bind(
        key_id="key-primary",
        api_key=API_KEY,
        identity=identity,
        pepper=PEPPER,
    )
    provider = ApiKeyIdentityProvider([credential], pepper=PEPPER, clock=lambda: NOW)

    context = provider.authenticate(
        API_KEY,
        expected_tenant_id="tenant-acme",
        required_scopes=("documents.read",),
        required_roles=("partner_admin",),
    )

    assert context.tenant_id == "tenant-acme"
    assert context.partner_id == "partner-acme"
    assert context.require_tenant("tenant-acme") is context
    assert API_KEY not in repr(credential)
    assert len(credential.key_digest) == 32


def test_identity_fails_closed_for_unknown_tenant_scope_and_expired_key():
    provider = make_provider()

    with pytest.raises(AuthenticationDenied, match="Authentication failed"):
        provider.authenticate("tai_live_" + "B" * 40)
    with pytest.raises(AuthenticationDenied, match="Authentication failed"):
        provider.authenticate(API_KEY, expected_tenant_id="tenant-other")
    with pytest.raises(AuthorizationDenied, match="Scope access denied"):
        provider.authenticate(API_KEY, required_scopes=("reports.write",))
    with pytest.raises(AuthorizationDenied, match="Tenant access denied"):
        provider.authenticate(API_KEY).require_tenant("tenant-other")

    expired = make_provider(make_identity(expires_at=NOW - timedelta(seconds=1)))
    with pytest.raises(AuthenticationDenied, match="Authentication failed"):
        expired.authenticate(API_KEY)


def test_identity_rejects_weak_peppers_and_ambiguous_key_mapping():
    with pytest.raises(IdentityConfigurationError, match="pepper"):
        ApiKeyCredential.bind(
            key_id="key-primary",
            api_key=API_KEY,
            identity=make_identity(),
            pepper=b"weak",
        )

    credential = ApiKeyCredential.bind(
        key_id="key-primary",
        api_key=API_KEY,
        identity=make_identity(),
        pepper=PEPPER,
    )
    duplicate = replace(credential, key_id="key-secondary")
    with pytest.raises(IdentityConfigurationError, match="multiple credentials"):
        ApiKeyIdentityProvider([credential, duplicate], pepper=PEPPER)


def test_rate_limit_returns_stable_headers_and_retry_after_then_resets():
    backend = InMemoryRateLimitBackend(max_keys=10)
    policy = RateLimitPolicy(limit=2, window_seconds=10, namespace="partner-api")

    first = backend.consume("tenant-acme", policy, now=100.25)
    second = backend.consume("tenant-acme", policy, now=100.50)
    denied = backend.consume("tenant-acme", policy, now=100.75)

    assert (first.allowed, first.remaining) == (True, 1)
    assert (second.allowed, second.remaining) == (True, 0)
    assert denied.allowed is False
    assert denied.retry_after_seconds == 10
    assert denied.headers["Retry-After"] == "10"
    assert denied.headers["RateLimit-Reset"] == "110"
    assert "Retry-After" not in first.headers

    reset = backend.consume("tenant-acme", policy, now=110.0)
    assert (reset.allowed, reset.remaining, reset.reset_at) == (True, 1, 120)


def test_rate_limit_is_bounded_and_fails_closed_instead_of_evicting_live_quota():
    backend = InMemoryRateLimitBackend(max_keys=1)
    policy = RateLimitPolicy(limit=100, window_seconds=10, namespace="partner-api")

    assert backend.consume("tenant-a", policy, now=100).allowed is True
    at_capacity = backend.consume("tenant-b", policy, now=101)

    assert at_capacity.allowed is False
    assert at_capacity.reason == "capacity"
    assert backend.size == 1
    assert backend.consume("tenant-b", policy, now=110).allowed is True


def test_rate_limit_fails_closed_when_wall_clock_crosses_backwards():
    backend = InMemoryRateLimitBackend(max_keys=1)
    policy = RateLimitPolicy(limit=10, window_seconds=10, namespace="partner-api")

    assert backend.consume("tenant-a", policy, now=110).allowed is True
    rollback = backend.consume("tenant-a", policy, now=99)

    assert rollback.allowed is False
    assert rollback.reason == "clock_rollback"
    assert rollback.reset_at == 120


def test_rate_limit_consumption_is_atomic_across_threads():
    backend = InMemoryRateLimitBackend(max_keys=10)
    policy = RateLimitPolicy(limit=25, window_seconds=60, namespace="partner-api")

    with ThreadPoolExecutor(max_workers=16) as executor:
        decisions = list(executor.map(lambda _: backend.consume("tenant-acme", policy, now=120), range(100)))

    assert sum(decision.allowed for decision in decisions) == 25
    assert sum(not decision.allowed for decision in decisions) == 75


class CleanScanner:
    def scan(self, content: bytes, *, filename: str, media_type: str) -> MalwareScanResult:
        assert content and filename and media_type
        return MalwareScanResult(ScanVerdict.CLEAN, engine="test-scanner")


class MaliciousScanner:
    def scan(self, content: bytes, *, filename: str, media_type: str) -> MalwareScanResult:
        del content, filename, media_type
        return MalwareScanResult(
            ScanVerdict.MALICIOUS,
            engine="test-scanner",
            signature="EICAR-Test-Signature",
        )


def deterministic_object_id() -> str:
    return "obj_" + "A" * 32


def make_office_document(kind: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        if kind == "docx":
            archive.writestr(
                "[Content_Types].xml",
                '<Types><Override PartName="/word/document.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                "</Types>",
            )
            archive.writestr("word/document.xml", "<document><body>Tender</body></document>")
        else:
            archive.writestr(
                "[Content_Types].xml",
                '<Types><Override PartName="/xl/workbook.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                "</Types>",
            )
            archive.writestr("xl/workbook.xml", "<workbook><sheet>Tender</sheet></workbook>")
    return buffer.getvalue()


def test_secure_storage_hashes_scans_and_releases_validated_pdf():
    content = b"%PDF-1.7\nTender document\n%%EOF\n"
    storage = SecureStorageService(scanner=CleanScanner(), object_id_factory=deterministic_object_id)

    prepared = storage.prepare_upload(content, filename="tender.pdf", declared_media_type=PDF_MIME)

    assert re.fullmatch(r"obj_[A-Za-z0-9_-]{32}", prepared.object_id)
    assert prepared.disposition is ObjectDisposition.RELEASED
    assert prepared.scan_verdict is ScanVerdict.CLEAN
    assert prepared.size_bytes == len(content)
    assert len(prepared.sha256) == 64
    assert storage.read_released(prepared) == content


@pytest.mark.parametrize(
    ("kind", "filename", "media_type"),
    [
        ("docx", "response.docx", DOCX_MIME),
        ("xlsx", "financials.xlsx", XLSX_MIME),
    ],
)
def test_secure_storage_validates_docx_and_xlsx_internals(kind: str, filename: str, media_type: str):
    storage = SecureStorageService(scanner=CleanScanner(), object_id_factory=deterministic_object_id)

    prepared = storage.prepare_upload(
        make_office_document(kind),
        filename=filename,
        declared_media_type=media_type,
    )

    assert prepared.media_type == media_type
    assert prepared.releasable is True


def test_secure_storage_quarantines_unscanned_and_malicious_objects():
    content = b"%PDF-1.7\nTender document\n%%EOF\n"
    unscanned_storage = SecureStorageService(object_id_factory=deterministic_object_id)
    unscanned = unscanned_storage.prepare_upload(content, filename="tender.pdf", declared_media_type=PDF_MIME)

    assert unscanned.scan_verdict is ScanVerdict.NOT_SCANNED
    assert unscanned.disposition is ObjectDisposition.QUARANTINED
    with pytest.raises(ObjectQuarantinedError):
        unscanned_storage.read_released(unscanned)

    malicious_storage = SecureStorageService(scanner=MaliciousScanner(), object_id_factory=deterministic_object_id)
    malicious = malicious_storage.prepare_upload(content, filename="tender.pdf", declared_media_type=PDF_MIME)
    assert malicious.scan_verdict is ScanVerdict.MALICIOUS
    assert malicious.disposition is ObjectDisposition.QUARANTINED


def test_secure_storage_rejects_spoofed_content_paths_sizes_and_missing_encryption():
    storage = SecureStorageService(
        policy=StoragePolicy(max_bytes=16, max_archive_uncompressed_bytes=32),
        scanner=CleanScanner(),
        object_id_factory=deterministic_object_id,
    )
    with pytest.raises(ContentValidationError, match="does not match"):
        storage.prepare_upload(b"plain text", filename="tender.pdf", declared_media_type=PDF_MIME)
    with pytest.raises(ContentValidationError, match="paths"):
        storage.prepare_upload(b"plain tender text", filename="../tender.txt", declared_media_type="text/plain")
    with pytest.raises(ContentValidationError, match="size limit"):
        storage.prepare_upload(b"x" * 17, filename="tender.txt", declared_media_type="text/plain")
    with pytest.raises(StorageConfigurationError, match="authenticated encryptor"):
        SecureStorageService(policy=StoragePolicy(require_encryption=True))


def test_aes_gcm_adapter_is_cryptography_backed_or_explicitly_unavailable():
    try:
        encryptor = AESGCMEncryptor(b"k" * 32)
    except EncryptionUnavailableError as exc:
        assert "cryptography" in str(exc)
        return

    associated_data = b"immutable object metadata"
    ciphertext = encryptor.encrypt(b"tender bytes", associated_data=associated_data)
    assert ciphertext != b"tender bytes"
    assert encryptor.decrypt(ciphertext, associated_data=associated_data) == b"tender bytes"
    with pytest.raises(ObjectIntegrityError):
        encryptor.decrypt(ciphertext, associated_data=b"tampered metadata")


def test_immutable_audit_chain_detaches_metadata_and_detects_tampering():
    audit = ImmutableAuditLog(clock=lambda: NOW)
    metadata = {"document_sha256": "a" * 64, "labels": ["financial", "reviewed"]}

    first = audit.append(
        tenant_id="tenant-acme",
        actor_id="integration-main",
        action="document.uploaded",
        resource_type="document",
        resource_id="doc-1",
        metadata=metadata,
    )
    metadata["labels"].append("mutated-after-append")
    second = audit.append(
        tenant_id="tenant-acme",
        actor_id="reviewer-1",
        action="document.approved",
        resource_type="document",
        resource_id="doc-1",
    )

    assert "mutated-after-append" not in first.payload_json
    assert second.previous_hash == first.event_hash
    assert audit.verify(expected_head_hash=second.event_hash).valid is True
    with pytest.raises(FrozenInstanceError):
        first.sequence = 99  # type: ignore[misc]

    changed_payload = first.payload_copy()
    changed_payload["action"] = "document.deleted"
    tampered = replace(first, payload_json=json.dumps(changed_payload, separators=(",", ":"), sort_keys=True))
    result = verify_audit_chain((tampered, second))
    assert result.valid is False
    assert result.reason == "event_hash_mismatch"


def test_immutable_audit_chain_is_atomic_and_rejects_non_finite_metadata():
    audit = ImmutableAuditLog(clock=lambda: NOW)

    with ThreadPoolExecutor(max_workers=8) as executor:
        events = list(
            executor.map(
                lambda index: audit.append(
                    tenant_id="tenant-acme",
                    actor_id="integration-main",
                    action="report.generated",
                    resource_type="report",
                    resource_id=f"report-{index}",
                ),
                range(50),
            )
        )

    assert len(events) == 50
    assert [event.sequence for event in audit.events] == list(range(1, 51))
    assert audit.verify().valid is True

    with pytest.raises(AuditPayloadError, match="NaN"):
        audit.append(
            tenant_id="tenant-acme",
            actor_id="integration-main",
            action="metric.recorded",
            resource_type="metric",
            resource_id="accuracy",
            metadata={"value": math.nan},
        )
