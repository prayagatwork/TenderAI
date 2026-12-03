from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.adapters.base import TenderListing
from app.core.auth import require_admin_api_key
from app.core.config import get_settings
from app.db.session import get_db
from app.models import (
    AuditLog,
    BidWorkspace,
    Company,
    CompanyDocument,
    MatchReport,
    PartnerUsageLog,
    ScraperRun,
    Tender,
    TenderDocument,
    TenderSource,
)
from app.schemas.dtos import (
    AuditLogOut,
    CompanyDeleteRequest,
    CompanyDeletionOut,
    MetricsOut,
    PartnerUsageSummaryOut,
    ProductionReadinessCheckOut,
    ProductionReadinessOut,
    ScraperRunOut,
    SourceDryRunRequest,
    SourceIngestRequest,
    SourceProbeRequest,
    SourceRunOut,
    TenderImportRequest,
    TenderListingPreviewOut,
    TenderSourceOut,
)
from app.services.audit import audit
from app.services.seed import seed_tenders_from_csv
from app.services.source_ingestion import (
    SourceConfig,
    SourceRunResult,
    import_tender_listings,
    ingest_source,
    probe_source,
    preview_source,
    sync_source_registry,
)
from app.services.tenancy import default_tenant

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_api_key)])


def percentage(part: int, total: int) -> float:
    return round((part / total) * 100, 1) if total else 0


def remove_company_uploads(company_id: int, storage_paths: list[str]) -> tuple[int, int]:
    """Best-effort cleanup restricted to this company's legacy local upload directory."""
    root = get_settings().resolved_upload_dir.resolve()
    company_dir = (root / f"company_{company_id}").resolve()
    deleted = 0
    retained = 0

    for raw_path in sorted({value for value in storage_paths if value}):
        path = Path(raw_path).expanduser().resolve()
        try:
            path.relative_to(company_dir)
        except ValueError:
            retained += 1
            continue
        if not path.exists():
            continue
        try:
            if path.is_file():
                path.unlink()
                deleted += 1
            else:
                retained += 1
        except OSError:
            retained += 1

    try:
        if company_dir.exists() and not any(company_dir.iterdir()):
            company_dir.rmdir()
    except OSError:
        pass
    return deleted, retained


def to_source_run_out(result: SourceRunResult) -> SourceRunOut:
    return SourceRunOut(
        source_name=result.source_name,
        adapter=result.adapter,
        url=result.url,
        acquisition_mode=result.acquisition_mode,
        document_strategy=result.document_strategy,
        source_health=result.source_health,
        status=result.status,
        records_found=result.records_found,
        records_inserted=result.records_inserted,
        duplicates=result.duplicates,
        sample=[TenderListingPreviewOut(**listing.__dict__) for listing in result.sample or []],
        error_message=result.error_message,
        operator_action=result.operator_action,
    )


def readiness_check(key: str, label: str, status: str, detail: str, remediation: str = "") -> ProductionReadinessCheckOut:
    return ProductionReadinessCheckOut(
        key=key,
        label=label,
        status=status,
        detail=detail,
        remediation=remediation,
    )


def import_row_to_listing(row, fallback_source_name: str, fallback_source_url: str) -> TenderListing:
    return TenderListing(
        source_portal=row.source_portal or fallback_source_name,
        listing_type=row.listing_type or "latest_tender",
        title=row.title,
        reference_number=row.reference_number,
        closing_date=row.closing_date,
        bid_opening_date=row.bid_opening_date,
        detail_url=row.detail_url or fallback_source_url,
        source_url=row.source_url or fallback_source_url,
    )


@router.get("/metrics", response_model=MetricsOut)
def metrics(db: Session = Depends(get_db)) -> MetricsOut:
    report_scores = db.scalars(select(MatchReport.score)).all()
    scraper_statuses = db.scalars(select(ScraperRun.status)).all()
    completed_scraper_runs = [status for status in scraper_statuses if status in {"success", "failed"}]
    tenders = list(db.scalars(select(Tender)).all())
    source_statuses = db.scalars(select(TenderSource.health_status)).all()
    document_total = db.scalar(select(func.count(TenderDocument.id))) or 0
    document_indexed = db.scalar(
        select(func.count(TenderDocument.id)).where(TenderDocument.extraction_status == "indexed")
    ) or 0

    return MetricsOut(
        tenders=db.scalar(select(func.count(Tender.id))) or 0,
        companies=db.scalar(select(func.count(Company.id))) or 0,
        reports=db.scalar(select(func.count(MatchReport.id))) or 0,
        open_tenders=db.scalar(select(func.count(Tender.id)).where(Tender.status == "open")) or 0,
        source_count=len(source_statuses),
        reachable_sources=sum(1 for status in source_statuses if status == "reachable"),
        manual_sources=sum(
            1 for status in source_statuses if status in {"manual_required", "disabled_source", "unknown", "no_records", "failed"}
        ),
        blocked_sources=sum(1 for status in source_statuses if status.startswith("blocked_")),
        avg_match_score=round(sum(report_scores) / len(report_scores), 1) if report_scores else 0,
        parser_success_rate=percentage(completed_scraper_runs.count("success"), len(completed_scraper_runs)),
        document_extraction_success_rate=percentage(document_indexed, document_total),
        average_data_quality_score=round(sum(tender.data_quality_score for tender in tenders) / len(tenders), 1)
        if tenders
        else 0,
        enriched_tenders=sum(1 for tender in tenders if tender.data_quality_label == "enriched"),
    )


