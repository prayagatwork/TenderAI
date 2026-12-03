from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
    data_quality_score: int
    data_quality_label: Literal["listing_only", "partial", "enriched"]
    missing_core_fields: str


class TenderListOut(BaseModel):
    total: int
    items: list[TenderOut]


class TenderRefreshOut(TenderOut):
    document_cache_status: Literal["ready", "partial", "manual_upload_required", "unavailable"]
    documents_cached: int
    documents_total: int


class TenderEnrichmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_portal: str = Field(default="CPPP eProcure", min_length=1, max_length=120)
    limit: int = Field(default=5, ge=1, le=10)
    only_listing_only: bool = True


class TenderEnrichmentItemOut(BaseModel):
    tender_id: int
    reference_number: str
    title: str
    status: Literal["enriched", "already_enriched", "handoff_required", "failed"]
    data_quality_score: int
    message: str


class TenderEnrichmentRunOut(BaseModel):
    source_portal: str
    requested: int
    enriched: int
    already_enriched: int
    handoff_required: int
    failed: int
    items: list[TenderEnrichmentItemOut]


class ExtractedClauseOut(BaseModel):
    clause_id: str
    requirement_type: str
    label: str
    source_text: str
    source_document: str
    page_reference: str
    severity: Literal["critical", "secondary"]
    canonical_document: str
    threshold_inr: int = Field(ge=0)
    period: str
    confidence: int = Field(ge=0, le=100)
    evidence_needed: list[str] = Field(default_factory=list)


class TenderDocumentClauseRunOut(BaseModel):
    tender_id: int
    document_index: int
    document_name: str
    media_type: str
    pages_extracted: int
    clauses_found: int
    requirements_added: int
    extraction_status: Literal["clauses_extracted", "no_text_extracted", "no_clauses_found"]
    message: str
    clauses: list[ExtractedClauseOut]


class TenderDocumentImportItemOut(BaseModel):
    file_name: str
    status: Literal["cached", "rejected"]
    message: str


class TenderDocumentImportOut(BaseModel):
    tender_id: int
    cached: int
    rejected: int
    cached_document_names: list[str]
    items: list[TenderDocumentImportItemOut]


class CompanyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=255)
    legal_name: str = Field(default="", max_length=255)
    industry: str = Field(default="", max_length=160)
    location: str = Field(default="", max_length=160)
    gstin: str = Field(default="", max_length=40)
    pan: str = Field(default="", max_length=40)
    annual_turnover_inr: str = Field(default="", max_length=80)
    years_experience: int = Field(default=0, ge=0, le=150)
    capabilities: str = Field(default="", max_length=4000)
    certifications: str = Field(default="", max_length=2000)


