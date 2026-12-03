from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import String, and_, cast, event as sqlalchemy_event, exists, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import BidReminder, BidWorkspace, Company, CompanyDocument, OutboxEvent, ReviewQueueItem
from app.services.persistent_audit import append_audit_event


DOCUMENT_EXPIRY_WARNING_EVENT = "company_document.expiry_warning"
DOCUMENT_EXPIRED_EVENT = "company_document.expired"
BID_REMINDER_DUE_EVENT = "reminder.due"
REVIEW_SLA_OVERDUE_EVENT = "review.sla_overdue"

DEFAULT_DOCUMENT_WARNING_WINDOWS: tuple[int, ...] = (30, 14, 7, 1)
ACTIVE_DOCUMENT_STATUSES = frozenset({"verified", "needs_review"})
ACTIVE_REVIEW_STATUSES = frozenset({"queued"})
MAX_AUTOMATION_BATCH_SIZE = 500
MAX_WARNING_WINDOWS = 32
MAX_WARNING_WINDOW = timedelta(days=3650)


@dataclass(frozen=True, slots=True)
class DocumentExpiryScanResult:
    documents_scanned: int
    documents_expired: int
    warning_events_enqueued: int
    expiry_events_enqueued: int
    duplicate_events: int

    @property
    def events_enqueued(self) -> int:
        return self.warning_events_enqueued + self.expiry_events_enqueued


@dataclass(frozen=True, slots=True)
class ReminderDispatchResult:
    reminders_scanned: int
    reminders_dispatched: int
    events_enqueued: int
    duplicate_events: int


@dataclass(frozen=True, slots=True)
class ReviewSlaAlertResult:
    reviews_scanned: int
    events_enqueued: int
    duplicate_events: int


@dataclass(frozen=True, slots=True)
class _WarningWindow:
    seconds: int

    @property
    def duration(self) -> timedelta:
        return timedelta(seconds=self.seconds)

    @property
    def days(self) -> int | float:
        days = self.seconds / 86_400
        return int(days) if days.is_integer() else days


@dataclass(frozen=True, slots=True)
class _OutboxCandidate:
    tenant_id: int
    partner_account_id: int | None
    event_type: str
    aggregate_type: str
    aggregate_id: str
    idempotency_key: str
    payload_json: str
    public_id: str


@dataclass(frozen=True, slots=True)
class _EnqueueResult:
    inserted_public_ids: frozenset[str]
    duplicates: int


def _utc_now(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return value.astimezone(UTC)


def _as_utc(value: datetime) -> datetime:
    # SQLite drops timezone metadata even for DateTime(timezone=True). All persisted
    # timestamps in this application are UTC, so a naive database value is UTC.
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _normalize_source_timestamp(
    _target: object,
    value: datetime | None,
    _old_value: object,
    _initiator: object,
) -> datetime | None:
    """Normalize worker-owned source deadlines before SQLite drops offsets."""

    if value is None:
        return None
    if not isinstance(value, datetime):
        raise TypeError("automation timestamps must be datetime values")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("automation timestamps must be timezone-aware")
    return value.astimezone(UTC)


# SQLAlchemy's SQLite DateTime binder preserves wall time but discards the UTC
# offset. Normalize the three source timestamps when they are assigned so their
# persisted wall time is UTC. PostgreSQL also benefits from a single UTC contract.
for _source_timestamp_attribute in (
    CompanyDocument.expires_at,
    BidReminder.scheduled_for,
    ReviewQueueItem.sla_due_at,
):
    sqlalchemy_event.listen(
        _source_timestamp_attribute,
        "set",
        _normalize_source_timestamp,
        retval=True,
    )


def _utc_iso(value: datetime) -> str:
    return _as_utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _validate_batch_size(batch_size: int) -> int:
    if isinstance(batch_size, bool) or not isinstance(batch_size, int):
        raise TypeError("batch_size must be an integer")
    if not 1 <= batch_size <= MAX_AUTOMATION_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {MAX_AUTOMATION_BATCH_SIZE}")
    return batch_size


def _validate_tenant_id(tenant_id: int | None) -> int | None:
    if tenant_id is None:
        return None
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) or tenant_id <= 0:
        raise ValueError("tenant_id must be a positive integer")
    return tenant_id


