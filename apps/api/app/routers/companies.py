import re
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models import Company, CompanyDocument
from app.schemas.dtos import (
    CompanyCreate,
    CompanyDocumentCreate,
    CompanyDocumentOut,
    CompanyDocumentUpdate,
    CompanyDocumentValidationOut,
    CompanyOut,
)
from app.services.audit import audit
from app.services.document_validation import validate_company_document
from app.services.tenancy import default_tenant

router = APIRouter(prefix="/companies", tags=["companies"])


def safe_filename(value: str) -> str:
    name = Path(value or "uploaded_document").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return cleaned[:180] or "uploaded_document"


def company_upload_dir(company_id: int) -> Path:
    settings = get_settings()
    path = settings.resolved_upload_dir / f"company_{company_id}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_company(company_id: int, db: Session) -> Company:
    tenant = default_tenant(db)
    company = db.get(Company, company_id)
    if company is None or company.tenant_id != tenant.id:
        raise HTTPException(status_code=404, detail="Company not found")
    return company


@router.get("", response_model=list[CompanyOut])
def list_companies(db: Session = Depends(get_db)) -> list[Company]:
    tenant = default_tenant(db)
    return list(db.scalars(select(Company).where(Company.tenant_id == tenant.id).order_by(Company.id.asc())).all())


@router.post("", response_model=CompanyOut, status_code=201)
def create_company(payload: CompanyCreate, db: Session = Depends(get_db)) -> Company:
    tenant = default_tenant(db)
    company = Company(tenant_id=tenant.id, **payload.model_dump())
    db.add(company)
    db.flush()
    audit(db, "company.created", "company", company.id, {"name": company.name})
    db.commit()
    db.refresh(company)
    return company


@router.get("/{company_id}", response_model=CompanyOut)
def get_company(company_id: int, db: Session = Depends(get_db)) -> Company:
    return ensure_company(company_id, db)


@router.get("/{company_id}/documents", response_model=list[CompanyDocumentOut])
def list_company_documents(company_id: int, db: Session = Depends(get_db)) -> list[CompanyDocument]:
    ensure_company(company_id, db)
    return list(db.scalars(select(CompanyDocument).where(CompanyDocument.company_id == company_id)).all())


@router.post("/{company_id}/documents", response_model=CompanyDocumentOut, status_code=201)
def add_company_document(company_id: int, payload: CompanyDocumentCreate, db: Session = Depends(get_db)) -> CompanyDocument:
    ensure_company(company_id, db)
    document = CompanyDocument(company_id=company_id, **payload.model_dump())
    db.add(document)
    db.flush()
    audit(db, "company_document.created", "company_document", document.id, {"company_id": company_id})
    db.commit()
    db.refresh(document)
    return document


@router.post("/{company_id}/documents/upload", response_model=CompanyDocumentOut, status_code=201)
async def upload_company_document(
    company_id: int,
    document_type: str = Form(..., min_length=1, max_length=120),
    status: str = Form("verified"),
    confidence: float = Form(0.9, ge=0, le=1),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> CompanyDocument:
    ensure_company(company_id, db)
    allowed_statuses = {"verified", "needs_review", "expired", "replaced"}
    if status not in allowed_statuses:
        raise HTTPException(status_code=422, detail="Invalid document status")
    settings = get_settings()
    original_name = safe_filename(file.filename or "evidence_document")
    content = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB upload limit")
    storage_name = f"{uuid4().hex}_{original_name}"
    storage_path = company_upload_dir(company_id) / storage_name
    storage_path.write_bytes(content)

    document = CompanyDocument(
        company_id=company_id,
        document_type=document_type.strip(),
        file_name=original_name,
        storage_path=str(storage_path),
        status=status,
        confidence=confidence,
    )
    db.add(document)
    db.flush()
    audit(
        db,
        "company_document.uploaded",
        "company_document",
        document.id,
        {"company_id": company_id, "document_type": document.document_type, "file_name": document.file_name},
    )
    db.commit()
    db.refresh(document)
    return document


@router.get("/{company_id}/documents/{document_id}/download")
def download_company_document(company_id: int, document_id: int, db: Session = Depends(get_db)) -> FileResponse:
    ensure_company(company_id, db)
    document = db.get(CompanyDocument, document_id)
    if document is None or document.company_id != company_id:
        raise HTTPException(status_code=404, detail="Document not found")
    if not document.storage_path:
        raise HTTPException(status_code=404, detail="No stored file is attached to this document")
    path = Path(document.storage_path)
    if not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="Stored file is missing from local storage")
    return FileResponse(path, filename=document.file_name, media_type="application/octet-stream")


@router.post("/{company_id}/documents/{document_id}/validate", response_model=CompanyDocumentValidationOut)
def validate_document(company_id: int, document_id: int, db: Session = Depends(get_db)) -> dict:
    ensure_company(company_id, db)
    document = db.get(CompanyDocument, document_id)
    if document is None or document.company_id != company_id:
        raise HTTPException(status_code=404, detail="Document not found")

    result = validate_company_document(document)
    if result.verdict == "matched":
        document.status = "verified"
        document.confidence = max(document.confidence, result.confidence / 100)
    elif result.verdict in {"mismatch", "needs_review"}:
        document.status = "needs_review"
        document.confidence = min(document.confidence, max(result.confidence / 100, 0.35))
    elif result.verdict == "filename_match":
        document.confidence = max(document.confidence, min(result.confidence / 100, 0.72))

    audit(
        db,
        "company_document.validated",
        "company_document",
        document.id,
        {"company_id": company_id, "verdict": result.verdict, "confidence": result.confidence},
    )
    db.commit()
    db.refresh(document)
    return {
        "document_id": document.id,
        "document_type": document.document_type,
        "file_name": document.file_name,
        "expected_type": result.expected_type,
        "detected_type": result.detected_type,
        "verdict": result.verdict,
        "confidence": result.confidence,
        "filename_score": result.filename_score,
        "content_score": result.content_score,
        "signals": result.signals,
        "warnings": result.warnings,
        "extracted_text_preview": result.extracted_text_preview,
        "updated_status": document.status,
    }


@router.patch("/{company_id}/documents/{document_id}", response_model=CompanyDocumentOut)
def update_company_document(
    company_id: int,
    document_id: int,
    payload: CompanyDocumentUpdate,
    db: Session = Depends(get_db),
) -> CompanyDocument:
    ensure_company(company_id, db)
    document = db.get(CompanyDocument, document_id)
    if document is None or document.company_id != company_id:
        raise HTTPException(status_code=404, detail="Document not found")

    document.document_type = payload.document_type
    document.file_name = payload.file_name
    document.status = payload.status
    document.confidence = payload.confidence
    audit(
        db,
        "company_document.updated",
        "company_document",
        document.id,
        {"company_id": company_id, "document_type": document.document_type, "status": document.status},
    )
    db.commit()
    db.refresh(document)
    return document
