import pytest
from fastapi import HTTPException
from pydantic import ValidationError


def test_health_ready_and_security_headers(client):
    response = client.get("/health", headers={"X-Request-ID": "buyer-demo-001"})

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["x-request-id"] == "buyer-demo-001"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"

    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "database": "ok"}

    healthz = client.get("/healthz")
    assert healthz.status_code == 200
    assert healthz.json()["status"] == "ok"


def test_admin_production_readiness_exposes_market_checks(client):
    response = client.get("/api/admin/production-readiness")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] in {"market_ready", "action_required"}
    assert payload["environment"] == "test"
    assert any(check["key"] == "api_key_auth" for check in payload["checks"])
    assert any(check["key"] == "portal_guardrails" and check["status"] == "pass" for check in payload["checks"])


def test_api_key_dependencies_enforce_when_enabled(monkeypatch):
    from app.core.auth import require_admin_api_key, require_partner_api_key
    from app.core.config import get_settings

    monkeypatch.setenv("API_KEY_AUTH_ENABLED", "true")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-secret")
    monkeypatch.setenv("PARTNER_API_KEYS", "partner-a,partner-b")
    get_settings.cache_clear()
    try:
        assert require_admin_api_key("admin-secret") == "admin-api-key"
        assert require_partner_api_key("partner-b") == "partner-api-key"
        with pytest.raises(HTTPException) as invalid_admin:
            require_admin_api_key("wrong")
        assert invalid_admin.value.status_code == 401
        with pytest.raises(HTTPException) as invalid_partner:
            require_partner_api_key("")
        assert invalid_partner.value.status_code == 401
    finally:
        get_settings.cache_clear()


