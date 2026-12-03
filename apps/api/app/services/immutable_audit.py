"""Canonical, hash-chained audit event payloads.

Events are frozen values whose payload is stored as canonical JSON.  Each digest
commits to the previous digest and current payload, making deletion, reordering,
or mutation detectable when the head hash is anchored outside the application.

This is a tamper-evident building block, not a claim that process memory is WORM
storage.  Production integration should persist events append-only and regularly
anchor ``head_hash`` in a separate trusted system or signed transparency log.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


GENESIS_HASH = "0" * 64
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_HASH_CONTEXT = b"TenderAI immutable audit event v1\x00"
_MAX_FIELD_LENGTH = 256
_MAX_JSON_DEPTH = 20


class AuditChainError(Exception):
    """Base error for audit chain operations."""


class AuditPayloadError(AuditChainError, ValueError):
    """Raised when an event cannot be represented safely and canonically."""


def _validate_hash(value: str, label: str) -> str:
    if not isinstance(value, str) or not _HASH_RE.fullmatch(value):
        raise AuditPayloadError(f"{label} must be a lowercase SHA-256 hex digest.")
    return value


def _validate_field(value: str, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise AuditPayloadError(f"{label} must be a string.")
    if (not allow_empty and not value) or len(value) > _MAX_FIELD_LENGTH:
        raise AuditPayloadError(f"{label} must contain at most {_MAX_FIELD_LENGTH} characters.")
    if value != value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise AuditPayloadError(f"{label} cannot contain surrounding whitespace or control characters.")
    return value


def _json_value(value: Any, *, depth: int = 0) -> Any:
    if depth > _MAX_JSON_DEPTH:
        raise AuditPayloadError("Audit metadata exceeds the maximum nesting depth.")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AuditPayloadError("Audit metadata cannot contain NaN or infinity.")
        return value
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise AuditPayloadError("Audit metadata object keys must be non-empty strings.")
            if key in normalized:
                raise AuditPayloadError("Audit metadata contains duplicate keys.")
            normalized[key] = _json_value(item, depth=depth + 1)
        return normalized
    if isinstance(value, (list, tuple)):
        return [_json_value(item, depth=depth + 1) for item in value]
    raise AuditPayloadError(f"Audit metadata type '{type(value).__name__}' is not JSON-compatible.")


def canonical_json(value: Mapping[str, Any]) -> str:
    """Return strict deterministic JSON with finite values and string object keys."""

    normalized = _json_value(value)
    if not isinstance(normalized, dict):
        raise AuditPayloadError("Audit payload must be a JSON object.")
    return json.dumps(
        normalized,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _utc_timestamp(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise AuditPayloadError("Audit timestamps must be timezone-aware datetimes.")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _event_hash(previous_hash: str, payload_json: str) -> str:
    previous = bytes.fromhex(_validate_hash(previous_hash, "previous_hash"))
    payload = payload_json.encode("utf-8")
    return hashlib.sha256(_HASH_CONTEXT + previous + b"\x00" + payload).hexdigest()


@dataclass(frozen=True, slots=True)
class ImmutableAuditEvent:
    """A deeply immutable event envelope; ``payload_json`` is its source of truth."""

    sequence: int
    previous_hash: str
    event_hash: str
    payload_json: str

    def __post_init__(self) -> None:
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int) or self.sequence < 1:
            raise AuditPayloadError("Audit event sequence must be a positive integer.")
        _validate_hash(self.previous_hash, "previous_hash")
        _validate_hash(self.event_hash, "event_hash")
        if not isinstance(self.payload_json, str) or not self.payload_json:
            raise AuditPayloadError("payload_json must be non-empty canonical JSON.")

    def payload_copy(self) -> dict[str, Any]:
        """Return a fresh copy so callers cannot mutate the event's canonical bytes."""

        payload = json.loads(self.payload_json)
        if not isinstance(payload, dict):
            raise AuditPayloadError("Stored audit payload is not a JSON object.")
        return payload

    @property
    def event_id(self) -> str:
        return f"aud_{self.event_hash}"


@dataclass(frozen=True, slots=True)
class AuditVerificationResult:
    valid: bool
    events_checked: int
    head_hash: str
    failure_index: int | None = None
    reason: str = ""


