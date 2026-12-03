from __future__ import annotations

import asyncio
import json
import io
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.distributed_rate_limit import enforce_rate_limit
from app.core.enterprise_auth import RequestPrincipal, enforce_widget_origin, require_scope
from app.db.session import get_db
from app.models import (
    BidWorkspace,
    Company,
    CompanyDocument,
    DocumentAnalysis,
    IntelligenceBenchmarkRun,
    OutcomeEvent,
    OutboxEvent,
    PartnerAccount,
    StoredObject,
    UsageEvent,
)
from app.routers.reports import MODEL_VERSION, readiness_response
from app.schemas.dtos import PartnerReadinessRequest
from app.schemas.enterprise import (
    ApprovalCreate,
    ApprovalOut,
    BenchmarkRunOut,
    BillingQuoteOut,
    CommentCreate,
    CommentOut,
    DocumentAnalysisOut,
    IdentityOut,
    ImmutableReadinessOut,
    OutcomeCreate,
    OutcomeOut,
    PilotScorecardOut,
    ReminderCreate,
    ReminderOut,
    ReviewCreate,
    ReviewOut,
    ReviewResolve,
    SnapshotOut,
    TaskCreate,
    TaskOut,
    TaskUpdate,
    UsageSummaryOut,
    VaultDocumentOut,
    VaultDocumentUpdate,
    WebhookCreate,
    WebhookCreatedOut,
    WebhookOut,
    WidgetSessionCreate,
    WidgetSessionOut,
    WorkspaceCreate,
    WorkspaceDetailOut,
    WorkspaceOut,
    WorkspaceUpdate,
)
from app.services.analysis_snapshots import (
    create_snapshot,
    find_snapshot_replay,
    get_snapshot,
    snapshot_payload,
    verify_snapshot_chain,
)
from app.services.annexure_templates import (
    TemplateError,
    render_docx_template,
    render_xlsx_template,
)
from app.services.billing_catalog import meter_unit_price, plan_for, quote_period
from app.services.bid_workflow import (
    create_approval,
    create_comment,
    create_reminder,
    create_review,
    create_task,
    create_workspace,
    queue_workspace_event,
    resolve_review,
    task_for_workspace,
    update_task,
    update_workspace,
    workspace_detail,
    workspace_for_tenant,
)
from app.services.document_analysis import analysis_payload_from_record, analyze_stored_object
from app.services.enterprise_storage import (
    build_storage_runtime,
    persist_secure_upload,
    read_secure_object,
)
from app.services.immutable_audit import canonical_json
from app.services.outcome_analytics import pilot_scorecard, record_outcome, usage_summary
from app.services.prompt_contract import PROMPT_VERSION
from app.services.persistent_audit import append_audit_event, verify_persistent_audit
from app.services.readiness_evidence import build_enterprise_evidence_overlay
from app.services.widget_sessions import mint_widget_session
from app.services.tenancy import ownership_scope
from app.services.webhook_delivery import WebhookTargetError
from app.services.webhook_registry import (
    WebhookEndpointNotFound,
    WebhookRegistryConfigurationError,
    WebhookRegistryError,
    disable_webhook_endpoint,
    list_webhook_endpoints,
    register_webhook_endpoint,
)


router = APIRouter(prefix="/v1", tags=["enterprise-v1"], dependencies=[Depends(enforce_rate_limit)])
_DOCUMENT_PROCESSING_SLOTS = asyncio.Semaphore(4)


def _bounded_request_id(value: str) -> str:
    clean = value.strip()
    if not clean or len(clean) > 100:
        raise HTTPException(status_code=422, detail="Idempotency-Key must contain 1-100 characters.")
    if any(ord(character) < 33 or ord(character) > 126 for character in clean):
        raise HTTPException(status_code=422, detail="Idempotency-Key must be printable ASCII without spaces.")
    return clean


def _document_analysis_response(
    db: Session,
    analysis: DocumentAnalysis,
    *,
    stored: StoredObject | None = None,
) -> dict[str, object]:
    stored_object = stored or db.get(StoredObject, analysis.stored_object_id)
    if stored_object is None or stored_object.tenant_id != analysis.tenant_id:
        raise HTTPException(status_code=500, detail="Analysis object metadata is unavailable.")
    payload = analysis_payload_from_record(analysis)
    payload["stored_object_public_id"] = stored_object.public_id
    return payload


