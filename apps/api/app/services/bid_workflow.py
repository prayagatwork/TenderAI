from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AnalysisSnapshot,
    BidApproval,
    BidComment,
    BidReminder,
    BidTask,
    BidWorkspace,
    Company,
    OutboxEvent,
    ReviewQueueItem,
)
from app.schemas.enterprise import (
    ApprovalCreate,
    CommentCreate,
    ReminderCreate,
    ReviewCreate,
    ReviewResolve,
    TaskCreate,
    TaskUpdate,
    WorkspaceCreate,
    WorkspaceUpdate,
)
from app.services.persistent_audit import append_audit_event
from app.services.tenancy import ownership_scope


WORKSPACE_TRANSITIONS = {
    "draft": {"in_review", "archived"},
    "in_review": {"draft", "approved", "archived"},
    "approved": {"in_review", "ready_for_handoff", "archived"},
    "ready_for_handoff": {"in_review", "submitted", "archived"},
    "submitted": {"won", "lost", "archived"},
    "won": {"archived"},
    "lost": {"archived"},
    "archived": set(),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


def workspace_for_tenant(
    db: Session,
    tenant_id: int,
    public_id: str,
    partner_account_id: int | None = None,
) -> BidWorkspace:
    statement = select(BidWorkspace).where(
        BidWorkspace.public_id == public_id,
        BidWorkspace.tenant_id == tenant_id,
    )
    if partner_account_id is not None:
        statement = statement.where(BidWorkspace.partner_account_id == partner_account_id)
    workspace = db.scalar(statement)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid workspace not found.")
    return workspace


def task_for_workspace(db: Session, workspace: BidWorkspace, public_id: str) -> BidTask:
    task = db.scalar(
        select(BidTask).where(BidTask.public_id == public_id, BidTask.workspace_id == workspace.id)
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bid task not found.")
    return task


def snapshot_for_tenant(
    db: Session,
    tenant_id: int,
    public_id: str,
    partner_account_id: int | None = None,
) -> AnalysisSnapshot | None:
    if not public_id:
        return None
    statement = select(AnalysisSnapshot).where(
        AnalysisSnapshot.public_id == public_id,
        AnalysisSnapshot.tenant_id == tenant_id,
    )
    if partner_account_id is not None:
        statement = statement.where(AnalysisSnapshot.partner_account_id == partner_account_id)
    snapshot = db.scalar(statement)
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis snapshot not found.")
    return snapshot


def validate_company_tenant(db: Session, tenant_id: int, company_id: int | None) -> None:
    if company_id is None:
        return
    company = db.scalar(select(Company).where(Company.id == company_id, Company.tenant_id == tenant_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found in this tenant.")


def queue_workspace_event(db: Session, workspace: BidWorkspace, event_type: str, payload: dict) -> None:
    db.add(
        OutboxEvent(
            tenant_id=workspace.tenant_id,
            partner_account_id=workspace.partner_account_id,
            event_type=event_type,
            aggregate_type="bid_workspace",
            aggregate_id=workspace.public_id,
            payload_json=json.dumps(payload, sort_keys=True, separators=(",", ":")),
        )
    )


def seed_tasks_from_snapshot(db: Session, workspace: BidWorkspace, snapshot: AnalysisSnapshot, actor: str) -> None:
    try:
        response = json.loads(snapshot.response_json)
    except json.JSONDecodeError:
        return
    seen: set[str] = set()
    for item in response.get("bid_plan", [])[:100]:
        requirement_id = str(item.get("step_id") or item.get("requirement_id") or "")[:100]
        title = str(item.get("action") or "Review bid requirement").strip()[:500]
        key = f"{requirement_id}:{title}"
        if not title or key in seen:
            continue
        seen.add(key)
        status_value = str(item.get("status") or "open")
        status_map = {"ready": "completed", "needs_review": "ready_for_review", "blocked": "blocked"}
        db.add(
            BidTask(
                workspace_id=workspace.id,
                requirement_id=requirement_id,
                title=title,
                description=str(item.get("reason") or "")[:8000],
                owner=str(item.get("owner") or "Unassigned")[:200],
                priority=str(item.get("priority") or "P1") if str(item.get("priority")) in {"P0", "P1", "P2"} else "P1",
                status=status_map.get(status_value, "open"),
                completed_at=utcnow() if status_map.get(status_value) == "completed" else None,
                created_by=actor,
            )
        )


def create_workspace(
    db: Session,
    tenant_id: int,
    actor: str,
    payload: WorkspaceCreate,
    partner_account_id: int | None = None,
) -> BidWorkspace:
    validate_company_tenant(db, tenant_id, payload.company_id)
    duplicate = db.scalar(
        select(BidWorkspace).where(
            BidWorkspace.tenant_id == tenant_id,
            BidWorkspace.external_reference == payload.external_reference,
            BidWorkspace.ownership_scope == ownership_scope(partner_account_id),
        )
    )
    if duplicate is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Workspace external_reference already exists.")
    snapshot = snapshot_for_tenant(db, tenant_id, payload.snapshot_public_id, partner_account_id)
    workspace = BidWorkspace(
        tenant_id=tenant_id,
        partner_account_id=partner_account_id,
        ownership_scope=ownership_scope(partner_account_id),
        tender_id=payload.tender_id,
        company_id=payload.company_id,
        analysis_snapshot_id=snapshot.id if snapshot else None,
        external_reference=payload.external_reference,
        title=payload.title,
        status="draft",
        submission_deadline=payload.submission_deadline,
        review_sla_due_at=payload.review_sla_due_at,
        created_by=actor,
        updated_by=actor,
    )
    db.add(workspace)
    db.flush()
    if snapshot:
        seed_tasks_from_snapshot(db, workspace, snapshot, actor)
    queue_workspace_event(db, workspace, "workspace.created", {"workspace_id": workspace.public_id})
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="workspace.created",
        resource_type="bid_workspace",
        resource_id=workspace.public_id,
        metadata={"external_reference": workspace.external_reference, "status": workspace.status},
    )
    db.commit()
    db.refresh(workspace)
    return workspace


def update_workspace(
    db: Session,
    workspace: BidWorkspace,
    actor: str,
    payload: WorkspaceUpdate,
) -> BidWorkspace:
    changes = payload.model_dump(exclude_unset=True)
    requested_status = changes.pop("status", None)
    if requested_status and requested_status != workspace.status:
        allowed = WORKSPACE_TRANSITIONS.get(workspace.status, set())
        if requested_status not in allowed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invalid workspace transition: {workspace.status} -> {requested_status}.",
            )
        workspace.status = requested_status
    for field, value in changes.items():
        setattr(workspace, field, value)
    workspace.updated_by = actor
    queue_workspace_event(
        db,
        workspace,
        "workspace.updated",
        {"workspace_id": workspace.public_id, "status": workspace.status},
    )
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="workspace.updated",
        resource_type="bid_workspace",
        resource_id=workspace.public_id,
        metadata={"status": workspace.status, "changed_fields": sorted(payload.model_fields_set)},
    )
    db.commit()
    db.refresh(workspace)
    return workspace


def create_task(db: Session, workspace: BidWorkspace, actor: str, payload: TaskCreate) -> BidTask:
    task = BidTask(workspace_id=workspace.id, created_by=actor, **payload.model_dump())
    db.add(task)
    db.flush()
    queue_workspace_event(
        db,
        workspace,
        "task.created",
        {"workspace_id": workspace.public_id, "task_id": task.public_id, "priority": task.priority},
    )
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="task.created",
        resource_type="bid_task",
        resource_id=task.public_id,
        metadata={"workspace_id": workspace.public_id, "priority": task.priority},
    )
    db.commit()
    db.refresh(task)
    return task


