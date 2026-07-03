from datetime import datetime

from pydantic import BaseModel, ConfigDict


class TenderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_portal: str
    tender_id: str
    reference_number: str
    title: str
    buyer_organisation: str
    buyer_department: str
    tender_type: str
    tender_category: str
    product_category: str
    work_description: str
    location: str
    pincode: str
    tender_value_inr: str
    emd_amount_inr: str
    tender_fee_inr: str
    published_date: str
    submission_deadline: str
    bid_opening_date: str
    period_of_work_days: str
    required_documents: str
    document_names: str
    document_links: str
    detail_url: str
    source_url: str
    status: str
    extraction_confidence: float


class TenderListOut(BaseModel):
    total: int
    items: list[TenderOut]


class CompanyCreate(BaseModel):
    name: str
    legal_name: str = ""
    industry: str = ""
    location: str = ""
    gstin: str = ""
    pan: str = ""
    annual_turnover_inr: str = ""
    years_experience: int = 0
    capabilities: str = ""
    certifications: str = ""


class CompanyOut(CompanyCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tenant_id: int


class CompanyDocumentCreate(BaseModel):
    document_type: str
    file_name: str
    status: str = "verified"
    confidence: float = 0.9


class CompanyDocumentUpdate(BaseModel):
    document_type: str
    file_name: str
    status: str = "verified"
    confidence: float = 0.9


class CompanyDocumentOut(CompanyDocumentCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    storage_path: str
    uploaded_at: datetime


class MatchRequest(BaseModel):
    tender_id: int
    company_id: int


class MatchReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tender_id: int
    company_id: int
    score: int
    eligibility_status: str
    deadline_risk: str
    missing_documents: str
    weak_documents: str
    strengths: str
    recommendations: str
    source_provenance: str
    model_version: str
    created_at: datetime


class MetricsOut(BaseModel):
    tenders: int
    companies: int
    reports: int
    open_tenders: int
    avg_match_score: float
    parser_success_rate: float
    document_extraction_success_rate: float


class ScraperRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int | None
    status: str
    records_found: int
    records_inserted: int
    error_message: str
    started_at: datetime
    finished_at: datetime | None


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor: str
    action: str
    entity_type: str
    entity_id: str
    metadata_json: str
    created_at: datetime
