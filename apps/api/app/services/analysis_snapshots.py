from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AnalysisSnapshot, Tenant
from app.services.immutable_audit import GENESIS_HASH, canonical_json
from app.services.tenancy import ownership_scope


SNAPSHOT_HASH_CONTEXT = b"TenderAI immutable analysis snapshot v1\x00"
SNAPSHOT_HASH_CONTEXT_V2 = b"TenderAI immutable analysis snapshot v2\x00"


@dataclass(frozen=True, slots=True)
class SnapshotVerification:
    valid: bool
    snapshots_checked: int
    head_hash: str
    failed_snapshot_id: str = ""
    reason: str = ""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _request_identity(request_id: str, request_payload: dict) -> tuple[str, str, str]:
    clean_request_id = request_id.strip()[:100]
    if not clean_request_id:
        raise HTTPException(status_code=422, detail="A request ID is required for immutable analysis.")
    request_json = canonical_json(request_payload)
    return clean_request_id, request_json, _digest(request_json)


def find_snapshot_replay(
    db: Session,
    *,
    tenant_id: int,
    request_id: str,
    request_payload: dict,
    partner_account_id: int | None = None,
) -> AnalysisSnapshot | None:
    """Resolve an idempotent replay before any expensive analysis is run.

    Service credentials are scoped to their owning partner account. Human SSO
    identities use the tenant-wide namespace because they intentionally operate
    across partner integrations.
    """

    clean_request_id, _request_json, input_sha = _request_identity(request_id, request_payload)
    scope = ownership_scope(partner_account_id)
    statement = select(AnalysisSnapshot).where(
        AnalysisSnapshot.tenant_id == tenant_id,
        AnalysisSnapshot.ownership_scope == scope,
        AnalysisSnapshot.request_id == clean_request_id,
    )
    existing = db.scalar(statement)
    if existing is not None and existing.input_sha256 != input_sha:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Request ID was already used with a different immutable input.",
        )
    return existing


def _event_hash_v1(
    *,
    tenant_id: int,
    request_id: str,
    input_sha256: str,
    output_sha256: str,
    model_version: str,
    prompt_version: str,
    previous_hash: str,
) -> str:
    payload = canonical_json(
        {
            "input_sha256": input_sha256,
            "model_version": model_version,
            "output_sha256": output_sha256,
            "previous_hash": previous_hash,
            "prompt_version": prompt_version,
            "request_id": request_id,
            "tenant_id": tenant_id,
            "version": 1,
        }
    )
    return hashlib.sha256(
        SNAPSHOT_HASH_CONTEXT + bytes.fromhex(previous_hash) + b"\x00" + payload.encode("utf-8")
    ).hexdigest()


def _event_hash_v2(
    *,
    tenant_id: int,
    partner_account_id: int | None,
    ownership_scope_value: str,
    request_id: str,
    input_sha256: str,
    output_sha256: str,
    model_version: str,
    prompt_version: str,
    previous_hash: str,
    external_reference: str,
    tender_reference: str,
    company_reference: str,
    actor: str,
    created_at: datetime,
) -> str:
    payload = canonical_json(
        {
            "actor": actor,
            "company_reference": company_reference,
            "created_at": created_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "external_reference": external_reference,
            "input_sha256": input_sha256,
            "integrity_version": 2,
            "model_version": model_version,
            "output_sha256": output_sha256,
            "ownership_scope": ownership_scope_value,
            "partner_account_id": partner_account_id,
            "previous_hash": previous_hash,
            "prompt_version": prompt_version,
            "request_id": request_id,
            "tenant_id": tenant_id,
            "tender_reference": tender_reference,
        }
    )
    return hashlib.sha256(
        SNAPSHOT_HASH_CONTEXT_V2 + bytes.fromhex(previous_hash) + b"\x00" + payload.encode("utf-8")
    ).hexdigest()


def create_snapshot(
    db: Session,
    *,
    tenant_id: int,
    request_id: str,
    request_payload: dict,
    response_payload: dict,
    model_version: str,
    prompt_version: str,
    actor: str,
    partner_account_id: int | None = None,
    external_reference: str = "",
    tender_reference: str = "",
    company_reference: str = "",
) -> tuple[AnalysisSnapshot, bool]:
    clean_request_id, request_json, input_sha = _request_identity(request_id, request_payload)
    # Serialize each tenant's chain head. PostgreSQL turns this into a row lock;
    # SQLite test databases already serialize writes at the database boundary.
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")
    response_json = canonical_json(response_payload)
    output_sha = _digest(response_json)
    existing = find_snapshot_replay(
        db,
        tenant_id=tenant_id,
        request_id=clean_request_id,
        request_payload=request_payload,
        partner_account_id=partner_account_id,
    )
    if existing is not None:
        return existing, False

    previous = db.scalar(
        select(AnalysisSnapshot)
        .where(AnalysisSnapshot.tenant_id == tenant_id)
        .order_by(AnalysisSnapshot.id.desc())
        .limit(1)
    )
    previous_hash = previous.event_hash if previous else GENESIS_HASH
    scope = ownership_scope(partner_account_id)
    clean_external_reference = external_reference[:160]
    clean_tender_reference = tender_reference[:220]
    clean_company_reference = company_reference[:220]
    clean_model_version = model_version[:100]
    clean_prompt_version = prompt_version[:100]
    clean_actor = actor[:200]
    created_at = datetime.now(UTC)
    event_hash = _event_hash_v2(
        tenant_id=tenant_id,
        partner_account_id=partner_account_id,
        ownership_scope_value=scope,
        request_id=clean_request_id,
        input_sha256=input_sha,
        output_sha256=output_sha,
        model_version=clean_model_version,
        prompt_version=clean_prompt_version,
        previous_hash=previous_hash,
        external_reference=clean_external_reference,
        tender_reference=clean_tender_reference,
        company_reference=clean_company_reference,
        actor=clean_actor,
        created_at=created_at,
    )
    snapshot = AnalysisSnapshot(
        tenant_id=tenant_id,
        partner_account_id=partner_account_id,
        ownership_scope=scope,
        request_id=clean_request_id,
        external_reference=clean_external_reference,
        tender_reference=clean_tender_reference,
        company_reference=clean_company_reference,
        model_version=clean_model_version,
        prompt_version=clean_prompt_version,
        input_sha256=input_sha,
        output_sha256=output_sha,
        request_json=request_json,
        response_json=response_json,
        previous_event_hash=previous_hash,
        event_hash=event_hash,
        integrity_version=2,
        created_by=clean_actor,
        created_at=created_at,
    )
    db.add(snapshot)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        replay = db.scalar(
            select(AnalysisSnapshot).where(
                AnalysisSnapshot.tenant_id == tenant_id,
                AnalysisSnapshot.ownership_scope == ownership_scope(partner_account_id),
                AnalysisSnapshot.request_id == clean_request_id,
            )
        )
        if replay is not None and replay.input_sha256 == input_sha:
            return replay, False
        raise HTTPException(status_code=409, detail="Concurrent immutable analysis conflict.") from exc
    return snapshot, True


