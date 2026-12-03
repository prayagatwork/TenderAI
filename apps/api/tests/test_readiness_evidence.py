from __future__ import annotations

import copy
import hashlib
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import Base
from app.models import DocumentAnalysis, StoredObject, Tenant
from app.services.document_analysis import intelligence_payload
from app.services.document_intelligence import extract_document_intelligence
from app.services.readiness_evidence import (
    MAX_ANALYSES_PER_OVERLAY,
    build_enterprise_evidence_overlay,
    empty_enterprise_evidence_overlay,
    verify_enterprise_evidence_overlay,
)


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


def _tenant(db: Session, suffix: str) -> Tenant:
    tenant = Tenant(name=f"Evidence Tenant {suffix}", slug=f"evidence-{suffix}")
    db.add(tenant)
    db.flush()
    return tenant


def _analysis(
    db: Session,
    tenant: Tenant,
    *,
    analysis_id: str,
    object_id: str,
    output: dict[str, object],
    status: str = "completed",
    error_code: str = "",
    original_name: str = "tender.pdf",
) -> tuple[DocumentAnalysis, StoredObject]:
    content_hash = hashlib.sha256(object_id.encode()).hexdigest()
    source = StoredObject(
        public_id=object_id,
        tenant_id=tenant.id,
        object_key=f"tenant/{tenant.id}/{object_id}",
        original_name=original_name,
        media_type="application/pdf",
        size_bytes=1024,
        sha256=content_hash,
        scan_status="clean",
        encrypted=True,
        encryption_algorithm="AES-256-GCM",
    )
    db.add(source)
    db.flush()
    analysis = DocumentAnalysis(
        public_id=analysis_id,
        tenant_id=tenant.id,
        stored_object_id=source.id,
        status=status,
        extraction_version="document-intelligence-v1",
        output_json=json.dumps(output),
        error_code=error_code,
    )
    db.add(analysis)
    db.flush()
    return analysis, source


def _clause(
    clause_id: str,
    *,
    source_document: str,
    citation: dict[str, object],
    human_review: bool = False,
    thresholds: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "clause_id": clause_id,
        "requirement_type": "financial_turnover",
        "label": "Annual turnover",
        "canonical_document": "Turnover Certificate",
        "source_text": "Annual turnover must be at least INR 2.5 crore.",
        "severity": "critical",
        "modality": "must",
        "confidence": 0.98,
        "thresholds": thresholds
        or [
            {
                "amount_inr": 25_000_000,
                "comparator": "gte",
                "currency": "INR",
                "raw_text": "INR 2.5 crore",
            }
        ],
        "periods": [],
        "evidence_needed": ["Turnover Certificate", "Audited Financial Statements"],
        "requires_human_review": human_review,
        "citation": {"source_document": source_document, **citation},
    }