class CompanyOut(CompanyCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tenant_id: int


class CompanyDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    confirm_name: str = Field(min_length=1, max_length=255)


class CompanyDeletionOut(BaseModel):
    company_id: int
    company_name: str
    documents_deleted: int = Field(ge=0)
    reports_deleted: int = Field(ge=0)
    workspaces_detached: int = Field(ge=0)
    files_deleted: int = Field(ge=0)
    files_retained: int = Field(ge=0)


class CompanyDocumentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    document_type: str = Field(min_length=1, max_length=120)
    file_name: str = Field(min_length=1, max_length=255)
    status: Literal["verified", "needs_review", "expired", "replaced"] = "verified"
    confidence: float = Field(default=0.9, ge=0, le=1)


class CompanyDocumentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    document_type: str = Field(min_length=1, max_length=120)
    file_name: str = Field(min_length=1, max_length=255)
    status: Literal["verified", "needs_review", "expired", "replaced"] = "verified"
    confidence: float = Field(default=0.9, ge=0, le=1)


class CompanyDocumentOut(CompanyDocumentCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    storage_path: str
    uploaded_at: datetime


class CompanyDocumentValidationOut(BaseModel):
    document_id: int
    document_type: str
    file_name: str
    expected_type: str
    detected_type: str
    verdict: Literal["matched", "filename_match", "mismatch", "needs_file", "needs_review"]
    confidence: int = Field(ge=0, le=100)
    filename_score: int = Field(ge=0, le=100)
    content_score: int = Field(ge=0, le=100)
    signals: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    extracted_text_preview: str = ""
    updated_status: Literal["verified", "needs_review", "expired", "replaced"]


class MatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tender_id: int = Field(gt=0)
    company_id: int = Field(gt=0)


class BidCopilotRequest(MatchRequest):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=2, max_length=2000)


class BidCopilotEvidenceOut(BaseModel):
    source_type: Literal["readiness", "tender", "company", "vault", "deadline"]
    label: str = Field(min_length=1, max_length=160)
    detail: str = Field(min_length=1, max_length=1200)
    status: Literal["positive", "watch", "risk", "neutral"]


class BidCopilotOut(BaseModel):
    tender_id: int
    company_id: int
    question: str
    answer: str
    confidence: int = Field(ge=0, le=100)
    analysis_mode: Literal["grounded_rules", "llm_assisted", "fallback_rules"]
    llm_used: bool
    review_required: bool
    evidence: list[BidCopilotEvidenceOut] = Field(default_factory=list, max_length=8)
    recommended_actions: list[str] = Field(default_factory=list, max_length=6)
    suggested_questions: list[str] = Field(default_factory=list, max_length=6)


class RfpResponseDraftRequest(MatchRequest):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(default="", max_length=5000)
    tone: Literal["technical", "formal", "concise", "compliance"] = "technical"


class RfpResponseDraftOut(BaseModel):
    tender_id: int
    company_id: int
    question: str
    tone: Literal["technical", "formal", "concise", "compliance"]
    draft: str
    evidence_used: list[str]
    assumptions: list[str]
    follow_up_actions: list[str]
    confidence: int = Field(ge=0, le=100)


class ReadinessTenderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_portal: str = Field(default="External tender feed", max_length=120)
    source_url: str = Field(default="", max_length=2000)
    detail_url: str = Field(default="", max_length=2000)
    tender_id: str = Field(default="external-tender", max_length=120)
    reference_number: str = Field(default="", max_length=220)
    title: str = Field(min_length=1, max_length=2000)
    buyer_organisation: str = Field(default="", max_length=255)
    buyer_department: str = Field(default="", max_length=255)
    tender_type: str = Field(default="", max_length=120)
    tender_category: str = Field(default="", max_length=120)
    product_category: str = Field(default="", max_length=160)
    work_description: str = Field(default="", max_length=8000)
    location: str = Field(default="", max_length=160)
    tender_value_inr: str = Field(default="", max_length=80)
    emd_amount_inr: str = Field(default="", max_length=80)
    tender_fee_inr: str = Field(default="", max_length=80)
    published_date: str = Field(default="", max_length=80)
    submission_deadline: str = Field(default="", max_length=80)
    bid_opening_date: str = Field(default="", max_length=80)
    period_of_work_days: str = Field(default="", max_length=80)
    required_documents: str = Field(default="", max_length=12000)
    document_names: str = Field(default="", max_length=12000)
    document_links: str = Field(default="", max_length=12000)


class ReadinessDocumentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    document_type: str = Field(min_length=1, max_length=120)
    file_name: str = Field(min_length=1, max_length=255)
    status: Literal["verified", "needs_review", "expired", "replaced"] = "verified"
    confidence: float = Field(default=0.9, ge=0, le=1)


class ReadinessCompanyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=255)
    legal_name: str = Field(default="", max_length=255)
    industry: str = Field(default="", max_length=160)
    location: str = Field(default="", max_length=160)
    gstin: str = Field(default="", max_length=40)
    pan: str = Field(default="", max_length=40)
    annual_turnover_inr: str = Field(default="", max_length=80)
    years_experience: int = Field(default=0, ge=0, le=150)
    capabilities: str = Field(default="", max_length=4000)
    certifications: str = Field(default="", max_length=2000)
    documents: list[ReadinessDocumentInput] = Field(default_factory=list, max_length=200)


class BidReadinessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tender: ReadinessTenderInput
    company: ReadinessCompanyInput
    partner_reference: str = Field(default="", max_length=120)


class BidReadinessBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: ReadinessCompanyInput
    tenders: list[ReadinessTenderInput] = Field(min_length=1, max_length=100)
    partner_reference: str = Field(default="", max_length=120)


class PromptContractOut(BaseModel):
    prompt_version: str
    system_prompt: str
    master_prompt: str


class ExecutiveSummaryOut(BaseModel):
    bid_confidence_score: int = Field(ge=0, le=100)
    go_no_go: Literal["Go", "Review", "No-Go"]
    rationale: str


