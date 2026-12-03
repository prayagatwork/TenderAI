from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def public_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class PartnerAccount(Base):
    __tablename__ = "partner_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("par"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False, unique=True, index=True)
    key_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    roles_json: Mapped[str] = mapped_column(Text, default="[]")
    scopes_json: Mapped[str] = mapped_column(Text, default="[]")
    allowed_origins_json: Mapped[str] = mapped_column(Text, default="[]")
    brand_json: Mapped[str] = mapped_column(Text, default="{}")
    locale: Mapped[str] = mapped_column(String(16), default="en")
    plan_code: Mapped[str] = mapped_column(String(60), default="pilot")
    requests_per_minute: Mapped[int] = mapped_column(Integer, default=60)
    monthly_analysis_limit: Mapped[int] = mapped_column(Integer, default=1000)
    status: Mapped[str] = mapped_column(String(30), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("tenant_id", "slug", name="uq_partner_tenant_slug"),)


class StoredObject(Base):
    __tablename__ = "stored_objects"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("obj"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(40), default="local_encrypted")
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    encryption_key_id: Mapped[str] = mapped_column(String(120), default="")
    scan_status: Mapped[str] = mapped_column(String(30), default="pending")
    scan_engine: Mapped[str] = mapped_column(String(80), default="")
    scan_signature: Mapped[str] = mapped_column(String(256), default="")
    scan_detail: Mapped[str] = mapped_column(Text, default="")
    quarantine_reason: Mapped[str] = mapped_column(Text, default="")
    encrypted: Mapped[bool] = mapped_column(Boolean, default=False)
    encryption_algorithm: Mapped[str] = mapped_column(String(80), default="none")
    retention_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("tenant_id", "sha256", "object_key", name="uq_object_tenant_hash_key"),)


class DocumentAnalysis(Base):
    __tablename__ = "document_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("dan"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    partner_account_id: Mapped[int | None] = mapped_column(ForeignKey("partner_accounts.id"), index=True)
    stored_object_id: Mapped[int | None] = mapped_column(ForeignKey("stored_objects.id"), index=True)
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True)
    extraction_version: Mapped[str] = mapped_column(String(80), default="document-intelligence-v1")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    clause_count: Mapped[int] = mapped_column(Integer, default=0)
    table_count: Mapped[int] = mapped_column(Integer, default=0)
    output_json: Mapped[str] = mapped_column(Text, default="{}")
    error_code: Mapped[str] = mapped_column(String(80), default="")
    error_detail: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AnalysisSnapshot(Base):
    __tablename__ = "analysis_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("snp"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    partner_account_id: Mapped[int | None] = mapped_column(ForeignKey("partner_accounts.id"), index=True)
    ownership_scope: Mapped[str] = mapped_column(String(80), nullable=False, default="tenant")
    request_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    external_reference: Mapped[str] = mapped_column(String(160), default="", index=True)
    tender_reference: Mapped[str] = mapped_column(String(220), default="", index=True)
    company_reference: Mapped[str] = mapped_column(String(220), default="", index=True)
    model_version: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(100), default="")
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    output_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    request_json: Mapped[str] = mapped_column(Text, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    previous_event_hash: Mapped[str] = mapped_column(String(64), default="")
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    integrity_version: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "ownership_scope",
            "request_id",
            name="uq_snapshot_owner_request",
        ),
    )


class BidWorkspace(Base):
    __tablename__ = "bid_workspaces"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("bid"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    partner_account_id: Mapped[int | None] = mapped_column(ForeignKey("partner_accounts.id"), index=True)
    ownership_scope: Mapped[str] = mapped_column(String(80), nullable=False, default="tenant")
    tender_id: Mapped[int | None] = mapped_column(ForeignKey("tenders.id"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)
    analysis_snapshot_id: Mapped[int | None] = mapped_column(ForeignKey("analysis_snapshots.id"), index=True)
    external_reference: Mapped[str] = mapped_column(String(160), default="", index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="draft", index=True)
    submission_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    review_sla_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    updated_by: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "ownership_scope",
            "external_reference",
            name="uq_workspace_owner_external",
        ),
    )