def test_overlay_preserves_exact_source_evidence_and_is_order_and_hash_stable(db: Session) -> None:
    tenant = _tenant(db, "stable")
    page_clause = _clause(
        "clause-page",
        source_document="scan.pdf",
        human_review=True,
        citation={
            "page_number": 7,
            "sheet_name": "",
            "row_start": None,
            "row_end": None,
            "table_index": None,
            "paragraph_index": None,
            "extraction_method": "ocr",
            "approximate_page": True,
            "reference": "scan.pdf#page~=7",
        },
    )
    row_clause = _clause(
        "clause-row",
        source_document="eligibility.xlsx",
        citation={
            "page_number": None,
            "sheet_name": "Eligibility",
            "row_start": 4,
            "row_end": 5,
            "table_index": 1,
            "paragraph_index": None,
            "extraction_method": "xlsx_xml",
            "approximate_page": False,
            "reference": "eligibility.xlsx#sheet=Eligibility&table=1&row=4-5",
        },
    )
    first, first_source = _analysis(
        db,
        tenant,
        analysis_id="dan_first",
        object_id="obj_z_source",
        output={"clauses": [page_clause], "warnings": ["OCR confidence requires review."]},
        original_name="scan.pdf",
    )
    second, second_source = _analysis(
        db,
        tenant,
        analysis_id="dan_second",
        object_id="obj_a_source",
        output={"clauses": [row_clause], "warnings": []},
        original_name="eligibility.xlsx",
    )

    forward = build_enterprise_evidence_overlay(
        db,
        tenant_id=tenant.id,
        analysis_public_ids=[first.public_id, second.public_id],
    )
    reverse = build_enterprise_evidence_overlay(
        db,
        tenant_id=tenant.id,
        analysis_public_ids=[second.public_id, first.public_id],
    )

    assert forward == reverse
    assert forward["status"] == "evidence_available"
    assert forward["grade"] == "source_cited_review_required"
    assert forward["analysis_ids"] == ["dan_first", "dan_second"]
    assert forward["source_object_ids"] == sorted([first_source.public_id, second_source.public_id])
    assert forward["evidence_count"] == 2
    assert forward["cited_evidence_count"] == 2
    assert forward["exact_citation_count"] == 1
    assert forward["threshold_count"] == 2
    assert forward["review_required"] is True
    assert verify_enterprise_evidence_overlay(forward) is True

    by_clause = {item["clause_id"]: item for item in forward["evidence"]}
    assert by_clause["clause-row"]["source_object_id"] == second_source.public_id
    assert by_clause["clause-row"]["thresholds"] == [
        {
            "amount_inr": 25_000_000,
            "comparator": "gte",
            "currency": "INR",
            "raw_text": "INR 2.5 crore",
        }
    ]
    assert by_clause["clause-row"]["citation"] == {
        "source_document": "eligibility.xlsx",
        "page_number": None,
        "sheet_name": "Eligibility",
        "row_start": 4,
        "row_end": 5,
        "table_index": 1,
        "paragraph_index": None,
        "extraction_method": "xlsx_xml",
        "approximate_page": False,
        "reference": "eligibility.xlsx#sheet=Eligibility&table=1&row=4-5",
    }
    assert by_clause["clause-page"]["review_flags"] == [
        "engine_requires_human_review",
        "approximate_page_citation",
    ]
    assert {source["source_object_id"] for source in forward["sources"]} == {
        first_source.public_id,
        second_source.public_id,
    }
    assert all(len(source["source_sha256"]) == 64 for source in forward["sources"])

    tampered = copy.deepcopy(forward)
    tampered["evidence"][0]["source_text"] = "Tampered requirement"
    assert verify_enterprise_evidence_overlay(tampered) is False


def test_overlay_accepts_the_real_document_intelligence_payload_contract(db: Session) -> None:
    tenant = _tenant(db, "real-contract")
    extracted = extract_document_intelligence(
        "eligibility.csv",
        (
            "Requirement,Condition\n"
            'Turnover,"Bidder must have annual turnover not less than INR 2.5 crore"\n'
        ).encode(),
        media_type="text/csv",
    )
    analysis, source = _analysis(
        db,
        tenant,
        analysis_id="dan_real_contract",
        object_id="obj_real_contract",
        output=intelligence_payload(extracted),
        original_name="eligibility.csv",
    )

    overlay = build_enterprise_evidence_overlay(
        db,
        tenant_id=tenant.id,
        analysis_public_ids=[analysis.public_id],
    )

    assert overlay["status"] == "evidence_available"
    assert overlay["grade"] == "source_cited_exact"
    assert overlay["source_object_ids"] == [source.public_id]
    assert overlay["threshold_count"] == 1
    assert overlay["evidence"][0]["thresholds"][0]["amount_inr"] == 25_000_000
    assert overlay["evidence"][0]["citation"]["reference"] == "eligibility.csv#table=1&row=2"


def test_no_source_and_completed_empty_analysis_have_explicit_no_evidence_states(db: Session) -> None:
    tenant = _tenant(db, "empty")
    no_sources = build_enterprise_evidence_overlay(db, tenant_id=tenant.id, analysis_public_ids=[])
    assert no_sources == empty_enterprise_evidence_overlay()
    assert no_sources["status"] == "no_evidence"
    assert no_sources["grade"] == "metadata_only"
    assert no_sources["review_required"] is True
    assert no_sources["review_flags"] == [{"code": "source_documents_required"}]
    assert verify_enterprise_evidence_overlay(no_sources) is True

    analysis, source = _analysis(
        db,
        tenant,
        analysis_id="dan_empty",
        object_id="obj_empty",
        output={"clauses": [], "warnings": []},
    )
    completed_empty = build_enterprise_evidence_overlay(
        db,
        tenant_id=tenant.id,
        analysis_public_ids=[analysis.public_id],
    )
    assert completed_empty["status"] == "no_evidence"
    assert completed_empty["evidence"] == []
    assert completed_empty["source_object_ids"] == [source.public_id]
    assert completed_empty["review_flags"] == [{"code": "no_extracted_requirements"}]
    assert verify_enterprise_evidence_overlay(completed_empty) is True


