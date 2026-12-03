from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EnterpriseAuditEvent, Tenant
from app.core.config import get_settings
from app.services.immutable_audit import GENESIS_HASH, canonical_json


AUDIT_HASH_CONTEXT = b"TenderAI persistent audit v1\x00"
_FIELD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,255}$")


class PersistentAuditError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PersistentAuditVerification:
    valid: bool
    events_checked: int
    head_hash: str
    failure_event_id: str = ""
    reason: str = ""


def _field(value: str, label: str) -> str:
    if not isinstance(value, str) or not _FIELD_RE.fullmatch(value):
        raise PersistentAuditError(f"{label} is invalid for immutable audit.")
    return value


def _previous_bytes(previous_hash: str) -> bytes:
    try:
        previous = bytes.fromhex(previous_hash)
    except ValueError as exc:
        raise PersistentAuditError("Previous audit hash is invalid.") from exc
    if len(previous) != 32:
        raise PersistentAuditError("Previous audit hash is invalid.")
    return previous


def _hash_v1(previous_hash: str, payload_json: str) -> str:
    previous = _previous_bytes(previous_hash)
    return hashlib.sha256(AUDIT_HASH_CONTEXT + previous + b"\x00" + payload_json.encode("utf-8")).hexdigest()


def _hash_v2(previous_hash: str, payload_json: str, signing_key: bytes) -> str:
    previous = _previous_bytes(previous_hash)
    if len(signing_key) != 32:
        raise PersistentAuditError("Audit signing key is unavailable.")
    return hmac.new(
        signing_key,
        AUDIT_HASH_CONTEXT + b"v2\x00" + previous + b"\x00" + payload_json.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def append_audit_event(
    db: Session,
    *,
    tenant_id: int,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str,
    metadata: Mapping[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> EnterpriseAuditEvent:
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise PersistentAuditError("Tenant is unavailable for immutable audit.")
    timestamp = occurred_at or datetime.now(UTC)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise PersistentAuditError("Audit timestamp must include a timezone.")
    previous = db.scalar(
        select(EnterpriseAuditEvent)
        .where(EnterpriseAuditEvent.tenant_id == tenant_id)
        .order_by(EnterpriseAuditEvent.sequence.desc())
        .limit(1)
    )
    sequence = previous.sequence + 1 if previous else 1
    previous_hash = previous.event_hash if previous else GENESIS_HASH
    payload_json = canonical_json(
        {
            "action": _field(action, "action"),
            "actor": _field(actor, "actor"),
            "metadata": dict(metadata or {}),
            "occurred_at": timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "resource": {
                "id": _field(resource_id, "resource_id"),
                "type": _field(resource_type, "resource_type"),
            },
            "sequence": sequence,
            "tenant_id": tenant_id,
            "version": 1,
        }
    )
    if len(payload_json.encode("utf-8")) > 64 * 1024:
        raise PersistentAuditError("Audit payload exceeds 64 KiB.")
    settings = get_settings()
    signing_key = settings.audit_signing_key
    integrity_version = 2 if signing_key else 1
    signing_key_id = settings.audit_signing_key_id if signing_key else ""
    event_hash = (
        _hash_v2(previous_hash, payload_json, signing_key)
        if integrity_version == 2
        else _hash_v1(previous_hash, payload_json)
    )
    event = EnterpriseAuditEvent(
        tenant_id=tenant_id,
        sequence=sequence,
        previous_hash=previous_hash,
        event_hash=event_hash,
        integrity_version=integrity_version,
        signing_key_id=signing_key_id,
        payload_json=payload_json,
        created_at=timestamp.astimezone(UTC),
    )
    db.add(event)
    db.flush()
    return event


def verify_persistent_audit(db: Session, *, tenant_id: int) -> PersistentAuditVerification:
    settings = get_settings()
    verification_keys = settings.audit_verification_keys
    events = list(
        db.scalars(
            select(EnterpriseAuditEvent)
            .where(EnterpriseAuditEvent.tenant_id == tenant_id)
            .order_by(EnterpriseAuditEvent.sequence.asc())
        )
    )
    previous_hash = GENESIS_HASH
    for index, event in enumerate(events, start=1):
        if event.sequence != index:
            return PersistentAuditVerification(False, index - 1, previous_hash, event.public_id, "sequence_mismatch")
        if event.previous_hash != previous_hash:
            return PersistentAuditVerification(False, index - 1, previous_hash, event.public_id, "previous_hash_mismatch")
        try:
            if event.integrity_version == 1:
                if settings.audit_signing_key and not settings.allow_legacy_unkeyed_audit:
                    return PersistentAuditVerification(
                        False,
                        index - 1,
                        previous_hash,
                        event.public_id,
                        "legacy_unkeyed_event_forbidden",
                    )
                calculated = _hash_v1(previous_hash, event.payload_json)
            elif event.integrity_version == 2:
                key = verification_keys.get(event.signing_key_id)
                if key is None:
                    return PersistentAuditVerification(
                        False,
                        index - 1,
                        previous_hash,
                        event.public_id,
                        "signing_key_unavailable",
                    )
                calculated = _hash_v2(previous_hash, event.payload_json, key)
            else:
                return PersistentAuditVerification(
                    False,
                    index - 1,
                    previous_hash,
                    event.public_id,
                    "unsupported_integrity_version",
                )
        except PersistentAuditError:
            return PersistentAuditVerification(False, index - 1, previous_hash, event.public_id, "invalid_hash")
        if not hmac.compare_digest(calculated, event.event_hash):
            return PersistentAuditVerification(False, index - 1, previous_hash, event.public_id, "event_hash_mismatch")
        previous_hash = event.event_hash
    return PersistentAuditVerification(True, len(events), previous_hash)


__all__ = [
    "PersistentAuditError",
    "PersistentAuditVerification",
    "append_audit_event",
    "verify_persistent_audit",
]
