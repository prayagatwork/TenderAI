from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import BidWorkspace, IntelligenceBenchmarkRun, OutcomeEvent, OutboxEvent, UsageEvent
from app.services.immutable_audit import canonical_json
from app.services.persistent_audit import append_audit_event
from app.services.tenancy import ownership_scope
from app.schemas.enterprise import OutcomeCreate


def utcnow() -> datetime:
    return datetime.now(UTC)


def percentage(part: int, total: int) -> float:
    return min(100.0, round(part / total * 100, 2)) if total else 0.0


def record_outcome(
    db: Session,
    tenant_id: int,
    payload: OutcomeCreate,
    partner_account_id: int | None = None,
    actor: str = "system",
) -> OutcomeEvent:
    external_event_id = payload.external_event_id or None
    existing = None
    if external_event_id:
        existing_statement = select(OutcomeEvent).where(
            OutcomeEvent.tenant_id == tenant_id,
            OutcomeEvent.ownership_scope == ownership_scope(partner_account_id),
            OutcomeEvent.external_event_id == external_event_id,
        )
        existing = db.scalar(existing_statement)
    workspace = None
    if payload.workspace_public_id:
        workspace_statement = select(BidWorkspace).where(
            BidWorkspace.public_id == payload.workspace_public_id,
            BidWorkspace.tenant_id == tenant_id,
        )
        if partner_account_id is not None:
            workspace_statement = workspace_statement.where(
                BidWorkspace.partner_account_id == partner_account_id
            )
        workspace = db.scalar(workspace_statement)
        if workspace is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid workspace not found.")
        if existing is None and payload.event_type == "submitted" and workspace.status not in {"approved", "ready_for_handoff"}:
            raise HTTPException(status_code=409, detail="Workspace must be approved before recording submission.")
        if existing is None and payload.event_type in {"won", "lost"} and workspace.status != "submitted":
            raise HTTPException(status_code=409, detail="Win/loss outcomes require a submitted workspace.")
    metadata_json = json.dumps(payload.metadata, sort_keys=True, separators=(",", ":"))
    if existing is not None:
        same_event = (
            existing.event_type == payload.event_type
            and existing.workspace_id == (workspace.id if workspace else None)
            and existing.partner_account_id == partner_account_id
            and existing.analyst_minutes == payload.analyst_minutes
            and existing.baseline_minutes == payload.baseline_minutes
            and existing.revenue_paise == payload.revenue_paise
            and existing.metadata_json == metadata_json
        )
        if not same_event:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Outcome event ID was reused with different data.")
        return existing
    event = OutcomeEvent(
        tenant_id=tenant_id,
        external_event_id=external_event_id,
        workspace_id=workspace.id if workspace else None,
        partner_account_id=partner_account_id,
        ownership_scope=ownership_scope(partner_account_id),
        event_type=payload.event_type,
        analyst_minutes=payload.analyst_minutes,
        baseline_minutes=payload.baseline_minutes,
        revenue_paise=payload.revenue_paise,
        metadata_json=metadata_json,
    )
    db.add(event)
    db.flush()
    if workspace and payload.event_type in {"submitted", "won", "lost"}:
        workspace.status = payload.event_type
        workspace.updated_at = utcnow()
    db.add(
        OutboxEvent(
            tenant_id=tenant_id,
            partner_account_id=partner_account_id,
            event_type="outcome.recorded",
            aggregate_type="outcome",
            aggregate_id=event.public_id,
            payload_json=canonical_json(
                {
                    "event_type": payload.event_type,
                    "external_event_id": external_event_id or "",
                    "workspace_id": payload.workspace_public_id,
                }
            ),
        )
    )
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="outcome.recorded",
        resource_type="outcome",
        resource_id=event.public_id,
        metadata={
            "event_type": payload.event_type,
            "external_event_id": external_event_id or "",
            "workspace_id": payload.workspace_public_id,
        },
    )
    db.commit()
    db.refresh(event)
    return event


