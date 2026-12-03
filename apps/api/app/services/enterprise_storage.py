"""Concrete encrypted object storage and malware-scanning adapters."""

from __future__ import annotations

import os
import socket
import struct
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Protocol, runtime_checkable

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import StoredObject
from app.services.secure_storage import (
    AESGCMEncryptor,
    MalwareScanResult,
    ObjectDisposition,
    PreparedSecureObject,
    ScanVerdict,
    SecureStorageService,
    StoragePolicy,
)


class ObjectStoreError(RuntimeError):
    pass


@runtime_checkable
class ObjectStore(Protocol):
    provider: str

    def put(self, *, tenant_id: int, object_id: str, payload: bytes) -> str: ...

    def get(self, object_key: str, *, max_bytes: int) -> bytes: ...

    def delete(self, object_key: str) -> None: ...


class LocalObjectStore:
    provider = "local_encrypted"

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, object_key: str) -> Path:
        if not object_key or object_key.startswith("/") or ".." in object_key.split("/"):
            raise ObjectStoreError("Invalid object key.")
        path = (self.root / object_key).resolve()
        if path != self.root and self.root not in path.parents:
            raise ObjectStoreError("Object key escapes the storage root.")
        return path

    def put(self, *, tenant_id: int, object_id: str, payload: bytes) -> str:
        object_key = f"tenant-{tenant_id}/{object_id}.bin"
        path = self._path(object_key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(path, flags, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError as exc:
            raise ObjectStoreError("Opaque object identifier collision.") from exc
        except OSError as exc:
            raise ObjectStoreError("Object could not be persisted.") from exc
        return object_key

    def get(self, object_key: str, *, max_bytes: int) -> bytes:
        path = self._path(object_key)
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(path, flags)
            with os.fdopen(descriptor, "rb") as handle:
                size = os.fstat(handle.fileno()).st_size
                if size < 1 or size > max_bytes:
                    raise ObjectStoreError("Object exceeds its bounded storage envelope.")
                payload = handle.read(max_bytes + 1)
                if len(payload) > max_bytes:
                    raise ObjectStoreError("Object exceeds its bounded storage envelope.")
                return payload
        except OSError as exc:
            raise ObjectStoreError("Object is unavailable.") from exc

    def delete(self, object_key: str) -> None:
        path = self._path(object_key)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise ObjectStoreError("Object could not be removed.") from exc


class S3ObjectStore:
    provider = "s3_kms_encrypted"

    def __init__(self, settings: Settings) -> None:
        if not settings.s3_bucket or not settings.s3_region or not settings.s3_kms_key_id:
            raise ObjectStoreError("S3 bucket, region, and KMS key are required.")
        try:
            import boto3
        except ImportError as exc:
            raise ObjectStoreError("The S3 adapter requires boto3.") from exc
        self.bucket = settings.s3_bucket
        self.kms_key_id = settings.s3_kms_key_id
        self.client = boto3.client(
            "s3",
            region_name=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url or None,
        )

    def put(self, *, tenant_id: int, object_id: str, payload: bytes) -> str:
        key = f"tenants/{tenant_id}/objects/{object_id}"
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=payload,
                ContentType="application/octet-stream",
                ServerSideEncryption="aws:kms",
                SSEKMSKeyId=self.kms_key_id,
                BucketKeyEnabled=True,
                Metadata={"tenderai-object-id": object_id, "tenant-id": str(tenant_id)},
            )
        except Exception as exc:
            raise ObjectStoreError("Object could not be persisted.") from exc
        return key

    def get(self, object_key: str, *, max_bytes: int) -> bytes:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=object_key)
            declared_size = int(response.get("ContentLength", 0))
            if declared_size < 1 or declared_size > max_bytes:
                response["Body"].close()
                raise ObjectStoreError("Object exceeds its bounded storage envelope.")
            payload = response["Body"].read(max_bytes + 1)
            response["Body"].close()
            if len(payload) > max_bytes:
                raise ObjectStoreError("Object exceeds its bounded storage envelope.")
            return payload
        except Exception as exc:
            raise ObjectStoreError("Object is unavailable.") from exc

    def delete(self, object_key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=object_key)
        except Exception as exc:
            raise ObjectStoreError("Object could not be removed.") from exc


class ClamAVScanner:
    """Minimal ClamAV INSTREAM adapter with bounded chunks and fail-closed errors."""

    def __init__(self, host: str, port: int, timeout_seconds: int) -> None:
        if not host:
            raise ValueError("ClamAV host is required.")
        self.host = host
        self.port = port
        self.timeout_seconds = timeout_seconds

    def scan(self, content: bytes, *, filename: str, media_type: str) -> MalwareScanResult:
        del filename, media_type
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout_seconds) as connection:
                connection.settimeout(self.timeout_seconds)
                connection.sendall(b"zINSTREAM\0")
                for offset in range(0, len(content), 64 * 1024):
                    chunk = content[offset : offset + 64 * 1024]
                    connection.sendall(struct.pack("!I", len(chunk)))
                    connection.sendall(chunk)
                connection.sendall(struct.pack("!I", 0))
                response = bytearray()
                while len(response) < 4096:
                    part = connection.recv(1024)
                    if not part or b"\0" in part:
                        response.extend(part.split(b"\0", 1)[0])
                        break
                    response.extend(part)
        except (OSError, TimeoutError) as exc:
            return MalwareScanResult(verdict=ScanVerdict.ERROR, engine="clamav", detail=type(exc).__name__)
        text = bytes(response).decode("utf-8", errors="replace").strip()
        if text.endswith(" OK"):
            return MalwareScanResult(verdict=ScanVerdict.CLEAN, engine="clamav")
        if text.endswith(" FOUND"):
            signature = text.rsplit(":", 1)[-1].removesuffix(" FOUND").strip()[:256]
            return MalwareScanResult(
                verdict=ScanVerdict.MALICIOUS,
                engine="clamav",
                signature=signature,
                detail="Malware signature detected.",
            )
        return MalwareScanResult(verdict=ScanVerdict.ERROR, engine="clamav", detail="Unexpected scanner response.")


