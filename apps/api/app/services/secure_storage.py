"""Secure upload preparation for an object-storage adapter.

The service validates bytes before persistence, assigns opaque identifiers,
computes integrity metadata, invokes a pluggable malware scanner, and keeps every
non-clean object quarantined.  It does not choose a cloud vendor or write files;
the returned payload and metadata can be persisted by an S3/GCS/Azure/local
adapter without allowing user-controlled paths.

Authenticated encryption is optional but explicit.  ``AESGCMEncryptor`` uses
AES-256-GCM from the ``cryptography`` package and binds ciphertext to immutable
object metadata through associated data.  No fallback cipher is provided.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import secrets
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import PurePosixPath
from typing import Protocol, runtime_checkable


PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TEXT_MIME = "text/plain"
CSV_MIME = "text/csv"
PNG_MIME = "image/png"
JPEG_MIME = "image/jpeg"
TIFF_MIME = "image/tiff"

DEFAULT_ALLOWED_MIME_TYPES = frozenset(
    {PDF_MIME, DOCX_MIME, XLSX_MIME, TEXT_MIME, CSV_MIME, PNG_MIME, JPEG_MIME, TIFF_MIME}
)

_MIME_ALIASES = {
    "application/x-pdf": PDF_MIME,
    "image/jpg": JPEG_MIME,
    "image/pjpeg": JPEG_MIME,
    "application/csv": CSV_MIME,
}
_EXTENSIONS = {
    PDF_MIME: frozenset({".pdf"}),
    DOCX_MIME: frozenset({".docx"}),
    XLSX_MIME: frozenset({".xlsx"}),
    TEXT_MIME: frozenset({".txt", ".md"}),
    CSV_MIME: frozenset({".csv"}),
    PNG_MIME: frozenset({".png"}),
    JPEG_MIME: frozenset({".jpg", ".jpeg"}),
    TIFF_MIME: frozenset({".tif", ".tiff"}),
}
_OBJECT_ID_RE = re.compile(r"^obj_[A-Za-z0-9_-]{32}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ENCRYPTED_PREFIX = b"TAE1"


class SecureStorageError(Exception):
    """Base error for secure-storage preparation and release."""


class StorageConfigurationError(SecureStorageError, ValueError):
    """Raised when security controls are configured unsafely."""


class ContentValidationError(SecureStorageError, ValueError):
    """Raised when uploaded bytes, filename, or MIME metadata are unsafe."""


class ObjectQuarantinedError(SecureStorageError):
    """Raised when an object that did not pass scanning is read."""


class ObjectIntegrityError(SecureStorageError):
    """Raised when stored bytes no longer match authenticated metadata."""


class EncryptionUnavailableError(StorageConfigurationError):
    """Raised when authenticated encryption was requested but is unavailable."""


class ScanVerdict(str, Enum):
    CLEAN = "clean"
    MALICIOUS = "malicious"
    ERROR = "error"
    NOT_SCANNED = "not_scanned"


class ObjectDisposition(str, Enum):
    RELEASED = "released"
    QUARANTINED = "quarantined"


@dataclass(frozen=True, slots=True)
class MalwareScanResult:
    verdict: ScanVerdict
    engine: str
    signature: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.verdict, ScanVerdict):
            raise StorageConfigurationError("Scanner verdict must be a ScanVerdict.")
        if not isinstance(self.engine, str) or not self.engine.strip() or len(self.engine) > 128:
            raise StorageConfigurationError("Scanner engine must be a non-empty name of at most 128 characters.")
        if not isinstance(self.signature, str) or not isinstance(self.detail, str):
            raise StorageConfigurationError("Scanner signature and detail must be strings.")
        if len(self.signature) > 256 or len(self.detail) > 1024:
            raise StorageConfigurationError("Scanner result details exceed their safe limits.")


@runtime_checkable
class MalwareScanner(Protocol):
    """Synchronous scanner contract; adapters may call ClamAV or a cloud API."""

    def scan(self, content: bytes, *, filename: str, media_type: str) -> MalwareScanResult:
        """Return CLEAN, MALICIOUS, or ERROR.  Exceptions are treated as ERROR."""


class UnavailableMalwareScanner:
    """Explicitly quarantines uploads when a scanner has not been provisioned."""

    def __init__(self, engine: str = "unavailable") -> None:
        self.engine = engine

    def scan(self, content: bytes, *, filename: str, media_type: str) -> MalwareScanResult:
        del content, filename, media_type
        return MalwareScanResult(
            verdict=ScanVerdict.ERROR,
            engine=self.engine,
            detail="Malware scanner is unavailable.",
        )


@runtime_checkable
class AuthenticatedEncryptor(Protocol):
    """Contract for an authenticated-encryption provider."""

    @property
    def algorithm(self) -> str:
        """Stable algorithm identifier persisted with the object."""

    def encrypt(self, plaintext: bytes, *, associated_data: bytes) -> bytes:
        """Encrypt and authenticate the plaintext and associated metadata."""

    def decrypt(self, ciphertext: bytes, *, associated_data: bytes) -> bytes:
        """Authenticate metadata and return plaintext, or raise on tampering."""


class AESGCMEncryptor:
    """AES-256-GCM implementation, available only with ``cryptography`` installed."""

    algorithm = "AES-256-GCM"

    def __init__(self, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) != 32:
            raise StorageConfigurationError("AES-256-GCM requires an exact 32-byte key from a KMS/secret manager.")
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore[import-not-found]
        except ImportError as exc:
            raise EncryptionUnavailableError(
                "AES-256-GCM requires the optional 'cryptography' package; no fallback cipher was used."
            ) from exc
        self._aesgcm = AESGCM(bytes(key))

    def encrypt(self, plaintext: bytes, *, associated_data: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        return _ENCRYPTED_PREFIX + nonce + self._aesgcm.encrypt(nonce, plaintext, associated_data)

    def decrypt(self, ciphertext: bytes, *, associated_data: bytes) -> bytes:
        if not isinstance(ciphertext, bytes) or len(ciphertext) < len(_ENCRYPTED_PREFIX) + 12 + 16:
            raise ObjectIntegrityError("Encrypted object envelope is truncated.")
        if not secrets.compare_digest(ciphertext[:4], _ENCRYPTED_PREFIX):
            raise ObjectIntegrityError("Encrypted object envelope has an unknown format.")
        nonce = ciphertext[4:16]
        try:
            return self._aesgcm.decrypt(nonce, ciphertext[16:], associated_data)
        except Exception as exc:
            raise ObjectIntegrityError("Encrypted object authentication failed.") from exc


@dataclass(frozen=True, slots=True)
class StoragePolicy:
    max_bytes: int = 25 * 1024 * 1024
    allowed_mime_types: frozenset[str] = field(default_factory=lambda: DEFAULT_ALLOWED_MIME_TYPES)
    require_matching_extension: bool = True
    require_malware_scan: bool = True
    require_encryption: bool = False
    allow_octet_stream_declaration: bool = False
    max_archive_entries: int = 5_000
    max_archive_uncompressed_bytes: int = 250 * 1024 * 1024
    max_archive_compression_ratio: float = 200.0

    def __post_init__(self) -> None:
        if isinstance(self.max_bytes, bool) or not isinstance(self.max_bytes, int) or self.max_bytes < 1:
            raise StorageConfigurationError("max_bytes must be a positive integer.")
        for name in (
            "require_matching_extension",
            "require_malware_scan",
            "require_encryption",
            "allow_octet_stream_declaration",
        ):
            if not isinstance(getattr(self, name), bool):
                raise StorageConfigurationError(f"{name} must be boolean.")
        allowed = frozenset(_canonical_mime(media_type) for media_type in self.allowed_mime_types)
        if not allowed or not allowed.issubset(DEFAULT_ALLOWED_MIME_TYPES):
            raise StorageConfigurationError("allowed_mime_types contains an unsupported or unsafe MIME type.")
        object.__setattr__(self, "allowed_mime_types", allowed)
        if (
            isinstance(self.max_archive_entries, bool)
            or not isinstance(self.max_archive_entries, int)
            or self.max_archive_entries < 1
        ):
            raise StorageConfigurationError("max_archive_entries must be positive.")
        if (
            isinstance(self.max_archive_uncompressed_bytes, bool)
            or not isinstance(self.max_archive_uncompressed_bytes, int)
            or self.max_archive_uncompressed_bytes < self.max_bytes
        ):
            raise StorageConfigurationError("Archive expansion limit cannot be lower than the upload limit.")
        if (
            isinstance(self.max_archive_compression_ratio, bool)
            or not isinstance(self.max_archive_compression_ratio, (int, float))
            or not math.isfinite(self.max_archive_compression_ratio)
            or self.max_archive_compression_ratio < 1
        ):
            raise StorageConfigurationError("Archive compression ratio must be a finite number of at least 1.")


@dataclass(frozen=True, slots=True)
class PreparedSecureObject:
    """Validated object bytes plus immutable integrity and quarantine metadata."""

    object_id: str
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    disposition: ObjectDisposition
    scan_verdict: ScanVerdict
    scan_engine: str
    scan_signature: str
    scan_detail: str
    encrypted: bool
    encryption_algorithm: str
    payload: bytes = field(repr=False)
    created_at: datetime

    def __post_init__(self) -> None:
        validate_object_id(self.object_id)
        _validate_filename(self.filename)
        if _canonical_mime(self.media_type) != self.media_type or self.media_type not in DEFAULT_ALLOWED_MIME_TYPES:
            raise StorageConfigurationError("Stored object has an unsupported non-canonical MIME type.")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int) or self.size_bytes < 1:
            raise StorageConfigurationError("Stored object size must be a positive integer.")
        if not isinstance(self.sha256, str) or not _SHA256_RE.fullmatch(self.sha256):
            raise StorageConfigurationError("Stored object SHA-256 must be lowercase hexadecimal.")
        if not isinstance(self.disposition, ObjectDisposition) or not isinstance(self.scan_verdict, ScanVerdict):
            raise StorageConfigurationError("Stored object disposition and scan verdict are invalid.")
        MalwareScanResult(
            verdict=self.scan_verdict,
            engine=self.scan_engine,
            signature=self.scan_signature,
            detail=self.scan_detail,
        )
        if self.disposition is ObjectDisposition.RELEASED and self.scan_verdict in {
            ScanVerdict.MALICIOUS,
            ScanVerdict.ERROR,
        }:
            raise StorageConfigurationError("Malicious or scanner-error objects cannot be marked released.")
        if not isinstance(self.encrypted, bool):
            raise StorageConfigurationError("Stored object encrypted flag must be boolean.")
        if (
            not isinstance(self.encryption_algorithm, str)
            or not self.encryption_algorithm
            or len(self.encryption_algorithm) > 128
            or any(ord(char) < 33 or ord(char) > 126 for char in self.encryption_algorithm)
        ):
            raise StorageConfigurationError("Stored object encryption algorithm is invalid.")
        if self.encrypted == (self.encryption_algorithm == "none"):
            raise StorageConfigurationError("Stored object encryption metadata is inconsistent.")
        if not isinstance(self.payload, bytes) or not self.payload:
            raise StorageConfigurationError("Stored object payload must be non-empty immutable bytes.")
        if (
            not isinstance(self.created_at, datetime)
            or self.created_at.tzinfo is None
            or self.created_at.utcoffset() is None
        ):
            raise StorageConfigurationError("Stored object creation time must be timezone-aware.")
        object.__setattr__(self, "payload", bytes(self.payload))
        object.__setattr__(self, "created_at", self.created_at.astimezone(timezone.utc))

    @property
    def releasable(self) -> bool:
        return self.disposition is ObjectDisposition.RELEASED


def generate_object_id() -> str:
    """Return a 192-bit opaque identifier that cannot encode a user path."""

    object_id = f"obj_{secrets.token_urlsafe(24)}"
    # token_urlsafe(24) is exactly 32 unpadded URL-safe base64 characters.
    return validate_object_id(object_id)


def validate_object_id(object_id: str) -> str:
    if not isinstance(object_id, str) or not _OBJECT_ID_RE.fullmatch(object_id):
        raise StorageConfigurationError("Object IDs must be opaque 'obj_' identifiers with 192 bits of entropy.")
    return object_id


def _canonical_mime(media_type: str) -> str:
    if not isinstance(media_type, str):
        raise StorageConfigurationError("MIME types must be strings.")
    value = media_type.split(";", 1)[0].strip().lower()
    value = _MIME_ALIASES.get(value, value)
    if not value or len(value) > 128 or "/" not in value:
        raise StorageConfigurationError("Invalid MIME type.")
    return value


def _validate_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename or len(filename.encode("utf-8")) > 255:
        raise ContentValidationError("Filename must be 1-255 UTF-8 bytes.")
    if filename in {".", ".."} or filename != filename.strip():
        raise ContentValidationError("Filename is not canonical.")
    if "/" in filename or "\\" in filename or any(ord(char) < 32 or ord(char) == 127 for char in filename):
        raise ContentValidationError("Filename cannot contain paths or control characters.")
    return filename


def _filename_extension(filename: str) -> str:
    suffix = PurePosixPath(filename).suffix.lower()
    return suffix


def _validate_office_archive(content: bytes, policy: StoragePolicy) -> str:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ContentValidationError("Office document is not a valid ZIP container.") from exc

    with archive:
        entries = archive.infolist()
        if not entries or len(entries) > policy.max_archive_entries:
            raise ContentValidationError("Office archive entry count exceeds the configured limit.")

        total_compressed = 0
        total_uncompressed = 0
        names: set[str] = set()
        for entry in entries:
            name = entry.filename
            normalized_name = name.lower()
            path = PurePosixPath(name)
            if (
                not name
                or "\\" in name
                or name.startswith("/")
                or ".." in path.parts
                or any(ord(char) < 32 or ord(char) == 127 for char in name)
            ):
                raise ContentValidationError("Office archive contains an unsafe member path.")
            if entry.flag_bits & 0x1:
                raise ContentValidationError("Encrypted Office archives cannot be inspected safely.")
            if normalized_name in names:
                raise ContentValidationError("Office archive contains duplicate member names.")
            names.add(normalized_name)
            if not entry.is_dir():
                total_compressed += entry.compress_size
                total_uncompressed += entry.file_size

        if total_uncompressed > policy.max_archive_uncompressed_bytes:
            raise ContentValidationError("Office archive expands beyond the configured safety limit.")
        if total_uncompressed and total_compressed == 0:
            raise ContentValidationError("Office archive has an invalid compression ratio.")
        if total_compressed and total_uncompressed / total_compressed > policy.max_archive_compression_ratio:
            raise ContentValidationError("Office archive compression ratio is suspicious.")

        suspicious = (
            any(name.endswith("vbaproject.bin") for name in names)
            or any("/embeddings/" in name for name in names)
            or any(name.endswith((".exe", ".dll", ".js", ".vbs", ".ps1")) for name in names)
        )
        if suspicious:
            raise ContentValidationError("Active or embedded content is not allowed in Office uploads.")

        content_types_name = next((name for name in archive.namelist() if name.lower() == "[content_types].xml"), None)
        if content_types_name is None:
            raise ContentValidationError("Office archive is missing [Content_Types].xml.")
        content_types_info = archive.getinfo(content_types_name)
        if content_types_info.file_size > 2 * 1024 * 1024:
            raise ContentValidationError("Office content-type manifest is unexpectedly large.")
        try:
            content_types = archive.read(content_types_name).decode("utf-8", errors="strict").lower()
        except (UnicodeDecodeError, RuntimeError, zipfile.BadZipFile, OSError) as exc:
            raise ContentValidationError("Office content-type manifest could not be validated.") from exc

        if "word/document.xml" in names and "wordprocessingml.document.main+xml" in content_types:
            return DOCX_MIME
        if "xl/workbook.xml" in names and "spreadsheetml.sheet.main+xml" in content_types:
            return XLSX_MIME
        raise ContentValidationError("ZIP upload is not a supported DOCX or XLSX document.")


def detect_media_type(content: bytes, *, filename: str, policy: StoragePolicy) -> str:
    """Detect a supported media type from bytes, including Office internals."""

    if content.startswith(b"%PDF-"):
        return PDF_MIME
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG_MIME
    if content.startswith(b"\xff\xd8\xff"):
        return JPEG_MIME
    if content.startswith((b"II*\x00", b"MM\x00*")):
        return TIFF_MIME
    if content.startswith(b"PK\x03\x04"):
        return _validate_office_archive(content, policy)

    if b"\x00" in content:
        raise ContentValidationError("Unknown binary content is not allowed.")
    try:
        decoded = content.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ContentValidationError("Unknown binary content is not allowed.") from exc
    if not decoded.strip():
        raise ContentValidationError("Text uploads cannot contain only whitespace.")
    control_count = sum(ord(char) < 32 and char not in "\n\r\t" for char in decoded)
    if control_count / max(1, len(decoded)) > 0.01:
        raise ContentValidationError("Text upload contains suspicious control characters.")
    return CSV_MIME if _filename_extension(filename) == ".csv" else TEXT_MIME


def _associated_data(
    *,
    object_id: str,
    filename: str,
    media_type: str,
    size_bytes: int,
    sha256: str,
) -> bytes:
    return json.dumps(
        {
            "filename": filename,
            "media_type": media_type,
            "object_id": object_id,
            "sha256": sha256,
            "size_bytes": size_bytes,
            "version": 1,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


class SecureStorageService:
    """Validate, quarantine, optionally encrypt, and later release upload bytes."""

    def __init__(
        self,
        *,
        policy: StoragePolicy | None = None,
        scanner: MalwareScanner | None = None,
        encryptor: AuthenticatedEncryptor | None = None,
        object_id_factory: Callable[[], str] = generate_object_id,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.policy = policy or StoragePolicy()
        if scanner is not None and not isinstance(scanner, MalwareScanner):
            raise StorageConfigurationError("scanner does not implement MalwareScanner.")
        if encryptor is not None and not isinstance(encryptor, AuthenticatedEncryptor):
            raise StorageConfigurationError("encryptor does not implement AuthenticatedEncryptor.")
        if encryptor is not None and (
            not isinstance(encryptor.algorithm, str)
            or not encryptor.algorithm
            or encryptor.algorithm == "none"
            or len(encryptor.algorithm) > 128
            or any(ord(char) < 33 or ord(char) > 126 for char in encryptor.algorithm)
        ):
            raise StorageConfigurationError("encryptor algorithm must be a stable printable identifier.")
        if self.policy.require_encryption and encryptor is None:
            raise StorageConfigurationError("This storage policy requires an authenticated encryptor.")
        self.scanner = scanner
        self.encryptor = encryptor
        self.object_id_factory = object_id_factory
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _scan(self, content: bytes, *, filename: str, media_type: str) -> MalwareScanResult:
        if self.scanner is None:
            return MalwareScanResult(
                verdict=ScanVerdict.NOT_SCANNED,
                engine="not-configured",
                detail="No malware scanner was configured.",
            )
        try:
            result = self.scanner.scan(content, filename=filename, media_type=media_type)
        except Exception:
            return MalwareScanResult(
                verdict=ScanVerdict.ERROR,
                engine=type(self.scanner).__name__,
                detail="Malware scanner raised an error.",
            )
        if not isinstance(result, MalwareScanResult):
            return MalwareScanResult(
                verdict=ScanVerdict.ERROR,
                engine=type(self.scanner).__name__,
                detail="Malware scanner returned an invalid result.",
            )
        return result

    def prepare_upload(
        self,
        content: bytes,
        *,
        filename: str,
        declared_media_type: str,
    ) -> PreparedSecureObject:
        canonical_filename = _validate_filename(filename)
        if not isinstance(content, bytes):
            raise ContentValidationError("Upload content must be immutable bytes.")
        if not content:
            raise ContentValidationError("Empty uploads are not allowed.")
        if len(content) > self.policy.max_bytes:
            raise ContentValidationError("Upload exceeds the configured size limit.")

        try:
            declared = _canonical_mime(declared_media_type)
        except StorageConfigurationError as exc:
            raise ContentValidationError("Declared MIME type is invalid.") from exc
        detected = detect_media_type(content, filename=canonical_filename, policy=self.policy)

        if declared == "application/octet-stream":
            if not self.policy.allow_octet_stream_declaration:
                raise ContentValidationError("Generic application/octet-stream declarations are not allowed.")
        elif declared != detected:
            raise ContentValidationError(
                f"Declared MIME type '{declared}' does not match detected content '{detected}'."
            )
        if detected not in self.policy.allowed_mime_types:
            raise ContentValidationError(f"Detected MIME type '{detected}' is not allowed.")

        extension = _filename_extension(canonical_filename)
        if self.policy.require_matching_extension and extension not in _EXTENSIONS[detected]:
            raise ContentValidationError("Filename extension does not match detected content.")

        object_id = validate_object_id(self.object_id_factory())
        digest = hashlib.sha256(content).hexdigest()
        size_bytes = len(content)
        scan = self._scan(content, filename=canonical_filename, media_type=detected)
        if scan.verdict is ScanVerdict.CLEAN:
            disposition = ObjectDisposition.RELEASED
        elif scan.verdict is ScanVerdict.NOT_SCANNED and not self.policy.require_malware_scan:
            disposition = ObjectDisposition.RELEASED
        else:
            disposition = ObjectDisposition.QUARANTINED

        associated_data = _associated_data(
            object_id=object_id,
            filename=canonical_filename,
            media_type=detected,
            size_bytes=size_bytes,
            sha256=digest,
        )
        if self.encryptor is not None:
            payload = self.encryptor.encrypt(content, associated_data=associated_data)
            if not isinstance(payload, bytes) or not payload:
                raise StorageConfigurationError("Authenticated encryptor returned an invalid ciphertext.")
            encrypted = True
            encryption_algorithm = self.encryptor.algorithm
        else:
            payload = content
            encrypted = False
            encryption_algorithm = "none"

        created_at = self.clock()
        if created_at.tzinfo is None or created_at.utcoffset() is None:
            raise StorageConfigurationError("Storage clock must return a timezone-aware datetime.")

        return PreparedSecureObject(
            object_id=object_id,
            filename=canonical_filename,
            media_type=detected,
            size_bytes=size_bytes,
            sha256=digest,
            disposition=disposition,
            scan_verdict=scan.verdict,
            scan_engine=scan.engine,
            scan_signature=scan.signature,
            scan_detail=scan.detail,
            encrypted=encrypted,
            encryption_algorithm=encryption_algorithm,
            payload=bytes(payload),
            created_at=created_at.astimezone(timezone.utc),
        )

    def read_released(self, stored: PreparedSecureObject) -> bytes:
        """Return verified plaintext only for objects whose disposition is RELEASED."""

        if not isinstance(stored, PreparedSecureObject):
            raise StorageConfigurationError("stored must be a PreparedSecureObject.")
        if (
            not stored.releasable
            or stored.scan_verdict in {ScanVerdict.MALICIOUS, ScanVerdict.ERROR}
            or (self.policy.require_malware_scan and stored.scan_verdict is not ScanVerdict.CLEAN)
        ):
            raise ObjectQuarantinedError("Object remains quarantined and cannot be released.")

        associated_data = _associated_data(
            object_id=stored.object_id,
            filename=stored.filename,
            media_type=stored.media_type,
            size_bytes=stored.size_bytes,
            sha256=stored.sha256,
        )
        if stored.encrypted:
            if self.encryptor is None or self.encryptor.algorithm != stored.encryption_algorithm:
                raise EncryptionUnavailableError("The object's authenticated encryptor is not configured.")
            try:
                plaintext = self.encryptor.decrypt(stored.payload, associated_data=associated_data)
            except ObjectIntegrityError:
                raise
            except Exception as exc:
                raise ObjectIntegrityError("Encrypted object authentication failed.") from exc
        else:
            if stored.encryption_algorithm != "none":
                raise ObjectIntegrityError("Object encryption metadata is inconsistent.")
            plaintext = stored.payload

        actual_digest = hashlib.sha256(plaintext).hexdigest()
        if len(plaintext) != stored.size_bytes or not secrets.compare_digest(actual_digest, stored.sha256):
            raise ObjectIntegrityError("Stored object failed its size or SHA-256 integrity check.")
        return bytes(plaintext)


__all__ = [
    "AESGCMEncryptor",
    "AuthenticatedEncryptor",
    "ContentValidationError",
    "CSV_MIME",
    "DEFAULT_ALLOWED_MIME_TYPES",
    "DOCX_MIME",
    "EncryptionUnavailableError",
    "MalwareScanResult",
    "MalwareScanner",
    "JPEG_MIME",
    "ObjectDisposition",
    "ObjectIntegrityError",
    "ObjectQuarantinedError",
    "PreparedSecureObject",
    "PDF_MIME",
    "PNG_MIME",
    "ScanVerdict",
    "SecureStorageError",
    "SecureStorageService",
    "StorageConfigurationError",
    "StoragePolicy",
    "TEXT_MIME",
    "TIFF_MIME",
    "UnavailableMalwareScanner",
    "detect_media_type",
    "generate_object_id",
    "validate_object_id",
    "XLSX_MIME",
]
