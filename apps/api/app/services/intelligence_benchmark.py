from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.services.document_intelligence import (
    CitedClause,
    DOCUMENT_INTELLIGENCE_ENGINE_VERSION,
    DocumentIntelligenceResult,
    IntelligenceLimits,
    detect_document_format,
    extract_document_intelligence,
)


BENCHMARK_SCHEMA_VERSION = "tenderai-document-intelligence-benchmark/v1"


@dataclass(frozen=True)
class ReviewedClause:
    """Human-reviewed clause used as benchmark ground truth."""

    requirement_type: str
    canonical_document: str = ""
    label: str = ""
    threshold_inr: int | None = None
    comparator: str = ""
    period_count: int | None = None
    period_unit: str = ""
    page_number: int | None = None
    sheet_name: str = ""
    row_number: int | None = None
    source_contains: str = ""

    def __post_init__(self) -> None:
        if not self.requirement_type.strip():
            raise ValueError("Reviewed clauses require requirement_type.")
        if self.threshold_inr is not None and self.threshold_inr < 0:
            raise ValueError("threshold_inr cannot be negative.")
        if self.period_count is not None and self.period_count <= 0:
            raise ValueError("period_count must be positive.")
        if self.page_number is not None and self.page_number <= 0:
            raise ValueError("page_number must be positive.")
        if self.row_number is not None and self.row_number <= 0:
            raise ValueError("row_number must be positive.")


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    filename: str
    content: bytes
    expected_clauses: tuple[ReviewedClause, ...]
    media_type: str = ""
    reviewer: str = ""
    review_version: str = ""

    def __post_init__(self) -> None:
        if not self.case_id.strip():
            raise ValueError("Benchmark cases require a stable case_id.")
        if not self.filename.strip():
            raise ValueError("Benchmark cases require filename.")
        if not isinstance(self.content, bytes) or not self.content:
            raise ValueError("Benchmark case content must be non-empty bytes.")


@dataclass(frozen=True)
class BenchmarkTargets:
    recommended_min_cases: int = 200
    recommended_max_cases: int = 500
    min_precision: float = 0.90
    min_recall: float = 0.90
    min_threshold_accuracy: float = 0.95
    min_period_accuracy: float = 0.90
    min_citation_accuracy: float = 0.98
    max_p95_latency_ms: int = 15_000

    def __post_init__(self) -> None:
        if self.recommended_min_cases <= 0:
            raise ValueError("recommended_min_cases must be positive.")
        if self.recommended_max_cases < self.recommended_min_cases:
            raise ValueError("recommended_max_cases must not be below recommended_min_cases.")
        for metric in (
            self.min_precision,
            self.min_recall,
            self.min_threshold_accuracy,
            self.min_period_accuracy,
            self.min_citation_accuracy,
        ):
            if not 0 <= metric <= 1:
                raise ValueError("Accuracy targets must be between zero and one.")
        if self.max_p95_latency_ms <= 0:
            raise ValueError("max_p95_latency_ms must be positive.")


@dataclass(frozen=True)
class ClauseMatch:
    expected_index: int
    predicted_clause_id: str
    threshold_exact: bool | None
    comparator_exact: bool | None
    period_exact: bool | None
    citation_exact: bool | None
    source_support_exact: bool | None


@dataclass(frozen=True)
class CaseEvaluation:
    case_id: str
    filename: str
    detected_format: str
    succeeded: bool
    elapsed_ms: int
    expected_count: int
    predicted_count: int
    true_positives: int
    false_positives: int
    false_negatives: int
    matches: tuple[ClauseMatch, ...]
    unmatched_expected: tuple[int, ...]
    unmatched_predictions: tuple[str, ...]
    error: str = ""


@dataclass(frozen=True)
class FormatEvaluation:
    document_format: str
    cases: int
    succeeded: int
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float


