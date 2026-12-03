"""Build a bounded, source-cited evidence overlay for immutable readiness reports.

The service deliberately consumes persisted ``DocumentAnalysis`` records instead
of re-extracting or inferring requirements from tender metadata.  Callers provide
public analysis IDs and a trusted tenant ID; the database query binds both the
analysis and its source object to that tenant before any payload is returned.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from collections.abc import Iterable, Mapping
from typing import Any, NoReturn

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DocumentAnalysis, StoredObject
from app.services.immutable_audit import AuditPayloadError, canonical_json


EVIDENCE_OVERLAY_VERSION = "enterprise-evidence-v1"
MAX_ANALYSES_PER_OVERLAY = 20
MAX_CLAUSES_PER_ANALYSIS = 1_000
MAX_TOTAL_EVIDENCE_ITEMS = 5_000
MAX_ANALYSIS_OUTPUT_BYTES = 8 * 1024 * 1024
EVIDENCE_HASH_CONTEXT = b"TenderAI enterprise evidence overlay v1\x00"


def _problem(http_status: int, code: str, message: str, **context: object) -> NoReturn:
    detail: dict[str, object] = {"code": code, "message": message}
    detail.update(context)
    raise HTTPException(status_code=http_status, detail=detail)


def _normalize_analysis_ids(values: Iterable[str] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)):
        _problem(
            422,
            "invalid_analysis_ids",
            "analysis_public_ids must be an array of public document-analysis IDs.",
        )
    normalized: list[str] = []
    for index, value in enumerate(values):
        if index >= MAX_ANALYSES_PER_OVERLAY:
            _problem(
                422,
                "analysis_limit_exceeded",
                f"At most {MAX_ANALYSES_PER_OVERLAY} document analyses may be attached.",
                limit=MAX_ANALYSES_PER_OVERLAY,
            )
        if not isinstance(value, str):
            _problem(
                422,
                "invalid_analysis_id",
                "Every document-analysis ID must be a string.",
            )
        clean = value.strip()
        if not clean or len(clean) > 80 or clean != value or any(ord(char) < 33 or ord(char) == 127 for char in clean):
            _problem(
                422,
                "invalid_analysis_id",
                "A document-analysis ID is empty or malformed.",
            )
        normalized.append(clean)
    return sorted(set(normalized))


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _invalid_payload(record: DocumentAnalysis, reason: str) -> NoReturn:
    _problem(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "document_analysis_payload_invalid",
        "A completed document analysis contains an invalid persisted payload.",
        analysis_id=record.public_id,
        reason=reason,
    )


def _load_output(record: DocumentAnalysis) -> tuple[dict[str, Any], str]:
    raw = record.output_json or "{}"
    if len(raw.encode("utf-8")) > MAX_ANALYSIS_OUTPUT_BYTES:
        _invalid_payload(record, "payload_limit_exceeded")
    try:
        payload = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except (json.JSONDecodeError, UnicodeError, ValueError):
        _invalid_payload(record, "invalid_json")
    if not isinstance(payload, dict):
        _invalid_payload(record, "root_not_object")
    try:
        canonical = canonical_json(payload)
    except (AuditPayloadError, TypeError, ValueError):
        _invalid_payload(record, "non_canonical_value")
    return payload, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _mapping(value: object, record: DocumentAnalysis, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _invalid_payload(record, f"{field}_not_object")
    return value


def _string(value: object, record: DocumentAnalysis, field: str, *, allow_empty: bool = True) -> str:
    if not isinstance(value, str) or (not allow_empty and not value):
        _invalid_payload(record, f"{field}_not_string")
    return value


def _boolean(value: object, record: DocumentAnalysis, field: str) -> bool:
    if not isinstance(value, bool):
        _invalid_payload(record, f"{field}_not_boolean")
    return value


def _optional_positive_int(value: object, record: DocumentAnalysis, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        _invalid_payload(record, f"{field}_not_positive_integer")
    return value


def _confidence(value: object, record: DocumentAnalysis) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _invalid_payload(record, "confidence_not_number")
    result = float(value)
    if not math.isfinite(result) or not 0 <= result <= 1:
        _invalid_payload(record, "confidence_out_of_range")
    return result


def _thresholds(value: object, record: DocumentAnalysis) -> list[dict[str, object]]:
    if value is None:
        return []
    if not isinstance(value, list):
        _invalid_payload(record, "thresholds_not_array")
    normalized: list[dict[str, object]] = []
    for index, raw in enumerate(value):
        threshold = _mapping(raw, record, f"thresholds[{index}]")
        amount = threshold.get("amount_inr")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            _invalid_payload(record, f"thresholds[{index}].amount_inr_not_integer")
        normalized.append(
            {
                "amount_inr": amount,
                "comparator": _string(
                    threshold.get("comparator"), record, f"thresholds[{index}].comparator", allow_empty=False
                ),
                "currency": _string(threshold.get("currency", ""), record, f"thresholds[{index}].currency"),
                "raw_text": _string(threshold.get("raw_text", ""), record, f"thresholds[{index}].raw_text"),
            }
        )
    return sorted(
        normalized,
        key=lambda item: (
            int(item["amount_inr"]),
            str(item["comparator"]),
            str(item["currency"]),
            str(item["raw_text"]),
        ),
    )


def _periods(value: object, record: DocumentAnalysis) -> list[dict[str, object]]:
    if value is None:
        return []
    if not isinstance(value, list):
        _invalid_payload(record, "periods_not_array")
    normalized: list[tuple[str, dict[str, object]]] = []
    for index, raw in enumerate(value):
        period = _mapping(raw, record, f"periods[{index}]")
        try:
            payload = json.loads(canonical_json(period))
        except (AuditPayloadError, TypeError, ValueError):
            _invalid_payload(record, f"periods[{index}]_invalid")
        normalized.append((canonical_json(payload), payload))
    return [payload for _, payload in sorted(normalized, key=lambda item: item[0])]


def _string_list(value: object, record: DocumentAnalysis, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        _invalid_payload(record, f"{field}_not_string_array")
    return sorted(set(value))


def _citation(value: object, record: DocumentAnalysis) -> tuple[dict[str, object], str]:
    citation = _mapping(value, record, "citation")
    page_number = _optional_positive_int(citation.get("page_number"), record, "citation.page_number")
    row_start = _optional_positive_int(citation.get("row_start"), record, "citation.row_start")
    row_end = _optional_positive_int(citation.get("row_end"), record, "citation.row_end")
    table_index = _optional_positive_int(citation.get("table_index"), record, "citation.table_index")
    paragraph_index = _optional_positive_int(
        citation.get("paragraph_index"), record, "citation.paragraph_index"
    )
    if row_start is not None and row_end is not None and row_end < row_start:
        _invalid_payload(record, "citation.row_range_invalid")
    approximate_page = _boolean(citation.get("approximate_page", False), record, "citation.approximate_page")
    payload: dict[str, object] = {
        "source_document": _string(citation.get("source_document", ""), record, "citation.source_document"),
        "page_number": page_number,
        "sheet_name": _string(citation.get("sheet_name", ""), record, "citation.sheet_name"),
        "row_start": row_start,
        "row_end": row_end,
        "table_index": table_index,
        "paragraph_index": paragraph_index,
        "extraction_method": _string(
            citation.get("extraction_method", ""), record, "citation.extraction_method"
        ),
        "approximate_page": approximate_page,
        "reference": _string(citation.get("reference", ""), record, "citation.reference"),
    }
    has_source = bool(payload["source_document"] and payload["reference"])
    has_exact_locator = bool(
        (page_number is not None and not approximate_page)
        or row_start is not None
        or table_index is not None
        or paragraph_index is not None
    )
    if not has_source:
        precision = "missing"
    elif approximate_page:
        precision = "approximate"
    elif has_exact_locator:
        precision = "exact"
    else:
        precision = "document_only"
    return payload, precision


def _clause_evidence(
    *,
    raw: object,
    clause_index: int,
    record: DocumentAnalysis,
    source: StoredObject,
) -> tuple[dict[str, object], list[dict[str, str]]]:
    clause = _mapping(raw, record, f"clauses[{clause_index}]")
    citation, citation_precision = _citation(clause.get("citation", {}), record)
    source_review_required = _boolean(
        clause.get("requires_human_review", False), record, f"clauses[{clause_index}].requires_human_review"
    )
    flags: list[str] = []
    if source_review_required:
        flags.append("engine_requires_human_review")
    if citation_precision == "approximate":
        flags.append("approximate_page_citation")
    elif citation_precision == "document_only":
        flags.append("document_level_citation_only")
    elif citation_precision == "missing":
        flags.append("missing_source_citation")

    evidence = {
        "analysis_id": record.public_id,
        "source_object_id": source.public_id,
        "clause_id": _string(clause.get("clause_id", ""), record, f"clauses[{clause_index}].clause_id"),
        "requirement_type": _string(
            clause.get("requirement_type", ""), record, f"clauses[{clause_index}].requirement_type"
        ),
        "label": _string(clause.get("label", ""), record, f"clauses[{clause_index}].label"),
        "canonical_document": _string(
            clause.get("canonical_document", ""), record, f"clauses[{clause_index}].canonical_document"
        ),
        "source_text": _string(clause.get("source_text", ""), record, f"clauses[{clause_index}].source_text"),
        "severity": _string(clause.get("severity", ""), record, f"clauses[{clause_index}].severity"),
        "modality": _string(clause.get("modality", ""), record, f"clauses[{clause_index}].modality"),
        "confidence": _confidence(clause.get("confidence", 0), record),
        "thresholds": _thresholds(clause.get("thresholds", []), record),
        "periods": _periods(clause.get("periods", []), record),
        "evidence_needed": _string_list(
            clause.get("evidence_needed", []), record, f"clauses[{clause_index}].evidence_needed"
        ),
        "source_requires_human_review": source_review_required,
        "requires_human_review": source_review_required or citation_precision != "exact",
        "review_flags": flags,
        "citation_precision": citation_precision,
        "citation": citation,
    }
    aggregate_flags = [
        {
            "analysis_id": record.public_id,
            "source_object_id": source.public_id,
            "clause_id": str(evidence["clause_id"]),
            "code": code,
        }
        for code in flags
    ]
    return evidence, aggregate_flags


def _evidence_sort_key(item: Mapping[str, object]) -> tuple[str, ...]:
    citation = item["citation"]
    assert isinstance(citation, Mapping)
    return (
        str(item["source_object_id"]),
        str(citation.get("reference", "")),
        str(item["clause_id"]),
        str(item["requirement_type"]),
        str(item["source_text"]),
        canonical_json(dict(item)),
    )


def _finalize_overlay(payload: dict[str, object]) -> dict[str, object]:
    canonical = canonical_json(payload)
    result = dict(payload)
    result["overlay_sha256"] = hashlib.sha256(
        EVIDENCE_HASH_CONTEXT + canonical.encode("utf-8")
    ).hexdigest()
    return result


def empty_enterprise_evidence_overlay() -> dict[str, object]:
    """Return the immutable-response representation for an analysis with no sources."""

    return _finalize_overlay(
        {
            "version": EVIDENCE_OVERLAY_VERSION,
            "status": "no_evidence",
            "grade": "metadata_only",
            "review_required": True,
            "reason": "No completed document analyses were supplied; source-document review is required.",
            "analysis_ids": [],
            "source_object_ids": [],
            "sources": [],
            "evidence": [],
            "evidence_count": 0,
            "cited_evidence_count": 0,
            "exact_citation_count": 0,
            "threshold_count": 0,
            "review_flags": [{"code": "source_documents_required"}],
            "warnings": [],
        }
    )


def build_enterprise_evidence_overlay(
    db: Session,
    *,
    tenant_id: int,
    analysis_public_ids: Iterable[str] | None,
    partner_account_id: int | None = None,
) -> dict[str, object]:
    """Return a deterministic evidence overlay for tenant-authorized analyses.

    Every requested analysis must exist for ``tenant_id``, have a source object
    owned by the same tenant, and be in ``completed`` state.  Missing records are
    reported generically to avoid cross-tenant existence disclosure.  Pending or
    failed records reject the request rather than being represented as evidence.
    """

    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) or tenant_id < 1:
        _problem(422, "invalid_tenant", "tenant_id must be a positive integer.")
    analysis_ids = _normalize_analysis_ids(analysis_public_ids)
    if not analysis_ids:
        return empty_enterprise_evidence_overlay()

    statement = (
        select(DocumentAnalysis, StoredObject)
        .join(StoredObject, StoredObject.id == DocumentAnalysis.stored_object_id)
        .where(
            DocumentAnalysis.tenant_id == tenant_id,
            StoredObject.tenant_id == tenant_id,
            DocumentAnalysis.public_id.in_(analysis_ids),
        )
    )
    if partner_account_id is not None:
        statement = statement.where(DocumentAnalysis.partner_account_id == partner_account_id)
    rows = db.execute(statement).all()
    by_id = {record.public_id: (record, source) for record, source in rows}
    if set(by_id) != set(analysis_ids):
        _problem(
            status.HTTP_404_NOT_FOUND,
            "document_analysis_not_found",
            "One or more document analyses were not found.",
        )

    incomplete = [
        {
            "analysis_id": analysis_id,
            "status": str(by_id[analysis_id][0].status),
            "error_code": str(by_id[analysis_id][0].error_code or ""),
        }
        for analysis_id in analysis_ids
        if by_id[analysis_id][0].status != "completed"
    ]
    if incomplete:
        has_failed = any(item["status"] in {"failed", "quarantined"} for item in incomplete)
        _problem(
            status.HTTP_409_CONFLICT,
            "document_analysis_failed" if has_failed else "document_analysis_not_completed",
            "Every requested document analysis must be completed before readiness is frozen.",
            analyses=incomplete,
        )

    sources: list[dict[str, object]] = []
    evidence: list[dict[str, object]] = []
    review_flags: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    for analysis_id in analysis_ids:
        record, source = by_id[analysis_id]
        output, output_sha256 = _load_output(record)
        clauses = output.get("clauses", [])
        if not isinstance(clauses, list):
            _invalid_payload(record, "clauses_not_array")
        if len(clauses) > MAX_CLAUSES_PER_ANALYSIS:
            _invalid_payload(record, "clause_limit_exceeded")
        if len(evidence) + len(clauses) > MAX_TOTAL_EVIDENCE_ITEMS:
            _problem(
                422,
                "evidence_limit_exceeded",
                f"At most {MAX_TOTAL_EVIDENCE_ITEMS} evidence items may be attached.",
                limit=MAX_TOTAL_EVIDENCE_ITEMS,
            )

        raw_warnings = output.get("warnings", [])
        if not isinstance(raw_warnings, list) or any(not isinstance(item, str) for item in raw_warnings):
            _invalid_payload(record, "warnings_not_string_array")
        for warning in sorted(set(raw_warnings)):
            warnings.append({"analysis_id": record.public_id, "source_object_id": source.public_id, "message": warning})
            review_flags.append(
                {
                    "analysis_id": record.public_id,
                    "source_object_id": source.public_id,
                    "clause_id": "",
                    "code": "analysis_warning",
                }
            )

        sources.append(
            {
                "analysis_id": record.public_id,
                "source_object_id": source.public_id,
                "source_sha256": source.sha256,
                "analysis_output_sha256": output_sha256,
                "extraction_version": record.extraction_version,
                "original_name": source.original_name,
                "media_type": source.media_type,
            }
        )
        for clause_index, raw_clause in enumerate(clauses):
            item, flags = _clause_evidence(
                raw=raw_clause,
                clause_index=clause_index,
                record=record,
                source=source,
            )
            evidence.append(item)
            review_flags.extend(flags)

    evidence.sort(key=_evidence_sort_key)
    review_flags.sort(
        key=lambda item: (
            item.get("source_object_id", ""),
            item.get("analysis_id", ""),
            item.get("clause_id", ""),
            item.get("code", ""),
        )
    )
    warnings.sort(key=lambda item: (item["source_object_id"], item["analysis_id"], item["message"]))

    cited_count = sum(item["citation_precision"] != "missing" for item in evidence)
    exact_count = sum(item["citation_precision"] == "exact" for item in evidence)
    threshold_count = sum(len(item["thresholds"]) for item in evidence)
    if not evidence:
        state = "no_evidence"
        grade = "metadata_only"
        reason = "Completed document analyses contained no extracted requirement evidence."
        review_flags.append({"code": "no_extracted_requirements"})
    elif cited_count == 0:
        state = "no_cited_evidence"
        grade = "uncited_extraction"
        reason = "Requirements were extracted, but none contains a usable source citation."
    elif exact_count == len(evidence) and not review_flags:
        state = "evidence_available"
        grade = "source_cited_exact"
        reason = "All extracted requirements contain exact source citations."
    else:
        state = "evidence_available"
        grade = "source_cited_review_required"
        reason = "Source-cited evidence is available, with one or more items requiring human review."

    review_flags.sort(
        key=lambda item: (
            item.get("source_object_id", ""),
            item.get("analysis_id", ""),
            item.get("clause_id", ""),
            item.get("code", ""),
        )
    )
    return _finalize_overlay(
        {
            "version": EVIDENCE_OVERLAY_VERSION,
            "status": state,
            "grade": grade,
            "review_required": bool(review_flags) or not evidence,
            "reason": reason,
            "analysis_ids": analysis_ids,
            "source_object_ids": sorted({source.public_id for _, source in by_id.values()}),
            "sources": sorted(sources, key=lambda item: (str(item["source_object_id"]), str(item["analysis_id"]))),
            "evidence": evidence,
            "evidence_count": len(evidence),
            "cited_evidence_count": cited_count,
            "exact_citation_count": exact_count,
            "threshold_count": threshold_count,
            "review_flags": review_flags,
            "warnings": warnings,
        }
    )


def verify_enterprise_evidence_overlay(overlay: Mapping[str, object]) -> bool:
    """Verify the deterministic overlay digest without trusting its contents."""

    expected = overlay.get("overlay_sha256")
    if not isinstance(expected, str) or len(expected) != 64:
        return False
    payload = dict(overlay)
    payload.pop("overlay_sha256", None)
    try:
        actual = hashlib.sha256(
            EVIDENCE_HASH_CONTEXT + canonical_json(payload).encode("utf-8")
        ).hexdigest()
    except (AuditPayloadError, TypeError, ValueError):
        return False
    return hmac.compare_digest(actual, expected)


__all__ = [
    "EVIDENCE_OVERLAY_VERSION",
    "MAX_ANALYSES_PER_OVERLAY",
    "build_enterprise_evidence_overlay",
    "empty_enterprise_evidence_overlay",
    "verify_enterprise_evidence_overlay",
]
