from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import Company, CompanyDocument, Tenant
from app.schemas.dtos import CompanyCreate, CompanyDocumentCreate, CompanyDocumentOut, CompanyDocumentUpdate, CompanyOut
from app.services.audit import audit

router = APIRouter(prefix="/companies", tags=["companies"])


def default_tenant(db: Session) -> Tenant:
    tenant = db.scalar(select(Tenant).where(Tenant.slug == "pilot-msme"))
    if tenant is None:
        raise HTTPException(status_code=500, detail="Default tenant has not been initialized")
    return tenant


@router.get("", response_model=list[CompanyOut])
def list_companies(db: Session = Depends(get_db)) -> list[Company]:
    return list(db.scalars(select(Company).order_by(Company.id.asc())).all())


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
    company = db.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return company


@router.get("/{company_id}/documents", response_model=list[CompanyDocumentOut])
def list_company_documents(company_id: int, db: Session = Depends(get_db)) -> list[CompanyDocument]:
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return list(db.scalars(select(CompanyDocument).where(CompanyDocument.company_id == company_id)).all())


@router.post("/{company_id}/documents", response_model=CompanyDocumentOut, status_code=201)
def add_company_document(company_id: int, payload: CompanyDocumentCreate, db: Session = Depends(get_db)) -> CompanyDocument:
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found")
    document = CompanyDocument(company_id=company_id, **payload.model_dump())
    db.add(document)
    db.flush()
    audit(db, "company_document.created", "company_document", document.id, {"company_id": company_id})
    db.commit()
    db.refresh(document)
    return document


@router.patch("/{company_id}/documents/{document_id}", response_model=CompanyDocumentOut)
def update_company_document(
    company_id: int,
    document_id: int,
    payload: CompanyDocumentUpdate,
    db: Session = Depends(get_db),
) -> CompanyDocument:
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found")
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