@router.delete("/companies/{company_id}", response_model=CompanyDeletionOut)
def delete_company(
    company_id: int,
    payload: CompanyDeleteRequest,
    db: Session = Depends(get_db),
) -> CompanyDeletionOut:
    tenant = default_tenant(db)
    company = db.scalar(select(Company).where(Company.id == company_id, Company.tenant_id == tenant.id))
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    if payload.confirm_name != company.name:
        raise HTTPException(status_code=422, detail="Company name confirmation does not match")

    deleted_company_id = company.id
    deleted_company_name = company.name
    documents = list(db.scalars(select(CompanyDocument).where(CompanyDocument.company_id == company.id)).all())
    report_count = db.scalar(select(func.count(MatchReport.id)).where(MatchReport.company_id == company.id)) or 0
    workspace_count = db.scalar(select(func.count(BidWorkspace.id)).where(BidWorkspace.company_id == company.id)) or 0
    storage_paths = [document.storage_path for document in documents if document.storage_path]

    audit(
        db,
        "company.deleted",
        "company",
        company.id,
        {
            "name": company.name,
            "documents_deleted": len(documents),
            "reports_deleted": report_count,
            "workspaces_detached": workspace_count,
        },
    )
    db.execute(update(BidWorkspace).where(BidWorkspace.company_id == company.id).values(company_id=None))
    db.execute(delete(MatchReport).where(MatchReport.company_id == company.id))
    db.execute(delete(CompanyDocument).where(CompanyDocument.company_id == company.id))
    db.execute(delete(Company).where(Company.id == company.id, Company.tenant_id == tenant.id))
    db.commit()

    files_deleted, files_retained = remove_company_uploads(deleted_company_id, storage_paths)
    return CompanyDeletionOut(
        company_id=deleted_company_id,
        company_name=deleted_company_name,
        documents_deleted=len(documents),
        reports_deleted=report_count,
        workspaces_detached=workspace_count,
        files_deleted=files_deleted,
        files_retained=files_retained,
    )


@router.get("/partner-usage", response_model=PartnerUsageSummaryOut)
def partner_usage(limit: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db)) -> PartnerUsageSummaryOut:
    logs = list(db.scalars(select(PartnerUsageLog)).all())
    total = len(logs)
    latest = list(
        db.scalars(select(PartnerUsageLog).order_by(PartnerUsageLog.created_at.desc(), PartnerUsageLog.id.desc()).limit(limit)).all()
    )
    return PartnerUsageSummaryOut(
        generated_at=datetime.now(UTC),
        total_requests=total,
        unique_buyers=len({log.buyer_account_id for log in logs if log.buyer_account_id}),
        llm_assisted_requests=sum(1 for log in logs if log.llm_used),
        avg_score=round(sum(log.score for log in logs) / total, 1) if total else 0,
        critical_blocker_rate=percentage(sum(1 for log in logs if log.critical_blockers > 0), total),
        high_revenue_opportunities=sum(1 for log in logs if log.bid_support_revenue_opportunity == "high"),
        estimated_hours_saved=round(sum(log.estimated_hours_saved for log in logs), 1),
        latest_requests=latest,
    )


