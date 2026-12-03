from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    plan: Mapped[str] = mapped_column(String(50), default="pilot")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    companies: Mapped[list[Company]] = relationship(back_populates="tenant")
    users: Mapped[list[User]] = relationship(back_populates="tenant")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(40), default="admin")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    oidc_issuer: Mapped[str | None] = mapped_column(String(500), nullable=True)
    oidc_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tenant: Mapped[Tenant] = relationship(back_populates="users")

    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_user_tenant_email"),
        UniqueConstraint("tenant_id", "oidc_issuer", "oidc_subject", name="uq_user_tenant_oidc_subject"),
    )


class TenderSource(Base):
    __tablename__ = "tender_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    adapter: Mapped[str] = mapped_column(String(80), nullable=False)
    source_type: Mapped[str] = mapped_column(String(40), default="html")
    acquisition_mode: Mapped[str] = mapped_column(String(40), default="public_html")
    access_policy: Mapped[str] = mapped_column(String(80), default="public_only_fail_closed")
    document_strategy: Mapped[str] = mapped_column(String(80), default="detail_page_links")
    url: Mapped[str] = mapped_column(Text, nullable=False)
    frequency: Mapped[str] = mapped_column(String(40), default="daily")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    health_status: Mapped[str] = mapped_column(String(80), default="unknown")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_records_found: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    operator_action: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tenders: Mapped[list[Tender]] = relationship(back_populates="source")
    scraper_runs: Mapped[list[ScraperRun]] = relationship(back_populates="source")

    @property
    def tender_count(self) -> int:
        return len(self.tenders)


class Tender(Base):
    __tablename__ = "tenders"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("tender_sources.id"))
    source_portal: Mapped[str] = mapped_column(String(120), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    detail_url: Mapped[str] = mapped_column(Text, nullable=False)
    listing_type: Mapped[str] = mapped_column(String(80), default="latest_tender")
    tender_id: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    reference_number: Mapped[str] = mapped_column(String(220), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    buyer_organisation: Mapped[str] = mapped_column(String(255), default="")
    buyer_department: Mapped[str] = mapped_column(String(255), default="")
    tender_type: Mapped[str] = mapped_column(String(120), default="")
    tender_category: Mapped[str] = mapped_column(String(120), default="")
    product_category: Mapped[str] = mapped_column(String(160), default="")
    work_description: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(String(160), default="")
    pincode: Mapped[str] = mapped_column(String(20), default="")
    tender_value_inr: Mapped[str] = mapped_column(String(80), default="")
    emd_amount_inr: Mapped[str] = mapped_column(String(80), default="")
    tender_fee_inr: Mapped[str] = mapped_column(String(80), default="")
    published_date: Mapped[str] = mapped_column(String(80), default="")
    submission_deadline: Mapped[str] = mapped_column(String(80), default="")
    bid_opening_date: Mapped[str] = mapped_column(String(80), default="")
    period_of_work_days: Mapped[str] = mapped_column(String(80), default="")
    required_documents: Mapped[str] = mapped_column(Text, default="")
    document_names: Mapped[str] = mapped_column(Text, default="")
    document_links: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(60), default="open")
    extraction_confidence: Mapped[float] = mapped_column(Float, default=0.86)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    source: Mapped[TenderSource | None] = relationship(back_populates="tenders")
    documents: Mapped[list[TenderDocument]] = relationship(back_populates="tender")
    match_reports: Mapped[list[MatchReport]] = relationship(back_populates="tender")

    @property
    def missing_core_fields(self) -> str:
        required_fields = {
            "published_date": self.published_date,
            "submission_deadline": self.submission_deadline,
            "bid_opening": self.bid_opening_date,
            "buyer": self.buyer_organisation,
            "category": self.product_category or self.tender_category,
            "work_description": self.work_description,
            "value": self.tender_value_inr,
            "documents": self.required_documents or self.document_names,
        }
        return " | ".join(label for label, value in required_fields.items() if not str(value or "").strip())

    @property
    def data_quality_score(self) -> int:
        core_fields = [
            self.title,
            self.reference_number,
            self.submission_deadline,
            self.bid_opening_date,
            self.source_url,
        ]
        enriched_fields = [
            self.buyer_organisation,
            self.buyer_department,
            self.tender_type,
            self.product_category or self.tender_category,
            self.work_description,
            self.location,
            self.tender_value_inr,
            self.emd_amount_inr,
            self.tender_fee_inr,
            self.published_date,
            self.required_documents or self.document_names,
            self.document_links,
        ]
        core_score = sum(1 for value in core_fields if str(value or "").strip()) / len(core_fields) * 42
        enriched_score = sum(1 for value in enriched_fields if str(value or "").strip()) / len(enriched_fields) * 58
        return round(core_score + enriched_score)

    @property
    def data_quality_label(self) -> str:
        score = self.data_quality_score
        if score >= 82:
            return "enriched"
        if score >= 58:
            return "partial"
        return "listing_only"


class TenderDocument(Base):
    __tablename__ = "tender_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(Text, default="")
    file_type: Mapped[str] = mapped_column(String(40), default="")
    extraction_status: Mapped[str] = mapped_column(String(80), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tender: Mapped[Tender] = relationship(back_populates="documents")


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(255), default="")
    industry: Mapped[str] = mapped_column(String(160), default="")
    location: Mapped[str] = mapped_column(String(160), default="")
    gstin: Mapped[str] = mapped_column(String(40), default="")
    pan: Mapped[str] = mapped_column(String(40), default="")
    annual_turnover_inr: Mapped[str] = mapped_column(String(80), default="")
    years_experience: Mapped[int] = mapped_column(Integer, default=0)
    capabilities: Mapped[str] = mapped_column(Text, default="")
    certifications: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tenant: Mapped[Tenant] = relationship(back_populates="companies")
    documents: Mapped[list[CompanyDocument]] = relationship(back_populates="company")
    match_reports: Mapped[list[MatchReport]] = relationship(back_populates="company")


class CompanyDocument(Base):
    __tablename__ = "company_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    document_type: Mapped[str] = mapped_column(String(120), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, default="")
    public_id: Mapped[str] = mapped_column(
        String(80),
        default=lambda: f"doc_{uuid4().hex}",
        unique=True,
        index=True,
    )
    stored_object_id: Mapped[int | None] = mapped_column(ForeignKey("stored_objects.id"), index=True)
    issuer: Mapped[str] = mapped_column(String(255), default="")
    document_number_masked: Mapped[str] = mapped_column(String(120), default="")
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    content_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    validation_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(80), default="verified")
    confidence: Mapped[float] = mapped_column(Float, default=0.9)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    company: Mapped[Company] = relationship(back_populates="documents")