def get_snapshot(db: Session, *, tenant_id: int, public_id: str) -> AnalysisSnapshot:
    snapshot = db.scalar(
        select(AnalysisSnapshot).where(
            AnalysisSnapshot.tenant_id == tenant_id,
            AnalysisSnapshot.public_id == public_id,
        )
    )
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Analysis snapshot not found.")
    return snapshot


def snapshot_payload(snapshot: AnalysisSnapshot) -> dict:
    try:
        response = json.loads(snapshot.response_json)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="Immutable snapshot payload is corrupt.") from exc
    if not isinstance(response, dict):
        raise HTTPException(status_code=500, detail="Immutable snapshot payload is corrupt.")
    return {
        "public_id": snapshot.public_id,
        "request_id": snapshot.request_id,
        "external_reference": snapshot.external_reference,
        "tender_reference": snapshot.tender_reference,
        "company_reference": snapshot.company_reference,
        "model_version": snapshot.model_version,
        "prompt_version": snapshot.prompt_version,
        "input_sha256": snapshot.input_sha256,
        "output_sha256": snapshot.output_sha256,
        "event_hash": snapshot.event_hash,
        "integrity_version": snapshot.integrity_version,
        "response": response,
        "created_at": snapshot.created_at,
    }


def verify_snapshot_chain(db: Session, *, tenant_id: int) -> SnapshotVerification:
    snapshots = list(
        db.scalars(
            select(AnalysisSnapshot)
            .where(AnalysisSnapshot.tenant_id == tenant_id)
            .order_by(AnalysisSnapshot.id.asc())
        )
    )
    previous_hash = GENESIS_HASH
    checked = 0
    for snapshot in snapshots:
        if snapshot.previous_event_hash != previous_hash:
            return SnapshotVerification(False, checked, previous_hash, snapshot.public_id, "previous_hash_mismatch")
        if _digest(snapshot.request_json) != snapshot.input_sha256:
            return SnapshotVerification(False, checked, previous_hash, snapshot.public_id, "request_hash_mismatch")
        if _digest(snapshot.response_json) != snapshot.output_sha256:
            return SnapshotVerification(False, checked, previous_hash, snapshot.public_id, "response_hash_mismatch")
        if snapshot.integrity_version == 1:
            expected = _event_hash_v1(
                tenant_id=tenant_id,
                request_id=snapshot.request_id,
                input_sha256=snapshot.input_sha256,
                output_sha256=snapshot.output_sha256,
                model_version=snapshot.model_version,
                prompt_version=snapshot.prompt_version,
                previous_hash=previous_hash,
            )
        elif snapshot.integrity_version == 2:
            created_at = (
                snapshot.created_at.replace(tzinfo=UTC)
                if snapshot.created_at.tzinfo is None
                else snapshot.created_at
            )
            expected = _event_hash_v2(
                tenant_id=tenant_id,
                partner_account_id=snapshot.partner_account_id,
                ownership_scope_value=snapshot.ownership_scope,
                request_id=snapshot.request_id,
                input_sha256=snapshot.input_sha256,
                output_sha256=snapshot.output_sha256,
                model_version=snapshot.model_version,
                prompt_version=snapshot.prompt_version,
                previous_hash=previous_hash,
                external_reference=snapshot.external_reference,
                tender_reference=snapshot.tender_reference,
                company_reference=snapshot.company_reference,
                actor=snapshot.created_by,
                created_at=created_at,
            )
        else:
            return SnapshotVerification(
                False,
                checked,
                previous_hash,
                snapshot.public_id,
                "unsupported_integrity_version",
            )
        if expected != snapshot.event_hash:
            return SnapshotVerification(False, checked, previous_hash, snapshot.public_id, "event_hash_mismatch")
        previous_hash = snapshot.event_hash
        checked += 1
    return SnapshotVerification(True, checked, previous_hash)


__all__ = [
    "SnapshotVerification",
    "create_snapshot",
    "find_snapshot_replay",
    "get_snapshot",
    "snapshot_payload",
    "verify_snapshot_chain",
]
