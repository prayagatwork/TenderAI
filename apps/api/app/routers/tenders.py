from datetime import UTC, datetime
from mimetypes import guess_type
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models import ScraperRun, Tender, TenderSource
from app.schemas.dtos import (
    TenderDocumentClauseRunOut,
    TenderDocumentImportOut,
    TenderEnrichmentItemOut,
    TenderEnrichmentRequest,
    TenderEnrichmentRunOut,
    TenderListOut,
    TenderOut,
    TenderRefreshOut,
)
from app.services.audit import audit
from app.services.clause_extraction import clauses_to_required_documents, extract_clauses_from_pages, extract_pages_from_bytes
from app.services.detail_extraction import (
    DetailSearchHandoffRequired,
    extract_tender_detail,
)
from app.services.source_ingestion import config_from_source, fetch_source_listings
from app.services.tender_document_cache import (
    MAX_CACHED_DOCUMENTS_PER_TENDER,
    cache_single_tender_document,
    cache_tender_document_pack,
    import_tender_document_payloads,
)

router = APIRouter(prefix="/tenders", tags=["tenders"])


DETAIL_FIELD_MAP = {
    "tender_reference_number": "reference_number",
    "tender_id": "tender_id",
    "tender_type": "tender_type",
    "tender_category": "tender_category",
    "product_category": "product_category",
    "work_description": "work_description",
    "location": "location",
    "pincode": "pincode",
    "tender_value_inr": "tender_value_inr",
    "emd_amount_inr": "emd_amount_inr",
    "tender_fee_inr": "tender_fee_inr",
    "published_date": "published_date",
    "submission_deadline": "submission_deadline",
    "bid_opening_date": "bid_opening_date",
    "period_of_work_days": "period_of_work_days",
    "required_documents": "required_documents",
    "document_names": "document_names",
    "document_links": "document_links",
    "buyer_organisation": "buyer_organisation",
    "buyer_department": "buyer_department",
}


def split_pipe(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split("|") if part.strip()]


def apply_detail_fields(tender: Tender, fields: dict[str, str]) -> list[str]:
    updated_fields = []
    for source_key, model_key in DETAIL_FIELD_MAP.items():
        value = fields.get(source_key)
        if value:
            setattr(tender, model_key, value)
            updated_fields.append(model_key)
    if fields:
        tender.extraction_confidence = min(0.98, max(tender.extraction_confidence, 0.94))
    return updated_fields


def resolve_tender_document(tender: Tender, document_index: int) -> tuple[str, str]:
    document_names = split_pipe(tender.document_names)
    document_links = split_pipe(tender.document_links)
    if document_index < 0 or document_index >= len(document_names):
        raise HTTPException(status_code=404, detail="Tender document not found")
    if document_index >= len(document_links):
        raise HTTPException(status_code=404, detail="No downloadable source URL is available for this document")
    return document_names[document_index], document_links[document_index]


def fetch_tender_document_content(tender: Tender, document_index: int, db: Session) -> tuple[str, bytes, str]:
    resolve_tender_document(tender, document_index)
    filename, content, media_type = cache_single_tender_document(tender, document_index, db)
    db.commit()
    return filename, content, media_type


