from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from threading import Barrier

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import Base
from app.models import BidReminder, BidWorkspace, Company, CompanyDocument, OutboxEvent, ReviewQueueItem, Tenant
from app.services.automation import (
    BID_REMINDER_DUE_EVENT,
    DOCUMENT_EXPIRED_EVENT,
    DOCUMENT_EXPIRY_WARNING_EVENT,
    REVIEW_SLA_OVERDUE_EVENT,
    dispatch_due_bid_reminders,
    enqueue_overdue_review_sla_alerts,
    scan_document_expiries,
)


NOW = datetime(2026, 7, 10, 12, 0, tzinfo=UTC)
INDIA = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture()
def db() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        yield session
    engine.dispose()


def _tenant_and_company(db: Session, suffix: str) -> tuple[Tenant, Company]:
    tenant = Tenant(name=f"Tenant {suffix}", slug=f"tenant-{suffix}")
    db.add(tenant)
    db.flush()
    company = Company(tenant_id=tenant.id, name=f"Company {suffix}")
    db.add(company)
    db.flush()
    return tenant, company


def _workspace(db: Session, tenant: Tenant, suffix: str) -> BidWorkspace:
    workspace = BidWorkspace(
        tenant_id=tenant.id,
        title=f"Workspace {suffix}",
        external_reference=f"workspace-{suffix}",
        created_by="test@example.com",
        updated_by="test@example.com",
    )
    db.add(workspace)
    db.flush()
    return workspace


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def test_document_expiry_scan_is_tenant_bound_windowed_and_idempotent(db: Session) -> None:
    tenant_a, company_a = _tenant_and_company(db, "expiry-a")
    tenant_b, company_b = _tenant_and_company(db, "expiry-b")
    expired_a = CompanyDocument(
        company_id=company_a.id,
        document_type="GST",
        file_name="gst.pdf",
        expires_at=NOW - timedelta(minutes=1),
        status="verified",
    )
    warning_a = CompanyDocument(
        company_id=company_a.id,
        document_type="ISO",
        file_name="iso.pdf",
        expires_at=NOW + timedelta(days=5),
        status="needs_review",
    )
    expired_b = CompanyDocument(
        company_id=company_b.id,
        document_type="EPFO",
        file_name="epfo.pdf",
        expires_at=NOW,
        status="needs_review",
    )
    far_future = CompanyDocument(
        company_id=company_a.id,
        document_type="PAN",
        file_name="pan.pdf",
        expires_at=NOW + timedelta(days=60),
        status="verified",
    )
    ineligible_status = CompanyDocument(
        company_id=company_a.id,
        document_type="ESIC",
        file_name="esic.pdf",
        expires_at=NOW - timedelta(days=1),
        status="rejected",
    )
    db.add_all([expired_a, warning_a, expired_b, far_future, ineligible_status])
    db.commit()

    result = scan_document_expiries(db, now=NOW, warning_windows=(30, 7, 1), batch_size=20)

    assert result.documents_scanned == 3
    assert result.documents_expired == 2
    assert result.warning_events_enqueued == 1
    assert result.expiry_events_enqueued == 2
    assert result.duplicate_events == 0
    assert expired_a.status == expired_b.status == "expired"
    assert warning_a.status == "needs_review"
    assert far_future.status == "verified"
    assert ineligible_status.status == "rejected"

    events = list(db.scalars(select(OutboxEvent).order_by(OutboxEvent.id)))
    assert len(events) == 3
    assert all(event.status == "pending" and event.endpoint_id is None for event in events)
    assert {event.tenant_id for event in events} == {tenant_a.id, tenant_b.id}
    warning_event = next(event for event in events if event.event_type == DOCUMENT_EXPIRY_WARNING_EVENT)
    warning_payload = json.loads(warning_event.payload_json)
    assert warning_event.tenant_id == tenant_a.id
    assert warning_payload["document_id"] == warning_a.public_id
    assert warning_payload["warning_window_days"] == 7
    assert warning_event.aggregate_id.startswith(f"{warning_a.id}@expiry:")
    assert warning_event.aggregate_id.endswith(f"@w:{7 * 86_400}")
    assert sum(event.event_type == DOCUMENT_EXPIRED_EVENT for event in events) == 2

    # Already-alerted current windows are excluded before LIMIT, while status
    # transitions keep due documents out of subsequent scans.
    replay = scan_document_expiries(db, now=NOW, warning_windows=(30, 7, 1), batch_size=20)
    assert replay.documents_scanned == 0
    assert replay.events_enqueued == 0
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 3

    # Entering a more urgent configured window creates exactly one new occurrence.
    urgent = scan_document_expiries(
        db,
        now=NOW + timedelta(days=4),
        warning_windows=(30, 7, 1),
        batch_size=20,
    )
    assert urgent.warning_events_enqueued == 1
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 4

    # Recovering a stale source status does not duplicate its deterministic event.
    expired_a.status = "verified"
    db.commit()
    recovered = scan_document_expiries(db, now=NOW, warning_windows=(30, 7, 1))
    assert recovered.documents_expired == 1
    assert recovered.expiry_events_enqueued == 0
    assert recovered.duplicate_events == 1
    assert expired_a.status == "expired"
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 4


