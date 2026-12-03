#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


@dataclass
class CheckResult:
    name: str
    status: str
    detail: str = ""


class ApiClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, Any]:
        body = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
        request = Request(
            f"{self.base_url}{path}",
            data=body,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=45) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else {}
        except HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                parsed: Any = json.loads(raw)
            except json.JSONDecodeError:
                parsed = raw
            return exc.code, parsed
        except URLError as exc:
            raise RuntimeError(f"Cannot reach {self.base_url}: {exc}") from exc


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def pick_first_tender(client: ApiClient) -> dict[str, Any]:
    status, payload = client.request("GET", "/api/tenders?limit=20")
    expect(status == 200, f"tender list returned HTTP {status}")
    items = payload.get("items") or []
    expect(items, "no tenders returned")
    return items[0]


def pick_first_company(client: ApiClient) -> dict[str, Any]:
    status, companies = client.request("GET", "/api/companies")
    expect(status == 200, f"companies returned HTTP {status}")
    expect(companies, "no companies returned")
    return companies[0]


def run_check(name: str, fn) -> CheckResult:
    try:
        detail = fn() or ""
        return CheckResult(name, "PASS", detail)
    except Exception as exc:  # noqa: BLE001 - smoke script reports every failure without aborting early.
        return CheckResult(name, "FAIL", str(exc))