def update_task(db: Session, workspace: BidWorkspace, task: BidTask, actor: str, payload: TaskUpdate) -> BidTask:
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(task, field, value)
    if changes.get("status") == "completed" and task.completed_at is None:
        task.completed_at = utcnow()
    elif changes.get("status") and changes.get("status") != "completed":
        task.completed_at = None
    queue_workspace_event(
        db,
        workspace,
        "task.updated",
        {"workspace_id": workspace.public_id, "task_id": task.public_id, "status": task.status},
    )
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="task.updated",
        resource_type="bid_task",
        resource_id=task.public_id,
        metadata={"workspace_id": workspace.public_id, "status": task.status},
    )
    db.commit()
    db.refresh(task)
    return task


def create_comment(db: Session, workspace: BidWorkspace, actor: str, payload: CommentCreate) -> BidComment:
    task = task_for_workspace(db, workspace, payload.task_public_id) if payload.task_public_id else None
    comment = BidComment(
        workspace_id=workspace.id,
        task_id=task.id if task else None,
        body=payload.body,
        author=actor,
    )
    db.add(comment)
    db.flush()
    queue_workspace_event(db, workspace, "comment.created", {"workspace_id": workspace.public_id})
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="comment.created",
        resource_type="bid_comment",
        resource_id=comment.public_id,
        metadata={"workspace_id": workspace.public_id, "task_id": payload.task_public_id},
    )
    db.commit()
    db.refresh(comment)
    return comment