class ComplianceRequirementOut(BaseModel):
    requirement_id: str
    requirement_type: Literal[
        "technical_eligibility",
        "financial_turnover",
        "joint_venture",
        "emd_tender_fee",
        "document_pack",
    ]
    source_text_verbatim: str
    page_reference: str
    severity_level: Literal["Critical", "Secondary"]


class GapMatrixRowOut(BaseModel):
    requirement_id: str
    required_evidence: str
    vault_status: Literal["matched", "missing", "weak", "not_applicable", "ambiguous"]
    mapped_vault_file: str
    action_required: str
    disqualification_risk: Literal["Critical", "Secondary"]


class ComplianceMappingRowOut(BaseModel):
    requirement_id: str
    tender_clause_code: str
    vault_file: str
    provenance: str
    verification_status: Literal["verified_metadata", "needs_human_review", "missing"]


class PortalDocumentManifestRowOut(BaseModel):
    requirement_id: str
    document_name: str
    source: Literal["vault", "tender_source", "manual_compilation"]
    upload_readiness: Literal["ready", "needs_review", "missing"]


class PortalHandoffPackageDetailsOut(BaseModel):
    manifest: list[PortalDocumentManifestRowOut]
    prefilled_form_metadata: dict[str, str]
    final_compliance_verification_report: str
    portal_handoff_constraints: list[str]


class PortalHandoffPackageOut(BaseModel):
    prompt_version: str
    executive_summary: ExecutiveSummaryOut
    compliance_matrix: list[ComplianceRequirementOut]
    bid_readiness_gap_matrix: list[GapMatrixRowOut]
    compliance_mapping: list[ComplianceMappingRowOut]
    portal_handoff_package: PortalHandoffPackageDetailsOut
    anomalies_risks: list[str]


class MatchEvidenceOut(BaseModel):
    requirement: str
    status: Literal["matched", "weak", "missing", "unknown"]
    matched_document: str
    document_status: str
    confidence: int = Field(ge=0, le=100)
    reason: str


class RequirementAssessmentOut(BaseModel):
    requirement_id: str
    requirement_type: str
    requirement: str
    source_text: str
    source_field: str
    severity: Literal["critical", "secondary"]
    status: Literal["matched", "weak", "missing", "unknown"]
    threshold_inr: int = Field(ge=0)
    period: str
    evidence_needed: list[str] = Field(default_factory=list)
    matched_document: str
    document_status: str
    confidence: int = Field(ge=0, le=100)
    action_required: str
    owner: str
    disqualification_risk: Literal["critical_blocker", "review_blocker", "secondary_gap", "controlled"]


class BidPlanStepOut(BaseModel):
    step_id: str
    priority: Literal["P0", "P1", "P2"]
    owner: str
    status: Literal["blocked", "needs_review", "ready"]
    action: str
    reason: str


class BidPackItemOut(BaseModel):
    requirement_id: str
    document_name: str
    source: Literal["vault", "manual_compilation"]
    readiness: Literal["ready", "needs_review", "missing"]
    action_required: str


class AutomationSummaryOut(BaseModel):
    total_requirements: int = Field(ge=0)
    ready_requirements: int = Field(ge=0)
    review_requirements: int = Field(ge=0)
    missing_requirements: int = Field(ge=0)
    critical_blockers: int = Field(ge=0)
    automation_confidence: int = Field(ge=0, le=100)
    estimated_prep_saved_minutes: int = Field(ge=0)
    estimated_review_remaining_minutes: int = Field(ge=0)
    recommended_next_step: str


class MonetizationSignalOut(BaseModel):
    upsell_type: str
    suggested_price_band: str
    sales_copy: str
    reason: str
    estimated_hours_saved: float = Field(ge=0)
    estimated_manual_review_minutes: int = Field(ge=0)
    bid_support_revenue_opportunity: str


class AIAssistOut(BaseModel):
    analysis_mode: Literal["rules_only", "llm_assisted", "fallback_rules"]
    ai_confidence: int = Field(ge=0, le=100)
    review_required: bool
    llm_used: bool
    executive_summary: str
    buyer_explanation: str
    sales_copy: str