@router.get("/production-readiness", response_model=ProductionReadinessOut)
def production_readiness(db: Session = Depends(get_db)) -> ProductionReadinessOut:
    settings = get_settings()
    source_count = db.scalar(select(func.count(TenderSource.id))) or 0
    reachable_sources = db.scalar(select(func.count(TenderSource.id)).where(TenderSource.health_status == "reachable")) or 0
    document_total = db.scalar(select(func.count(TenderDocument.id))) or 0
    document_indexed = db.scalar(
        select(func.count(TenderDocument.id)).where(TenderDocument.extraction_status == "indexed")
    ) or 0
    partner_usage_count = db.scalar(select(func.count(PartnerUsageLog.id))) or 0

    checks = [
        readiness_check(
            "environment",
            "Production environment flag",
            "pass" if settings.is_production else "warn",
            f"ENVIRONMENT is {settings.environment}.",
            "Set ENVIRONMENT=production for buyer-hosted deployments." if not settings.is_production else "",
        ),
        readiness_check(
            "api_key_auth",
            "API key enforcement",
            "pass" if settings.api_key_auth_required else "warn",
            "API-key checks are enforced." if settings.api_key_auth_required else "API-key checks are disabled.",
            "Enable API_KEY_AUTH_ENABLED=true or run with ENVIRONMENT=production." if not settings.api_key_auth_required else "",
        ),
        readiness_check(
            "admin_key",
            "Admin API key configured",
            "pass" if (not settings.api_key_auth_required or settings.admin_api_key.strip()) else "fail",
            "Admin key is configured." if settings.admin_api_key.strip() else "Admin key is not configured.",
            "Set ADMIN_API_KEY before exposing /api/admin endpoints." if settings.api_key_auth_required and not settings.admin_api_key.strip() else "",
        ),
        readiness_check(
            "partner_keys",
            "Partner API keys configured",
            "pass" if (not settings.api_key_auth_required or settings.partner_api_key_list) else "fail",
            f"{len(settings.partner_api_key_list)} partner key(s) configured.",
            "Set PARTNER_API_KEYS with one or more comma-separated buyer integration keys." if settings.api_key_auth_required and not settings.partner_api_key_list else "",
        ),
        readiness_check(
            "database",
            "Database backend",
            "fail" if settings.is_production and settings.database_url.startswith("sqlite") else "warn" if settings.database_url.startswith("sqlite") else "pass",
            "SQLite is active." if settings.database_url.startswith("sqlite") else "External database URL is configured.",
            "Use managed PostgreSQL or another durable production database for buyer deployments." if settings.database_url.startswith("sqlite") else "",
        ),
        readiness_check(
            "allowed_hosts",
            "Trusted hosts",
            "fail" if settings.is_production and "*" in settings.allowed_host_list else "pass",
            f"{len(settings.allowed_host_list)} allowed host(s) configured.",
            "Pin ALLOWED_HOSTS to buyer-owned domains and service hostnames." if "*" in settings.allowed_host_list else "",
        ),
        readiness_check(
            "cors",
            "CORS origins",
            "fail" if settings.is_production and "*" in settings.cors_origin_list else "pass",
            f"{len(settings.cors_origin_list)} CORS origin(s) configured.",
            "Pin CORS_ORIGINS to the buyer web app origins." if "*" in settings.cors_origin_list else "",
        ),
        readiness_check(
            "api_docs",
            "API docs exposure",
            "fail" if settings.is_production and settings.api_docs_enabled else "pass" if not settings.api_docs_enabled else "warn",
            "Interactive docs are enabled." if settings.api_docs_enabled else "Interactive docs are disabled.",
            "Set ENABLE_API_DOCS=false for production." if settings.api_docs_enabled else "",
        ),
        readiness_check(
            "llm_cost_profile",
            "LLM cost profile",
            "pass" if settings.openai_model == "gpt-5.4-nano" else "warn",
            f"Default OpenAI model is {settings.openai_model}. LLM is {'enabled' if settings.openai_api_key.strip() else 'disabled'}; rules fallback remains active.",
            "Use gpt-5.4-nano for lowest default cost, or document why a higher-cost model is required." if settings.openai_model != "gpt-5.4-nano" else "",
        ),
        readiness_check(
            "source_registry",
            "Tender source registry",
            "pass" if source_count else "fail",
            f"{source_count} source(s) configured; {reachable_sources} marked reachable.",
            "Sync data/sources.yaml and probe sources before a buyer demo." if not source_count else "",
        ),
        readiness_check(
            "document_extraction",
            "Document extraction telemetry",
            "pass" if document_total and document_indexed else "warn",
            f"{document_indexed}/{document_total} tender document(s) indexed.",
            "Run document extraction on buyer sample tenders before commercial demo." if not document_total or not document_indexed else "",
        ),
        readiness_check(
            "partner_usage_ledger",
            "Partner usage ledger",
            "pass" if partner_usage_count else "warn",
            f"{partner_usage_count} partner readiness request(s) recorded.",
            "Run at least one Classic Tender partner API check before a buyer walkthrough." if not partner_usage_count else "",
        ),
        readiness_check(
            "portal_guardrails",
            "Portal safety guardrails",
            "pass",
            "CAPTCHA, DSC, OTP, login-wall bypass, and portal auto-submit are explicitly out of scope.",
        ),
    ]
    return ProductionReadinessOut(
        status="action_required" if any(check.status != "pass" for check in checks) else "market_ready",
        generated_at=datetime.now(UTC),
        environment=settings.environment,
        api_key_auth_required=settings.api_key_auth_required,
        checks=checks,
    )


