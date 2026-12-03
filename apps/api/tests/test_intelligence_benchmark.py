from __future__ import annotations

import hashlib
import json

import pytest

from app.services.intelligence_benchmark import (
    BenchmarkCase,
    BenchmarkTargets,
    ReviewedClause,
    load_benchmark_manifest,
    run_benchmark,
)


TURNOVER_CSV = (
    "Requirement,Condition\n"
    'Turnover,"The bidder must have average annual turnover not less than INR 2.5 crore during the last three financial years"\n'
).encode()


def _turnover_case() -> BenchmarkCase:
    return BenchmarkCase(
        case_id="reviewed-001",
        filename="turnover.csv",
        content=TURNOVER_CSV,
        reviewer="analyst@example.test",
        review_version="v1",
        expected_clauses=(
            ReviewedClause(
                requirement_type="financial_turnover",
                canonical_document="turnover",
                threshold_inr=25_000_000,
                comparator="gte",
                period_count=3,
                period_unit="financial_year",
                row_number=2,
                source_contains="average annual turnover",
            ),
        ),
    )


def test_benchmark_measures_exact_threshold_period_citation_and_source_support():
    targets = BenchmarkTargets(recommended_min_cases=1, recommended_max_cases=10)

    report = run_benchmark([_turnover_case()], targets=targets)

    assert report.extraction_success_rate == 1
    assert report.reviewed_cases == 1
    assert report.review_metadata_rate == 1
    assert report.engine_versions == ("1.0.0",)
    assert report.benchmark_schema_version.endswith("/v1")
    assert report.precision == 1
    assert report.recall == 1
    assert report.f1 == 1
    assert report.threshold_accuracy == 1
    assert report.comparator_accuracy == 1
    assert report.period_accuracy == 1
    assert report.citation_accuracy == 1
    assert report.source_support_accuracy == 1
    assert report.threshold_annotations == 1
    assert report.period_annotations == 1
    assert report.citation_annotations == 1
    assert report.production_gate_passed is True
    assert report.by_format[0].document_format == "csv"
    assert len(report.dataset_fingerprint) == 64


def test_default_benchmark_gate_requires_200_to_500_reviewed_tenders():
    report = run_benchmark([_turnover_case()])

    assert report.dataset_size_ready is False
    assert report.production_gate_passed is False
    assert any("200-500 reviewed tenders" in failure for failure in report.gate_failures)


def test_benchmark_reports_false_negative_and_value_accuracy_failure():
    case = BenchmarkCase(
        case_id="reviewed-incorrect-expectation",
        filename="turnover.csv",
        content=TURNOVER_CSV,
        expected_clauses=(
            ReviewedClause(
                requirement_type="financial_turnover",
                canonical_document="turnover",
                threshold_inr=30_000_000,
                comparator="gte",
                period_count=5,
                period_unit="financial_year",
                row_number=9,
            ),
            ReviewedClause(requirement_type="statutory_registration", canonical_document="gst"),
        ),
    )
    targets = BenchmarkTargets(recommended_min_cases=1, recommended_max_cases=10)

    report = run_benchmark([case], targets=targets)

    assert report.true_positives == 1
    assert report.false_negatives == 1
    assert report.threshold_accuracy == 0
    assert report.period_accuracy == 0
    assert report.citation_accuracy == 0
    assert report.production_gate_passed is False


def test_unmatched_annotated_clause_counts_as_exact_metric_failure():
    case = BenchmarkCase(
        case_id="missing-clause",
        filename="empty.csv",
        content=b"Field,Value\nTitle,Office chairs\n",
        expected_clauses=(
            ReviewedClause(
                requirement_type="financial_turnover",
                threshold_inr=10_000_000,
                comparator="gte",
                period_count=3,
                period_unit="financial_year",
                row_number=2,
                source_contains="turnover",
            ),
        ),
    )

    report = run_benchmark(
        [case],
        targets=BenchmarkTargets(recommended_min_cases=1, recommended_max_cases=10),
    )

    assert report.recall == 0
    assert report.threshold_annotations == 1
    assert report.threshold_accuracy == 0
    assert report.comparator_accuracy == 0
    assert report.period_accuracy == 0
    assert report.citation_accuracy == 0
    assert report.source_support_accuracy == 0


def test_benchmark_report_json_can_exclude_case_level_content():
    report = run_benchmark(
        [_turnover_case()],
        targets=BenchmarkTargets(recommended_min_cases=1, recommended_max_cases=10),
    )

    payload = json.loads(report.to_json(include_cases=False))

    assert "case_evaluations" not in payload
    assert payload["dataset_fingerprint"] == report.dataset_fingerprint


def test_manifest_loader_verifies_hash_and_builds_reviewed_case(tmp_path):
    documents = tmp_path / "documents"
    documents.mkdir()
    source = documents / "turnover.csv"
    source.write_bytes(TURNOVER_CSV)
    manifest = tmp_path / "benchmark.json"
    manifest.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "manifest-001",
                        "file": "turnover.csv",
                        "sha256": hashlib.sha256(TURNOVER_CSV).hexdigest(),
                        "reviewer": "reviewer-1",
                        "review_version": "v2",
                        "expected_clauses": [
                            {
                                "requirement_type": "financial_turnover",
                                "canonical_document": "turnover",
                                "threshold_inr": 25000000,
                                "row_number": 2,
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    cases = load_benchmark_manifest(manifest, document_root=documents)

    assert cases[0].case_id == "manifest-001"
    assert cases[0].review_version == "v2"
    assert cases[0].expected_clauses[0].threshold_inr == 25_000_000


def test_manifest_loader_rejects_path_escape(tmp_path):
    outside = tmp_path / "outside.csv"
    outside.write_bytes(TURNOVER_CSV)
    root = tmp_path / "documents"
    root.mkdir()
    manifest = tmp_path / "benchmark.jsonl"
    manifest.write_text(
        json.dumps(
            {
                "case_id": "escape",
                "file": "../outside.csv",
                "expected_clauses": [],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="escapes document_root"):
        load_benchmark_manifest(manifest, document_root=root)


def test_manifest_loader_rejects_hash_drift(tmp_path):
    source = tmp_path / "turnover.csv"
    source.write_bytes(TURNOVER_CSV)
    manifest = tmp_path / "benchmark.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "case_id": "hash-drift",
                    "file": "turnover.csv",
                    "sha256": "0" * 64,
                    "expected_clauses": [],
                }
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_benchmark_manifest(manifest)