@dataclass(frozen=True)
class BenchmarkReport:
    benchmark_schema_version: str
    engine_versions: tuple[str, ...]
    cases: int
    successful_cases: int
    reviewed_cases: int
    review_metadata_rate: float
    extraction_success_rate: float
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float
    threshold_accuracy: float
    comparator_accuracy: float
    period_accuracy: float
    citation_accuracy: float
    source_support_accuracy: float
    threshold_annotations: int
    comparator_annotations: int
    period_annotations: int
    citation_annotations: int
    source_support_annotations: int
    median_latency_ms: int
    p95_latency_ms: int
    dataset_size_ready: bool
    production_gate_passed: bool
    gate_failures: tuple[str, ...]
    dataset_fingerprint: str
    by_format: tuple[FormatEvaluation, ...]
    case_evaluations: tuple[CaseEvaluation, ...]

    def to_dict(self, *, include_cases: bool = True) -> dict[str, Any]:
        payload = asdict(self)
        if not include_cases:
            payload.pop("case_evaluations", None)
        return payload

    def to_json(self, *, include_cases: bool = True, indent: int = 2) -> str:
        return json.dumps(self.to_dict(include_cases=include_cases), indent=indent, sort_keys=True)


Extractor = Callable[..., DocumentIntelligenceResult]


