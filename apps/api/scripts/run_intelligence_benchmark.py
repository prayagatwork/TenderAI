#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import IntelligenceBenchmarkRun, Tenant
from app.services.intelligence_benchmark import load_benchmark_manifest, run_benchmark


def main() -> None:
    parser = argparse.ArgumentParser(description="Run and persist a reviewed TenderAI extraction benchmark.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--document-root", type=Path)
    parser.add_argument("--dataset-name", required=True)
    parser.add_argument("--tenant-slug", required=True)
    parser.add_argument("--created-by", required=True)
    parser.add_argument("--include-case-results", action="store_true")
    parser.add_argument("--require-gate", action="store_true")
    args = parser.parse_args()

    cases = load_benchmark_manifest(args.manifest, document_root=args.document_root)
    report = run_benchmark(cases)
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant_slug))
        if tenant is None:
            raise SystemExit("Tenant slug was not found.")
        record = IntelligenceBenchmarkRun(
            tenant_id=tenant.id,
            dataset_name=args.dataset_name[:200],
            extraction_version="document-intelligence-v1",
            sample_count=report.cases,
            true_positives=report.true_positives,
            false_positives=report.false_positives,
            false_negatives=report.false_negatives,
            precision=report.precision,
            recall=report.recall,
            f1=report.f1,
            exact_match_rate=min(
                report.threshold_accuracy,
                report.period_accuracy,
                report.citation_accuracy,
            ),
            report_json=report.to_json(include_cases=args.include_case_results, indent=2),
            created_by=args.created_by[:200],
        )
        db.add(record)
        db.commit()
        db.refresh(record)
    print(
        json.dumps(
            {
                "benchmark_id": record.public_id,
                "cases": report.cases,
                "precision": report.precision,
                "recall": report.recall,
                "f1": report.f1,
                "threshold_accuracy": report.threshold_accuracy,
                "citation_accuracy": report.citation_accuracy,
                "production_gate_passed": report.production_gate_passed,
                "gate_failures": report.gate_failures,
            },
            indent=2,
        )
    )
    if args.require_gate and not report.production_gate_passed:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