def _validate_commit(commit: bool) -> bool:
    if not isinstance(commit, bool):
        raise TypeError("commit must be a boolean")
    return commit


def _normalize_warning_windows(windows: Sequence[int | timedelta]) -> tuple[_WarningWindow, ...]:
    if isinstance(windows, (str, bytes)):
        raise TypeError("warning_windows must be a sequence of day counts or timedeltas")
    seconds: set[int] = set()
    for value in windows:
        if isinstance(value, bool):
            raise TypeError("warning window values must be integers or timedeltas")
        if isinstance(value, int):
            duration = timedelta(days=value)
        elif isinstance(value, timedelta):
            duration = value
        else:
            raise TypeError("warning window values must be integers or timedeltas")
        total_seconds = duration.total_seconds()
        if total_seconds <= 0 or duration > MAX_WARNING_WINDOW:
            raise ValueError("warning windows must be positive and no greater than 3650 days")
        if not total_seconds.is_integer():
            raise ValueError("warning windows must resolve to whole seconds")
        seconds.add(int(total_seconds))
    if len(seconds) > MAX_WARNING_WINDOWS:
        raise ValueError(f"no more than {MAX_WARNING_WINDOWS} warning windows are allowed")
    return tuple(_WarningWindow(value) for value in sorted(seconds))


def _with_worker_lock(db: Session, statement: Any, model: type[Any]) -> Any:
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        return statement.with_for_update(skip_locked=True, of=model)
    if dialect in {"mysql", "mariadb", "oracle"}:
        return statement.with_for_update(skip_locked=True)
    # SQLite has no row-level FOR UPDATE. Its writer serialization still preserves
    # transaction atomicity, while deterministic event IDs enforce deduplication.
    return statement


def _begin_worker_transaction(db: Session) -> None:
    # SQLite cannot SKIP LOCKED. A dedicated worker Session can instead acquire
    # the writer reservation before reading, keeping this bounded batch atomic.
    if db.get_bind().dialect.name == "sqlite" and not db.in_transaction():
        db.execute(text("BEGIN IMMEDIATE"))


def _event_public_id(tenant_id: int, idempotency_key: str) -> str:
    digest = hashlib.sha256(f"{tenant_id}\x00{idempotency_key}".encode("utf-8")).hexdigest()
    return f"evt_auto_{digest}"