def test_document_warning_batches_progress_past_prior_alerts(db: Session) -> None:
    _, company = _tenant_and_company(db, "warning-batch")
    documents = [
        CompanyDocument(
            company_id=company.id,
            document_type=f"Certificate {number}",
            file_name=f"certificate-{number}.pdf",
            expires_at=NOW + timedelta(days=5),
            status="verified",
        )
        for number in range(2)
    ]
    db.add_all(documents)
    db.commit()

    first = scan_document_expiries(db, now=NOW, warning_windows=(7,), batch_size=1)
    second = scan_document_expiries(db, now=NOW, warning_windows=(7,), batch_size=1)
    exhausted = scan_document_expiries(db, now=NOW, warning_windows=(7,), batch_size=1)

    assert (first.warning_events_enqueued, second.warning_events_enqueued) == (1, 1)
    assert exhausted.documents_scanned == 0
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 2


def test_renewed_document_can_alert_again_in_the_same_warning_window(db: Session) -> None:
    _, company = _tenant_and_company(db, "renewed-document")
    document = CompanyDocument(
        company_id=company.id,
        document_type="ISO 27001",
        file_name="iso.pdf",
        expires_at=NOW + timedelta(days=5),
        status="verified",
    )
    db.add(document)
    db.commit()

    first = scan_document_expiries(db, now=NOW, warning_windows=(7,))
    first_event = db.scalar(
        select(OutboxEvent).where(OutboxEvent.event_type == DOCUMENT_EXPIRY_WARNING_EVENT)
    )
    assert first.warning_events_enqueued == 1

    document.expires_at = NOW + timedelta(days=6, hours=1)
    db.commit()
    renewed = scan_document_expiries(db, now=NOW, warning_windows=(7,))
    replay = scan_document_expiries(db, now=NOW, warning_windows=(7,))

    events = list(
        db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.event_type == DOCUMENT_EXPIRY_WARNING_EVENT)
            .order_by(OutboxEvent.id)
        )
    )
    assert renewed.warning_events_enqueued == 1
    assert replay.documents_scanned == 0
    assert len(events) == 2
    assert events[0].aggregate_id == first_event.aggregate_id
    assert events[0].aggregate_id != events[1].aggregate_id
    assert {json.loads(event.payload_json)["expires_at"] for event in events} == {
        "2026-07-15T12:00:00.000000Z",
        "2026-07-16T13:00:00.000000Z",
    }


def test_due_reminders_dispatch_in_bounded_tenant_batches_and_reconcile_retries(db: Session) -> None:
    tenant_a, _ = _tenant_and_company(db, "reminder-a")
    tenant_b, _ = _tenant_and_company(db, "reminder-b")
    workspace_a = _workspace(db, tenant_a, "reminder-a")
    workspace_b = _workspace(db, tenant_b, "reminder-b")
    due_a = BidReminder(
        workspace_id=workspace_a.id,
        message="Submit the final eligibility pack",
        scheduled_for=NOW - timedelta(hours=2),
        created_by="owner@example.com",
    )
    second_due_a = BidReminder(
        workspace_id=workspace_a.id,
        message="Check the commercial annexure",
        scheduled_for=NOW - timedelta(hours=1),
        created_by="owner@example.com",
    )
    due_b = BidReminder(
        workspace_id=workspace_b.id,
        message="Tenant B reminder",
        scheduled_for=NOW - timedelta(minutes=30),
        created_by="owner@example.com",
    )
    future = BidReminder(
        workspace_id=workspace_a.id,
        message="Not due yet",
        scheduled_for=NOW + timedelta(hours=1),
        created_by="owner@example.com",
    )
    db.add_all([due_a, second_due_a, due_b, future])
    db.commit()

    first = dispatch_due_bid_reminders(
        db,
        now=NOW.astimezone(INDIA),
        tenant_id=tenant_a.id,
        batch_size=1,
    )
    second = dispatch_due_bid_reminders(db, now=NOW, tenant_id=tenant_a.id, batch_size=1)
    assert first.reminders_dispatched == second.reminders_dispatched == 1
    assert due_a.status == second_due_a.status == "sent"
    assert _aware(due_a.sent_at) == _aware(second_due_a.sent_at) == NOW
    assert due_b.status == future.status == "scheduled"
    assert due_b.sent_at is future.sent_at is None

    tenant_b_result = dispatch_due_bid_reminders(db, now=NOW, batch_size=10)
    assert tenant_b_result.reminders_dispatched == 1
    assert due_b.status == "sent" and _aware(due_b.sent_at) == NOW
    events = list(db.scalars(select(OutboxEvent).where(OutboxEvent.event_type == BID_REMINDER_DUE_EVENT)))
    assert len(events) == 3
    assert {event.tenant_id for event in events} == {tenant_a.id, tenant_b.id}
    assert all(event.status == "pending" and event.delivered_at is None for event in events)
    payload = json.loads(next(event.payload_json for event in events if event.aggregate_id == due_a.public_id))
    assert payload["reminder_id"] == due_a.public_id
    assert payload["workspace_id"] == workspace_a.public_id

    # A stale scheduled status is repaired, but the already-created outbox event
    # remains unique because its public ID is derived from the reminder identity.
    due_a.status = "scheduled"
    due_a.sent_at = None
    db.commit()
    retried = dispatch_due_bid_reminders(db, now=NOW, tenant_id=tenant_a.id)
    assert retried.reminders_dispatched == 1
    assert retried.events_enqueued == 0
    assert retried.duplicate_events == 1
    assert due_a.status == "sent" and _aware(due_a.sent_at) == NOW
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 3