class BidReadinessOut(BaseModel):
    partner_reference: str
    score: int = Field(ge=0, le=100)
    eligibility_status: str
    deadline_risk: str
    missing_documents: list[str]
    weak_documents: list[str]
    strengths: list[str]
    recommendations: list[str]
    source_provenance: list[str]
    model_version: str
    score_breakdown: dict[str, int] = Field(default_factory=dict)
    evidence_matrix: list[MatchEvidenceOut] = Field(default_factory=list)
    score_rationale: list[str] = Field(default_factory=list)
    requirement_matrix: list[RequirementAssessmentOut] = Field(default_factory=list)
    bid_plan: list[BidPlanStepOut] = Field(default_factory=list)
    bid_pack_manifest: list[BidPackItemOut] = Field(default_factory=list)
    automation_summary: AutomationSummaryOut
    red_flags: list[str] = Field(default_factory=list)
    monetization_signal: str
    monetization_signal_details: MonetizationSignalOut
    ai_assist: AIAssistOut
    readiness_fingerprint: str
    integration_notes: list[str] = Field(default_factory=list)


class BidReadinessBatchItemOut(BaseModel):
    partner_tender_id: str
    reference_number: str
    title: str
    score: int = Field(ge=0, le=100)
    eligibility_status: str
    deadline_risk: str
    automation_confidence: int = Field(ge=0, le=100)
    critical_blockers: int = Field(ge=0)
    missing_requirements: int = Field(ge=0)
    recommended_next_step: str
    monetization_signal: str
    monetization_signal_details: MonetizationSignalOut
    analysis_mode: Literal["rules_only", "llm_assisted", "fallback_rules"] = "rules_only"
    red_flags: list[str] = Field(default_factory=list)
    readiness_fingerprint: str


class BidReadinessBatchOut(BaseModel):
    partner_reference: str
    total: int
    items: list[BidReadinessBatchItemOut]


class PartnerReadinessRequest(BidReadinessRequest):
    model_config = ConfigDict(extra="forbid")

    integration_surface: Literal["tender_detail", "bidder_dashboard", "document_vault", "consultant_workspace"] = "tender_detail"
    buyer_account_id: str = Field(default="", max_length=120)
    document_analysis_ids: list[str] = Field(default_factory=list, max_length=20)


class PartnerReadinessOut(BidReadinessOut):
    integration_surface: str
    buyer_account_id: str
    request_id: str = ""
    widget_payload: dict[str, object] = Field(default_factory=dict)
    integration_security: dict[str, object] = Field(default_factory=dict)
    acquisition_pitch: list[str] = Field(default_factory=list)


class PartnerIntegrationStatusOut(BaseModel):
    status: Literal["ready", "configuration_required"]
    model_version: str
    prompt_version: str
    default_model: str
    api_key_auth_required: bool
    partner_auth_configured: bool
    llm_enabled: bool
    supported_surfaces: list[str]
    guardrails: list[str]
    response_features: list[str]


class PartnerUsageEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    request_id: str
    buyer_account_id: str
    partner_reference: str
    integration_surface: str
    tender_reference: str
    company_name: str
    score: int = Field(ge=0, le=100)
    eligibility_status: str
    critical_blockers: int = Field(ge=0)
    missing_requirements: int = Field(ge=0)
    monetization_signal: str
    bid_support_revenue_opportunity: str
    estimated_hours_saved: float = Field(ge=0)
    analysis_mode: str
    llm_used: bool
    readiness_fingerprint: str
    created_at: datetime


class PartnerUsageSummaryOut(BaseModel):
    generated_at: datetime
    total_requests: int = Field(ge=0)
    unique_buyers: int = Field(ge=0)
    llm_assisted_requests: int = Field(ge=0)
    avg_score: float = Field(ge=0)
    critical_blocker_rate: float = Field(ge=0)
    high_revenue_opportunities: int = Field(ge=0)
    estimated_hours_saved: float = Field(ge=0)
    latest_requests: list[PartnerUsageEventOut]


class TenderShortlistItemOut(BaseModel):
    tender_id: int
    reference_number: str
    title: str
    buyer_organisation: str
    submission_deadline: str
    score: int = Field(ge=0, le=100)
    eligibility_status: str
    deadline_risk: str
    data_quality_score: int = Field(ge=0, le=100)
    automation_confidence: int = Field(ge=0, le=100)
    critical_blockers: int = Field(ge=0)
    ready_requirements: int = Field(ge=0)
    missing_requirements: int = Field(ge=0)
    recommended_next_step: str
    monetization_signal: str
    red_flags: list[str] = Field(default_factory=list)


class TenderShortlistOut(BaseModel):
    company_id: int
    company_name: str
    generated_at: datetime
    total_considered: int
    go_count: int
    review_count: int
    no_go_count: int
    items: list[TenderShortlistItemOut]