def usage_summary(
    db: Session,
    tenant_id: int,
    start: datetime,
    end: datetime,
    partner_account_id: int | None = None,
) -> dict:
    statement = select(
        UsageEvent.meter,
        func.coalesce(func.sum(UsageEvent.quantity), 0),
        func.coalesce(func.sum(UsageEvent.quantity * UsageEvent.unit_price_paise), 0),
    ).where(
        UsageEvent.tenant_id == tenant_id,
        UsageEvent.occurred_at >= start,
        UsageEvent.occurred_at < end,
    )
    if partner_account_id is not None:
        statement = statement.where(UsageEvent.partner_account_id == partner_account_id)
    rows = db.execute(statement.group_by(UsageEvent.meter)).all()
    return {
        "period_start": start,
        "period_end": end,
        "totals": {str(row[0]): int(row[1]) for row in rows},
        "amount_paise": sum(int(row[2]) for row in rows),
    }


def pilot_scorecard(
    db: Session,
    tenant_id: int,
    start: datetime,
    end: datetime,
    partner_account_id: int | None = None,
) -> dict:
    statement = select(OutcomeEvent).where(
        OutcomeEvent.tenant_id == tenant_id,
        OutcomeEvent.occurred_at >= start,
        OutcomeEvent.occurred_at < end,
    )
    if partner_account_id is not None:
        statement = statement.where(OutcomeEvent.partner_account_id == partner_account_id)
    events = list(db.scalars(statement))
    counts: dict[str, int] = {}
    for event in events:
        counts[event.event_type] = counts.get(event.event_type, 0) + 1

    analyses = counts.get("analysis_completed", 0)
    completed_reviews = counts.get("review_completed", 0)
    paid = counts.get("paid_report", 0) + counts.get("bid_pack_purchased", 0)
    submissions = counts.get("submitted", 0)
    wins = counts.get("won", 0)
    losses = counts.get("lost", 0)
    baseline_minutes = sum(event.baseline_minutes for event in events)
    analyst_minutes = sum(event.analyst_minutes for event in events)
    minutes_saved = max(0, baseline_minutes - analyst_minutes)
    latest_benchmark = db.scalar(
        select(IntelligenceBenchmarkRun)
        .where(IntelligenceBenchmarkRun.tenant_id == tenant_id)
        .order_by(IntelligenceBenchmarkRun.created_at.desc())
        .limit(1)
    )
    caveats = []
    if analyses < 30:
        caveats.append("Conversion rates are directional until at least 30 completed analyses are recorded.")
    if not latest_benchmark or latest_benchmark.sample_count < 200:
        caveats.append("Extraction quality is not release-grade until the reviewed benchmark contains at least 200 samples.")
    if not baseline_minutes:
        caveats.append("Time reduction requires buyers to record both baseline and assisted analyst minutes.")

    benchmark_report: dict = {}
    if latest_benchmark:
        try:
            parsed_report = json.loads(latest_benchmark.report_json or "{}")
            if isinstance(parsed_report, dict):
                benchmark_report = parsed_report
        except json.JSONDecodeError:
            caveats.append("Latest extraction benchmark detail is unreadable and must be regenerated.")

    return {
        "generated_at": utcnow(),
        "period_start": start,
        "period_end": end,
        "analyses": analyses,
        "completed_reviews": completed_reviews,
        "paid_conversions": paid,
        "submissions": submissions,
        "wins": wins,
        "losses": losses,
        "paid_conversion_rate": percentage(paid, analyses),
        "win_rate": percentage(wins, wins + losses),
        "baseline_minutes": baseline_minutes,
        "analyst_minutes": analyst_minutes,
        "minutes_saved": minutes_saved,
        "minutes_saved_per_analysis": round(minutes_saved / analyses, 2) if analyses else 0.0,
        "time_reduction_rate": percentage(minutes_saved, baseline_minutes),
        "attributed_revenue_paise": sum(event.revenue_paise for event in events),
        "benchmark_sample_count": latest_benchmark.sample_count if latest_benchmark else 0,
        "benchmark_precision": latest_benchmark.precision if latest_benchmark else 0,
        "benchmark_recall": latest_benchmark.recall if latest_benchmark else 0,
        "benchmark_f1": latest_benchmark.f1 if latest_benchmark else 0,
        "benchmark_exact_match_rate": latest_benchmark.exact_match_rate if latest_benchmark else 0,
        "benchmark_citation_accuracy": float(benchmark_report.get("citation_accuracy", 0)),
        "caveats": caveats,
    }