def test_overdue_review_sla_alerts_are_bounded_tenant_safe_and_nonduplicating(db: Session) -> None:
    tenant_a, _ = _tenant_and_company(db, "review-a")
    tenant_b, _ = _tenant_and_company(db, "review-b")
    workspace_a = _workspace(db, tenant_a, "review-a")
    workspace_b = _workspace(db, tenant_b, "review-b")
    overdue_a = ReviewQueueItem(
        workspace_id=workspace_a.id,
        reason="Validate turnover evidence",
        priority="P0",
        assigned_to="reviewer@example.com",
        sla_due_at=NOW - timedelta(hours=2),
    )
    second_overdue_a = ReviewQueueItem(
        workspace_id=workspace_a.id,
        reason="Validate EMD exemption",
        sla_due_at=NOW - timedelta(hours=1),
    )
    overdue_b = ReviewQueueItem(
        workspace_id=workspace_b.id,
        reason="Tenant B review",
        sla_due_at=NOW - timedelta(minutes=30),
    )
    future = ReviewQueueItem(
        workspace_id=workspace_a.id,
        reason="Future review",
        sla_due_at=NOW + timedelta(hours=1),
    )
    resolved = ReviewQueueItem(
        workspace_id=workspace_a.id,
        reason="Already resolved",
        status="resolved",
        resolved_at=NOW - timedelta(hours=1),
        sla_due_at=NOW - timedelta(days=1),
    )
    db.add_all([overdue_a, second_overdue_a, overdue_b, future, resolved])
    db.commit()

    first = enqueue_overdue_review_sla_alerts(db, now=NOW, tenant_id=tenant_a.id, batch_size=1)
    second = enqueue_overdue_review_sla_alerts(db, now=NOW, tenant_id=tenant_a.id, batch_size=1)
    exhausted_a = enqueue_overdue_review_sla_alerts(db, now=NOW, tenant_id=tenant_a.id, batch_size=1)
    assert (first.events_enqueued, second.events_enqueued) == (1, 1)
    assert exhausted_a.reviews_scanned == 0

    other_tenant = enqueue_overdue_review_sla_alerts(db, now=NOW, batch_size=10)
    replay = enqueue_overdue_review_sla_alerts(db, now=NOW, batch_size=10)
    assert other_tenant.events_enqueued == 1
    assert replay.reviews_scanned == 0

    events = list(db.scalars(select(OutboxEvent).where(OutboxEvent.event_type == REVIEW_SLA_OVERDUE_EVENT)))
    assert len(events) == 3
    assert {event.tenant_id for event in events} == {tenant_a.id, tenant_b.id}
    payload = next(
        json.loads(event.payload_json)
        for event in events
        if json.loads(event.payload_json)["review_id"] == overdue_a.public_id
    )
    assert payload["review_id"] == overdue_a.public_id
    assert payload["workspace_id"] == workspace_a.public_id
    assert payload["sla_due_at"].endswith("Z")


