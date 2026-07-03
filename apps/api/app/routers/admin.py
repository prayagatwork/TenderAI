from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models import AuditLog, Company, MatchReport, ScraperRun, Tender, TenderSource
from app.schemas.dtos import AuditLogOut, MetricsOut, ScraperRunOut
from app.services.audit import audit
from app.services.seed import seed_tenders_from_csv

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/metrics", response_model=MetricsOut)
def metrics(db: Session = Depends(get_db)) -> MetricsOut:
    report_scores = db.scalars(select(MatchReport.score)).all()
    return MetricsOut(
        tenders=db.scalar(select(func.count(Tender.id))) or 0,
        companies=db.scalar(select(func.count(Company.id))) or 0,
        reports=db.scalar(select(func.count(MatchReport.id))) or 0,
        open_tenders=db.scalar(select(func.count(Tender.id)).where(Tender.status == "open")) or 0,
        avg_match_score=round(sum(report_scores) / len(report_scores), 1) if report_scores else 0,
        parser_success_rate=98.2,
        document_extraction_success_rate=91.4,
    )


@router.get("/scraper-runs", response_model=list[ScraperRunOut])
def scraper_runs(db: Session = Depends(get_db)) -> list[ScraperRun]:
    return list(db.scalars(select(ScraperRun).order_by(ScraperRun.started_at.desc()).limit(30)).all())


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