def main() -> int:
    parser = argparse.ArgumentParser(description="TenderAI functional smoke checks for UI-backed workflows.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="API base URL")
    parser.add_argument("--include-live-sources", action="store_true", help="Probe public sources that call external portals")
    parser.add_argument("--keep-artifacts", action="store_true", help="Keep smoke-created demo rows in the local database")
    parser.add_argument("--sqlite-db", default="apps/api/tenderai.db", help="Local SQLite DB used for smoke artifact cleanup")
    args = parser.parse_args()

    client = ApiClient(args.base_url)
    created_company_id: int | None = None
    created_document_id: int | None = None
    stamp = int(time.time())

    def health_ready() -> str:
        health_status, health = client.request("GET", "/health")
        ready_status, ready = client.request("GET", "/ready")
        expect(health_status == 200 and health.get("status") == "ok", "health endpoint is not ok")
        expect(ready_status == 200 and ready.get("database") == "ok", "ready endpoint database is not ok")
        return "health and DB ready"

    def dashboard_load() -> str:
        metrics_status, metrics = client.request("GET", "/api/admin/metrics")
        tenders_status, tenders = client.request("GET", "/api/tenders?limit=10")
        companies_status, companies = client.request("GET", "/api/companies")
        reports_status, reports = client.request("GET", "/api/reports")
        sources_status, sources = client.request("GET", "/api/admin/sources")
        expect(metrics_status == 200, "metrics failed")
        expect(tenders_status == 200 and tenders.get("items"), "tenders failed or empty")
        expect(companies_status == 200 and companies, "companies failed or empty")
        expect(reports_status == 200 and isinstance(reports, list), "reports failed")
        expect(sources_status == 200 and sources, "sources failed or empty")
        return f"{metrics.get('tenders')} tenders, {len(sources)} sources"

    def critical_dates_present() -> str:
        status, tenders = client.request("GET", "/api/tenders?limit=20")
        expect(status == 200, "tenders request failed")
        missing = [
            item["id"]
            for item in tenders["items"]
            if not item.get("submission_deadline") or not item.get("bid_opening_date")
        ]
        expect(not missing, f"missing critical listing dates on tender ids {missing}")
        return "submission deadline and bid opening present on first 20 records"

    def source_sync_manual_probe() -> str:
        sync_status, sources = client.request("POST", "/api/admin/sources/sync", {})
        expect(sync_status == 200 and sources, "source sync failed")
        probe_status, probe = client.request(
            "POST",
            "/api/admin/sources/probe",
            {"source_names": ["GeM BidPlus"], "max_records_per_source": 1, "include_disabled": True},
        )
        expect(probe_status == 200 and probe[0]["status"] == "manual_required", "manual source probe did not fail closed")
        return "source sync works; manual source fails closed"

    def public_source_probe() -> str:
        if not args.include_live_sources:
            return "skipped live public probes"
        probe_status, probe = client.request(
            "POST",
            "/api/admin/sources/probe",
            {"source_names": ["CPPP eProcure", "MahaTenders"], "max_records_per_source": 1, "include_disabled": True},
        )
        expect(probe_status == 200, f"public source probe returned HTTP {probe_status}")
        statuses = {item["source_name"]: item["status"] for item in probe}
        expect(statuses.get("CPPP eProcure") == "success", f"CPPP probe status {statuses.get('CPPP eProcure')}")
        expect(statuses.get("MahaTenders") == "success", f"Maha probe status {statuses.get('MahaTenders')}")
        return "CPPP and MahaTenders public probes returned rows"

    def detail_extraction_or_handoff() -> str:
        tender = pick_first_tender(client)
        status, payload = client.request("POST", f"/api/tenders/{tender['id']}/refresh-detail", {})
        expect(status in {200, 409, 502}, f"unexpected detail refresh HTTP {status}")
        if status == 200:
            expect(payload.get("data_quality_label") in {"partial", "enriched"}, "detail refresh did not improve quality label")
            return f"detail extraction enriched tender {tender['id']}"
        detail = payload.get("detail", "") if isinstance(payload, dict) else str(payload)
        expect("handoff" in detail.lower() or "challenge" in detail.lower() or "stale" in detail.lower(), detail)
        return f"detail extraction failed closed with actionable message: {detail[:90]}"

    def batch_cppp_enrichment() -> str:
        if not args.include_live_sources:
            return "skipped live batch enrichment"
        status, result = client.request(
            "POST",
            "/api/tenders/enrich",
            {"source_portal": "CPPP eProcure", "limit": 2, "only_listing_only": True},
        )
        expect(status == 200, f"batch enrichment returned HTTP {status}")
        expect(result.get("requested", 0) >= 0, "batch enrichment response missing requested count")
        processed = result.get("enriched", 0) + result.get("handoff_required", 0) + result.get("failed", 0)
        expect(processed == result.get("requested", 0), "batch enrichment counts do not add up")
        return f"{result.get('enriched', 0)} enriched, {result.get('handoff_required', 0)} handoff, {result.get('failed', 0)} failed"

    def company_onboarding() -> str:
        nonlocal created_company_id
        status, company = client.request(
            "POST",
            "/api/companies",
            {
                "name": f"Smoke Demo Infra {stamp}",
                "legal_name": f"Smoke Demo Infra Private Limited {stamp}",
                "industry": "Civil Works",
                "location": "Delhi NCR",
                "annual_turnover_inr": "300000000",
                "years_experience": 8,
                "capabilities": "civil works, electrical maintenance, public infrastructure",
                "certifications": "GST, PAN, ISO 9001",
            },
        )
        expect(status == 201 and company.get("id"), f"company create failed HTTP {status}")
        created_company_id = int(company["id"])
        return f"created company {created_company_id}"

    def document_add_update() -> str:
        nonlocal created_document_id
        company_id = created_company_id or pick_first_company(client)["id"]
        status, document = client.request(
            "POST",
            f"/api/companies/{company_id}/documents",
            {"document_type": "GST Registration", "file_name": "smoke_gst_registration.pdf", "status": "verified", "confidence": 0.93},
        )
        expect(status == 201 and document.get("id"), f"document create failed HTTP {status}")
        created_document_id = int(document["id"])
        patch_status, patched = client.request(
            "PATCH",
            f"/api/companies/{company_id}/documents/{created_document_id}",
            {
                "document_type": "GST Registration",
                "file_name": "smoke_gst_registration_v2.pdf",
                "status": "verified",
                "confidence": 0.95,
            },
        )
        expect(patch_status == 200 and patched.get("file_name") == "smoke_gst_registration_v2.pdf", "document update failed")
        return f"created and updated document {created_document_id}"

    def match_and_handoff() -> str:
        tender = pick_first_tender(client)
        company_id = created_company_id or pick_first_company(client)["id"]
        match_status, report = client.request(
            "POST",
            "/api/reports/check-match",
            {"tender_id": tender["id"], "company_id": company_id},
        )
        expect(match_status == 201 and "score_breakdown" in report, f"match failed HTTP {match_status}")
        handoff_status, handoff = client.request(
            "POST",
            "/api/reports/portal-handoff",
            {"tender_id": tender["id"], "company_id": company_id},
        )
        expect(handoff_status == 200, f"handoff export failed HTTP {handoff_status}")
        expect(handoff.get("portal_handoff_package", {}).get("manifest"), "handoff manifest missing")
        return f"match score {report['score']}; handoff manifest exported"

    def operator_import() -> str:
        status, result = client.request(
            "POST",
            "/api/admin/ingest/import",
            {
                "source_name": "Operator Tender Feed",
                "source_url": "https://eprocure.gov.in/eprocure/app",
                "records": [
                    {
                        "source_portal": "Operator Tender Feed",
                        "listing_type": "operator_verified",
                        "title": f"Smoke imported tender {stamp}",
                        "reference_number": f"SMOKE/{stamp}",
                        "closing_date": "31-Dec-2026 05:00 PM",
                        "bid_opening_date": "01-Jan-2027 11:00 AM",
                        "detail_url": "https://eprocure.gov.in/eprocure/app",
                        "source_url": "https://eprocure.gov.in/eprocure/app",
                    }
                ],
            },
        )
        expect(status == 201 and result.get("records_found") == 1, f"operator import failed HTTP {status}")
        return f"operator import inserted {result.get('records_inserted')} of 1"

    checks = [
        ("health/ready", health_ready),
        ("dashboard load", dashboard_load),
        ("critical listing dates", critical_dates_present),
        ("source sync/manual probe", source_sync_manual_probe),
        ("public source probe", public_source_probe),
        ("detail extraction/handoff", detail_extraction_or_handoff),
        ("batch CPPP enrichment", batch_cppp_enrichment),
        ("company onboarding", company_onboarding),
        ("document add/update", document_add_update),
        ("match and handoff export", match_and_handoff),
        ("operator import", operator_import),
    ]

    results = [run_check(name, fn) for name, fn in checks]
    for result in results:
        suffix = f" - {result.detail}" if result.detail else ""
        print(f"[{result.status}] {result.name}{suffix}")

    failures = [result for result in results if result.status != "PASS"]
    if failures:
        print(f"\n{len(failures)} functional checks failed.", file=sys.stderr)
        return 1

    if not args.keep_artifacts:
        cleanup_smoke_artifacts(Path(args.sqlite_db), stamp)
        try:
            client.request(
                "POST",
                "/api/admin/sources/probe",
                {"source_names": ["Operator Tender Feed"], "max_records_per_source": 1, "include_disabled": True},
            )
        except Exception:
            pass
        print("Smoke artifacts cleaned from local demo DB.")
    print(f"\nAll {len(results)} functional checks passed.")
    return 0


def cleanup_smoke_artifacts(db_path: Path, stamp: int) -> None:
    if not db_path.exists():
        return
    company_name = f"Smoke Demo Infra {stamp}"
    reference_number = f"SMOKE/{stamp}"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "DELETE FROM match_reports WHERE company_id IN (SELECT id FROM companies WHERE name = ?)",
            (company_name,),
        )
        connection.execute(
            "DELETE FROM company_documents WHERE company_id IN (SELECT id FROM companies WHERE name = ?)",
            (company_name,),
        )
        connection.execute("DELETE FROM companies WHERE name = ?", (company_name,))
        connection.execute("DELETE FROM tenders WHERE reference_number = ?", (reference_number,))
        connection.commit()


if __name__ == "__main__":
    raise SystemExit(main())