def _aware_period(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    period_end = end or now
    period_start = start or (period_end - timedelta(days=30))
    if period_start.tzinfo is None or period_end.tzinfo is None:
        raise HTTPException(status_code=422, detail="Metric periods must include a timezone.")
    period_start = period_start.astimezone(UTC)
    period_end = period_end.astimezone(UTC)
    if period_start >= period_end or period_end - period_start > timedelta(days=366):
        raise HTTPException(status_code=422, detail="Metric period must be positive and at most 366 days.")
    return period_start, period_end


def _billing_period(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    if (start is None) != (end is None):
        raise HTTPException(status_code=422, detail="Billing period requires both start and end.")
    if start is None:
        now = datetime.now(UTC)
        period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if period_start.month == 12:
            period_end = period_start.replace(year=period_start.year + 1, month=1)
        else:
            period_end = period_start.replace(month=period_start.month + 1)
        return period_start, period_end
    period_start, period_end = _aware_period(start, end)
    if period_end - period_start > timedelta(days=32):
        raise HTTPException(status_code=422, detail="Billing periods cannot exceed 32 days.")
    return period_start, period_end


def _principal_plan_code(db: Session, principal: RequestPrincipal) -> str:
    if principal.partner_account_id is not None:
        account = db.get(PartnerAccount, principal.partner_account_id)
        if account is not None and account.tenant_id == principal.tenant_db_id:
            return plan_for(account.plan_code).code
    return "pilot"


def _reserve_analysis_entitlement(
    db: Session,
    principal: RequestPrincipal,
    request_id: str,
) -> UsageEvent | None:
    if principal.partner_account_id is None:
        return None
    account = db.scalar(
        select(PartnerAccount)
        .where(
            PartnerAccount.id == principal.partner_account_id,
            PartnerAccount.tenant_id == principal.tenant_db_id,
            PartnerAccount.status == "active",
        )
        .with_for_update()
    )
    if account is None or account.tenant_id != principal.tenant_db_id:
        raise HTTPException(status_code=401, detail="Authentication failed.")
    scope = ownership_scope(account.id)
    existing = db.scalar(
        select(UsageEvent).where(
            UsageEvent.tenant_id == principal.tenant_db_id,
            UsageEvent.ownership_scope == scope,
            UsageEvent.request_id == request_id,
            UsageEvent.meter == "readiness_analysis",
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Analysis request is already reserved or in progress.")
    now = datetime.now(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    used = db.scalar(
        select(func.coalesce(func.sum(UsageEvent.quantity), 0)).where(
            UsageEvent.tenant_id == principal.tenant_db_id,
            UsageEvent.partner_account_id == account.id,
            UsageEvent.meter == "readiness_analysis",
            UsageEvent.occurred_at >= month_start,
        )
    )
    if int(used or 0) >= account.monthly_analysis_limit:
        raise HTTPException(status_code=429, detail="Monthly readiness-analysis entitlement exhausted.")
    reservation = UsageEvent(
        tenant_id=principal.tenant_db_id,
        partner_account_id=account.id,
        ownership_scope=scope,
        request_id=request_id,
        meter="readiness_analysis",
        quantity=1,
        unit_price_paise=meter_unit_price(plan_for(account.plan_code).code, "readiness_analysis"),
        metadata_json=canonical_json({"status": "reserved"}),
        occurred_at=now,
    )
    db.add(reservation)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Analysis request is already reserved or in progress.") from exc
    db.refresh(reservation)
    return reservation


def _release_analysis_reservation(db: Session, reservation_id: int) -> None:
    db.rollback()
    reservation = db.get(UsageEvent, reservation_id)
    if reservation is not None and reservation.meter == "readiness_analysis":
        db.delete(reservation)
        db.commit()


def _mark_analysis_reservation_failed(db: Session, reservation_id: int, error_type: str) -> None:
    """Keep consumed compute metered while persisting only a safe failure class."""

    db.rollback()
    reservation = db.get(UsageEvent, reservation_id)
    if reservation is not None and reservation.meter == "readiness_analysis":
        reservation.metadata_json = canonical_json(
            {"status": "failed", "error_type": error_type[:80]}
        )
        db.commit()


def _vault_document_payload(db: Session, document: CompanyDocument) -> dict[str, object]:
    stored = db.get(StoredObject, document.stored_object_id) if document.stored_object_id else None
    return {
        "public_id": document.public_id,
        "company_id": document.company_id,
        "stored_object_public_id": stored.public_id if stored else None,
        "document_type": document.document_type,
        "file_name": document.file_name,
        "issuer": document.issuer,
        "document_number_masked": document.document_number_masked,
        "issued_at": document.issued_at,
        "expires_at": document.expires_at,
        "content_sha256": document.content_sha256,
        "status": document.status,
        "confidence": document.confidence,
        "uploaded_at": document.uploaded_at,
    }


def _company_for_principal(db: Session, principal: RequestPrincipal, company_id: int) -> Company:
    company = db.scalar(
        select(Company).where(Company.id == company_id, Company.tenant_id == principal.tenant_db_id)
    )
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    return company


def _attachment_headers(filename: str, sha256: str, object_id: str = "") -> dict[str, str]:
    encoded = quote(filename, safe="")
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
        "X-Content-SHA256": sha256,
        "Cache-Control": "private, no-store",
    }
    if object_id:
        headers["X-TenderAI-Object-ID"] = object_id
    return headers


def _webhook_view_payload(view) -> dict[str, object]:
    return {
        "public_id": view.public_id,
        "target_url": view.target_url,
        "event_types": list(view.event_types),
        "status": view.status,
        "created_at": view.created_at,
    }


@router.get("/identity", response_model=IdentityOut)
def identity(principal: RequestPrincipal = Depends(require_scope("analyses.read"))) -> dict[str, object]:
    return {
        "tenant_id": principal.tenant_db_id,
        "partner_id": principal.partner_id,
        "subject_id": principal.subject_id,
        "authentication_scheme": principal.authentication_scheme,
        "roles": sorted(principal.roles),
        "scopes": sorted(principal.scopes),
    }


@router.post("/widget/sessions", response_model=WidgetSessionOut, status_code=status.HTTP_201_CREATED)
def create_widget_session(
    payload: WidgetSessionCreate,
    principal: RequestPrincipal = Depends(require_scope("widget.sessions.write")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    if principal.partner_account_id is None:
        raise HTTPException(status_code=403, detail="Widget sessions require a partner service identity.")
    account = db.get(PartnerAccount, principal.partner_account_id)
    if account is None or account.tenant_id != principal.tenant_db_id or account.status != "active":
        raise HTTPException(status_code=401, detail="Authentication failed.")
    if payload.access_mode == "snapshot_read":
        snapshot = get_snapshot(
            db,
            tenant_id=principal.tenant_db_id,
            public_id=payload.snapshot_id,
        )
        if (
            snapshot.partner_account_id != account.id
            or snapshot.tender_reference != payload.tender_reference
            or snapshot.company_reference != payload.company_reference
        ):
            raise HTTPException(status_code=404, detail="Analysis snapshot not found.")
    session = mint_widget_session(account=account, payload=payload, settings=get_settings())
    append_audit_event(
        db,
        tenant_id=principal.tenant_db_id,
        actor=principal.subject_id,
        action="widget.session_issued",
        resource_type="partner_account",
        resource_id=account.public_id,
        metadata={
            "access_mode": payload.access_mode,
            "allowed_origin": session["allowed_origin"],
            "snapshot_id": payload.snapshot_id,
            "ttl_seconds": payload.ttl_seconds,
        },
    )
    db.commit()
    return session


@router.post("/analyses/readiness", response_model=ImmutableReadinessOut, status_code=status.HTTP_201_CREATED)
def create_readiness_analysis(
    payload: PartnerReadinessRequest,
    request: Request,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    principal: RequestPrincipal = Depends(require_scope("analyses.write")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    enforce_widget_origin(request, principal)
    tender_reference = payload.tender.reference_number or payload.tender.tender_id or payload.partner_reference
    company_reference = payload.company.name
    if principal.authentication_scheme == "widget" and (
        tender_reference != principal.tender_reference or company_reference != principal.company_reference
    ):
        raise HTTPException(status_code=403, detail="Widget token is not valid for this tender and company.")
    request_id = _bounded_request_id(idempotency_key)
    request_payload = payload.model_dump(mode="json")
    replay = find_snapshot_replay(
        db,
        tenant_id=principal.tenant_db_id,
        request_id=request_id,
        request_payload=request_payload,
        partner_account_id=principal.partner_account_id,
    )
    if replay is not None:
        return {"snapshot": snapshot_payload(replay), "replayed": True}
    # Evidence authorization/shape checks are bounded database work. Resolve
    # them before reserving quota so an invalid reference does not consume an
    # entitlement, then reserve before the CPU/LLM readiness computation.
    evidence_overlay = build_enterprise_evidence_overlay(
        db,
        tenant_id=principal.tenant_db_id,
        analysis_public_ids=payload.document_analysis_ids,
        partner_account_id=principal.partner_account_id,
    )
    # Partner quota is reserved and committed before optional LLM/CPU work.
    # The partial unique index makes a same-key concurrent reservation atomic.
    reservation = _reserve_analysis_entitlement(db, principal, request_id)
    reservation_id = reservation.id if reservation is not None else None
    try:
        response = readiness_response(payload)
        response["enterprise_evidence"] = evidence_overlay
        snapshot, created = create_snapshot(
            db,
            tenant_id=principal.tenant_db_id,
            request_id=request_id,
            request_payload=request_payload,
            response_payload=response,
            model_version=MODEL_VERSION,
            prompt_version=PROMPT_VERSION,
            actor=principal.subject_id,
            partner_account_id=principal.partner_account_id,
            external_reference=payload.partner_reference,
            tender_reference=tender_reference,
            company_reference=company_reference,
        )
        if not created:
            if reservation_id is not None:
                _release_analysis_reservation(db, reservation_id)
            return {"snapshot": snapshot_payload(snapshot), "replayed": True}

        usage_metadata = canonical_json(
            {
                "status": "completed",
                "snapshot_id": snapshot.public_id,
                "evidence_grade": evidence_overlay["grade"],
                "document_analysis_count": len(payload.document_analysis_ids),
            }
        )
        if reservation_id is not None:
            persisted_reservation = db.get(UsageEvent, reservation_id)
            if persisted_reservation is None:
                raise HTTPException(status_code=409, detail="Analysis entitlement reservation was lost.")
            persisted_reservation.metadata_json = usage_metadata
        else:
            db.add(
                UsageEvent(
                    tenant_id=principal.tenant_db_id,
                    partner_account_id=None,
                    ownership_scope="tenant",
                    request_id=request_id,
                    meter="readiness_analysis",
                    quantity=1,
                    unit_price_paise=meter_unit_price("pilot", "readiness_analysis"),
                    metadata_json=usage_metadata,
                )
            )
        db.add(
            OutcomeEvent(
                tenant_id=principal.tenant_db_id,
                partner_account_id=principal.partner_account_id,
                ownership_scope=ownership_scope(principal.partner_account_id),
                external_event_id=f"analysis:{snapshot.public_id}",
                event_type="analysis_completed",
                metadata_json=canonical_json(
                    {
                        "snapshot_id": snapshot.public_id,
                        "cohort": payload.integration_surface,
                        "partner_reference": payload.partner_reference,
                        "evidence_grade": evidence_overlay["grade"],
                    }
                ),
            )
        )
        db.add(
            OutboxEvent(
                tenant_id=principal.tenant_db_id,
                partner_account_id=principal.partner_account_id,
                event_type="analysis.completed",
                aggregate_type="analysis_snapshot",
                aggregate_id=snapshot.public_id,
                payload_json=canonical_json(
                    {
                        "snapshot_id": snapshot.public_id,
                        "tender_reference": tender_reference,
                        "company_reference": company_reference,
                        "score": response["score"],
                        "eligibility_status": response["eligibility_status"],
                    }
                ),
            )
        )
        append_audit_event(
            db,
            tenant_id=principal.tenant_db_id,
            actor=principal.subject_id,
            action="analysis.completed",
            resource_type="analysis_snapshot",
            resource_id=snapshot.public_id,
            metadata={
                "request_id": request_id,
                "model_version": MODEL_VERSION,
                "evidence_grade": evidence_overlay["grade"],
                "snapshot_event_hash": snapshot.event_hash,
                "snapshot_integrity_version": snapshot.integrity_version,
            },
        )
        db.commit()
    except BaseException as error:
        if reservation_id is not None:
            try:
                _mark_analysis_reservation_failed(db, reservation_id, type(error).__name__)
            except Exception:
                db.rollback()
        raise
    db.refresh(snapshot)
    return {"snapshot": snapshot_payload(snapshot), "replayed": False}


@router.get("/snapshots/{snapshot_id}", response_model=SnapshotOut)
def read_snapshot(
    snapshot_id: str,
    request: Request,
    principal: RequestPrincipal = Depends(require_scope("snapshots.read")),
    db: Session = Depends(get_db),
) -> dict:
    enforce_widget_origin(request, principal)
    if (
        principal.authentication_scheme == "widget"
        and principal.widget_access_mode == "snapshot_read"
        and snapshot_id != principal.snapshot_id
    ):
        raise HTTPException(status_code=404, detail="Analysis snapshot not found.")
    snapshot = get_snapshot(db, tenant_id=principal.tenant_db_id, public_id=snapshot_id)
    if principal.partner_account_id is not None and snapshot.partner_account_id != principal.partner_account_id:
        raise HTTPException(status_code=404, detail="Analysis snapshot not found.")
    if principal.authentication_scheme == "widget" and (
        snapshot.tender_reference != principal.tender_reference
        or snapshot.company_reference != principal.company_reference
    ):
        raise HTTPException(status_code=404, detail="Analysis snapshot not found.")
    return snapshot_payload(snapshot)


@router.get("/snapshots/chain/verify")
def verify_snapshots(
    principal: RequestPrincipal = Depends(require_scope("snapshots.read")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    result = verify_snapshot_chain(db, tenant_id=principal.tenant_db_id)
    return {
        "valid": result.valid,
        "snapshots_checked": result.snapshots_checked,
        "head_hash": result.head_hash,
        "failed_snapshot_id": result.failed_snapshot_id,
        "reason": result.reason,
    }


@router.get("/audit/chain/verify")
def verify_audit_log(
    principal: RequestPrincipal = Depends(require_scope("audit.read")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    result = verify_persistent_audit(db, tenant_id=principal.tenant_db_id)
    return {
        "valid": result.valid,
        "events_checked": result.events_checked,
        "head_hash": result.head_hash,
        "failure_event_id": result.failure_event_id,
        "reason": result.reason,
    }


@router.post("/documents/analyze", response_model=DocumentAnalysisOut, status_code=status.HTTP_201_CREATED)
async def analyze_document(
    request: Request,
    file: UploadFile = File(...),
    principal: RequestPrincipal = Depends(require_scope("documents.write")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    enforce_widget_origin(request, principal)
    settings = get_settings()
    content = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB upload limit.")
    async with _DOCUMENT_PROCESSING_SLOTS:
        runtime = await run_in_threadpool(build_storage_runtime, settings)
        stored, _prepared = await run_in_threadpool(
            persist_secure_upload,
            db,
            runtime=runtime,
            tenant_id=principal.tenant_db_id,
            actor=principal.subject_id,
            filename=file.filename or "tender-document",
            declared_media_type=file.content_type or "application/octet-stream",
            content=content,
        )
        analysis, _payload = await run_in_threadpool(
            analyze_stored_object,
            db,
            runtime=runtime,
            stored=stored,
            tenant_id=principal.tenant_db_id,
            partner_account_id=principal.partner_account_id,
            request_id=getattr(request.state, "request_id", ""),
            plan_code=_principal_plan_code(db, principal),
            actor=principal.subject_id,
        )
    return _document_analysis_response(db, analysis, stored=stored)


@router.get("/documents/analyses/{analysis_id}", response_model=DocumentAnalysisOut)
def get_document_analysis(
    analysis_id: str,
    principal: RequestPrincipal = Depends(require_scope("documents.read")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    statement = select(DocumentAnalysis).where(
        DocumentAnalysis.public_id == analysis_id,
        DocumentAnalysis.tenant_id == principal.tenant_db_id,
    )
    if principal.partner_account_id is not None:
        statement = statement.where(DocumentAnalysis.partner_account_id == principal.partner_account_id)
    analysis = db.scalar(statement)
    if analysis is None:
        raise HTTPException(status_code=404, detail="Document analysis not found.")
    return _document_analysis_response(db, analysis)


@router.get("/companies/{company_id}/documents", response_model=list[VaultDocumentOut])
def list_vault_documents(
    company_id: int,
    principal: RequestPrincipal = Depends(require_scope("documents.read")),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    _company_for_principal(db, principal, company_id)
    documents = list(
        db.scalars(
            select(CompanyDocument)
            .where(CompanyDocument.company_id == company_id)
            .order_by(CompanyDocument.uploaded_at.desc())
        )
    )
    return [_vault_document_payload(db, document) for document in documents]


@router.post(
    "/companies/{company_id}/documents",
    response_model=VaultDocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_vault_document(
    company_id: int,
    document_type: str = Form(..., min_length=1, max_length=120),
    issuer: str = Form("", max_length=255),
    document_number_masked: str = Form("", max_length=120),
    issued_at: datetime | None = Form(default=None),
    expires_at: datetime | None = Form(default=None),
    file: UploadFile = File(...),
    principal: RequestPrincipal = Depends(require_scope("documents.write")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    _company_for_principal(db, principal, company_id)
    if issued_at and issued_at.tzinfo is None or expires_at and expires_at.tzinfo is None:
        raise HTTPException(status_code=422, detail="Document dates must include a timezone.")
    if issued_at and expires_at and expires_at <= issued_at:
        raise HTTPException(status_code=422, detail="Document expiry must be after its issue date.")
    settings = get_settings()
    content = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB upload limit.")
    async with _DOCUMENT_PROCESSING_SLOTS:
        runtime = await run_in_threadpool(build_storage_runtime, settings)
        stored, prepared = await run_in_threadpool(
            persist_secure_upload,
            db,
            runtime=runtime,
            tenant_id=principal.tenant_db_id,
            actor=principal.subject_id,
            filename=file.filename or "evidence-document",
            declared_media_type=file.content_type or "application/octet-stream",
            content=content,
        )
    if not prepared.releasable:
        db.commit()
        raise HTTPException(status_code=423, detail="Uploaded object is quarantined pending a clean malware scan.")
    document = CompanyDocument(
        company_id=company_id,
        stored_object_id=stored.id,
        document_type=document_type.strip(),
        file_name=stored.original_name,
        issuer=issuer.strip(),
        document_number_masked=document_number_masked.strip(),
        issued_at=issued_at.astimezone(UTC) if issued_at else None,
        expires_at=expires_at.astimezone(UTC) if expires_at else None,
        content_sha256=stored.sha256,
        validation_json=canonical_json({"scan_status": stored.scan_status, "object_id": stored.public_id}),
        status="needs_review",
        confidence=0.5,
    )
    db.add(document)
    db.flush()
    append_audit_event(
        db,
        tenant_id=principal.tenant_db_id,
        actor=principal.subject_id,
        action="vault_document.uploaded",
        resource_type="company_document",
        resource_id=document.public_id,
        metadata={"company_id": company_id, "object_id": stored.public_id, "document_type": document.document_type},
    )
    db.commit()
    db.refresh(document)
    return _vault_document_payload(db, document)


@router.patch("/companies/{company_id}/documents/{document_id}", response_model=VaultDocumentOut)
def update_vault_document(
    company_id: int,
    document_id: str,
    payload: VaultDocumentUpdate,
    principal: RequestPrincipal = Depends(require_scope("documents.write")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    _company_for_principal(db, principal, company_id)
    document = db.scalar(
        select(CompanyDocument).where(
            CompanyDocument.public_id == document_id,
            CompanyDocument.company_id == company_id,
        )
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Company document not found.")
    changes = payload.model_dump(exclude_unset=True)
    for field_name in ("issued_at", "expires_at"):
        supplied = changes.get(field_name)
        if supplied is not None and supplied.tzinfo is None:
            raise HTTPException(status_code=422, detail="Document dates must include a timezone.")
        if supplied is not None:
            changes[field_name] = supplied.astimezone(UTC)
    issued = changes.get("issued_at", document.issued_at)
    expires = changes.get("expires_at", document.expires_at)
    if issued and issued.tzinfo is None:
        issued = issued.replace(tzinfo=UTC)
    if expires and expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if issued and expires and expires <= issued:
        raise HTTPException(status_code=422, detail="Document expiry must be after its issue date.")
    for name, value in changes.items():
        setattr(document, name, value)
    append_audit_event(
        db,
        tenant_id=principal.tenant_db_id,
        actor=principal.subject_id,
        action="vault_document.updated",
        resource_type="company_document",
        resource_id=document.public_id,
        metadata={"company_id": company_id, "changed_fields": sorted(payload.model_fields_set)},
    )
    db.commit()
    db.refresh(document)
    return _vault_document_payload(db, document)


@router.get("/companies/{company_id}/documents/{document_id}/download")
def download_vault_document(
    company_id: int,
    document_id: str,
    principal: RequestPrincipal = Depends(require_scope("documents.read")),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    _company_for_principal(db, principal, company_id)
    document = db.scalar(
        select(CompanyDocument).where(
            CompanyDocument.public_id == document_id,
            CompanyDocument.company_id == company_id,
        )
    )
    if document is None or document.stored_object_id is None:
        raise HTTPException(status_code=404, detail="Company document file not found.")
    stored = db.get(StoredObject, document.stored_object_id)
    if stored is None or stored.tenant_id != principal.tenant_db_id:
        raise HTTPException(status_code=404, detail="Company document file not found.")
    runtime = build_storage_runtime(get_settings())
    content = read_secure_object(runtime, stored)
    append_audit_event(
        db,
        tenant_id=principal.tenant_db_id,
        actor=principal.subject_id,
        action="vault_document.downloaded",
        resource_type="company_document",
        resource_id=document.public_id,
        metadata={"company_id": company_id, "object_id": stored.public_id},
    )
    db.commit()
    return StreamingResponse(
        io.BytesIO(content),
        media_type=stored.media_type,
        headers=_attachment_headers(stored.original_name, stored.sha256, stored.public_id),
    )


@router.get("/workspaces", response_model=list[WorkspaceOut])
def list_workspaces(
    principal: RequestPrincipal = Depends(require_scope("workspaces.read")),
    db: Session = Depends(get_db),
) -> list[BidWorkspace]:
    statement = select(BidWorkspace).where(BidWorkspace.tenant_id == principal.tenant_db_id)
    if principal.partner_account_id is not None:
        statement = statement.where(BidWorkspace.partner_account_id == principal.partner_account_id)
    return list(db.scalars(statement.order_by(BidWorkspace.updated_at.desc()).limit(250)))


@router.post("/workspaces", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
def add_workspace(
    payload: WorkspaceCreate,
    principal: RequestPrincipal = Depends(require_scope("workspaces.write")),
    db: Session = Depends(get_db),
) -> BidWorkspace:
    return create_workspace(
        db,
        principal.tenant_db_id,
        principal.subject_id,
        payload,
        partner_account_id=principal.partner_account_id,
    )


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceDetailOut)
def get_workspace(
    workspace_id: str,
    principal: RequestPrincipal = Depends(require_scope("workspaces.read")),
    db: Session = Depends(get_db),
) -> dict:
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return workspace_detail(db, workspace)


@router.post("/workspaces/{workspace_id}/annexures/render")
async def render_annexure(
    workspace_id: str,
    output_filename: str = Form(..., min_length=6, max_length=255),
    replacements_json: str = Form(..., min_length=2, max_length=100_000),
    template: UploadFile = File(...),
    principal: RequestPrincipal = Depends(require_scope("workspaces.write")),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    settings = get_settings()
    content = await template.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Template exceeds {settings.max_upload_mb} MB upload limit.")
    try:
        replacements = json.loads(replacements_json)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="replacements_json must be valid JSON.") from exc
    if not isinstance(replacements, dict):
        raise HTTPException(status_code=422, detail="replacements_json must be a JSON object.")
    source_filename = template.filename or "template.docx"
    try:
        async with _DOCUMENT_PROCESSING_SLOTS:
            if source_filename.lower().endswith(".docx") and output_filename.lower().endswith(".docx"):
                rendered = await run_in_threadpool(
                    render_docx_template,
                    content,
                    replacements,
                    source_filename=source_filename,
                    output_filename=output_filename,
                )
            elif source_filename.lower().endswith(".xlsx") and output_filename.lower().endswith(".xlsx"):
                rendered = await run_in_threadpool(
                    render_xlsx_template,
                    content,
                    replacements,
                    source_filename=source_filename,
                    output_filename=output_filename,
                )
            else:
                raise HTTPException(status_code=422, detail="Template and output must use the same DOCX or XLSX format.")
            runtime = await run_in_threadpool(build_storage_runtime, settings)
            stored, prepared = await run_in_threadpool(
                persist_secure_upload,
                db,
                runtime=runtime,
                tenant_id=principal.tenant_db_id,
                actor=principal.subject_id,
                filename=rendered.filename,
                declared_media_type=rendered.media_type,
                content=rendered.content,
            )
    except TemplateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not prepared.releasable:
        db.commit()
        raise HTTPException(status_code=423, detail="Generated export is quarantined pending a clean malware scan.")
    plan_code = _principal_plan_code(db, principal)
    db.add(
        UsageEvent(
            tenant_id=principal.tenant_db_id,
            partner_account_id=principal.partner_account_id,
            ownership_scope=ownership_scope(principal.partner_account_id),
            request_id=f"annexure:{workspace.public_id}"[:100],
            meter="annexure_export",
            quantity=1,
            unit_price_paise=meter_unit_price(plan_code, "annexure_export"),
            metadata_json=canonical_json(
                {
                    "workspace_id": workspace.public_id,
                    "object_id": stored.public_id,
                    "replacement_count": rendered.replacement_count,
                }
            ),
        )
    )
    queue_workspace_event(
        db,
        workspace,
        "annexure.rendered",
        {"workspace_id": workspace.public_id, "object_id": stored.public_id, "format": rendered.media_type},
    )
    append_audit_event(
        db,
        tenant_id=principal.tenant_db_id,
        actor=principal.subject_id,
        action="annexure.rendered",
        resource_type="stored_object",
        resource_id=stored.public_id,
        metadata={"workspace_id": workspace.public_id, "replacement_count": rendered.replacement_count},
    )
    db.commit()
    headers = _attachment_headers(rendered.filename, rendered.sha256, stored.public_id)
    headers["X-TenderAI-Replacements"] = str(rendered.replacement_count)
    return StreamingResponse(io.BytesIO(rendered.content), media_type=rendered.media_type, headers=headers)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceOut)
def patch_workspace(
    workspace_id: str,
    payload: WorkspaceUpdate,
    principal: RequestPrincipal = Depends(require_scope("workspaces.write")),
    db: Session = Depends(get_db),
) -> BidWorkspace:
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return update_workspace(db, workspace, principal.subject_id, payload)


@router.post("/workspaces/{workspace_id}/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def add_task(
    workspace_id: str,
    payload: TaskCreate,
    principal: RequestPrincipal = Depends(require_scope("workspaces.write")),
    db: Session = Depends(get_db),
):
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return create_task(db, workspace, principal.subject_id, payload)


@router.patch("/workspaces/{workspace_id}/tasks/{task_id}", response_model=TaskOut)
def patch_task(
    workspace_id: str,
    task_id: str,
    payload: TaskUpdate,
    principal: RequestPrincipal = Depends(require_scope("workspaces.write")),
    db: Session = Depends(get_db),
):
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    task = task_for_workspace(db, workspace, task_id)
    return update_task(db, workspace, task, principal.subject_id, payload)


@router.post("/workspaces/{workspace_id}/comments", response_model=CommentOut, status_code=status.HTTP_201_CREATED)
def add_comment(
    workspace_id: str,
    payload: CommentCreate,
    principal: RequestPrincipal = Depends(require_scope("workspaces.write")),
    db: Session = Depends(get_db),
):
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return create_comment(db, workspace, principal.subject_id, payload)


@router.post("/workspaces/{workspace_id}/approvals", response_model=ApprovalOut, status_code=status.HTTP_201_CREATED)
def add_approval(
    workspace_id: str,
    payload: ApprovalCreate,
    principal: RequestPrincipal = Depends(require_scope("reviews.write")),
    db: Session = Depends(get_db),
):
    principal.require_any_role({"admin", "reviewer"})
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return create_approval(db, workspace, principal.subject_id, payload)


@router.post("/workspaces/{workspace_id}/reminders", response_model=ReminderOut, status_code=status.HTTP_201_CREATED)
def add_reminder(
    workspace_id: str,
    payload: ReminderCreate,
    principal: RequestPrincipal = Depends(require_scope("workspaces.write")),
    db: Session = Depends(get_db),
):
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return create_reminder(db, workspace, principal.subject_id, payload)


@router.post("/workspaces/{workspace_id}/reviews", response_model=ReviewOut, status_code=status.HTTP_201_CREATED)
def add_review(
    workspace_id: str,
    payload: ReviewCreate,
    principal: RequestPrincipal = Depends(require_scope("reviews.write")),
    db: Session = Depends(get_db),
):
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return create_review(db, workspace, principal.subject_id, payload)


@router.patch("/workspaces/{workspace_id}/reviews/{review_id}", response_model=ReviewOut)
def close_review(
    workspace_id: str,
    review_id: str,
    payload: ReviewResolve,
    principal: RequestPrincipal = Depends(require_scope("reviews.write")),
    db: Session = Depends(get_db),
):
    principal.require_any_role({"admin", "reviewer"})
    workspace = workspace_for_tenant(db, principal.tenant_db_id, workspace_id, principal.partner_account_id)
    return resolve_review(db, workspace, review_id, principal.subject_id, payload)


@router.post("/webhooks", response_model=WebhookCreatedOut, status_code=status.HTTP_201_CREATED)
def create_webhook(
    payload: WebhookCreate,
    principal: RequestPrincipal = Depends(require_scope("webhooks.write")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        registration = register_webhook_endpoint(
            db,
            settings=get_settings(),
            tenant_id=principal.tenant_db_id,
            partner_account_id=principal.partner_account_id,
            target_url=payload.target_url,
            event_types=payload.event_types,
            created_by=principal.subject_id,
        )
    except WebhookRegistryConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (WebhookTargetError, WebhookRegistryError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    append_audit_event(
        db,
        tenant_id=principal.tenant_db_id,
        actor=principal.subject_id,
        action="webhook.registered",
        resource_type="webhook_endpoint",
        resource_id=registration.endpoint.public_id,
        metadata={"event_types": list(registration.endpoint.event_types)},
    )
    db.commit()
    result = _webhook_view_payload(registration.endpoint)
    result["signing_secret"] = registration.signing_secret
    return result


@router.get("/webhooks", response_model=list[WebhookOut])
def get_webhooks(
    principal: RequestPrincipal = Depends(require_scope("webhooks.read")),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    views = list_webhook_endpoints(
        db,
        tenant_id=principal.tenant_db_id,
        partner_account_id=principal.partner_account_id,
    )
    return [_webhook_view_payload(view) for view in views]


@router.delete("/webhooks/{endpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_webhook(
    endpoint_id: str,
    principal: RequestPrincipal = Depends(require_scope("webhooks.write")),
    db: Session = Depends(get_db),
) -> Response:
    try:
        disabled = disable_webhook_endpoint(
            db,
            tenant_id=principal.tenant_db_id,
            endpoint_public_id=endpoint_id,
            partner_account_id=principal.partner_account_id,
        )
    except WebhookEndpointNotFound as exc:
        raise HTTPException(status_code=404, detail="Webhook endpoint not found.") from exc
    append_audit_event(
        db,
        tenant_id=principal.tenant_db_id,
        actor=principal.subject_id,
        action="webhook.disabled",
        resource_type="webhook_endpoint",
        resource_id=disabled.public_id,
        metadata={},
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/outcomes", response_model=OutcomeOut, status_code=status.HTTP_201_CREATED)
def add_outcome(
    payload: OutcomeCreate,
    principal: RequestPrincipal = Depends(require_scope("outcomes.write")),
    db: Session = Depends(get_db),
):
    return record_outcome(
        db,
        principal.tenant_db_id,
        payload,
        principal.partner_account_id,
        actor=principal.subject_id,
    )


@router.get("/usage", response_model=UsageSummaryOut)
def get_usage(
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    principal: RequestPrincipal = Depends(require_scope("usage.read")),
    db: Session = Depends(get_db),
) -> dict:
    period_start, period_end = _aware_period(start, end)
    return usage_summary(
        db,
        principal.tenant_db_id,
        period_start,
        period_end,
        principal.partner_account_id,
    )


@router.get("/billing/quote", response_model=BillingQuoteOut)
def get_billing_quote(
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    principal: RequestPrincipal = Depends(require_scope("usage.read")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    period_start, period_end = _billing_period(start, end)
    return quote_period(
        db,
        tenant_id=principal.tenant_db_id,
        plan_code=_principal_plan_code(db, principal),
        period_start=period_start,
        period_end=period_end,
        partner_account_id=principal.partner_account_id,
    )


@router.get("/outcomes/scorecard", response_model=PilotScorecardOut)
def get_scorecard(
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    principal: RequestPrincipal = Depends(require_scope("outcomes.read")),
    db: Session = Depends(get_db),
) -> dict:
    period_start, period_end = _aware_period(start, end)
    return pilot_scorecard(
        db,
        principal.tenant_db_id,
        period_start,
        period_end,
        principal.partner_account_id,
    )


@router.get("/benchmarks/latest", response_model=BenchmarkRunOut)
def latest_benchmark(
    principal: RequestPrincipal = Depends(require_scope("benchmarks.read")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    run = db.scalar(
        select(IntelligenceBenchmarkRun)
        .where(IntelligenceBenchmarkRun.tenant_id == principal.tenant_db_id)
        .order_by(IntelligenceBenchmarkRun.created_at.desc())
        .limit(1)
    )
    if run is None:
        raise HTTPException(status_code=404, detail="No reviewed intelligence benchmark has been recorded.")
    try:
        report = json.loads(run.report_json or "{}")
    except json.JSONDecodeError:
        report = {}
    return {
        "public_id": run.public_id,
        "dataset_name": run.dataset_name,
        "extraction_version": run.extraction_version,
        "sample_count": run.sample_count,
        "precision": run.precision,
        "recall": run.recall,
        "f1": run.f1,
        "exact_match_rate": run.exact_match_rate,
        "production_gate_passed": bool(report.get("production_gate_passed", False)),
        "gate_failures": list(report.get("gate_failures", [])),
        "created_at": run.created_at,
    }