@dataclass(frozen=True, slots=True)
class EnterpriseStorageRuntime:
    service: SecureStorageService
    store: ObjectStore
    encryption_key_id: str


def build_storage_runtime(settings: Settings) -> EnterpriseStorageRuntime:
    scanner = None
    if settings.malware_scanner == "clamav":
        scanner = ClamAVScanner(settings.clamav_host, settings.clamav_port, settings.clamav_timeout_seconds)
    encryptor = AESGCMEncryptor(settings.storage_encryption_key) if settings.storage_encryption_key else None
    policy = StoragePolicy(
        max_bytes=settings.max_upload_mb * 1024 * 1024,
        require_malware_scan=settings.is_deployed,
        require_encryption=settings.is_deployed,
    )
    service = SecureStorageService(policy=policy, scanner=scanner, encryptor=encryptor)
    if settings.storage_backend == "s3":
        store: ObjectStore = S3ObjectStore(settings)
    else:
        store = LocalObjectStore(settings.resolved_upload_dir / "objects")
    return EnterpriseStorageRuntime(
        service=service,
        store=store,
        encryption_key_id=settings.storage_encryption_key_id or ("development" if encryptor else "none"),
    )


def persist_secure_upload(
    db: Session,
    *,
    runtime: EnterpriseStorageRuntime,
    tenant_id: int,
    actor: str,
    filename: str,
    declared_media_type: str,
    content: bytes,
) -> tuple[StoredObject, PreparedSecureObject]:
    prepared = runtime.service.prepare_upload(
        content,
        filename=filename,
        declared_media_type=declared_media_type,
    )
    try:
        object_key = runtime.store.put(
            tenant_id=tenant_id,
            object_id=prepared.object_id,
            payload=prepared.payload,
        )
    except ObjectStoreError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Object storage is unavailable.") from exc
    stored = StoredObject(
        public_id=prepared.object_id,
        tenant_id=tenant_id,
        provider=runtime.store.provider,
        object_key=object_key,
        original_name=prepared.filename,
        media_type=prepared.media_type,
        size_bytes=prepared.size_bytes,
        sha256=prepared.sha256,
        encryption_key_id=runtime.encryption_key_id,
        scan_status=prepared.scan_verdict.value,
        scan_engine=prepared.scan_engine,
        scan_signature=prepared.scan_signature,
        scan_detail=prepared.scan_detail,
        quarantine_reason=prepared.scan_detail if not prepared.releasable else "",
        encrypted=prepared.encrypted,
        encryption_algorithm=prepared.encryption_algorithm,
        created_by=actor[:200],
        created_at=prepared.created_at,
    )
    db.add(stored)
    try:
        db.flush()
    except Exception:
        runtime.store.delete(object_key)
        raise
    return stored, prepared


def read_secure_object(runtime: EnterpriseStorageRuntime, stored: StoredObject) -> bytes:
    if stored.size_bytes < 1 or stored.size_bytes > runtime.service.policy.max_bytes:
        raise HTTPException(status_code=423, detail="Object metadata exceeds the configured storage policy.")
    try:
        payload = runtime.store.get(
            stored.object_key,
            max_bytes=runtime.service.policy.max_bytes + 64,
        )
    except ObjectStoreError as exc:
        raise HTTPException(status_code=503, detail="Object storage is unavailable.") from exc
    try:
        verdict = ScanVerdict(stored.scan_status)
        disposition = ObjectDisposition.RELEASED if verdict in {ScanVerdict.CLEAN, ScanVerdict.NOT_SCANNED} else ObjectDisposition.QUARANTINED
        prepared = PreparedSecureObject(
            object_id=stored.public_id,
            filename=stored.original_name,
            media_type=stored.media_type,
            size_bytes=stored.size_bytes,
            sha256=stored.sha256,
            disposition=disposition,
            scan_verdict=verdict,
            scan_engine=stored.scan_engine or "unknown",
            scan_signature=stored.scan_signature,
            scan_detail=stored.scan_detail,
            encrypted=stored.encrypted,
            encryption_algorithm=stored.encryption_algorithm,
            payload=payload,
            created_at=(
                stored.created_at.replace(tzinfo=UTC)
                if stored.created_at.tzinfo is None
                else stored.created_at
            ),
        )
        return runtime.service.read_released(prepared)
    except Exception as exc:
        raise HTTPException(status_code=423, detail="Object is quarantined or failed integrity verification.") from exc


__all__ = [
    "ClamAVScanner",
    "EnterpriseStorageRuntime",
    "LocalObjectStore",
    "ObjectStore",
    "ObjectStoreError",
    "S3ObjectStore",
    "build_storage_runtime",
    "persist_secure_upload",
    "read_secure_object",
]