def _candidate(
    *,
    tenant_id: int,
    partner_account_id: int | None = None,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    idempotency_key: str,
    payload: dict[str, Any],
) -> _OutboxCandidate:
    if len(aggregate_type) > 80 or len(aggregate_id) > 100:
        raise ValueError("outbox aggregate identity exceeds the database limit")
    event_payload = {**payload, "idempotency_key": idempotency_key, "schema_version": 1}
    return _OutboxCandidate(
        tenant_id=tenant_id,
        partner_account_id=partner_account_id,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        idempotency_key=idempotency_key,
        payload_json=json.dumps(event_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        public_id=_event_public_id(tenant_id, idempotency_key),
    )


def _enqueue_candidates(db: Session, candidates: Sequence[_OutboxCandidate], now: datetime) -> _EnqueueResult:
    unique_candidates: dict[str, _OutboxCandidate] = {}
    duplicates = 0
    for candidate in candidates:
        previous = unique_candidates.get(candidate.public_id)
        if previous is None:
            unique_candidates[candidate.public_id] = candidate
        elif previous == candidate:
            duplicates += 1
        else:  # A SHA-256 collision or a programming error must fail closed.
            raise RuntimeError("conflicting automation events resolved to the same public ID")

    if not unique_candidates:
        return _EnqueueResult(frozenset(), duplicates)

    existing = {
        event.public_id: event
        for event in db.scalars(
            select(OutboxEvent).where(OutboxEvent.public_id.in_(tuple(unique_candidates)))
        )
    }
    for public_id, event in existing.items():
        if not _stored_event_matches(event, unique_candidates[public_id]):
            raise RuntimeError("an existing outbox event conflicts with an automation event identity")
    inserted: set[str] = set()
    duplicates += len(existing)

    for public_id, candidate in unique_candidates.items():
        if public_id in existing:
            continue
        event = OutboxEvent(
            public_id=public_id,
            tenant_id=candidate.tenant_id,
            partner_account_id=candidate.partner_account_id,
            endpoint_id=None,
            event_type=candidate.event_type,
            aggregate_type=candidate.aggregate_type,
            aggregate_id=candidate.aggregate_id,
            payload_json=candidate.payload_json,
            status="pending",
            attempts=0,
            available_at=now,
            locked_at=None,
            last_error="",
            delivered_at=None,
            created_at=now,
        )
        try:
            # The savepoint turns a concurrent deterministic-public-ID conflict into
            # an idempotent no-op without discarding other work in this batch.
            with db.begin_nested():
                db.add(event)
                db.flush()
        except IntegrityError:
            winner = db.scalar(
                select(OutboxEvent).where(OutboxEvent.public_id == public_id).with_for_update()
            )
            if winner is None or not _stored_event_matches(winner, candidate):
                raise
            duplicates += 1
        else:
            inserted.add(public_id)

    return _EnqueueResult(frozenset(inserted), duplicates)


def _stored_event_matches(event: OutboxEvent, candidate: _OutboxCandidate) -> bool:
    return (
        event.tenant_id == candidate.tenant_id
        and event.partner_account_id == candidate.partner_account_id
        and event.endpoint_id is None
        and event.event_type == candidate.event_type
        and event.aggregate_type == candidate.aggregate_type
        and event.aggregate_id == candidate.aggregate_id
        and event.payload_json == candidate.payload_json
    )


def _finish(db: Session, *, commit: bool) -> None:
    db.flush()
    if commit:
        db.commit()


def _timestamp_token_expression(db: Session, column: Any) -> Any:
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        return func.to_char(func.timezone("UTC", column), "YYYYMMDDHH24MISSUS")
    if dialect in {"mysql", "mariadb"}:
        return func.date_format(column, "%Y%m%d%H%i%s%f")
    if dialect == "oracle":
        return func.to_char(column, "YYYYMMDDHH24MISSFF6")
    # SQLite's DateTime binder writes a stable ISO-like UTC wall time after the
    # assignment normalizer above has removed any non-UTC offset.
    return cast(column, String(32))


def _occurrence_aggregate_expression(
    db: Session,
    *,
    database_id: Any,
    timestamp_column: Any,
    marker: str,
    suffix: str = "",
) -> Any:
    return (
        cast(database_id, String(20))
        .concat(f"@{marker}:")
        .concat(_timestamp_token_expression(db, timestamp_column))
        .concat(suffix)
    )


def _occurrence_aggregate_id(
    *,
    database_id: int,
    timestamp_token: str,
    marker: str,
    suffix: str = "",
) -> str:
    return f"{database_id}@{marker}:{timestamp_token}{suffix}"


def _document_warning_condition(
    db: Session,
    now: datetime,
    window: _WarningWindow,
    lower_seconds: int,
) -> Any:
    aggregate_id = _occurrence_aggregate_expression(
        db,
        database_id=CompanyDocument.id,
        timestamp_column=CompanyDocument.expires_at,
        marker="expiry",
        suffix=f"@w:{window.seconds}",
    )
    already_alerted = exists(
        select(OutboxEvent.id).where(
            OutboxEvent.tenant_id == Company.tenant_id,
            OutboxEvent.event_type == DOCUMENT_EXPIRY_WARNING_EVENT,
            OutboxEvent.aggregate_type == "company_document",
            OutboxEvent.aggregate_id == aggregate_id,
        )
    ).correlate(CompanyDocument, Company)
    return and_(
        CompanyDocument.expires_at > now + timedelta(seconds=lower_seconds),
        CompanyDocument.expires_at <= now + window.duration,
        ~already_alerted,
    )


def scan_document_expiries(
    db: Session,
    *,
    now: datetime | None = None,
    warning_windows: Sequence[int | timedelta] = DEFAULT_DOCUMENT_WARNING_WINDOWS,
    batch_size: int = 100,
    tenant_id: int | None = None,
    commit: bool = True,
) -> DocumentExpiryScanResult:
    """Expire due vault documents and queue one alert per reached warning window.

    Integer warning-window values are interpreted as days. The nearest reached
    window is emitted, so a delayed first run does not flood a tenant with stale
    warnings. The document status change and outbox inserts share one transaction.
    """

    current_time = _utc_now(now)
    limit = _validate_batch_size(batch_size)
    scoped_tenant_id = _validate_tenant_id(tenant_id)
    commit = _validate_commit(commit)
    windows = _normalize_warning_windows(warning_windows)

    try:
        _begin_worker_transaction(db)
        selection_conditions: list[Any] = [CompanyDocument.expires_at <= current_time]
        lower_seconds = 0
        for window in windows:
            selection_conditions.append(
                _document_warning_condition(db, current_time, window, lower_seconds)
            )
            lower_seconds = window.seconds

        expiry_token = _timestamp_token_expression(db, CompanyDocument.expires_at).label("expiry_token")
        statement = (
            select(CompanyDocument, Company.tenant_id, expiry_token)
            .join(Company, Company.id == CompanyDocument.company_id)
            .where(
                CompanyDocument.status.in_(ACTIVE_DOCUMENT_STATUSES),
                CompanyDocument.expires_at.is_not(None),
                or_(*selection_conditions),
            )
            .order_by(CompanyDocument.expires_at, CompanyDocument.id)
            .limit(limit)
        )
        if scoped_tenant_id is not None:
            statement = statement.where(Company.tenant_id == scoped_tenant_id)
        rows = db.execute(_with_worker_lock(db, statement, CompanyDocument)).all()
        rows.sort(key=lambda row: (row[1], row[0].id))

        candidates: list[_OutboxCandidate] = []
        expired_count = 0
        for document, row_tenant_id, row_expiry_token in rows:
            expires_at = _as_utc(document.expires_at)
            expires_iso = _utc_iso(expires_at)
            base_payload = {
                "company_id": document.company_id,
                "document_id": document.public_id,
                "document_type": document.document_type,
                "expires_at": expires_iso,
            }
            if expires_at <= current_time:
                previous_status = document.status
                document.status = "expired"
                expired_count += 1
                append_audit_event(
                    db,
                    tenant_id=row_tenant_id,
                    actor="system:automation",
                    action="vault_document.expired",
                    resource_type="company_document",
                    resource_id=document.public_id,
                    metadata={"previous_status": previous_status, "expires_at": expires_iso},
                    occurred_at=current_time,
                )
                idempotency_key = f"company-document:{document.public_id}:expired:{expires_iso}"
                candidates.append(
                    _candidate(
                        tenant_id=row_tenant_id,
                        event_type=DOCUMENT_EXPIRED_EVENT,
                        aggregate_type="company_document",
                        aggregate_id=document.public_id,
                        idempotency_key=idempotency_key,
                        payload={**base_payload, "previous_status": previous_status, "status": "expired"},
                    )
                )
                continue

            remaining_seconds = (expires_at - current_time).total_seconds()
            reached_window = next((window for window in windows if remaining_seconds <= window.seconds), None)
            if reached_window is None:
                continue
            warning_suffix = f"@w:{reached_window.seconds}"
            idempotency_key = (
                f"company-document:{document.public_id}:expiry-warning:"
                f"{row_expiry_token}:{reached_window.seconds}"
            )
            candidates.append(
                _candidate(
                    tenant_id=row_tenant_id,
                    event_type=DOCUMENT_EXPIRY_WARNING_EVENT,
                    aggregate_type="company_document",
                    aggregate_id=_occurrence_aggregate_id(
                        database_id=document.id,
                        timestamp_token=row_expiry_token,
                        marker="expiry",
                        suffix=warning_suffix,
                    ),
                    idempotency_key=idempotency_key,
                    payload={
                        **base_payload,
                        "status": document.status,
                        "warning_window_days": reached_window.days,
                        "warning_window_seconds": reached_window.seconds,
                    },
                )
            )

        queued = _enqueue_candidates(db, candidates, current_time)
        warning_count = sum(
            candidate.public_id in queued.inserted_public_ids
            for candidate in candidates
            if candidate.event_type == DOCUMENT_EXPIRY_WARNING_EVENT
        )
        expiry_count = sum(
            candidate.public_id in queued.inserted_public_ids
            for candidate in candidates
            if candidate.event_type == DOCUMENT_EXPIRED_EVENT
        )
        _finish(db, commit=commit)
        return DocumentExpiryScanResult(
            documents_scanned=len(rows),
            documents_expired=expired_count,
            warning_events_enqueued=warning_count,
            expiry_events_enqueued=expiry_count,
            duplicate_events=queued.duplicates,
        )
    except Exception:
        if commit:
            db.rollback()
        raise


def dispatch_due_bid_reminders(
    db: Session,
    *,
    now: datetime | None = None,
    batch_size: int = 100,
    tenant_id: int | None = None,
    commit: bool = True,
) -> ReminderDispatchResult:
    """Atomically mark due reminders sent and queue their tenant-bound events."""

    current_time = _utc_now(now)
    limit = _validate_batch_size(batch_size)
    scoped_tenant_id = _validate_tenant_id(tenant_id)
    commit = _validate_commit(commit)
    try:
        _begin_worker_transaction(db)
        statement = (
            select(
                BidReminder,
                BidWorkspace.tenant_id,
                BidWorkspace.public_id,
                BidWorkspace.partner_account_id,
            )
            .join(BidWorkspace, BidWorkspace.id == BidReminder.workspace_id)
            .where(BidReminder.status == "scheduled", BidReminder.scheduled_for <= current_time)
            .order_by(BidReminder.scheduled_for, BidReminder.id)
            .limit(limit)
        )
        if scoped_tenant_id is not None:
            statement = statement.where(BidWorkspace.tenant_id == scoped_tenant_id)
        rows = db.execute(_with_worker_lock(db, statement, BidReminder)).all()
        rows.sort(key=lambda row: (row[1], row[0].id))

        candidates: list[_OutboxCandidate] = []
        for reminder, row_tenant_id, workspace_public_id, row_partner_account_id in rows:
            scheduled_iso = _utc_iso(reminder.scheduled_for)
            idempotency_key = f"bid-reminder:{reminder.public_id}:due"
            candidates.append(
                _candidate(
                    tenant_id=row_tenant_id,
                    partner_account_id=row_partner_account_id,
                    event_type=BID_REMINDER_DUE_EVENT,
                    aggregate_type="bid_reminder",
                    aggregate_id=reminder.public_id,
                    idempotency_key=idempotency_key,
                    payload={
                        "channel": reminder.channel,
                        "destination": reminder.destination,
                        "message": reminder.message,
                        "reminder_id": reminder.public_id,
                        "scheduled_for": scheduled_iso,
                        "task_id": reminder.task_id,
                        "workspace_id": workspace_public_id,
                    },
                )
            )
            reminder.status = "sent"
            reminder.sent_at = current_time
            append_audit_event(
                db,
                tenant_id=row_tenant_id,
                actor="system:automation",
                action="reminder.dispatched",
                resource_type="bid_reminder",
                resource_id=reminder.public_id,
                metadata={"workspace_id": workspace_public_id, "channel": reminder.channel},
                occurred_at=current_time,
            )

        queued = _enqueue_candidates(db, candidates, current_time)
        _finish(db, commit=commit)
        return ReminderDispatchResult(
            reminders_scanned=len(rows),
            reminders_dispatched=len(rows),
            events_enqueued=len(queued.inserted_public_ids),
            duplicate_events=queued.duplicates,
        )
    except Exception:
        if commit:
            db.rollback()
        raise


def enqueue_overdue_review_sla_alerts(
    db: Session,
    *,
    now: datetime | None = None,
    batch_size: int = 100,
    tenant_id: int | None = None,
    commit: bool = True,
) -> ReviewSlaAlertResult:
    """Queue one SLA-overdue alert for each still-open review queue item."""

    current_time = _utc_now(now)
    limit = _validate_batch_size(batch_size)
    scoped_tenant_id = _validate_tenant_id(tenant_id)
    commit = _validate_commit(commit)
    try:
        _begin_worker_transaction(db)
        due_aggregate_id = _occurrence_aggregate_expression(
            db,
            database_id=ReviewQueueItem.id,
            timestamp_column=ReviewQueueItem.sla_due_at,
            marker="due",
        )
        already_alerted = exists(
            select(OutboxEvent.id).where(
                OutboxEvent.tenant_id == BidWorkspace.tenant_id,
                OutboxEvent.event_type == REVIEW_SLA_OVERDUE_EVENT,
                OutboxEvent.aggregate_type == "review_queue_item",
                OutboxEvent.aggregate_id == due_aggregate_id,
            )
        ).correlate(ReviewQueueItem, BidWorkspace)
        due_token = _timestamp_token_expression(db, ReviewQueueItem.sla_due_at).label("due_token")
        statement = (
            select(
                ReviewQueueItem,
                BidWorkspace.tenant_id,
                BidWorkspace.public_id,
                BidWorkspace.partner_account_id,
                due_token,
            )
            .join(BidWorkspace, BidWorkspace.id == ReviewQueueItem.workspace_id)
            .where(
                ReviewQueueItem.status.in_(ACTIVE_REVIEW_STATUSES),
                ReviewQueueItem.sla_due_at.is_not(None),
                ReviewQueueItem.sla_due_at <= current_time,
                ~already_alerted,
            )
            .order_by(ReviewQueueItem.sla_due_at, ReviewQueueItem.id)
            .limit(limit)
        )
        if scoped_tenant_id is not None:
            statement = statement.where(BidWorkspace.tenant_id == scoped_tenant_id)
        rows = db.execute(_with_worker_lock(db, statement, ReviewQueueItem)).all()
        rows.sort(key=lambda row: (row[1], row[0].id))

        candidates: list[_OutboxCandidate] = []
        for review, row_tenant_id, workspace_public_id, row_partner_account_id, row_due_token in rows:
            due_iso = _utc_iso(review.sla_due_at)
            idempotency_key = (
                f"review-queue-item:{review.public_id}:sla-overdue:{row_due_token}"
            )
            candidates.append(
                _candidate(
                    tenant_id=row_tenant_id,
                    partner_account_id=row_partner_account_id,
                    event_type=REVIEW_SLA_OVERDUE_EVENT,
                    aggregate_type="review_queue_item",
                    aggregate_id=_occurrence_aggregate_id(
                        database_id=review.id,
                        timestamp_token=row_due_token,
                        marker="due",
                    ),
                    idempotency_key=idempotency_key,
                    payload={
                        "assigned_to": review.assigned_to,
                        "priority": review.priority,
                        "reason": review.reason,
                        "review_id": review.public_id,
                        "sla_due_at": due_iso,
                        "workspace_id": workspace_public_id,
                    },
                )
            )
            append_audit_event(
                db,
                tenant_id=row_tenant_id,
                actor="system:automation",
                action="review.sla_overdue",
                resource_type="review_queue_item",
                resource_id=review.public_id,
                metadata={"workspace_id": workspace_public_id, "priority": review.priority},
                occurred_at=current_time,
            )

        queued = _enqueue_candidates(db, candidates, current_time)
        _finish(db, commit=commit)
        return ReviewSlaAlertResult(
            reviews_scanned=len(rows),
            events_enqueued=len(queued.inserted_public_ids),
            duplicate_events=queued.duplicates,
        )
    except Exception:
        if commit:
            db.rollback()
        raise