def test_production_environment_always_requires_api_keys(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("API_KEY_AUTH_ENABLED", "false")
    get_settings.cache_clear()
    try:
        assert get_settings().api_key_auth_required is True
    finally:
        get_settings.cache_clear()


def test_deployed_environments_fail_closed_and_unknown_names_are_rejected(monkeypatch):
    from app.core.config import Settings

    staging = Settings(environment="staging", enable_api_docs=None, enable_legacy_api=None, _env_file=None)
    assert staging.api_key_auth_required is True
    assert staging.api_docs_enabled is False
    assert staging.legacy_api_enabled is False

    monkeypatch.delenv("ENVIRONMENT", raising=False)
    assert Settings(_env_file=None).environment == "production"

    with pytest.raises(ValidationError):
        Settings(environment="prod", _env_file=None)


def test_oidc_endpoints_require_canonical_https_and_exact_host_allowlist():
    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(
            environment="test",
            oidc_issuer="http://id.example.com",
            oidc_audience="tenderai",
            oidc_jwks_url="https://id.example.com/.well-known/jwks.json",
            oidc_allowed_hosts="id.example.com",
            _env_file=None,
        )

    configured = Settings(
        environment="test",
        oidc_issuer="https://id.example.com",
        oidc_audience="tenderai",
        oidc_jwks_url="https://id.example.com/.well-known/jwks.json",
        oidc_allowed_hosts="id.example.com",
        _env_file=None,
    )
    assert configured.oidc_enabled is True


def test_seeded_match_flow(client):
    tenders = client.get("/api/tenders?limit=5").json()
    companies = client.get("/api/companies").json()

    assert tenders["total"] > 0
    assert companies

    report = client.post(
        "/api/reports/check-match",
        json={"tender_id": tenders["items"][0]["id"], "company_id": companies[0]["id"]},
    )

    assert report.status_code == 201
    payload = report.json()
    assert 0 <= payload["score"] <= 100
    assert payload["model_version"] == "hybrid-v1-bid-readiness"
    assert payload["score_breakdown"]
    assert "source_quality" in payload["score_breakdown"]
    assert payload["score_rationale"]
    assert payload["automation_summary"]["total_requirements"] >= len(payload["requirement_matrix"])
    assert payload["automation_summary"]["recommended_next_step"]
    assert payload["bid_pack_manifest"]
    assert all(item["requirement_id"] for item in payload["requirement_matrix"])
    assert all(item["action_required"] for item in payload["requirement_matrix"])
    assert payload["monetization_signal"]
    assert payload["monetization_signal_details"]["suggested_price_band"]
    assert payload["ai_assist"]["analysis_mode"] in {"rules_only", "fallback_rules", "llm_assisted"}
    assert len(payload["readiness_fingerprint"]) == 20


def test_bid_copilot_returns_grounded_answer_with_evidence(client):
    tender = client.get("/api/tenders?limit=1").json()["items"][0]
    company = client.get("/api/companies").json()[0]

    response = client.post(
        "/api/reports/copilot",
        json={
            "tender_id": tender["id"],
            "company_id": company["id"],
            "question": "Should we bid, and what could disqualify us?",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["analysis_mode"] == "grounded_rules"
    assert payload["llm_used"] is False
    assert payload["answer"]
    assert 0 <= payload["confidence"] <= 100
    assert {item["source_type"] for item in payload["evidence"]} >= {"readiness", "tender", "vault"}
    assert payload["recommended_actions"]
    assert "Which documents are missing or weak?" in payload["suggested_questions"]


def test_admin_can_delete_company_with_explicit_name_confirmation(client):
    company = client.post(
        "/api/companies",
        json={"name": "Disposable Bidder", "industry": "Testing"},
    ).json()
    document = client.post(
        f"/api/companies/{company['id']}/documents",
        json={"document_type": "GST Registration", "file_name": "gst.pdf"},
    )
    assert document.status_code == 201

    tender = client.get("/api/tenders?limit=1").json()["items"][0]
    report = client.post(
        "/api/reports/check-match",
        json={"tender_id": tender["id"], "company_id": company["id"]},
    )
    assert report.status_code == 201

    rejected = client.request(
        "DELETE",
        f"/api/admin/companies/{company['id']}",
        json={"confirm_name": "wrong name"},
    )
    assert rejected.status_code == 422
    assert client.get(f"/api/companies/{company['id']}").status_code == 200

    deleted = client.request(
        "DELETE",
        f"/api/admin/companies/{company['id']}",
        json={"confirm_name": company["name"]},
    )
    assert deleted.status_code == 200
    payload = deleted.json()
    assert payload["company_name"] == "Disposable Bidder"
    assert payload["documents_deleted"] == 1
    assert payload["reports_deleted"] == 1
    assert client.get(f"/api/companies/{company['id']}").status_code == 404
    assert all(item["id"] != company["id"] for item in client.get("/api/companies").json())
    assert any(item["action"] == "company.deleted" for item in client.get("/api/admin/audit-logs").json())


def test_integration_contract_explains_buyer_website_upgrade(client):
    response = client.get("/api/reports/integration-contract")

    assert response.status_code == 200
    payload = response.json()
    assert payload["model_version"] == "hybrid-v1-bid-readiness"
    assert "Classic Tender" in payload["buyer_positioning"]
    assert any(item["mode"] == "stateless_api" for item in payload["integration_modes"])
    assert any(item["mode"] == "classic_tender_partner_api" for item in payload["integration_modes"])
    assert "website_upgrade_slots" in payload
    assert any("AI bid readiness" in item for item in payload["website_upgrade_slots"])


def test_prompt_contract_exposes_zero_submission_risk_guardrail(client):
    response = client.get("/api/reports/prompt-contract")

    assert response.status_code == 200
    payload = response.json()
    assert payload["prompt_version"].startswith("bid-readiness-hybrid-")
    assert "Do not attempt direct state submission" in payload["system_prompt"]
    assert "Do not output execution scripts" in payload["master_prompt"]


def test_portal_handoff_package_has_provenance_and_manifest(client):
    tenders = client.get("/api/tenders?limit=1").json()
    companies = client.get("/api/companies").json()

    response = client.post(
        "/api/reports/portal-handoff",
        json={"tender_id": tenders["items"][0]["id"], "company_id": companies[0]["id"]},
    )

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "prompt_version",
        "executive_summary",
        "compliance_matrix",
        "bid_readiness_gap_matrix",
        "compliance_mapping",
        "portal_handoff_package",
        "anomalies_risks",
    }
    assert 0 <= payload["executive_summary"]["bid_confidence_score"] <= 100
    assert payload["compliance_matrix"]
    assert all(item["source_text_verbatim"] for item in payload["compliance_matrix"])
    assert all(item["page_reference"] for item in payload["compliance_matrix"])
    assert payload["portal_handoff_package"]["manifest"]
    constraints = " ".join(payload["portal_handoff_package"]["portal_handoff_constraints"]).lower()
    assert "captcha" in constraints
    assert "auto-submit" in constraints


def test_stateless_bid_readiness_api_returns_white_label_package(client):
    response = client.post(
        "/api/reports/bid-readiness",
        json={
            "partner_reference": "partner-tender-001",
            "tender": {
                "title": "Security manpower services",
                "reference_number": "EXT-001",
                "work_description": "Deployment of security manpower with EPFO and ESIC compliance",
                "tender_value_inr": "50000000",
                "emd_amount_inr": "100000",
                "submission_deadline": "31-Dec-2099",
                "required_documents": "GST | PAN | EPFO | ESIC | Experience Certificate | Turnover Certificate | EMD",
            },
            "company": {
                "name": "External Bidder",
                "industry": "Security",
                "annual_turnover_inr": "12000000",
                "years_experience": 2,
                "capabilities": "security manpower",
                "documents": [
                    {"document_type": "GST Registration", "file_name": "gst.pdf"},
                    {"document_type": "PAN Card", "file_name": "pan.pdf"},
                ],
            },
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["partner_reference"] == "partner-tender-001"
    assert payload["model_version"] == "hybrid-v1-bid-readiness"
    assert payload["requirement_matrix"]
    assert payload["bid_plan"]
    assert payload["bid_pack_manifest"]
    assert payload["automation_summary"]["critical_blockers"] >= 1
    assert payload["monetization_signal"] == "assisted_bid_pack"
    assert payload["monetization_signal_details"]["upsell_type"] == "Assisted Bid Pack"
    assert payload["ai_assist"]["llm_used"] is False
    assert len(payload["readiness_fingerprint"]) == 20
    assert "Stateless white-label" in " ".join(payload["integration_notes"])


def test_partner_readiness_check_returns_classic_tender_widget(client):
    request_payload = {
        "partner_reference": "classic-tender-demo-001",
        "buyer_account_id": "classic-tender-enterprise-demo",
        "integration_surface": "tender_detail",
        "tender": {
            "title": "Security manpower services",
            "reference_number": "EXT-001",
            "work_description": "Deployment of security manpower with EPFO and ESIC compliance",
            "tender_value_inr": "50000000",
            "emd_amount_inr": "100000",
            "submission_deadline": "31-Dec-2099",
            "required_documents": "GST | PAN | EPFO | ESIC | Experience Certificate | Turnover Certificate | EMD",
        },
        "company": {
            "name": "External Bidder",
            "industry": "Security",
            "annual_turnover_inr": "12000000",
            "years_experience": 2,
            "capabilities": "security manpower",
            "documents": [
                {"document_type": "GST Registration", "file_name": "gst.pdf"},
                {"document_type": "PAN Card", "file_name": "pan.pdf"},
            ],
        },
    }
    response = client.post(
        "/api/partner/readiness-check",
        headers={"X-Request-ID": "classic-tender-request-1", "Idempotency-Key": "idem-classic-001"},
        json=request_payload,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["buyer_account_id"] == "classic-tender-enterprise-demo"
    assert payload["request_id"] == "classic-tender-request-1"
    assert payload["integration_surface"] == "tender_detail"
    assert payload["widget_payload"]["component"] == "classic_tender_ai_readiness_widget"
    assert payload["widget_payload"]["primary_cta"] == "Get assisted bid pack"
    assert payload["integration_security"]["auth_mode"] == "development_disabled"
    assert payload["integration_security"]["request_id"] == "classic-tender-request-1"
    assert payload["integration_security"]["idempotency_key"] == "idem-classic-001"
    assert payload["monetization_signal_details"]["bid_support_revenue_opportunity"] == "high"
    assert any("Classic Tender" in item for item in payload["acquisition_pitch"])

    replay = client.post(
        "/api/partner/readiness-check",
        headers={"X-Request-ID": "classic-tender-request-2", "Idempotency-Key": "idem-classic-001"},
        json=request_payload,
    )
    assert replay.status_code == 200
    assert replay.json()["request_id"] == "classic-tender-request-1"

    usage = client.get("/api/admin/partner-usage")
    assert usage.status_code == 200
    usage_payload = usage.json()
    assert usage_payload["total_requests"] == 1
    assert usage_payload["unique_buyers"] == 1
    assert usage_payload["high_revenue_opportunities"] == 1
    assert usage_payload["latest_requests"][0]["request_id"] == "classic-tender-request-1"
    assert usage_payload["latest_requests"][0]["readiness_fingerprint"] == payload["readiness_fingerprint"]


def test_partner_integration_status_is_buyer_demo_safe(client):
    response = client.get("/api/partner/integration-status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["model_version"] == "hybrid-v1-bid-readiness"
    assert payload["default_model"] == "gpt-5.4-nano"
    assert "tender_detail" in payload["supported_surfaces"]
    assert any("No CAPTCHA" in item for item in payload["guardrails"])
    assert "Readiness fingerprint" in payload["response_features"]


def test_stateless_bid_readiness_batch_ranks_partner_tenders(client):
    response = client.post(
        "/api/reports/bid-readiness/batch",
        json={
            "partner_reference": "daily-alert-batch",
            "company": {
                "name": "Batch Bidder",
                "industry": "Civil Works",
                "annual_turnover_inr": "250000000",
                "years_experience": 7,
                "capabilities": "civil maintenance",
                "documents": [
                    {"document_type": "GST Registration", "file_name": "gst.pdf"},
                    {"document_type": "PAN Card", "file_name": "pan.pdf"},
                    {"document_type": "Turnover Certificate", "file_name": "turnover.pdf"},
                    {"document_type": "Experience Certificate", "file_name": "experience.pdf"},
                ],
            },
            "tenders": [
                {
                    "tender_id": "fit-001",
                    "title": "Civil maintenance work",
                    "reference_number": "FIT-001",
                    "work_description": "Civil maintenance and repair",
                    "tender_value_inr": "10000000",
                    "submission_deadline": "31-Dec-2099",
                    "required_documents": "GST | PAN | Experience Certificate | Turnover Certificate",
                },
                {
                    "tender_id": "blocked-001",
                    "title": "Manpower with EMD and ESIC",
                    "reference_number": "BLOCK-001",
                    "work_description": "Security manpower",
                    "tender_value_inr": "10000000",
                    "emd_amount_inr": "250000",
                    "submission_deadline": "31-Dec-2099",
                    "required_documents": "GST | PAN | ESIC | EMD",
                },
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert payload["items"][0]["critical_blockers"] <= payload["items"][1]["critical_blockers"]
    assert payload["items"][0]["monetization_signal_details"]["suggested_price_band"]
    assert payload["items"][0]["analysis_mode"] == "rules_only"
    assert all(len(item["readiness_fingerprint"]) == 20 for item in payload["items"])


def test_shortlist_and_document_gap_analytics(client):
    company = client.get("/api/companies").json()[0]

    shortlist = client.get(f"/api/reports/shortlist/{company['id']}?limit=5")
    assert shortlist.status_code == 200
    shortlist_payload = shortlist.json()
    assert shortlist_payload["company_id"] == company["id"]
    assert shortlist_payload["items"]
    assert shortlist_payload["total_considered"] >= len(shortlist_payload["items"])
    assert all("monetization_signal" in item for item in shortlist_payload["items"])

    gaps = client.get(f"/api/reports/document-gaps/{company['id']}?limit=10")
    assert gaps.status_code == 200
    gaps_payload = gaps.json()
    assert gaps_payload["company_id"] == company["id"]
    assert gaps_payload["tenders_analyzed"] > 0
    assert "recommended_bundle" in gaps_payload


def test_report_markdown_export(client):
    tenders = client.get("/api/tenders?limit=1").json()
    company = client.get("/api/companies").json()[0]
    report = client.post(
        "/api/reports/check-match",
        json={"tender_id": tenders["items"][0]["id"], "company_id": company["id"]},
    ).json()

    response = client.get(f"/api/reports/{report['id']}/brief.md")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert "# TenderAI Bid Readiness Brief" in response.text
    assert "## Bid Action Plan" in response.text


def test_batch_tender_enrichment_updates_listing_record(client, monkeypatch):
    from app.adapters.base import TenderListing
    from app.routers import tenders as tender_router

    tenders = client.get("/api/tenders?limit=50").json()["items"]
    first_tender = next((item for item in tenders if item["data_quality_label"] != "enriched"), None)
    if first_tender is None:
        pytest.skip("seed data has no listing-only tender to enrich")

    def fake_extract_tender_detail(tender):
        return {
            "buyer_organisation": "Smoke Buyer",
            "buyer_department": "Smoke Department",
            "product_category": "Electrical Works",
            "work_description": "Verified detail extraction workflow",
            "tender_value_inr": "1000000",
            "published_date": "01-Jan-2026 10:00 AM",
            "required_documents": "GST | PAN",
        }

    def fake_fetch_source_listings(config, max_records=100):
        return [
            TenderListing(
                source_portal=first_tender["source_portal"],
                listing_type="latest_tender",
                title=first_tender["title"],
                reference_number=first_tender["reference_number"],
                closing_date=first_tender["submission_deadline"],
                bid_opening_date=first_tender["bid_opening_date"],
                detail_url=first_tender["detail_url"],
                source_url=first_tender["source_url"],
            )
        ]

    monkeypatch.setattr(tender_router, "extract_tender_detail", fake_extract_tender_detail)
    monkeypatch.setattr(tender_router, "fetch_source_listings", fake_fetch_source_listings)

    response = client.post(
        "/api/tenders/enrich",
        json={"source_portal": first_tender["source_portal"], "limit": 1, "only_listing_only": False},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["requested"] == 1
    assert payload["enriched"] == 1
    assert payload["items"][0]["status"] == "enriched"

    updated = client.get(f"/api/tenders/{payload['items'][0]['tender_id']}").json()
    assert updated["buyer_organisation"] == "Smoke Buyer"
    assert updated["data_quality_label"] in {"partial", "enriched"}


def test_tender_document_clause_extraction_updates_required_documents(client, monkeypatch):
    from app.routers import tenders as tender_router

    tender = client.get("/api/tenders?limit=1").json()["items"][0]

    def fake_fetch_tender_document_content(tender_obj, document_index, db):
        text = """
        The bidder should have average annual turnover of Rs. 2 crore during the last three financial years.
        Earnest Money Deposit (EMD) of Rs. 1,20,000 shall be submitted.
        GST registration and PAN card are mandatory.
        """
        return "eligibility.txt", text.encode("utf-8"), "text/plain"

    monkeypatch.setattr(tender_router, "fetch_tender_document_content", fake_fetch_tender_document_content)

    response = client.post(f"/api/tenders/{tender['id']}/documents/0/extract-clauses")

    assert response.status_code == 200
    payload = response.json()
    assert payload["extraction_status"] == "clauses_extracted"
    assert payload["pages_extracted"] == 1
    assert payload["clauses_found"] >= 3
    assert any(item["threshold_inr"] == 20_000_000 for item in payload["clauses"])
    assert all(item["page_reference"] == "eligibility.txt#page=1" for item in payload["clauses"])

    updated = client.get(f"/api/tenders/{tender['id']}").json()
    assert "Turnover threshold" in updated["required_documents"]
    assert "eligibility.txt#page=1" in updated["required_documents"]


def test_tender_document_bulk_import_accepts_human_downloaded_files(client, monkeypatch):
    from app.db.session import SessionLocal
    from app.models import Tender
    from app.routers import tenders as tender_router
    from app.services.tender_document_cache import TenderDocumentImportItem, TenderDocumentImportSummary

    tender = client.get("/api/tenders?limit=1").json()["items"][0]
    with SessionLocal() as db:
        record = db.get(Tender, tender["id"])
        record.document_names = "Tendernotice_1.pdf"
        record.document_links = "https://eprocure.gov.in/eprocure/app?session=T"
        db.commit()

    def fake_import(tender_obj, payloads, db):
        assert tender_obj.id == tender["id"]
        assert payloads[0][0] == "Tendernotice_1.pdf"
        assert payloads[0][1] == b"%PDF-official"
        return TenderDocumentImportSummary(
            cached_document_names=("Tendernotice_1.pdf",),
            items=(TenderDocumentImportItem("Tendernotice_1.pdf", "cached", "Stored."),),
        )

    monkeypatch.setattr(tender_router, "import_tender_document_payloads", fake_import)

    response = client.post(
        f"/api/tenders/{tender['id']}/documents/import",
        files=[("files", ("Tendernotice_1.pdf", b"%PDF-official", "application/pdf"))],
    )

    assert response.status_code == 200
    assert response.json()["cached_document_names"] == ["Tendernotice_1.pdf"]
    assert response.json()["rejected"] == 0


def test_tender_detail_refresh_reports_captcha_import_requirement(client, monkeypatch):
    from app.routers import tenders as tender_router
    from app.services.tender_document_cache import TenderDocumentCacheSummary

    tender = client.get("/api/tenders?limit=1").json()["items"][0]
    monkeypatch.setattr(
        tender_router,
        "extract_tender_detail",
        lambda _tender: {
            "document_names": "Tendernotice_1.pdf",
            "document_links": "https://eprocure.gov.in/eprocure/app?session=T",
        },
    )
    monkeypatch.setattr(
        tender_router,
        "cache_tender_document_pack",
        lambda _tender, _db: TenderDocumentCacheSummary(
            requested=1,
            cached=0,
            already_cached=0,
            failed=1,
            manual_upload_required=1,
            errors=("CAPTCHA required",),
        ),
    )

    response = client.post(f"/api/tenders/{tender['id']}/refresh-detail")

    assert response.status_code == 200
    assert response.json()["document_cache_status"] == "manual_upload_required"
    assert response.json()["documents_cached"] == 0
    assert response.json()["documents_total"] == 1


def test_company_create_rejects_extra_fields(client):
    response = client.post(
        "/api/companies",
        json={"name": "Extra Field Bidder", "tenant_id": 999},
    )

    assert response.status_code == 422


def test_company_document_update_validates_confidence(client):
    company = client.get("/api/companies").json()[0]
    document = client.get(f"/api/companies/{company['id']}/documents").json()[0]

    response = client.patch(
        f"/api/companies/{company['id']}/documents/{document['id']}",
        json={
            "document_type": document["document_type"],
            "file_name": document["file_name"],
            "status": "verified",
            "confidence": 1.5,
        },
    )

    assert response.status_code == 422


def test_company_document_upload_stores_file_locally(client):
    company = client.get("/api/companies").json()[0]

    response = client.post(
        f"/api/companies/{company['id']}/documents/upload",
        data={"document_type": "GST Registration", "status": "verified", "confidence": "0.91"},
        files={"file": ("gst-demo.txt", b"GST registration evidence", "text/plain")},
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["file_name"] == "gst-demo.txt"
    assert payload["storage_path"]
    assert payload["confidence"] == 0.91

    download = client.get(f"/api/companies/{company['id']}/documents/{payload['id']}/download")
    assert download.status_code == 200
    assert download.content == b"GST registration evidence"


def test_company_document_validation_checks_filename_and_uploaded_content(client):
    company = client.get("/api/companies").json()[0]
    existing_document = client.get(f"/api/companies/{company['id']}/documents").json()[0]

    metadata_check = client.post(f"/api/companies/{company['id']}/documents/{existing_document['id']}/validate")
    assert metadata_check.status_code == 200
    metadata_payload = metadata_check.json()
    assert metadata_payload["verdict"] in {"filename_match", "needs_file"}
    assert metadata_payload["warnings"]

    upload = client.post(
        f"/api/companies/{company['id']}/documents/upload",
        data={"document_type": "GST Registration", "status": "needs_review", "confidence": "0.4"},
        files={
            "file": (
                "wrong-looking-name.txt",
                b"Goods and Services Tax GSTIN registration certificate for bidder",
                "text/plain",
            )
        },
    ).json()

    validation = client.post(f"/api/companies/{company['id']}/documents/{upload['id']}/validate")
    assert validation.status_code == 200
    payload = validation.json()
    assert payload["verdict"] == "matched"
    assert payload["content_score"] >= 70
    assert "gst" in payload["signals"]
    assert payload["updated_status"] == "verified"


def test_rfp_response_draft_uses_company_tender_and_evidence(client):
    tender = client.get("/api/tenders?limit=1").json()["items"][0]
    company = client.get("/api/companies").json()[0]

    response = client.post(
        "/api/reports/rfp-response-draft",
        json={
            "tender_id": tender["id"],
            "company_id": company["id"],
            "question": "Describe your technical approach and statutory compliance evidence.",
            "tone": "technical",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["tender_id"] == tender["id"]
    assert payload["company_id"] == company["id"]
    assert payload["confidence"] >= 45
    assert company["name"] in payload["draft"]
    assert "Evidence to attach" in payload["draft"]
    assert payload["follow_up_actions"]