def refresh_tender_detail_record(tender: Tender, db: Session) -> Tender:
    run = ScraperRun(source_id=tender.source_id, status="running", started_at=datetime.now(UTC))
    db.add(run)
    db.flush()

    try:
        fields = extract_tender_detail(tender)
    except DetailSearchHandoffRequired as exc:
        run.status = "handoff_required"
        run.error_message = str(exc)
        run.finished_at = datetime.now(UTC)
        audit(db, "tender_detail.handoff_required", "tender", tender.id, {"error": str(exc)})
        db.commit()
        raise
    except Exception as exc:
        run.status = "failed"
        run.error_message = str(exc)
        run.finished_at = datetime.now(UTC)
        audit(db, "tender_detail.refresh_failed", "tender", tender.id, {"error": str(exc)})
        db.commit()
        raise

    official_tender_id = fields.get("tender_id")
    if official_tender_id:
        existing_id = db.scalar(select(Tender.id).where(Tender.tender_id == official_tender_id, Tender.id != tender.id))
        if existing_id is not None:
            fields.pop("tender_id", None)

    updated_fields = apply_detail_fields(tender, fields)

    document_cache = cache_tender_document_pack(tender, db)
    cached_document_count = document_cache.cached + document_cache.already_cached
    if document_cache.requested and cached_document_count == document_cache.requested:
        document_cache_status = "ready"
    elif document_cache.manual_upload_required and cached_document_count == 0:
        document_cache_status = "manual_upload_required"
    elif cached_document_count:
        document_cache_status = "partial"
    else:
        document_cache_status = "unavailable"
    tender.document_cache_status = document_cache_status
    tender.documents_cached = cached_document_count
    tender.documents_total = document_cache.requested

    run.status = "success"
    run.records_found = 1
    run.records_inserted = 1 if fields else 0
    run.finished_at = datetime.now(UTC)
    audit(
        db,
        "tender_detail.refreshed",
        "tender",
        tender.id,
        {
            "updated_fields": updated_fields,
            "documents_requested": document_cache.requested,
            "documents_cached": document_cache.cached + document_cache.already_cached,
            "document_cache_failures": document_cache.failed,
        },
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(tender)
    return tender


@router.get("", response_model=TenderListOut)
def list_tenders(
    q: str = "",
    location: str = "",
    category: str = "",
    buyer: str = "",
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> TenderListOut:
    stmt = select(Tender)
    filters = []
    if q:
        term = f"%{q.lower()}%"
        filters.append(or_(func.lower(Tender.title).like(term), func.lower(Tender.reference_number).like(term)))
    if location:
        filters.append(func.lower(Tender.location).like(f"%{location.lower()}%"))
    if category:
        filters.append(func.lower(Tender.product_category).like(f"%{category.lower()}%"))
    if buyer:
        filters.append(func.lower(Tender.buyer_organisation).like(f"%{buyer.lower()}%"))
    if filters:
        stmt = stmt.where(*filters)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = db.scalars(stmt.order_by(Tender.id.desc()).offset(offset).limit(limit)).all()
    return TenderListOut(total=total, items=items)


@router.post("/enrich", response_model=TenderEnrichmentRunOut)
def enrich_tenders(payload: TenderEnrichmentRequest, db: Session = Depends(get_db)) -> TenderEnrichmentRunOut:
    source = db.scalar(select(TenderSource).where(TenderSource.name == payload.source_portal))
    if source is None:
        raise HTTPException(status_code=404, detail=f"Source not found: {payload.source_portal}")

    try:
        current_listings = fetch_source_listings(config_from_source(source), max_records=max(payload.limit * 4, payload.limit))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Current listing fetch failed: {exc}") from exc

    current_references = {listing.reference_number.strip() for listing in current_listings if listing.reference_number.strip()}
    if not current_references:
        return TenderEnrichmentRunOut(
            source_portal=payload.source_portal,
            requested=0,
            enriched=0,
            already_enriched=0,
            handoff_required=0,
            failed=0,
            items=[],
        )

    candidates = list(
        db.scalars(
            select(Tender)
            .where(Tender.source_portal == payload.source_portal, Tender.reference_number.in_(current_references))
            .order_by(Tender.id.desc())
            .limit(max(payload.limit * 4, payload.limit, len(current_references)))
        ).all()
    )
    if payload.only_listing_only:
        candidates = [tender for tender in candidates if tender.data_quality_label != "enriched"]
    candidates = candidates[: payload.limit]

    items: list[TenderEnrichmentItemOut] = []
    for tender in candidates:
        tender_snapshot = {
            "id": tender.id,
            "reference_number": tender.reference_number,
            "title": tender.title,
            "data_quality_score": tender.data_quality_score,
        }
        if tender.data_quality_label == "enriched":
            items.append(
                TenderEnrichmentItemOut(
                    tender_id=tender_snapshot["id"],
                    reference_number=tender_snapshot["reference_number"],
                    title=tender_snapshot["title"],
                    status="already_enriched",
                    data_quality_score=tender_snapshot["data_quality_score"],
                    message="Tender already has enriched detail coverage.",
                )
            )
            continue

        try:
            refreshed = refresh_tender_detail_record(tender, db)
            items.append(
                TenderEnrichmentItemOut(
                    tender_id=refreshed.id,
                    reference_number=refreshed.reference_number,
                    title=refreshed.title,
                    status="enriched",
                    data_quality_score=refreshed.data_quality_score,
                    message="Detail fields, critical dates, and document evidence refreshed.",
                )
            )
        except DetailSearchHandoffRequired as exc:
            items.append(
                TenderEnrichmentItemOut(
                    tender_id=tender_snapshot["id"],
                    reference_number=tender_snapshot["reference_number"],
                    title=tender_snapshot["title"],
                    status="handoff_required",
                    data_quality_score=tender_snapshot["data_quality_score"],
                    message=str(exc),
                )
            )
        except Exception as exc:
            db.rollback()
            items.append(
                TenderEnrichmentItemOut(
                    tender_id=tender_snapshot["id"],
                    reference_number=tender_snapshot["reference_number"],
                    title=tender_snapshot["title"],
                    status="failed",
                    data_quality_score=tender_snapshot["data_quality_score"],
                    message=str(exc),
                )
            )

    statuses = [item.status for item in items]
    return TenderEnrichmentRunOut(
        source_portal=payload.source_portal,
        requested=len(candidates),
        enriched=statuses.count("enriched"),
        already_enriched=statuses.count("already_enriched"),
        handoff_required=statuses.count("handoff_required"),
        failed=statuses.count("failed"),
        items=items,
    )


@router.get("/{tender_id}", response_model=TenderOut)
def get_tender(tender_id: int, db: Session = Depends(get_db)) -> Tender:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    return tender


@router.post("/{tender_id}/refresh-detail", response_model=TenderRefreshOut)
def refresh_tender_detail(tender_id: int, db: Session = Depends(get_db)) -> Tender:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")

    try:
        return refresh_tender_detail_record(tender, db)
    except DetailSearchHandoffRequired as exc:
        raise HTTPException(status_code=409, detail=f"Portal search handoff required: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Detail extraction failed: {exc}") from exc


@router.get("/{tender_id}/documents/{document_index}/download")
def download_tender_document(tender_id: int, document_index: int, db: Session = Depends(get_db)) -> Response:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")

    try:
        filename, content, media_type = fetch_tender_document_content(tender, document_index, db)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Document download failed: {exc}") from exc

    guessed_type = guess_type(filename)[0]
    media_type = guessed_type or media_type or "application/octet-stream"
    safe_filename = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{safe_filename}",
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.post("/{tender_id}/documents/import", response_model=TenderDocumentImportOut)
async def import_tender_documents(
    tender_id: int,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
) -> dict:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    if not split_pipe(tender.document_names):
        raise HTTPException(status_code=409, detail="Run tender detail extraction before importing official files")
    if len(files) > MAX_CACHED_DOCUMENTS_PER_TENDER:
        raise HTTPException(status_code=413, detail=f"At most {MAX_CACHED_DOCUMENTS_PER_TENDER} files can be imported at once")

    settings = get_settings()
    max_bytes = settings.max_document_download_mb * 1024 * 1024
    max_total_bytes = max_bytes * 2
    total_bytes = 0
    payloads: list[tuple[str, bytes, str]] = []
    for file in files:
        content = await file.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise HTTPException(status_code=413, detail=f"{file.filename or 'Document'} exceeds the document size limit")
        total_bytes += len(content)
        if total_bytes > max_total_bytes:
            raise HTTPException(status_code=413, detail="Combined document import exceeds the request size limit")
        payloads.append((file.filename or "official_document", content, file.content_type or "application/octet-stream"))

    result = import_tender_document_payloads(tender, payloads, db)
    cached_items = [item for item in result.items if item.status == "cached"]
    rejected_items = [item for item in result.items if item.status == "rejected"]
    audit(
        db,
        "tender_documents.imported",
        "tender",
        tender.id,
        {
            "files_received": len(files),
            "documents_cached": len(result.cached_document_names),
            "files_rejected": len(rejected_items),
        },
    )
    db.commit()
    return {
        "tender_id": tender.id,
        "cached": len(result.cached_document_names),
        "rejected": len(rejected_items),
        "cached_document_names": list(result.cached_document_names),
        "items": [
            {"file_name": item.file_name, "status": item.status, "message": item.message}
            for item in (*cached_items, *rejected_items)
        ],
    }


@router.post("/{tender_id}/documents/{document_index}/extract-clauses", response_model=TenderDocumentClauseRunOut)
def extract_tender_document_clauses(
    tender_id: int,
    document_index: int,
    db: Session = Depends(get_db),
) -> dict:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")

    try:
        filename, content, media_type = fetch_tender_document_content(tender, document_index, db)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Document clause extraction failed: {exc}") from exc

    pages = extract_pages_from_bytes(filename, content, media_type)
    clauses = extract_clauses_from_pages(pages)
    status = "clauses_extracted" if clauses else "no_clauses_found" if pages else "no_text_extracted"
    message = (
        f"Extracted {len(clauses)} bid-readiness clauses from {len(pages)} pages."
        if clauses
        else "No extractable text was found. Use OCR or upload a text-layer PDF."
        if not pages
        else "Text was extracted, but no supported bid-readiness clauses were detected."
    )

    added_count = 0
    if clauses:
        existing = split_pipe(tender.required_documents)
        additions = split_pipe(clauses_to_required_documents(clauses))
        merged = list(dict.fromkeys(existing + additions))
        added_count = len(merged) - len(existing)
        tender.required_documents = " | ".join(merged)
        tender.extraction_confidence = min(0.99, max(tender.extraction_confidence, 0.96))

    document_names = split_pipe(tender.document_names)
    document_name = document_names[document_index] if document_index < len(document_names) else filename
    document = next((item for item in tender.documents if item.name == document_name), None)
    if document is not None:
        document.extraction_status = status

    audit(
        db,
        "tender_document.clauses_extracted",
        "tender",
        tender.id,
        {"document_index": document_index, "document_name": filename, "clauses_found": len(clauses), "pages": len(pages)},
    )
    db.commit()

    return {
        "tender_id": tender.id,
        "document_index": document_index,
        "document_name": filename,
        "media_type": media_type,
        "pages_extracted": len(pages),
        "clauses_found": len(clauses),
        "requirements_added": added_count,
        "extraction_status": status,
        "message": message,
        "clauses": [
            {
                "clause_id": clause.clause_id,
                "requirement_type": clause.requirement_type,
                "label": clause.label,
                "source_text": clause.source_text,
                "source_document": clause.source_document,
                "page_reference": clause.page_reference,
                "severity": clause.severity,
                "canonical_document": clause.canonical_document,
                "threshold_inr": clause.threshold_inr,
                "period": clause.period,
                "confidence": clause.confidence,
                "evidence_needed": list(clause.evidence_needed),
            }
            for clause in clauses
        ],
    }