def test_changed_review_sla_creates_a_new_overdue_occurrence(db: Session) -> None:
    tenant, _ = _tenant_and_company(db, "review-reopened")
    workspace = _workspace(db, tenant, "review-reopened")
    review = ReviewQueueItem(
        workspace_id=workspace.id,
        reason="Recheck revised evidence",
        sla_due_at=NOW - timedelta(hours=2),
    )
    db.add(review)
    db.commit()

    first = enqueue_overdue_review_sla_alerts(db, now=NOW)
    review.sla_due_at = NOW - timedelta(minutes=30)
    db.commit()
    revised = enqueue_overdue_review_sla_alerts(db, now=NOW)
    replay = enqueue_overdue_review_sla_alerts(db, now=NOW)

    events = list(
        db.scalars(select(OutboxEvent).where(OutboxEvent.event_type == REVIEW_SLA_OVERDUE_EVENT))
    )
    assert first.events_enqueued == revised.events_enqueued == 1
    assert replay.reviews_scanned == 0
    assert len(events) == 2
    assert events[0].aggregate_id != events[1].aggregate_id


def test_offset_deadlines_are_normalized_before_sqlite_persistence(db: Session) -> None:
    tenant, company = _tenant_and_company(db, "offsets")
    workspace = _workspace(db, tenant, "offsets")
    due_in_india = datetime(2026, 7, 10, 17, 15, tzinfo=INDIA)  # 11:45 UTC
    future_in_india = datetime(2026, 7, 10, 18, 30, tzinfo=INDIA)  # 13:00 UTC
    document = CompanyDocument(
        company_id=company.id,
        document_type="Offset certificate",
        file_name="offset.pdf",
        expires_at=due_in_india,
        status="verified",
    )
    reminder = BidReminder(
        workspace_id=workspace.id,
        message="Offset reminder",
        scheduled_for=due_in_india,
        created_by="owner@example.com",
    )
    future_reminder = BidReminder(
        workspace_id=workspace.id,
        message="Future offset reminder",
        scheduled_for=future_in_india,
        created_by="owner@example.com",
    )
    review = ReviewQueueItem(
        workspace_id=workspace.id,
        reason="Offset SLA",
        sla_due_at=due_in_india,
    )
    db.add_all([document, reminder, future_reminder, review])
    assert document.expires_at == reminder.scheduled_for == review.sla_due_at == due_in_india.astimezone(UTC)
    db.commit()
    db.expunge_all()  # Prove correctness after SQLite has removed tzinfo.

    documents = scan_document_expiries(db, now=NOW, warning_windows=())
    reminders = dispatch_due_bid_reminders(db, now=NOW)
    reviews = enqueue_overdue_review_sla_alerts(db, now=NOW)

    assert documents.documents_expired == 1
    assert reminders.reminders_dispatched == 1
    assert reviews.events_enqueued == 1
    persisted_future = db.scalar(select(BidReminder).where(BidReminder.message == "Future offset reminder"))
    assert persisted_future.status == "scheduled"
    assert persisted_future.sent_at is None


def test_sqlite_workers_serialize_concurrent_reminder_claims(tmp_path) -> None:
    engine = create_engine(
        f"sqlite+pysqlite:///{tmp_path / 'automation-workers.db'}",
        connect_args={"check_same_thread": False, "timeout": 5},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as seed:
        tenant, _ = _tenant_and_company(seed, "concurrent")
        workspace = _workspace(seed, tenant, "concurrent")
        seed.add(
            BidReminder(
                workspace_id=workspace.id,
                message="Claim me once",
                scheduled_for=NOW - timedelta(minutes=1),
                created_by="owner@example.com",
            )
        )
        seed.commit()

    barrier = Barrier(2)

    def run_worker() -> tuple[int, int]:
        with factory() as worker:
            barrier.wait(timeout=5)
            result = dispatch_due_bid_reminders(worker, now=NOW)
            return result.reminders_dispatched, result.events_enqueued

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: run_worker(), range(2)))

    with factory() as verify:
        reminder = verify.scalar(select(BidReminder).where(BidReminder.message == "Claim me once"))
        event_count = verify.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == BID_REMINDER_DUE_EVENT)
        )
        assert sorted(results) == [(0, 0), (1, 1)]
        assert reminder.status == "sent"
        assert event_count == 1
    engine.dispose()


def test_automation_rejects_unbounded_or_naive_inputs(db: Session) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        dispatch_due_bid_reminders(db, now=datetime(2026, 7, 10, 12, 0))
    with pytest.raises(ValueError, match="batch_size"):
        enqueue_overdue_review_sla_alerts(db, now=NOW, batch_size=0)
    with pytest.raises(ValueError, match="batch_size"):
        scan_document_expiries(db, now=NOW, batch_size=501)
    with pytest.raises(ValueError, match="positive"):
        scan_document_expiries(db, now=NOW, warning_windows=(0,))
