from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import Company, MatchReport, Tender
from app.schemas.dtos import MatchReportOut, MatchRequest
from app.services.audit import audit
from app.services.matching import build_match_report

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("", response_model=list[MatchReportOut])
def list_reports(db: Session = Depends(get_db)) -> list[MatchReport]:
    return list(db.scalars(select(MatchReport).order_by(MatchReport.created_at.desc()).limit(50)).all())


@router.post("/check-match", response_model=MatchReportOut, status_code=201)
def check_match(payload: MatchRequest, db: Session = Depends(get_db)) -> MatchReport:
    tender = db.get(Tender, payload.tender_id)
    company = db.get(Company, payload.company_id)
    if tender is None:
        raise HTTPException(status_code=404, detail="Tender not found")
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    report = build_match_report(tender, company)
    db.add(report)
    db.flush()
    audit(
        db,
        "match_report.created",
        "match_report",
        report.id,
        {"tender_id": tender.id, "company_id": company.id, "score": report.score},
    )
    db.commit()
    db.refresh(report)
    return report


@router.get("/{report_id}", response_model=MatchReportOut)
def get_report(report_id: int, db: Session = Depends(get_db)) -> MatchReport:
    report = db.get(MatchReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return report