@router.get("/scraper-runs", response_model=list[ScraperRunOut])
def scraper_runs(db: Session = Depends(get_db)) -> list[ScraperRun]:
    return list(db.scalars(select(ScraperRun).order_by(ScraperRun.started_at.desc()).limit(30)).all())


@router.get("/sources", response_model=list[TenderSourceOut])
def list_sources(db: Session = Depends(get_db)) -> list[TenderSource]:
    sync_source_registry(db)
    db.commit()
    return list(db.scalars(select(TenderSource).order_by(TenderSource.name.asc())).all())


@router.post("/sources/sync", response_model=list[TenderSourceOut])
def sync_sources(db: Session = Depends(get_db)) -> list[TenderSource]:
    sources = sync_source_registry(db)
    audit(db, "source_registry.synced", "tender_source", metadata={"count": len(sources)})
    db.commit()
    return sources


@router.post("/sources/dry-run", response_model=SourceRunOut)
def dry_run_source(payload: SourceDryRunRequest, db: Session = Depends(get_db)) -> SourceRunOut:
    result = preview_source(
        SourceConfig(name=payload.name, adapter=payload.adapter, url=payload.url),
        db=db,
        max_records=payload.max_records,
    )
    return to_source_run_out(result)


@router.post("/sources/probe", response_model=list[SourceRunOut])
def probe_sources(payload: SourceProbeRequest, db: Session = Depends(get_db)) -> list[SourceRunOut]:
    sync_source_registry(db)
    stmt = select(TenderSource).order_by(TenderSource.name.asc())
    if payload.source_names:
        stmt = stmt.where(TenderSource.name.in_(payload.source_names))
    elif not payload.include_disabled:
        stmt = stmt.where(TenderSource.enabled.is_(True))

    sources = list(db.scalars(stmt).all())
    if payload.source_names and len(sources) != len(set(payload.source_names)):
        found_names = {source.name for source in sources}
        missing = sorted(set(payload.source_names) - found_names)
        raise HTTPException(status_code=404, detail=f"Source not found: {', '.join(missing)}")

    results = [to_source_run_out(probe_source(db, source, payload.max_records_per_source)) for source in sources]
    db.commit()
    return results


@router.post("/ingest/sources", response_model=list[SourceRunOut], status_code=201)
def ingest_sources(payload: SourceIngestRequest, db: Session = Depends(get_db)) -> list[SourceRunOut]:
    sync_source_registry(db)
    stmt = select(TenderSource).order_by(TenderSource.name.asc())
    if payload.source_names:
        stmt = stmt.where(TenderSource.name.in_(payload.source_names))
    elif not payload.include_disabled:
        stmt = stmt.where(TenderSource.enabled.is_(True))

    sources = list(db.scalars(stmt).all())
    if payload.source_names and len(sources) != len(set(payload.source_names)):
        found_names = {source.name for source in sources}
        missing = sorted(set(payload.source_names) - found_names)
        raise HTTPException(status_code=404, detail=f"Source not found: {', '.join(missing)}")

    results = [to_source_run_out(ingest_source(db, source, max_records=payload.max_records_per_source)) for source in sources]
    db.commit()
    return results


@router.post("/ingest/import", response_model=SourceRunOut, status_code=201)
def import_tenders(payload: TenderImportRequest, db: Session = Depends(get_db)) -> SourceRunOut:
    listings = [import_row_to_listing(row, payload.source_name, payload.source_url) for row in payload.records]
    try:
        result = import_tender_listings(db, payload.source_name, payload.source_url, listings)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.commit()
    return to_source_run_out(result)


@router.post("/ingest/sample", response_model=ScraperRunOut, status_code=201)
def ingest_sample(db: Session = Depends(get_db)) -> ScraperRun:
    settings = get_settings()
    source = db.scalar(select(TenderSource).where(TenderSource.adapter == "cppp"))
    run = ScraperRun(source_id=source.id if source else None, status="running", started_at=datetime.now(UTC))
    db.add(run)
    db.flush()
    inserted = seed_tenders_from_csv(db, settings.resolved_seed_csv_path, source.id if source else 1)
    run.status = "success"
    run.records_found = inserted
    run.records_inserted = inserted
    run.finished_at = datetime.now(UTC)
    audit(db, "scraper_run.completed", "scraper_run", run.id, {"inserted": inserted})
    db.commit()
    db.refresh(run)
    return run


@router.get("/audit-logs", response_model=list[AuditLogOut])
def audit_logs(db: Session = Depends(get_db)) -> list[AuditLog]:
    return list(db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(50)).all())