class BidTask(Base):
    __tablename__ = "bid_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("tsk"), unique=True, index=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("bid_workspaces.id"), nullable=False, index=True)
    requirement_id: Mapped[str] = mapped_column(String(100), default="", index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(200), default="Unassigned", index=True)
    priority: Mapped[str] = mapped_column(String(20), default="P1", index=True)
    status: Mapped[str] = mapped_column(String(40), default="open", index=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BidApproval(Base):
    __tablename__ = "bid_approvals"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("apr"), unique=True, index=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("bid_workspaces.id"), nullable=False, index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("bid_tasks.id"), index=True)
    stage: Mapped[str] = mapped_column(String(80), nullable=False)
    decision: Mapped[str] = mapped_column(String(30), nullable=False)
    comment: Mapped[str] = mapped_column(Text, default="")
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BidComment(Base):
    __tablename__ = "bid_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("cmt"), unique=True, index=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("bid_workspaces.id"), nullable=False, index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("bid_tasks.id"), index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BidReminder(Base):
    __tablename__ = "bid_reminders"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("rem"), unique=True, index=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("bid_workspaces.id"), nullable=False, index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("bid_tasks.id"), index=True)
    channel: Mapped[str] = mapped_column(String(30), default="in_app")
    destination: Mapped[str] = mapped_column(String(255), default="")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="scheduled", index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReviewQueueItem(Base):
    __tablename__ = "review_queue_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("rev"), unique=True, index=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("bid_workspaces.id"), nullable=False, index=True)
    snapshot_id: Mapped[int | None] = mapped_column(ForeignKey("analysis_snapshots.id"), index=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    priority: Mapped[str] = mapped_column(String(20), default="P1", index=True)
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True)
    assigned_to: Mapped[str] = mapped_column(String(200), default="", index=True)
    sla_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    resolution: Mapped[str] = mapped_column(Text, default="")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WebhookEndpoint(Base):
    __tablename__ = "webhook_endpoints"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("whk"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    partner_account_id: Mapped[int | None] = mapped_column(ForeignKey("partner_accounts.id"), index=True)
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    event_types_json: Mapped[str] = mapped_column(Text, default="[]")
    signing_secret_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="active", index=True)
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("evt"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    partner_account_id: Mapped[int | None] = mapped_column(ForeignKey("partner_accounts.id"), index=True)
    endpoint_id: Mapped[int | None] = mapped_column(ForeignKey("webhook_endpoints.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    aggregate_type: Mapped[str] = mapped_column(String(80), default="")
    aggregate_id: Mapped[str] = mapped_column(String(100), default="", index=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_token: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str] = mapped_column(Text, default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UsageEvent(Base):
    __tablename__ = "usage_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("use"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    partner_account_id: Mapped[int | None] = mapped_column(ForeignKey("partner_accounts.id"), index=True)
    ownership_scope: Mapped[str] = mapped_column(String(80), nullable=False, default="tenant")
    request_id: Mapped[str] = mapped_column(String(100), default="", index=True)
    meter: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price_paise: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class OutcomeEvent(Base):
    __tablename__ = "outcome_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("out"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    external_event_id: Mapped[str | None] = mapped_column(String(160), index=True)
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("bid_workspaces.id"), index=True)
    partner_account_id: Mapped[int | None] = mapped_column(ForeignKey("partner_accounts.id"), index=True)
    ownership_scope: Mapped[str] = mapped_column(String(80), nullable=False, default="tenant")
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    analyst_minutes: Mapped[int] = mapped_column(Integer, default=0)
    baseline_minutes: Mapped[int] = mapped_column(Integer, default=0)
    revenue_paise: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "ownership_scope",
            "external_event_id",
            name="uq_outcome_owner_external_event",
        ),
    )


class IntelligenceBenchmarkRun(Base):
    __tablename__ = "intelligence_benchmark_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("bnc"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    dataset_name: Mapped[str] = mapped_column(String(200), nullable=False)
    extraction_version: Mapped[str] = mapped_column(String(80), nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False)
    true_positives: Mapped[int] = mapped_column(Integer, default=0)
    false_positives: Mapped[int] = mapped_column(Integer, default=0)
    false_negatives: Mapped[int] = mapped_column(Integer, default=0)
    precision: Mapped[float] = mapped_column(Float, default=0)
    recall: Mapped[float] = mapped_column(Float, default=0)
    f1: Mapped[float] = mapped_column(Float, default=0)
    exact_match_rate: Mapped[float] = mapped_column(Float, default=0)
    report_json: Mapped[str] = mapped_column(Text, default="{}")
    created_by: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class EnterpriseAuditEvent(Base):
    __tablename__ = "enterprise_audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(80), default=lambda: public_id("aud"), unique=True, index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    integrity_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    signing_key_id: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    __table_args__ = (UniqueConstraint("tenant_id", "sequence", name="uq_enterprise_audit_tenant_sequence"),)


Index("ix_outbox_ready", OutboxEvent.status, OutboxEvent.available_at)
Index("ix_outbox_lease", OutboxEvent.status, OutboxEvent.locked_at)
Index(
    "uq_usage_readiness_reservation",
    UsageEvent.tenant_id,
    UsageEvent.ownership_scope,
    UsageEvent.request_id,
    unique=True,
    sqlite_where=UsageEvent.meter == "readiness_analysis",
    postgresql_where=UsageEvent.meter == "readiness_analysis",
)
Index("ix_task_workspace_status", BidTask.workspace_id, BidTask.status)
Index("ix_outcome_tenant_type_date", OutcomeEvent.tenant_id, OutcomeEvent.event_type, OutcomeEvent.occurred_at)
Index("ix_enterprise_audit_tenant_created", EnterpriseAuditEvent.tenant_id, EnterpriseAuditEvent.created_at)