class DocumentGapItemOut(BaseModel):
    evidence: str
    missing_count: int = Field(ge=0)
    weak_count: int = Field(ge=0)
    critical_blocker_count: int = Field(ge=0)
    affected_tender_ids: list[int]
    affected_references: list[str]
    recommended_action: str
    monetization_signal: str


class DocumentGapAnalyticsOut(BaseModel):
    company_id: int
    company_name: str
    generated_at: datetime
    tenders_analyzed: int
    vault_documents: int
    verified_documents: int
    expired_or_review_documents: int
    top_gaps: list[DocumentGapItemOut]
    recommended_bundle: str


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
    score_breakdown: dict[str, int] = Field(default_factory=dict)
    evidence_matrix: list[MatchEvidenceOut] = Field(default_factory=list)
    score_rationale: list[str] = Field(default_factory=list)
    requirement_matrix: list[RequirementAssessmentOut] = Field(default_factory=list)
    bid_plan: list[BidPlanStepOut] = Field(default_factory=list)
    bid_pack_manifest: list[BidPackItemOut] = Field(default_factory=list)
    automation_summary: AutomationSummaryOut | None = None
    red_flags: list[str] = Field(default_factory=list)
    monetization_signal: str = ""
    monetization_signal_details: MonetizationSignalOut | None = None
    ai_assist: AIAssistOut | None = None
    readiness_fingerprint: str = ""


class MetricsOut(BaseModel):
    tenders: int
    companies: int
    reports: int
    open_tenders: int
    source_count: int
    reachable_sources: int
    manual_sources: int
    blocked_sources: int
    avg_match_score: float
    parser_success_rate: float
    document_extraction_success_rate: float
    average_data_quality_score: float
    enriched_tenders: int


class ProductionReadinessCheckOut(BaseModel):
    key: str
    label: str
    status: Literal["pass", "warn", "fail"]
    detail: str
    remediation: str = ""


class ProductionReadinessOut(BaseModel):
    status: Literal["market_ready", "action_required"]
    generated_at: datetime
    environment: str
    api_key_auth_required: bool
    checks: list[ProductionReadinessCheckOut]


class TenderSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    adapter: str
    source_type: str
    acquisition_mode: str
    access_policy: str
    document_strategy: str
    url: str
    frequency: str
    enabled: bool
    health_status: str
    last_checked_at: datetime | None
    last_success_at: datetime | None
    last_records_found: int
    last_error: str
    operator_action: str
    notes: str
    tender_count: int
    created_at: datetime


class TenderListingPreviewOut(BaseModel):
    source_portal: str
    listing_type: str
    title: str
    reference_number: str
    closing_date: str
    bid_opening_date: str
    detail_url: str
    source_url: str


class SourceDryRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(default="Ad hoc tender source", min_length=1, max_length=120)
    adapter: Literal["cppp", "nic_eprocure", "nicgep", "generic_table", "generic", "gem", "json_api", "public_json"] = "generic_table"
    url: str = Field(min_length=8, max_length=2000)
    max_records: int = Field(default=100, ge=1, le=500)


class SourceProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_names: list[str] = Field(default_factory=list, max_length=30)
    max_records_per_source: int = Field(default=50, ge=1, le=250)
    include_disabled: bool = True


class TenderImportRow(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_portal: str = Field(default="", max_length=120)
    listing_type: str = Field(default="latest_tender", max_length=80)
    title: str = Field(min_length=1, max_length=2000)
    reference_number: str = Field(default="", max_length=220)
    closing_date: str = Field(default="", max_length=80)
    bid_opening_date: str = Field(default="", max_length=80)
    detail_url: str = Field(default="", max_length=2000)
    source_url: str = Field(default="", max_length=2000)


class TenderImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_name: str = Field(min_length=1, max_length=120)
    source_url: str = Field(min_length=8, max_length=2000)
    records: list[TenderImportRow] = Field(min_length=1, max_length=1000)


class SourceIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_names: list[str] = Field(default_factory=list, max_length=20)
    max_records_per_source: int = Field(default=100, ge=1, le=500)
    include_disabled: bool = False


class SourceRunOut(BaseModel):
    source_name: str
    adapter: str
    url: str
    acquisition_mode: str
    document_strategy: str
    source_health: str
    status: str
    records_found: int
    records_inserted: int
    duplicates: int
    sample: list[TenderListingPreviewOut]
    error_message: str
    operator_action: str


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
