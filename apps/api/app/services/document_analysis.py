from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import DocumentAnalysis, OutboxEvent, StoredObject, UsageEvent
from app.services.document_intelligence import (
    Citation,
    DocumentIntelligenceError,
    DocumentIntelligenceResult,
    extract_document_intelligence,
)
from app.services.enterprise_storage import EnterpriseStorageRuntime, read_secure_object
from app.services.immutable_audit import canonical_json
from app.services.billing_catalog import meter_unit_price
from app.services.persistent_audit import append_audit_event
from app.services.tenancy import ownership_scope


def utcnow() -> datetime:
    return datetime.now(UTC)


def citation_payload(citation: Citation) -> dict[str, object]:
    return {
        "source_document": citation.source_document,
        "page_number": citation.page_number,
        "sheet_name": citation.sheet_name,
        "row_start": citation.row_start,
        "row_end": citation.row_end,
        "table_index": citation.table_index,
        "paragraph_index": citation.paragraph_index,
        "extraction_method": citation.extraction_method,
        "approximate_page": citation.approximate_page,
        "reference": citation.reference,
    }


def intelligence_payload(result: DocumentIntelligenceResult) -> dict[str, object]:
    artifacts: list[dict[str, object]] = []
    for artifact in result.artifacts:
        artifacts.append(
            {
                "source_document": artifact.source_document,
                "detected_format": artifact.detected_format,
                "media_type": artifact.media_type,
                "sha256": artifact.sha256,
                "ocr_used": artifact.ocr_used,
                "warnings": list(artifact.warnings),
                "blocks": [
                    {
                        "text": block.text,
                        "kind": block.kind,
                        "confidence": block.confidence,
                        "citation": citation_payload(block.citation),
                    }
                    for block in artifact.blocks
                ],
                "tables": [
                    {
                        "title": table.title,
                        "headers": list(table.headers),
                        "rows": [list(row) for row in table.rows],
                        "citation": citation_payload(table.citation),
                    }
                    for table in artifact.tables
                ],
            }
        )
    clauses: list[dict[str, object]] = []
    for clause in result.clauses:
        clauses.append(
            {
                "clause_id": clause.clause_id,
                "requirement_type": clause.requirement_type,
                "label": clause.label,
                "canonical_document": clause.canonical_document,
                "source_text": clause.source_text,
                "citation": citation_payload(clause.citation),
                "severity": clause.severity,
                "modality": clause.modality,
                "confidence": clause.confidence,
                "thresholds": [
                    {
                        "amount_inr": threshold.amount_inr,
                        "comparator": threshold.comparator,
                        "raw_text": threshold.raw_text,
                        "currency": threshold.currency,
                    }
                    for threshold in clause.thresholds
                ],
                "periods": [
                    {
                        "kind": period.kind,
                        "raw_text": period.raw_text,
                        "count": period.count,
                        "unit": period.unit,
                        "fiscal_years": [list(years) for years in period.fiscal_years],
                        "start_date": period.start_date,
                        "end_date": period.end_date,
                    }
                    for period in clause.periods
                ],
                "evidence_needed": list(clause.evidence_needed),
                "requires_human_review": clause.requires_human_review,
            }
        )
    pages = sorted(
        {
            (block.citation.source_document, block.citation.page_number)
            for block in result.blocks
            if block.citation.page_number is not None
        }
    )
    return {
        "engine_version": result.engine_version,
        "elapsed_ms": result.elapsed_ms,
        "page_count": len(pages),
        "table_count": len(result.tables),
        "clause_count": len(result.clauses),
        "artifacts": artifacts,
        "clauses": clauses,
        "warnings": list(result.warnings),
        "review_required": any(clause.requires_human_review for clause in result.clauses),
    }


def analyze_stored_object(
    db: Session,
    *,
    runtime: EnterpriseStorageRuntime,
    stored: StoredObject,
    tenant_id: int,
    partner_account_id: int | None,
    request_id: str,
    plan_code: str = "pilot",
    actor: str = "system",
) -> tuple[DocumentAnalysis, dict[str, object]]:
    if stored.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Stored object not found.")
    analysis = DocumentAnalysis(
        tenant_id=tenant_id,
        partner_account_id=partner_account_id,
        stored_object_id=stored.id,
        status="processing",
        started_at=utcnow(),
    )
    db.add(analysis)
    db.flush()
    try:
        content = read_secure_object(runtime, stored)
        result = extract_document_intelligence(stored.original_name, content, media_type=stored.media_type)
        payload = intelligence_payload(result)
        analysis.status = "completed"
        analysis.extraction_version = result.engine_version
        analysis.page_count = int(payload["page_count"])
        analysis.clause_count = int(payload["clause_count"])
        analysis.table_count = int(payload["table_count"])
        analysis.output_json = canonical_json(payload)
        analysis.completed_at = utcnow()
        db.add(
            UsageEvent(
                tenant_id=tenant_id,
                partner_account_id=partner_account_id,
                ownership_scope=ownership_scope(partner_account_id),
                request_id=request_id[:100],
                meter="document_page",
                quantity=max(1, analysis.page_count),
                unit_price_paise=meter_unit_price(plan_code, "document_page"),
                metadata_json=canonical_json(
                    {
                        "analysis_id": analysis.public_id,
                        "format": result.artifacts[0].detected_format if result.artifacts else "unknown",
                    }
                ),
            )
        )
        db.add(
            OutboxEvent(
                tenant_id=tenant_id,
                partner_account_id=partner_account_id,
                event_type="document.analyzed",
                aggregate_type="document_analysis",
                aggregate_id=analysis.public_id,
                payload_json=canonical_json(
                    {
                        "analysis_id": analysis.public_id,
                        "object_id": stored.public_id,
                        "page_count": analysis.page_count,
                        "clause_count": analysis.clause_count,
                        "review_required": bool(payload["review_required"]),
                    }
                ),
            )
        )
        append_audit_event(
            db,
            tenant_id=tenant_id,
            actor=actor,
            action="document.analyzed",
            resource_type="document_analysis",
            resource_id=analysis.public_id,
            metadata={
                "object_id": stored.public_id,
                "page_count": analysis.page_count,
                "clause_count": analysis.clause_count,
                "review_required": bool(payload["review_required"]),
            },
        )
    except HTTPException as exc:
        analysis.status = "quarantined" if exc.status_code == 423 else "failed"
        analysis.error_code = "object_unavailable"
        analysis.error_detail = str(exc.detail)[:2000]
        analysis.completed_at = utcnow()
        db.commit()
        raise
    except DocumentIntelligenceError as exc:
        analysis.status = "failed"
        analysis.error_code = type(exc).__name__
        analysis.error_detail = str(exc)[:2000]
        analysis.completed_at = utcnow()
        db.commit()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    db.commit()
    db.refresh(analysis)
    return analysis, payload


def analysis_payload_from_record(record: DocumentAnalysis) -> dict[str, object]:
    try:
        output = json.loads(record.output_json or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="Stored analysis output is corrupt.") from exc
    if not isinstance(output, dict):
        raise HTTPException(status_code=500, detail="Stored analysis output is corrupt.")
    return {
        "public_id": record.public_id,
        "stored_object_id": record.stored_object_id,
        "status": record.status,
        "extraction_version": record.extraction_version,
        "page_count": record.page_count,
        "clause_count": record.clause_count,
        "table_count": record.table_count,
        "output": output,
        "error_code": record.error_code,
        "created_at": record.created_at,
        "completed_at": record.completed_at,
    }


__all__ = [
    "analysis_payload_from_record",
    "analyze_stored_object",
    "citation_payload",
    "intelligence_payload",
]