def create_approval(db: Session, workspace: BidWorkspace, actor: str, payload: ApprovalCreate) -> BidApproval:
    task = task_for_workspace(db, workspace, payload.task_public_id) if payload.task_public_id else None
    approval = BidApproval(
        workspace_id=workspace.id,
        task_id=task.id if task else None,
        stage=payload.stage,
        decision=payload.decision,
        comment=payload.comment,
        actor=actor,
    )
    db.add(approval)
    db.flush()
    queue_workspace_event(
        db,
        workspace,
        "approval.recorded",
        {"workspace_id": workspace.public_id, "stage": payload.stage, "decision": payload.decision},
    )
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="approval.recorded",
        resource_type="bid_approval",
        resource_id=approval.public_id,
        metadata={"workspace_id": workspace.public_id, "stage": payload.stage, "decision": payload.decision},
    )
    db.commit()
    db.refresh(approval)
    return approval


def create_reminder(db: Session, workspace: BidWorkspace, actor: str, payload: ReminderCreate) -> BidReminder:
    task = task_for_workspace(db, workspace, payload.task_public_id) if payload.task_public_id else None
    if payload.scheduled_for <= utcnow():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Reminder must be scheduled in the future.")
    reminder = BidReminder(
        workspace_id=workspace.id,
        task_id=task.id if task else None,
        channel=payload.channel,
        destination=payload.destination,
        message=payload.message,
        scheduled_for=payload.scheduled_for,
        created_by=actor,
    )
    db.add(reminder)
    db.flush()
    queue_workspace_event(db, workspace, "reminder.scheduled", {"workspace_id": workspace.public_id})
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="reminder.scheduled",
        resource_type="bid_reminder",
        resource_id=reminder.public_id,
        metadata={"workspace_id": workspace.public_id, "channel": payload.channel},
    )
    db.commit()
    db.refresh(reminder)
    return reminder


def create_review(db: Session, workspace: BidWorkspace, actor: str, payload: ReviewCreate) -> ReviewQueueItem:
    snapshot = snapshot_for_tenant(
        db,
        workspace.tenant_id,
        payload.snapshot_public_id,
        workspace.partner_account_id,
    )
    review = ReviewQueueItem(
        workspace_id=workspace.id,
        snapshot_id=snapshot.id if snapshot else workspace.analysis_snapshot_id,
        reason=payload.reason,
        priority=payload.priority,
        assigned_to=payload.assigned_to,
        sla_due_at=payload.sla_due_at,
    )
    db.add(review)
    db.flush()
    queue_workspace_event(db, workspace, "review.queued", {"workspace_id": workspace.public_id})
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="review.queued",
        resource_type="review_queue_item",
        resource_id=review.public_id,
        metadata={"workspace_id": workspace.public_id, "priority": review.priority},
    )
    db.commit()
    db.refresh(review)
    return review


def resolve_review(
    db: Session,
    workspace: BidWorkspace,
    review_public_id: str,
    actor: str,
    payload: ReviewResolve,
) -> ReviewQueueItem:
    review = db.scalar(
        select(ReviewQueueItem).where(
            ReviewQueueItem.public_id == review_public_id,
            ReviewQueueItem.workspace_id == workspace.id,
        )
    )
    if review is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review queue item not found.")
    if review.status in {"resolved", "rejected"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Review queue item is already closed.")
    review.status = payload.status
    review.resolution = payload.resolution
    review.resolved_at = utcnow()
    queue_workspace_event(
        db,
        workspace,
        "review.resolved",
        {"workspace_id": workspace.public_id, "review_id": review.public_id, "status": review.status},
    )
    append_audit_event(
        db,
        tenant_id=workspace.tenant_id,
        actor=actor,
        action="review.resolved",
        resource_type="review_queue_item",
        resource_id=review.public_id,
        metadata={"workspace_id": workspace.public_id, "status": review.status},
    )
    db.commit()
    db.refresh(review)
    return review


def workspace_detail(db: Session, workspace: BidWorkspace) -> dict:
    return {
        "public_id": workspace.public_id,
        "external_reference": workspace.external_reference,
        "title": workspace.title,
        "status": workspace.status,
        "tender_id": workspace.tender_id,
        "company_id": workspace.company_id,
        "submission_deadline": workspace.submission_deadline,
        "review_sla_due_at": workspace.review_sla_due_at,
        "created_by": workspace.created_by,
        "updated_by": workspace.updated_by,
        "created_at": workspace.created_at,
        "updated_at": workspace.updated_at,
        "tasks": list(db.scalars(select(BidTask).where(BidTask.workspace_id == workspace.id).order_by(BidTask.created_at))),
        "comments": list(db.scalars(select(BidComment).where(BidComment.workspace_id == workspace.id).order_by(BidComment.created_at))),
        "approvals": list(db.scalars(select(BidApproval).where(BidApproval.workspace_id == workspace.id).order_by(BidApproval.decided_at))),
        "reminders": list(db.scalars(select(BidReminder).where(BidReminder.workspace_id == workspace.id).order_by(BidReminder.scheduled_for))),
        "reviews": list(db.scalars(select(ReviewQueueItem).where(ReviewQueueItem.workspace_id == workspace.id).order_by(ReviewQueueItem.created_at))),
    }