def _safe_ratio(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 1.0
    return numerator / denominator


def _f1(precision: float, recall: float) -> float:
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def _percentile(values: Sequence[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    rank = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[rank]


def _normalized(value: str) -> str:
    return " ".join((value or "").lower().split())


def _threshold_exact(expected: ReviewedClause, predicted: CitedClause) -> bool | None:
    if expected.threshold_inr is None:
        return None
    return any(item.amount_inr == expected.threshold_inr for item in predicted.thresholds)


def _comparator_exact(expected: ReviewedClause, predicted: CitedClause) -> bool | None:
    if not expected.comparator:
        return None
    return any(
        item.amount_inr == expected.threshold_inr and item.comparator == expected.comparator
        for item in predicted.thresholds
    ) if expected.threshold_inr is not None else any(
        item.comparator == expected.comparator for item in predicted.thresholds
    )


def _period_exact(expected: ReviewedClause, predicted: CitedClause) -> bool | None:
    if expected.period_count is None and not expected.period_unit:
        return None
    for period in predicted.periods:
        if expected.period_count is not None and period.count != expected.period_count:
            continue
        if expected.period_unit and period.unit != expected.period_unit:
            continue
        return True
    return False


def _citation_exact(expected: ReviewedClause, predicted: CitedClause) -> bool | None:
    checks: list[bool] = []
    citation = predicted.citation
    if expected.page_number is not None:
        checks.append(citation.page_number == expected.page_number and not citation.approximate_page)
    if expected.sheet_name:
        checks.append(_normalized(citation.sheet_name) == _normalized(expected.sheet_name))
    if expected.row_number is not None:
        end = citation.row_end if citation.row_end is not None else citation.row_start
        checks.append(
            citation.row_start is not None
            and end is not None
            and citation.row_start <= expected.row_number <= end
        )
    return all(checks) if checks else None


def _source_support_exact(expected: ReviewedClause, predicted: CitedClause) -> bool | None:
    if not expected.source_contains:
        return None
    return _normalized(expected.source_contains) in _normalized(predicted.source_text)


def _candidate_score(expected: ReviewedClause, predicted: CitedClause) -> int | None:
    if _normalized(expected.requirement_type) != _normalized(predicted.requirement_type):
        return None
    if expected.canonical_document and _normalized(expected.canonical_document) != _normalized(
        predicted.canonical_document
    ):
        return None
    score = 100
    if expected.label and _normalized(expected.label) == _normalized(predicted.label):
        score += 10
    threshold = _threshold_exact(expected, predicted)
    if threshold is True:
        score += 30
    elif threshold is False:
        score -= 20
    period = _period_exact(expected, predicted)
    if period is True:
        score += 15
    elif period is False:
        score -= 8
    citation = _citation_exact(expected, predicted)
    if citation is True:
        score += 20
    elif citation is False:
        score -= 10
    source = _source_support_exact(expected, predicted)
    if source is True:
        score += 10
    elif source is False:
        score -= 5
    return score


def evaluate_case(
    case: BenchmarkCase,
    result: DocumentIntelligenceResult,
    *,
    detected_format: str,
    elapsed_ms: int,
) -> CaseEvaluation:
    predictions = list(result.clauses)
    available = set(range(len(predictions)))
    matches: list[ClauseMatch] = []
    unmatched_expected: list[int] = []

    # Match the most specific reviewed clauses first so repeated requirement types remain stable.
    expected_order = sorted(
        range(len(case.expected_clauses)),
        key=lambda index: sum(
            (
                case.expected_clauses[index].threshold_inr is not None,
                case.expected_clauses[index].page_number is not None,
                bool(case.expected_clauses[index].canonical_document),
                bool(case.expected_clauses[index].source_contains),
            )
        ),
        reverse=True,
    )
    for expected_index in expected_order:
        expected = case.expected_clauses[expected_index]
        candidates: list[tuple[int, str, int]] = []
        for prediction_index in available:
            score = _candidate_score(expected, predictions[prediction_index])
            if score is not None:
                candidates.append((score, predictions[prediction_index].clause_id, prediction_index))
        if not candidates:
            unmatched_expected.append(expected_index)
            continue
        _, _, prediction_index = max(candidates, key=lambda item: (item[0], item[1]))
        predicted = predictions[prediction_index]
        available.remove(prediction_index)
        matches.append(
            ClauseMatch(
                expected_index=expected_index,
                predicted_clause_id=predicted.clause_id,
                threshold_exact=_threshold_exact(expected, predicted),
                comparator_exact=_comparator_exact(expected, predicted),
                period_exact=_period_exact(expected, predicted),
                citation_exact=_citation_exact(expected, predicted),
                source_support_exact=_source_support_exact(expected, predicted),
            )
        )

    matches.sort(key=lambda item: item.expected_index)
    unmatched_expected.sort()
    unmatched_predictions = tuple(sorted(predictions[index].clause_id for index in available))
    true_positives = len(matches)
    return CaseEvaluation(
        case_id=case.case_id,
        filename=case.filename,
        detected_format=detected_format,
        succeeded=True,
        elapsed_ms=elapsed_ms,
        expected_count=len(case.expected_clauses),
        predicted_count=len(predictions),
        true_positives=true_positives,
        false_positives=len(predictions) - true_positives,
        false_negatives=len(case.expected_clauses) - true_positives,
        matches=tuple(matches),
        unmatched_expected=tuple(unmatched_expected),
        unmatched_predictions=unmatched_predictions,
    )


def _failed_case(case: BenchmarkCase, detected_format: str, elapsed_ms: int, error: str) -> CaseEvaluation:
    return CaseEvaluation(
        case_id=case.case_id,
        filename=case.filename,
        detected_format=detected_format,
        succeeded=False,
        elapsed_ms=elapsed_ms,
        expected_count=len(case.expected_clauses),
        predicted_count=0,
        true_positives=0,
        false_positives=0,
        false_negatives=len(case.expected_clauses),
        matches=(),
        unmatched_expected=tuple(range(len(case.expected_clauses))),
        unmatched_predictions=(),
        error=error,
    )


def _format_evaluations(cases: Sequence[CaseEvaluation]) -> tuple[FormatEvaluation, ...]:
    formats = sorted({case.detected_format for case in cases})
    evaluations: list[FormatEvaluation] = []
    for document_format in formats:
        selected = [case for case in cases if case.detected_format == document_format]
        true_positives = sum(case.true_positives for case in selected)
        false_positives = sum(case.false_positives for case in selected)
        false_negatives = sum(case.false_negatives for case in selected)
        precision = _safe_ratio(true_positives, true_positives + false_positives)
        recall = _safe_ratio(true_positives, true_positives + false_negatives)
        evaluations.append(
            FormatEvaluation(
                document_format=document_format,
                cases=len(selected),
                succeeded=sum(case.succeeded for case in selected),
                true_positives=true_positives,
                false_positives=false_positives,
                false_negatives=false_negatives,
                precision=round(precision, 6),
                recall=round(recall, 6),
                f1=round(_f1(precision, recall), 6),
            )
        )
    return tuple(evaluations)


def _fingerprint(cases: Sequence[BenchmarkCase]) -> str:
    digest = hashlib.sha256()
    for case in sorted(cases, key=lambda item: item.case_id):
        digest.update(case.case_id.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(case.content).digest())
        digest.update(b"\0")
        digest.update(case.reviewer.encode("utf-8"))
        digest.update(b"\0")
        digest.update(case.review_version.encode("utf-8"))
        digest.update(b"\0")
        for expected in case.expected_clauses:
            digest.update(
                json.dumps(asdict(expected), sort_keys=True, separators=(",", ":")).encode("utf-8")
            )
            digest.update(b"\0")
    return digest.hexdigest()


def run_benchmark(
    cases: Iterable[BenchmarkCase],
    *,
    extractor: Extractor = extract_document_intelligence,
    limits: IntelligenceLimits | None = None,
    targets: BenchmarkTargets | None = None,
) -> BenchmarkReport:
    """Evaluate extraction, exact values, periods, and source locators against reviewed data."""

    case_list = list(cases)
    if not case_list:
        raise ValueError("At least one benchmark case is required.")
    case_ids = [case.case_id for case in case_list]
    if len(set(case_ids)) != len(case_ids):
        raise ValueError("Benchmark case_id values must be unique.")
    targets = targets or BenchmarkTargets()
    limits = limits or IntelligenceLimits()

    evaluations: list[CaseEvaluation] = []
    engine_versions: set[str] = set()
    for case in case_list:
        try:
            detected_format = detect_document_format(case.filename, case.content, case.media_type)
        except Exception:
            detected_format = "unknown"
        started = time.perf_counter()
        try:
            result = extractor(
                case.filename,
                case.content,
                case.media_type,
                limits=limits,
            )
            engine_versions.add(
                str(getattr(result, "engine_version", DOCUMENT_INTELLIGENCE_ENGINE_VERSION))
            )
            elapsed_ms = max(result.elapsed_ms, round((time.perf_counter() - started) * 1_000))
            evaluations.append(
                evaluate_case(
                    case,
                    result,
                    detected_format=detected_format,
                    elapsed_ms=elapsed_ms,
                )
            )
        except Exception as exc:
            elapsed_ms = max(0, round((time.perf_counter() - started) * 1_000))
            evaluations.append(_failed_case(case, detected_format, elapsed_ms, str(exc)))

    true_positives = sum(case.true_positives for case in evaluations)
    false_positives = sum(case.false_positives for case in evaluations)
    false_negatives = sum(case.false_negatives for case in evaluations)
    precision = _safe_ratio(true_positives, true_positives + false_positives)
    recall = _safe_ratio(true_positives, true_positives + false_negatives)

    matches = [match for case in evaluations for match in case.matches]
    threshold_values = [match.threshold_exact for match in matches if match.threshold_exact is not None]
    comparator_values = [match.comparator_exact for match in matches if match.comparator_exact is not None]
    period_values = [match.period_exact for match in matches if match.period_exact is not None]
    citation_values = [match.citation_exact for match in matches if match.citation_exact is not None]
    source_values = [match.source_support_exact for match in matches if match.source_support_exact is not None]
    # A missing clause is also a failed exact-value/citation extraction when that field
    # was human-annotated. Excluding misses would inflate these metrics.
    for case, evaluation in zip(case_list, evaluations, strict=True):
        for expected_index in evaluation.unmatched_expected:
            expected = case.expected_clauses[expected_index]
            if expected.threshold_inr is not None:
                threshold_values.append(False)
            if expected.comparator:
                comparator_values.append(False)
            if expected.period_count is not None or expected.period_unit:
                period_values.append(False)
            if expected.page_number is not None or expected.sheet_name or expected.row_number is not None:
                citation_values.append(False)
            if expected.source_contains:
                source_values.append(False)

    def accuracy(values: Sequence[bool]) -> float:
        return _safe_ratio(sum(values), len(values))

    threshold_accuracy = accuracy(threshold_values)
    comparator_accuracy = accuracy(comparator_values)
    period_accuracy = accuracy(period_values)
    citation_accuracy = accuracy(citation_values)
    source_support_accuracy = accuracy(source_values)
    successful_cases = sum(case.succeeded for case in evaluations)
    reviewed_cases = sum(
        bool(case.reviewer.strip()) and bool(case.review_version.strip()) for case in case_list
    )
    extraction_success_rate = _safe_ratio(successful_cases, len(evaluations))
    latencies = [case.elapsed_ms for case in evaluations]
    median_latency = _percentile(latencies, 0.50)
    p95_latency = _percentile(latencies, 0.95)
    dataset_size_ready = targets.recommended_min_cases <= len(case_list) <= targets.recommended_max_cases

    gate_failures: list[str] = []
    if not dataset_size_ready:
        gate_failures.append(
            f"Dataset must contain {targets.recommended_min_cases}-{targets.recommended_max_cases} reviewed tenders; "
            f"found {len(case_list)}."
        )
    metric_gates = (
        ("precision", precision, targets.min_precision),
        ("recall", recall, targets.min_recall),
        ("threshold_accuracy", threshold_accuracy, targets.min_threshold_accuracy),
        ("period_accuracy", period_accuracy, targets.min_period_accuracy),
        ("citation_accuracy", citation_accuracy, targets.min_citation_accuracy),
    )
    annotation_gates = (
        ("threshold", len(threshold_values)),
        ("period", len(period_values)),
        ("citation", len(citation_values)),
    )
    for label, count in annotation_gates:
        if count == 0:
            gate_failures.append(f"Dataset has no human-reviewed {label} annotations.")
    for label, observed, required in metric_gates:
        if observed < required:
            gate_failures.append(f"{label} {observed:.3f} is below required {required:.3f}.")
    if p95_latency > targets.max_p95_latency_ms:
        gate_failures.append(
            f"p95 latency {p95_latency}ms exceeds {targets.max_p95_latency_ms}ms."
        )
    if successful_cases != len(evaluations):
        gate_failures.append(
            f"Extraction failed for {len(evaluations) - successful_cases} benchmark case(s)."
        )
    if reviewed_cases != len(case_list):
        gate_failures.append(
            f"Reviewer identity and review_version are missing for {len(case_list) - reviewed_cases} case(s)."
        )

    return BenchmarkReport(
        benchmark_schema_version=BENCHMARK_SCHEMA_VERSION,
        engine_versions=tuple(sorted(engine_versions)),
        cases=len(case_list),
        successful_cases=successful_cases,
        reviewed_cases=reviewed_cases,
        review_metadata_rate=round(_safe_ratio(reviewed_cases, len(case_list)), 6),
        extraction_success_rate=round(extraction_success_rate, 6),
        true_positives=true_positives,
        false_positives=false_positives,
        false_negatives=false_negatives,
        precision=round(precision, 6),
        recall=round(recall, 6),
        f1=round(_f1(precision, recall), 6),
        threshold_accuracy=round(threshold_accuracy, 6),
        comparator_accuracy=round(comparator_accuracy, 6),
        period_accuracy=round(period_accuracy, 6),
        citation_accuracy=round(citation_accuracy, 6),
        source_support_accuracy=round(source_support_accuracy, 6),
        threshold_annotations=len(threshold_values),
        comparator_annotations=len(comparator_values),
        period_annotations=len(period_values),
        citation_annotations=len(citation_values),
        source_support_annotations=len(source_values),
        median_latency_ms=median_latency,
        p95_latency_ms=p95_latency,
        dataset_size_ready=dataset_size_ready,
        production_gate_passed=not gate_failures,
        gate_failures=tuple(gate_failures),
        dataset_fingerprint=_fingerprint(case_list),
        by_format=_format_evaluations(evaluations),
        case_evaluations=tuple(evaluations),
    )


def _reviewed_clause_from_mapping(payload: Mapping[str, Any]) -> ReviewedClause:
    allowed = {
        "requirement_type",
        "canonical_document",
        "label",
        "threshold_inr",
        "comparator",
        "period_count",
        "period_unit",
        "page_number",
        "sheet_name",
        "row_number",
        "source_contains",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(f"Unknown reviewed-clause fields: {', '.join(sorted(unknown))}.")
    return ReviewedClause(**dict(payload))


def _manifest_records(path: Path) -> list[Mapping[str, Any]]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        records: list[Mapping[str, Any]] = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            payload = json.loads(line)
            if not isinstance(payload, Mapping):
                raise ValueError(f"JSONL line {line_number} must be an object.")
            records.append(payload)
        return records
    payload = json.loads(text)
    if isinstance(payload, Mapping):
        payload = payload.get("cases", [])
    if not isinstance(payload, list) or not all(isinstance(item, Mapping) for item in payload):
        raise ValueError("Benchmark manifest must be a list or an object containing a cases list.")
    return list(payload)


def load_benchmark_manifest(
    manifest_path: str | Path,
    *,
    document_root: str | Path | None = None,
    max_file_bytes: int = 50 * 1024 * 1024,
    max_manifest_bytes: int = 10 * 1024 * 1024,
) -> tuple[BenchmarkCase, ...]:
    """Load a reviewed JSON/JSONL manifest while preventing path escape and oversized reads."""

    manifest = Path(manifest_path).expanduser().resolve()
    if not manifest.is_file():
        raise FileNotFoundError(manifest)
    manifest_size = manifest.stat().st_size
    if manifest_size <= 0 or manifest_size > max_manifest_bytes:
        raise ValueError(f"Benchmark manifest has invalid size {manifest_size}.")
    root = Path(document_root).expanduser().resolve() if document_root else manifest.parent.resolve()
    records = _manifest_records(manifest)
    cases: list[BenchmarkCase] = []
    for index, record in enumerate(records, start=1):
        allowed = {
            "case_id",
            "file",
            "filename",
            "media_type",
            "reviewer",
            "review_version",
            "sha256",
            "expected_clauses",
        }
        unknown = set(record) - allowed
        if unknown:
            raise ValueError(f"Unknown case fields at record {index}: {', '.join(sorted(unknown))}.")
        relative_file = str(record.get("file", ""))
        if not relative_file:
            raise ValueError(f"Manifest record {index} is missing file.")
        candidate = (root / relative_file).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"Manifest file escapes document_root: {relative_file!r}.") from exc
        if not candidate.is_file():
            raise FileNotFoundError(candidate)
        size = candidate.stat().st_size
        if size <= 0 or size > max_file_bytes:
            raise ValueError(f"Benchmark file {relative_file!r} has invalid size {size}.")
        content = candidate.read_bytes()
        expected_sha = str(record.get("sha256", "")).lower().strip()
        actual_sha = hashlib.sha256(content).hexdigest()
        if expected_sha and expected_sha != actual_sha:
            raise ValueError(f"SHA-256 mismatch for benchmark file {relative_file!r}.")
        raw_expectations = record.get("expected_clauses", [])
        if not isinstance(raw_expectations, list) or not all(
            isinstance(item, Mapping) for item in raw_expectations
        ):
            raise ValueError(f"expected_clauses at record {index} must be a list of objects.")
        cases.append(
            BenchmarkCase(
                case_id=str(record.get("case_id", f"case-{index:04d}")),
                filename=str(record.get("filename", candidate.name)),
                content=content,
                media_type=str(record.get("media_type", "")),
                reviewer=str(record.get("reviewer", "")),
                review_version=str(record.get("review_version", "")),
                expected_clauses=tuple(
                    _reviewed_clause_from_mapping(item) for item in raw_expectations
                ),
            )
        )
    return tuple(cases)
