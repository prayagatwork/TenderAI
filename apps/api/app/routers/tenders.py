from datetime import UTC, datetime
from mimetypes import guess_type
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import ScraperRun, Tender, TenderDocument
from app.schemas.dtos import TenderListOut, TenderOut
from app.services.audit import audit
from app.services.detail_extraction import extract_tender_detail, fetch_binary, is_stale_session_page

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


def stale_document_payload(content: bytes, media_type: str) -> bool:
    if media_type != "text/html":
        return False
    return is_stale_session_page(content[:8000].decode("utf-8", errors="replace"))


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


@router.get("/{tender_id}", response_model=TenderOut)
def get_tender(tender_id: int, db: Session = Depends(get_db)) -> Tender:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    return tender


@router.post("/{tender_id}/refresh-detail", response_model=TenderOut)
def refresh_tender_detail(tender_id: int, db: Session = Depends(get_db)) -> Tender:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")

    run = ScraperRun(source_id=tender.source_id, status="running", started_at=datetime.now(UTC))
    db.add(run)
    db.flush()

    try:
        fields = extract_tender_detail(tender)
    except Exception as exc:
        run.status = "failed"
        run.error_message = str(exc)
        run.finished_at = datetime.now(UTC)
        audit(db, "tender_detail.refresh_failed", "tender", tender.id, {"error": str(exc)})
        db.commit()
        raise HTTPException(status_code=502, detail=f"Detail extraction failed: {exc}") from exc

    updated_fields = apply_detail_fields(tender, fields)

    document_names = split_pipe(tender.document_names)
    document_links = split_pipe(tender.document_links)
    existing_names = {document.name for document in tender.documents}
    for index, name in enumerate(document_names[:30]):
        if name in existing_names:
            continue
        db.add(
            TenderDocument(
                tender_id=tender.id,
                name=name,
                url=document_links[index] if index < len(document_links) else "",
                file_type=name.rsplit(".", 1)[-1].lower() if "." in name else "",
                extraction_status="indexed",
            )
        )

    run.status = "success"
    run.records_found = 1
    run.records_inserted = 1 if fields else 0
    run.finished_at = datetime.now(UTC)
    audit(db, "tender_detail.refreshed", "tender", tender.id, {"updated_fields": updated_fields})
    db.commit()
    db.refresh(tender)
    return tender


@router.get("/{tender_id}/documents/{document_index}/download")
def download_tender_document(tender_id: int, document_index: int, db: Session = Depends(get_db)) -> Response:
    tender = db.get(Tender, tender_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")

    document_names = split_pipe(tender.document_names)
    document_links = split_pipe(tender.document_links)
    if document_index < 0 or document_index >= len(document_names):
        raise HTTPException(status_code=404, detail="Tender document not found")
    if document_index >= len(document_links):
        raise HTTPException(status_code=404, detail="No downloadable source URL is available for this document")

    filename = document_names[document_index]
    url = document_links[document_index]
    try:
        content, media_type = fetch_binary(url)
        if stale_document_payload(content, media_type):
            fields = extract_tender_detail(tender)
            apply_detail_fields(tender, fields)
            db.commit()
            db.refresh(tender)
            document_links = split_pipe(tender.document_links)
            if document_index >= len(document_links):
                raise RuntimeError("Official portal did not return a refreshed document URL")
            content, media_type = fetch_binary(document_links[document_index])
            if stale_document_payload(content, media_type):
                raise RuntimeError("Official portal returned a stale document session")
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