class MatchReport(Base):
    __tablename__ = "match_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    tender_id: Mapped[int] = mapped_column(ForeignKey("tenders.id"), nullable=False)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    eligibility_status: Mapped[str] = mapped_column(String(80), nullable=False)
    deadline_risk: Mapped[str] = mapped_column(String(80), nullable=False)
    missing_documents: Mapped[str] = mapped_column(Text, default="")
    weak_documents: Mapped[str] = mapped_column(Text, default="")
    strengths: Mapped[str] = mapped_column(Text, default="")
    recommendations: Mapped[str] = mapped_column(Text, default="")
    source_provenance: Mapped[str] = mapped_column(Text, default="")
    model_version: Mapped[str] = mapped_column(String(80), default="hybrid-v1-bid-readiness")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tender: Mapped[Tender] = relationship(back_populates="match_reports")
    company: Mapped[Company] = relationship(back_populates="match_reports")


class ScraperRun(Base):
    __tablename__ = "scraper_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("tender_sources.id"))
    status: Mapped[str] = mapped_column(String(80), nullable=False)
    records_found: Mapped[int] = mapped_column(Integer, default=0)
    records_inserted: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    source: Mapped[TenderSource | None] = relationship(back_populates="scraper_runs")


class PartnerUsageLog(Base):
    __tablename__ = "partner_usage_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), default="", index=True)
    actor: Mapped[str] = mapped_column(String(160), default="")
    buyer_account_id: Mapped[str] = mapped_column(String(120), default="", index=True)
    partner_reference: Mapped[str] = mapped_column(String(120), default="")
    integration_surface: Mapped[str] = mapped_column(String(80), default="")
    tender_reference: Mapped[str] = mapped_column(String(220), default="")
    company_name: Mapped[str] = mapped_column(String(255), default="")
    score: Mapped[int] = mapped_column(Integer, default=0)
    eligibility_status: Mapped[str] = mapped_column(String(80), default="")
    critical_blockers: Mapped[int] = mapped_column(Integer, default=0)
    missing_requirements: Mapped[int] = mapped_column(Integer, default=0)
    monetization_signal: Mapped[str] = mapped_column(String(100), default="")
    bid_support_revenue_opportunity: Mapped[str] = mapped_column(String(40), default="")
    estimated_hours_saved: Mapped[float] = mapped_column(Float, default=0)
    analysis_mode: Mapped[str] = mapped_column(String(40), default="")
    llm_used: Mapped[bool] = mapped_column(Boolean, default=False)
    readiness_fingerprint: Mapped[str] = mapped_column(String(40), default="")
    response_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(160), default="system")
    action: Mapped[str] = mapped_column(String(160), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(120), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), default="")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