def verify_audit_chain(
    events: Iterable[ImmutableAuditEvent],
    *,
    genesis_hash: str = GENESIS_HASH,
    expected_head_hash: str | None = None,
) -> AuditVerificationResult:
    """Verify ordering, canonical payloads, links, hashes, and an optional anchor."""

    previous = _validate_hash(genesis_hash, "genesis_hash")
    checked = 0
    for index, event in enumerate(events):
        if not isinstance(event, ImmutableAuditEvent):
            return AuditVerificationResult(False, checked, previous, index, "invalid_event_type")
        if event.sequence != index + 1:
            return AuditVerificationResult(False, checked, previous, index, "sequence_mismatch")
        if event.previous_hash != previous:
            return AuditVerificationResult(False, checked, previous, index, "previous_hash_mismatch")
        try:
            parsed = event.payload_copy()
            if canonical_json(parsed) != event.payload_json:
                return AuditVerificationResult(False, checked, previous, index, "non_canonical_payload")
            if parsed.get("sequence") != event.sequence:
                return AuditVerificationResult(False, checked, previous, index, "payload_sequence_mismatch")
            calculated = _event_hash(previous, event.payload_json)
        except (AuditPayloadError, json.JSONDecodeError, UnicodeError, ValueError):
            return AuditVerificationResult(False, checked, previous, index, "invalid_payload")
        if calculated != event.event_hash:
            return AuditVerificationResult(False, checked, previous, index, "event_hash_mismatch")
        previous = event.event_hash
        checked += 1

    if expected_head_hash is not None:
        expected = _validate_hash(expected_head_hash, "expected_head_hash")
        if previous != expected:
            return AuditVerificationResult(False, checked, previous, checked, "head_hash_mismatch")
    return AuditVerificationResult(True, checked, previous)


class ImmutableAuditLog:
    """Thread-safe append-only builder for hash-chained audit events."""

    def __init__(
        self,
        *,
        genesis_hash: str = GENESIS_HASH,
        max_payload_bytes: int = 64 * 1024,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._genesis_hash = _validate_hash(genesis_hash, "genesis_hash")
        if (
            isinstance(max_payload_bytes, bool)
            or not isinstance(max_payload_bytes, int)
            or max_payload_bytes < 256
        ):
            raise AuditPayloadError("max_payload_bytes must be an integer of at least 256.")
        self._max_payload_bytes = max_payload_bytes
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._events: list[ImmutableAuditEvent] = []
        self._lock = threading.RLock()

    @property
    def head_hash(self) -> str:
        with self._lock:
            return self._events[-1].event_hash if self._events else self._genesis_hash

    @property
    def events(self) -> tuple[ImmutableAuditEvent, ...]:
        """Return an immutable snapshot of the append-only chain."""

        with self._lock:
            return tuple(self._events)

    def append(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        metadata: Mapping[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> ImmutableAuditEvent:
        """Canonicalize a detached payload and atomically append its chained event."""

        validated_tenant = _validate_field(tenant_id, "tenant_id")
        validated_actor = _validate_field(actor_id, "actor_id")
        validated_action = _validate_field(action, "action")
        validated_resource_type = _validate_field(resource_type, "resource_type")
        validated_resource_id = _validate_field(resource_id, "resource_id", allow_empty=True)
        normalized_metadata = _json_value(metadata or {})
        if not isinstance(normalized_metadata, dict):
            raise AuditPayloadError("metadata must be a JSON object.")
        timestamp = _utc_timestamp(occurred_at or self._clock())

        with self._lock:
            sequence = len(self._events) + 1
            previous_hash = self._events[-1].event_hash if self._events else self._genesis_hash
            payload_json = canonical_json(
                {
                    "action": validated_action,
                    "actor_id": validated_actor,
                    "metadata": normalized_metadata,
                    "occurred_at": timestamp,
                    "resource": {
                        "id": validated_resource_id,
                        "type": validated_resource_type,
                    },
                    "sequence": sequence,
                    "tenant_id": validated_tenant,
                    "version": 1,
                }
            )
            if len(payload_json.encode("utf-8")) > self._max_payload_bytes:
                raise AuditPayloadError("Audit payload exceeds the configured byte limit.")
            event = ImmutableAuditEvent(
                sequence=sequence,
                previous_hash=previous_hash,
                event_hash=_event_hash(previous_hash, payload_json),
                payload_json=payload_json,
            )
            self._events.append(event)
            return event

    def verify(self, *, expected_head_hash: str | None = None) -> AuditVerificationResult:
        return verify_audit_chain(
            self.events,
            genesis_hash=self._genesis_hash,
            expected_head_hash=expected_head_hash,
        )


__all__ = [
    "AuditChainError",
    "AuditPayloadError",
    "AuditVerificationResult",
    "GENESIS_HASH",
    "ImmutableAuditEvent",
    "ImmutableAuditLog",
    "canonical_json",
    "verify_audit_chain",
]