def test_exact_and_uncited_extractions_receive_distinct_evidence_grades(db: Session) -> None:
    tenant = _tenant(db, "grades")
    exact, _ = _analysis(
        db,
        tenant,
        analysis_id="dan_exact",
        object_id="obj_exact",
        output={
            "clauses": [
                _clause(
                    "clause-exact",
                    source_document="conditions.pdf",
                    citation={
                        "page_number": 12,
                        "approximate_page": False,
                        "reference": "conditions.pdf#page=12",
                    },
                )
            ],
            "warnings": [],
        },
    )
    exact_overlay = build_enterprise_evidence_overlay(
        db,
        tenant_id=tenant.id,
        analysis_public_ids=[exact.public_id],
    )
    assert exact_overlay["grade"] == "source_cited_exact"
    assert exact_overlay["review_required"] is False
    assert exact_overlay["review_flags"] == []

    uncited, _ = _analysis(
        db,
        tenant,
        analysis_id="dan_uncited",
        object_id="obj_uncited",
        output={
            "clauses": [
                _clause(
                    "clause-uncited",
                    source_document="conditions.pdf",
                    citation={},
                )
            ],
            "warnings": [],
        },
    )
    uncited_overlay = build_enterprise_evidence_overlay(
        db,
        tenant_id=tenant.id,
        analysis_public_ids=[uncited.public_id],
    )
    assert uncited_overlay["status"] == "no_cited_evidence"
    assert uncited_overlay["grade"] == "uncited_extraction"
    assert uncited_overlay["cited_evidence_count"] == 0
    assert uncited_overlay["review_required"] is True
    item = uncited_overlay["evidence"][0]
    assert item["citation_precision"] == "missing"
    assert item["citation"]["reference"] == ""
    assert item["review_flags"] == ["missing_source_citation"]


@pytest.mark.parametrize(
    ("analysis_status", "error_code", "expected_code"),
    [
        ("queued", "", "document_analysis_not_completed"),
        ("processing", "", "document_analysis_not_completed"),
        ("failed", "MalformedDocumentError", "document_analysis_failed"),
        ("quarantined", "object_unavailable", "document_analysis_failed"),
    ],
)
def test_non_completed_or_failed_analysis_is_never_presented_as_evidence(
    db: Session,
    analysis_status: str,
    error_code: str,
    expected_code: str,
) -> None:
    tenant = _tenant(db, f"state-{analysis_status}")
    analysis, _ = _analysis(
        db,
        tenant,
        analysis_id=f"dan_{analysis_status}",
        object_id=f"obj_{analysis_status}",
        output={"clauses": []},
        status=analysis_status,
        error_code=error_code,
    )

    with pytest.raises(HTTPException) as captured:
        build_enterprise_evidence_overlay(
            db,
            tenant_id=tenant.id,
            analysis_public_ids=[analysis.public_id],
        )

    assert captured.value.status_code == 409
    assert captured.value.detail["code"] == expected_code
    assert captured.value.detail["analyses"] == [
        {"analysis_id": analysis.public_id, "status": analysis_status, "error_code": error_code}
    ]


def test_tenant_boundary_fails_closed_without_disclosing_foreign_analysis(db: Session) -> None:
    tenant = _tenant(db, "authorized")
    other = _tenant(db, "foreign")
    foreign, _ = _analysis(
        db,
        other,
        analysis_id="dan_foreign",
        object_id="obj_foreign",
        output={"clauses": [], "warnings": []},
    )

    with pytest.raises(HTTPException) as captured:
        build_enterprise_evidence_overlay(
            db,
            tenant_id=tenant.id,
            analysis_public_ids=[foreign.public_id],
        )

    assert captured.value.status_code == 404
    assert captured.value.detail == {
        "code": "document_analysis_not_found",
        "message": "One or more document analyses were not found.",
    }


def test_invalid_persisted_payload_fails_closed_and_input_is_bounded(db: Session) -> None:
    tenant = _tenant(db, "invalid")
    analysis, _ = _analysis(
        db,
        tenant,
        analysis_id="dan_invalid",
        object_id="obj_invalid",
        output={"clauses": "not-an-array", "warnings": []},
    )

    with pytest.raises(HTTPException) as captured:
        build_enterprise_evidence_overlay(
            db,
            tenant_id=tenant.id,
            analysis_public_ids=[analysis.public_id],
        )
    assert captured.value.status_code == 500
    assert captured.value.detail["code"] == "document_analysis_payload_invalid"
    assert captured.value.detail["reason"] == "clauses_not_array"

    with pytest.raises(HTTPException) as bounded:
        build_enterprise_evidence_overlay(
            db,
            tenant_id=tenant.id,
            analysis_public_ids=[f"dan_{index}" for index in range(MAX_ANALYSES_PER_OVERLAY + 1)],
        )
    assert bounded.value.status_code == 422
    assert bounded.value.detail["code"] == "analysis_limit_exceeded"
