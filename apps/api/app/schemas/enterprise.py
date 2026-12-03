from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


WorkspaceStatus = Literal["draft", "in_review", "approved", "ready_for_handoff", "submitted", "won", "lost", "archived"]
TaskStatus = Literal["open", "in_progress", "blocked", "ready_for_review", "completed", "cancelled"]
Priority = Literal["P0", "P1", "P2"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class WorkspaceCreate(StrictModel):
    title: str = Field(min_length=1, max_length=500)
    external_reference: str = Field(min_length=1, max_length=160)
    tender_id: int | None = Field(default=None, gt=0)
    company_id: int | None = Field(default=None, gt=0)
    snapshot_public_id: str = Field(default="", max_length=80)
    submission_deadline: datetime | None = None
    review_sla_due_at: datetime | None = None


class WorkspaceUpdate(StrictModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    status: WorkspaceStatus | None = None
    submission_deadline: datetime | None = None
    review_sla_due_at: datetime | None = None


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    external_reference: str
    title: str
    status: WorkspaceStatus
    tender_id: int | None
    company_id: int | None
    submission_deadline: datetime | None
    review_sla_due_at: datetime | None
    created_by: str
    updated_by: str
    created_at: datetime
    updated_at: datetime


class TaskCreate(StrictModel):
    requirement_id: str = Field(default="", max_length=100)
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=8000)
    owner: str = Field(default="Unassigned", max_length=200)
    priority: Priority = "P1"
    due_at: datetime | None = None


class TaskUpdate(StrictModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=8000)
    owner: str | None = Field(default=None, max_length=200)
    priority: Priority | None = None
    status: TaskStatus | None = None
    due_at: datetime | None = None


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    requirement_id: str
    title: str
    description: str
    owner: str
    priority: Priority
    status: TaskStatus
    due_at: datetime | None
    completed_at: datetime | None
    created_by: str
    created_at: datetime
    updated_at: datetime


class CommentCreate(StrictModel):
    task_public_id: str = Field(default="", max_length=80)
    body: str = Field(min_length=1, max_length=8000)


class CommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    body: str
    author: str
    created_at: datetime


class ApprovalCreate(StrictModel):
    task_public_id: str = Field(default="", max_length=80)
    stage: Literal["eligibility", "technical", "financial", "legal", "final"]
    decision: Literal["approved", "rejected", "changes_requested"]
    comment: str = Field(default="", max_length=8000)


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    stage: str
    decision: str
    comment: str
    actor: str
    decided_at: datetime


class ReminderCreate(StrictModel):
    task_public_id: str = Field(default="", max_length=80)
    channel: Literal["in_app", "email", "whatsapp"] = "in_app"
    destination: str = Field(default="", max_length=255)
    message: str = Field(min_length=1, max_length=4000)
    scheduled_for: datetime


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    channel: str
    destination: str
    message: str
    scheduled_for: datetime
    status: str
    sent_at: datetime | None
    created_at: datetime


class ReviewCreate(StrictModel):
    snapshot_public_id: str = Field(default="", max_length=80)
    reason: str = Field(min_length=1, max_length=500)
    priority: Priority = "P1"
    assigned_to: str = Field(default="", max_length=200)
    sla_due_at: datetime | None = None


class ReviewResolve(StrictModel):
    status: Literal["resolved", "rejected"] = "resolved"
    resolution: str = Field(min_length=1, max_length=8000)


class ReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    reason: str
    priority: Priority
    status: str
    assigned_to: str
    sla_due_at: datetime | None
    resolution: str
    resolved_at: datetime | None
    created_at: datetime


class WorkspaceDetailOut(WorkspaceOut):
    tasks: list[TaskOut] = Field(default_factory=list)
    comments: list[CommentOut] = Field(default_factory=list)
    approvals: list[ApprovalOut] = Field(default_factory=list)
    reminders: list[ReminderOut] = Field(default_factory=list)
    reviews: list[ReviewOut] = Field(default_factory=list)


class WebhookCreate(StrictModel):
    target_url: str = Field(min_length=8, max_length=2000)
    event_types: list[str] = Field(min_length=1, max_length=30)

    @field_validator("event_types")
    @classmethod
    def validate_event_types(cls, values: list[str]) -> list[str]:
        clean = list(dict.fromkeys(value.strip() for value in values if value.strip()))
        if not clean or any(len(value) > 120 for value in clean):
            raise ValueError("event_types must contain bounded non-empty event names")
        return clean


class WebhookCreatedOut(BaseModel):
    public_id: str
    target_url: str
    event_types: list[str]
    signing_secret: str
    status: str
    created_at: datetime


class UsageSummaryOut(BaseModel):
    period_start: datetime
    period_end: datetime
    totals: dict[str, int]
    amount_paise: int = Field(ge=0)


class OutcomeCreate(StrictModel):
    external_event_id: str = Field(default="", max_length=160, pattern=r"^(?:[A-Za-z0-9][A-Za-z0-9_.:-]{0,159})?$")
    workspace_public_id: str = Field(default="", max_length=80)
    event_type: Literal[
        "analysis_started",
        "analysis_completed",
        "review_completed",
        "report_viewed",
        "paid_report",
        "bid_pack_purchased",
        "submitted",
        "won",
        "lost",
        "withdrawn",
    ]
    analyst_minutes: int = Field(default=0, ge=0, le=100_000)
    baseline_minutes: int = Field(default=0, ge=0, le=100_000)
    revenue_paise: int = Field(default=0, ge=0, le=10_000_000_000)
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)


class OutcomeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    external_event_id: str | None
    event_type: str
    analyst_minutes: int
    baseline_minutes: int
    revenue_paise: int
    occurred_at: datetime


class PilotScorecardOut(BaseModel):
    generated_at: datetime
    period_start: datetime
    period_end: datetime
    analyses: int
    completed_reviews: int
    paid_conversions: int
    submissions: int
    wins: int
    losses: int
    paid_conversion_rate: float = Field(ge=0, le=100)
    win_rate: float = Field(ge=0, le=100)
    baseline_minutes: int = Field(ge=0)
    analyst_minutes: int = Field(ge=0)
    minutes_saved: int = Field(ge=0)
    minutes_saved_per_analysis: float = Field(ge=0)
    time_reduction_rate: float = Field(ge=0, le=100)
    attributed_revenue_paise: int = Field(ge=0)
    benchmark_sample_count: int = Field(ge=0)
    benchmark_precision: float = Field(ge=0, le=1)
    benchmark_recall: float = Field(ge=0, le=1)
    benchmark_f1: float = Field(ge=0, le=1)
    benchmark_exact_match_rate: float = Field(ge=0, le=1)
    benchmark_citation_accuracy: float = Field(ge=0, le=1)
    caveats: list[str] = Field(default_factory=list)


class WidgetSessionCreate(StrictModel):
    external_user_id: str = Field(min_length=1, max_length=160)
    tender_reference: str = Field(min_length=1, max_length=220)
    company_reference: str = Field(min_length=1, max_length=220)
    allowed_origin: str = Field(min_length=8, max_length=500)
    locale: str = Field(default="en", pattern=r"^[a-z]{2}(?:-[A-Z]{2})?$")
    ttl_seconds: int = Field(default=900, ge=60, le=3600)
    access_mode: Literal["snapshot_read", "analysis_create"] = "snapshot_read"
    snapshot_id: str = Field(default="", max_length=80, pattern=r"^$|^snp_[A-Za-z0-9]+$")

    @model_validator(mode="after")
    def validate_access_binding(self) -> "WidgetSessionCreate":
        if self.access_mode == "snapshot_read" and not self.snapshot_id:
            raise ValueError("snapshot_id is required for snapshot_read widget sessions")
        if self.access_mode == "analysis_create" and self.snapshot_id:
            raise ValueError("snapshot_id must be omitted for analysis_create widget sessions")
        return self


class WidgetSessionOut(BaseModel):
    token: str
    expires_at: datetime
    allowed_origin: str
    brand: dict[str, str]
    locale: str
    access_mode: Literal["snapshot_read", "analysis_create"]
    snapshot_id: str


class SnapshotOut(BaseModel):
    public_id: str
    request_id: str
    external_reference: str
    tender_reference: str
    company_reference: str
    model_version: str
    prompt_version: str
    input_sha256: str
    output_sha256: str
    event_hash: str
    integrity_version: int = Field(ge=1)
    response: dict[str, object]
    created_at: datetime


class IdentityOut(BaseModel):
    tenant_id: int
    partner_id: str
    subject_id: str
    authentication_scheme: str
    roles: list[str]
    scopes: list[str]


class ImmutableReadinessOut(BaseModel):
    snapshot: SnapshotOut
    replayed: bool


class DocumentAnalysisOut(BaseModel):
    public_id: str
    stored_object_public_id: str
    status: str
    extraction_version: str
    page_count: int = Field(ge=0)
    clause_count: int = Field(ge=0)
    table_count: int = Field(ge=0)
    output: dict[str, object]
    error_code: str = ""
    created_at: datetime
    completed_at: datetime | None


class BenchmarkRunOut(BaseModel):
    public_id: str
    dataset_name: str
    extraction_version: str
    sample_count: int = Field(ge=0)
    precision: float = Field(ge=0, le=1)
    recall: float = Field(ge=0, le=1)
    f1: float = Field(ge=0, le=1)
    exact_match_rate: float = Field(ge=0, le=1)
    production_gate_passed: bool
    gate_failures: list[str] = Field(default_factory=list)
    created_at: datetime


class BillingChargeOut(BaseModel):
    meter: str
    quantity: int = Field(ge=0)
    included_quantity: int = Field(ge=0)
    billable_quantity: int = Field(ge=0)
    unit_price_paise: int = Field(ge=0)
    amount_paise: int = Field(ge=0)


class BillingQuoteOut(BaseModel):
    plan_code: str
    currency: Literal["INR"]
    period_start: datetime
    period_end: datetime
    monthly_platform_fee_paise: int = Field(ge=0)
    usage_amount_paise: int = Field(ge=0)
    total_amount_paise: int = Field(ge=0)
    event_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    charges: list[BillingChargeOut]


class WebhookOut(BaseModel):
    public_id: str
    target_url: str
    event_types: list[str]
    status: str
    created_at: datetime


class VaultDocumentOut(BaseModel):
    public_id: str
    company_id: int
    stored_object_public_id: str | None
    document_type: str
    file_name: str
    issuer: str
    document_number_masked: str
    issued_at: datetime | None
    expires_at: datetime | None
    content_sha256: str
    status: str
    confidence: float = Field(ge=0, le=1)
    uploaded_at: datetime


class VaultDocumentUpdate(StrictModel):
    document_type: str | None = Field(default=None, min_length=1, max_length=120)
    issuer: str | None = Field(default=None, max_length=255)
    document_number_masked: str | None = Field(default=None, max_length=120)
    issued_at: datetime | None = None
    expires_at: datetime | None = None
    status: Literal["verified", "needs_review", "expired", "replaced"] | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
