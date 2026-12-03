from __future__ import annotations

import base64
import io
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from docx import Document

from app.core.identity import derive_api_key_digest
from app.db.session import SessionLocal
from app.models import IntelligenceBenchmarkRun, PartnerAccount, Tenant, UsageEvent, User


READINESS = {
    "partner_reference": "partner-tender-001",
    "buyer_account_id": "",
    "integration_surface": "tender_detail",
    "tender": {
        "title": "Security manpower services",
        "reference_number": "EXT-001",
        "work_description": "Security manpower with EPFO and ESIC compliance",
        "submission_deadline": "31-Dec-2099",
        "required_documents": "GST | PAN | EPFO | ESIC | Turnover Certificate",
    },
    "company": {
        "name": "External Bidder",
        "industry": "Security",
        "annual_turnover_inr": "12000000",
        "years_experience": 3,
        "capabilities": "security manpower",
        "documents": [
            {"document_type": "GST Registration", "file_name": "gst.pdf"},
            {"document_type": "PAN Card", "file_name": "pan.pdf"},
        ],
    },
}


def test_v1_readiness_is_immutable_idempotent_and_hash_chained(client, monkeypatch):
    first = client.post(
        "/api/v1/analyses/readiness",
        headers={"Idempotency-Key": "analysis-001"},
        json=READINESS,
    )
    assert first.status_code == 201, first.text
    payload = first.json()
    assert payload["replayed"] is False
    assert payload["snapshot"]["response"]["enterprise_evidence"]["grade"] == "metadata_only"
    assert len(payload["snapshot"]["event_hash"]) == 64

    def expensive_analysis_must_not_run(_payload):
        raise AssertionError("idempotent replay/conflict must resolve before analysis")

    monkeypatch.setattr("app.routers.v1.readiness_response", expensive_analysis_must_not_run)

    replay = client.post(
        "/api/v1/analyses/readiness",
        headers={"Idempotency-Key": "analysis-001"},
        json=READINESS,
    )
    assert replay.status_code == 201
    assert replay.json()["replayed"] is True
    assert replay.json()["snapshot"] == payload["snapshot"]

    changed = json.loads(json.dumps(READINESS))
    changed["company"]["name"] = "Different Bidder"
    conflict = client.post(
        "/api/v1/analyses/readiness",
        headers={"Idempotency-Key": "analysis-001"},
        json=changed,
    )
    assert conflict.status_code == 409

    verify = client.get("/api/v1/snapshots/chain/verify")
    assert verify.status_code == 200
    assert verify.json()["valid"] is True
    assert verify.json()["snapshots_checked"] == 1


def test_v1_document_analysis_extracts_table_threshold_and_source_locator(client):
    content = (
        "Requirement,Condition\n"
        'Turnover,"Bidder must have annual turnover not less than INR 2.5 crore during the last three financial years"\n'
    ).encode()
    response = client.post(
        "/api/v1/documents/analyze",
        files={"file": ("eligibility.csv", content, "text/csv")},
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["status"] == "completed"
    assert payload["table_count"] == 1
    clause = next(item for item in payload["output"]["clauses"] if item["requirement_type"] == "financial_turnover")
    assert clause["thresholds"][0]["amount_inr"] == 25_000_000
    assert clause["thresholds"][0]["comparator"] == "gte"
    assert clause["citation"]["reference"] == "eligibility.csv#table=1&row=2"

    stored = client.get(f"/api/v1/documents/analyses/{payload['public_id']}")
    assert stored.status_code == 200
    assert stored.json()["output"] == payload["output"]

    cited_request = json.loads(json.dumps(READINESS))
    cited_request["document_analysis_ids"] = [payload["public_id"]]
    readiness = client.post(
        "/api/v1/analyses/readiness",
        headers={"Idempotency-Key": "cited-readiness-001"},
        json=cited_request,
    )
    assert readiness.status_code == 201, readiness.text
    evidence = readiness.json()["snapshot"]["response"]["enterprise_evidence"]
    assert evidence["grade"] == "source_cited_exact"
    assert evidence["threshold_count"] == 1
    assert len(evidence["overlay_sha256"]) == 64
    assert evidence["evidence"][0]["thresholds"][0]["amount_inr"] == 25_000_000
    assert evidence["evidence"][0]["citation"]["reference"] == "eligibility.csv#table=1&row=2"


def test_v1_persists_workspace_tasks_comments_approval_reminder_and_review(client):
    deadline = datetime.now(UTC) + timedelta(days=10)
    workspace_response = client.post(
        "/api/v1/workspaces",
        json={
            "title": "EXT-001 bid room",
            "external_reference": "room-001",
            "submission_deadline": deadline.isoformat(),
        },
    )
    assert workspace_response.status_code == 201, workspace_response.text
    workspace_id = workspace_response.json()["public_id"]

    task = client.post(
        f"/api/v1/workspaces/{workspace_id}/tasks",
        json={"title": "Collect turnover certificate", "priority": "P0"},
    )
    assert task.status_code == 201
    task_id = task.json()["public_id"]
    assert client.patch(
        f"/api/v1/workspaces/{workspace_id}/tasks/{task_id}",
        json={"status": "ready_for_review"},
    ).status_code == 200
    assert client.post(
        f"/api/v1/workspaces/{workspace_id}/comments",
        json={"task_public_id": task_id, "body": "Uploaded by finance."},
    ).status_code == 201
    assert client.post(
        f"/api/v1/workspaces/{workspace_id}/approvals",
        json={"task_public_id": task_id, "stage": "financial", "decision": "approved"},
    ).status_code == 201
    assert client.post(
        f"/api/v1/workspaces/{workspace_id}/reminders",
        json={
            "task_public_id": task_id,
            "message": "Final check",
            "scheduled_for": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
        },
    ).status_code == 201
    review = client.post(
        f"/api/v1/workspaces/{workspace_id}/reviews",
        json={"reason": "Verify financial threshold", "priority": "P0"},
    )
    assert review.status_code == 201
    assert client.patch(
        f"/api/v1/workspaces/{workspace_id}/reviews/{review.json()['public_id']}",
        json={"status": "resolved", "resolution": "Verified against audited statement."},
    ).status_code == 200

    detail = client.get(f"/api/v1/workspaces/{workspace_id}")
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["tasks"]) == 1
    assert len(detail.json()["comments"]) == 1
    assert len(detail.json()["approvals"]) == 1
    assert len(detail.json()["reminders"]) == 1
    assert detail.json()["reviews"][0]["status"] == "resolved"
    audit = client.get("/api/v1/audit/chain/verify")
    assert audit.status_code == 200
    assert audit.json()["valid"] is True
    assert audit.json()["events_checked"] >= 7


def test_v1_outcome_scorecard_measures_time_conversion_and_win_rate(client):
    events = [
        {"event_type": "analysis_completed", "baseline_minutes": 120, "analyst_minutes": 40},
        {"event_type": "paid_report", "revenue_paise": 250_000},
        {"event_type": "won"},
        {"event_type": "lost"},
    ]
    for event in events:
        response = client.post("/api/v1/outcomes", json=event)
        assert response.status_code == 201, response.text
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).order_by(Tenant.id))
        db.add(
            IntelligenceBenchmarkRun(
                tenant_id=tenant.id,
                dataset_name="reviewed-250",
                extraction_version="document-intelligence-v1",
                sample_count=250,
                true_positives=940,
                false_positives=40,
                false_negatives=60,
                precision=0.9592,
                recall=0.94,
                f1=0.9495,
                exact_match_rate=0.97,
                report_json=json.dumps({"citation_accuracy": 0.99, "production_gate_passed": True}),
                created_by="review-lead",
            )
        )
        db.commit()
    scorecard = client.get("/api/v1/outcomes/scorecard")
    assert scorecard.status_code == 200
    payload = scorecard.json()
    assert payload["paid_conversion_rate"] == 100
    assert payload["win_rate"] == 50
    assert payload["minutes_saved"] == 80
    assert payload["time_reduction_rate"] == 66.67
    assert payload["attributed_revenue_paise"] == 250_000
    assert payload["minutes_saved_per_analysis"] == 80
    assert payload["benchmark_sample_count"] == 250
    assert payload["benchmark_exact_match_rate"] == 0.97
    assert payload["benchmark_citation_accuracy"] == 0.99


def test_v1_outcomes_are_idempotent_and_conflicting_reuse_is_rejected(client):
    event = {
        "external_event_id": "partner-outcome-001",
        "event_type": "paid_report",
        "revenue_paise": 199_900,
        "metadata": {"source": "checkout"},
    }
    first = client.post("/api/v1/outcomes", json=event)
    replay = client.post("/api/v1/outcomes", json=event)
    assert first.status_code == replay.status_code == 201
    assert first.json()["public_id"] == replay.json()["public_id"]
    changed = {**event, "revenue_paise": 299_900}
    conflict = client.post("/api/v1/outcomes", json=changed)
    assert conflict.status_code == 409


def test_partner_api_key_is_tenant_bound_and_scope_limited(client, monkeypatch):
    from app.core.config import get_settings

    api_key = "tai_live_abcdefghijklmnopqrstuvwxyz0123456789"
    pepper = b"p" * 32
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).order_by(Tenant.id))
        account = PartnerAccount(
            tenant_id=tenant.id,
            name="Scoped Partner",
            slug="scoped-partner",
            key_prefix=api_key[:16],
            key_digest=derive_api_key_digest(api_key, pepper).hex(),
            roles_json='["viewer"]',
            scopes_json='["analyses.read"]',
            allowed_origins_json='["https://partner.example"]',
        )
        db.add(account)
        db.commit()

    monkeypatch.setenv("API_KEY_AUTH_ENABLED", "true")
    monkeypatch.setenv("IDENTITY_HMAC_PEPPER_B64", base64.b64encode(pepper).decode())
    get_settings.cache_clear()
    try:
        missing = client.get("/api/v1/identity")
        assert missing.status_code == 401
        identity = client.get("/api/v1/identity", headers={"X-API-Key": api_key})
        assert identity.status_code == 200, identity.text
        assert identity.json()["authentication_scheme"] == "api_key"
        denied = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": api_key, "Idempotency-Key": "denied-001"},
            json=READINESS,
        )
        assert denied.status_code == 403
    finally:
        get_settings.cache_clear()


def test_exhausted_partner_entitlement_rejects_before_analysis(client, monkeypatch):
    from app.core.config import get_settings

    api_key = "tai_quota_abcdefghijklmnopqrstuvwxyz0123456789"
    pepper = b"e" * 32
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).order_by(Tenant.id))
        db.add(
            PartnerAccount(
                tenant_id=tenant.id,
                name="Exhausted Partner",
                slug="exhausted-partner",
                key_prefix=api_key[:16],
                key_digest=derive_api_key_digest(api_key, pepper).hex(),
                roles_json='["analyst"]',
                scopes_json='["analyses.read","analyses.write"]',
                monthly_analysis_limit=0,
            )
        )
        db.commit()

    monkeypatch.setenv("API_KEY_AUTH_ENABLED", "true")
    monkeypatch.setenv("IDENTITY_HMAC_PEPPER_B64", base64.b64encode(pepper).decode())
    get_settings.cache_clear()

    def expensive_analysis_must_not_run(_payload):
        raise AssertionError("quota must be checked before analysis")

    monkeypatch.setattr("app.routers.v1.readiness_response", expensive_analysis_must_not_run)
    try:
        denied = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": api_key, "Idempotency-Key": "quota-denied-001"},
            json=READINESS,
        )
        assert denied.status_code == 429
    finally:
        get_settings.cache_clear()


def test_failed_partner_compute_remains_metered_and_cannot_be_replayed_for_free(client, monkeypatch):
    from app.core.config import get_settings

    api_key = "tai_failed_compute_abcdefghijklmnopqrstuvwxyz0123456789"
    pepper = b"f" * 32
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).order_by(Tenant.id))
        account = PartnerAccount(
            tenant_id=tenant.id,
            name="Failed Compute Partner",
            slug="failed-compute-partner",
            key_prefix=api_key[:16],
            key_digest=derive_api_key_digest(api_key, pepper).hex(),
            roles_json='["analyst"]',
            scopes_json='["analyses.read","analyses.write"]',
            monthly_analysis_limit=5,
        )
        db.add(account)
        db.commit()
        account_id = account.id

    monkeypatch.setenv("API_KEY_AUTH_ENABLED", "true")
    monkeypatch.setenv("IDENTITY_HMAC_PEPPER_B64", base64.b64encode(pepper).decode())
    get_settings.cache_clear()

    def fail_after_reservation(_payload):
        raise HTTPException(status_code=503, detail="Analysis temporarily unavailable.")

    monkeypatch.setattr("app.routers.v1.readiness_response", fail_after_reservation)
    try:
        failed = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": api_key, "Idempotency-Key": "failed-compute-001"},
            json=READINESS,
        )
        assert failed.status_code == 503
        with SessionLocal() as db:
            usage = db.scalar(
                select(UsageEvent).where(
                    UsageEvent.partner_account_id == account_id,
                    UsageEvent.request_id == "failed-compute-001",
                    UsageEvent.meter == "readiness_analysis",
                )
            )
            assert usage is not None
            assert usage.quantity == 1
            assert json.loads(usage.metadata_json) == {
                "error_type": "HTTPException",
                "status": "failed",
            }

        replay = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": api_key, "Idempotency-Key": "failed-compute-001"},
            json=READINESS,
        )
        assert replay.status_code == 409
    finally:
        get_settings.cache_clear()


def test_widget_session_is_short_lived_origin_and_resource_bound(client, monkeypatch):
    from app.core.config import get_settings

    api_key = "tai_widget_abcdefghijklmnopqrstuvwxyz0123456789"
    pepper = b"q" * 32
    widget_key = b"w" * 32
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).order_by(Tenant.id))
        account = PartnerAccount(
            tenant_id=tenant.id,
            name="Widget Partner",
            slug="widget-partner",
            key_prefix=api_key[:16],
            key_digest=derive_api_key_digest(api_key, pepper).hex(),
            roles_json='["admin"]',
            scopes_json='["widget.sessions.write"]',
            allowed_origins_json='["https://partner.example"]',
            brand_json='{"name":"Partner Tender","primary_color":"#0b5fff"}',
        )
        db.add(account)
        db.commit()
        account_id = account.id

    monkeypatch.setenv("API_KEY_AUTH_ENABLED", "true")
    monkeypatch.setenv("IDENTITY_HMAC_PEPPER_B64", base64.b64encode(pepper).decode())
    monkeypatch.setenv("WIDGET_SIGNING_KEY_B64", base64.b64encode(widget_key).decode())
    get_settings.cache_clear()
    try:
        missing_snapshot = client.post(
            "/api/v1/widget/sessions",
            headers={"X-API-Key": api_key},
            json={
                "external_user_id": "customer-42",
                "tender_reference": "EXT-001",
                "company_reference": "External Bidder",
                "allowed_origin": "https://partner.example",
            },
        )
        assert missing_snapshot.status_code == 422
        session = client.post(
            "/api/v1/widget/sessions",
            headers={"X-API-Key": api_key},
            json={
                "external_user_id": "customer-42",
                "tender_reference": "EXT-001",
                "company_reference": "External Bidder",
                "allowed_origin": "https://partner.example",
                "locale": "en",
                "ttl_seconds": 300,
                "access_mode": "analysis_create",
            },
        )
        assert session.status_code == 201, session.text
        assert session.json()["access_mode"] == "analysis_create"
        assert session.json()["snapshot_id"] == ""
        token = session.json()["token"]
        headers = {
            "Authorization": f"Bearer {token}",
            "Origin": "https://partner.example",
            "Idempotency-Key": "widget-analysis-001",
        }
        allowed = client.post("/api/v1/analyses/readiness", headers=headers, json=READINESS)
        assert allowed.status_code == 201, allowed.text
        snapshot_id = allowed.json()["snapshot"]["public_id"]
        analysis_token_read = client.get(
            f"/api/v1/snapshots/{snapshot_id}",
            headers={"Authorization": f"Bearer {token}", "Origin": "https://partner.example"},
        )
        assert analysis_token_read.status_code == 403

        read_session = client.post(
            "/api/v1/widget/sessions",
            headers={"X-API-Key": api_key},
            json={
                "external_user_id": "customer-42",
                "tender_reference": "EXT-001",
                "company_reference": "External Bidder",
                "allowed_origin": "https://partner.example",
                "locale": "en",
                "ttl_seconds": 300,
                "snapshot_id": snapshot_id,
            },
        )
        assert read_session.status_code == 201, read_session.text
        assert read_session.json()["access_mode"] == "snapshot_read"
        assert read_session.json()["snapshot_id"] == snapshot_id
        read_token = read_session.json()["token"]
        read_headers = {
            "Authorization": f"Bearer {read_token}",
            "Origin": "https://partner.example",
        }
        snapshot_read = client.get(
            f"/api/v1/snapshots/{snapshot_id}",
            headers=read_headers,
        )
        assert snapshot_read.status_code == 200
        read_only_write = client.post(
            "/api/v1/analyses/readiness",
            headers={**read_headers, "Idempotency-Key": "widget-read-only-write"},
            json=READINESS,
        )
        assert read_only_write.status_code == 403
        snapshot_wrong_origin = client.get(
            f"/api/v1/snapshots/{snapshot_id}",
            headers={"Authorization": f"Bearer {read_token}", "Origin": "https://attacker.example"},
        )
        assert snapshot_wrong_origin.status_code == 403

        from app.services.analysis_snapshots import create_snapshot

        with SessionLocal() as db:
            tenant = db.scalar(select(Tenant).order_by(Tenant.id))
            other_snapshot, _ = create_snapshot(
                db,
                tenant_id=tenant.id,
                request_id="tenant-admin-snapshot",
                request_payload={"tender": "OTHER-001"},
                response_payload={"score": 1},
                model_version="test",
                prompt_version="test",
                actor="development-user",
            )
            same_resource_snapshot, _ = create_snapshot(
                db,
                tenant_id=tenant.id,
                request_id="same-resource-other-snapshot",
                request_payload={"tender": "EXT-001", "version": 2},
                response_payload={"score": 2},
                model_version="test",
                prompt_version="test",
                actor="partner-test",
                partner_account_id=account_id,
                tender_reference="EXT-001",
                company_reference="External Bidder",
            )
            db.commit()
            other_snapshot_id = other_snapshot.public_id
            same_resource_snapshot_id = same_resource_snapshot.public_id
        cross_partner_snapshot = client.get(
            f"/api/v1/snapshots/{other_snapshot_id}",
            headers=read_headers,
        )
        assert cross_partner_snapshot.status_code == 404
        exact_snapshot_denied = client.get(
            f"/api/v1/snapshots/{same_resource_snapshot_id}",
            headers=read_headers,
        )
        assert exact_snapshot_denied.status_code == 404

        wrong_origin = client.post(
            "/api/v1/analyses/readiness",
            headers={**headers, "Origin": "https://attacker.example", "Idempotency-Key": "widget-analysis-002"},
            json=READINESS,
        )
        assert wrong_origin.status_code == 403
        wrong_resource = json.loads(json.dumps(READINESS))
        wrong_resource["tender"]["reference_number"] = "OTHER-001"
        denied = client.post(
            "/api/v1/analyses/readiness",
            headers={**headers, "Idempotency-Key": "widget-analysis-003"},
            json=wrong_resource,
        )
        assert denied.status_code == 403
    finally:
        get_settings.cache_clear()


def test_partner_workspaces_are_isolated_inside_a_shared_tenant(client, monkeypatch):
    from app.core.config import get_settings

    pepper = b"r" * 32
    key_a = "tai_live_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    key_b = "tai_live_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).order_by(Tenant.id))
        for slug, key in (("partner-a", key_a), ("partner-b", key_b)):
            db.add(
                PartnerAccount(
                    tenant_id=tenant.id,
                    name=slug,
                    slug=slug,
                    key_prefix=key[:16],
                    key_digest=derive_api_key_digest(key, pepper).hex(),
                    roles_json='["admin"]',
                    scopes_json='["analyses.read","analyses.write","documents.read","documents.write","workspaces.read","workspaces.write"]',
                )
            )
        db.commit()

    monkeypatch.setenv("API_KEY_AUTH_ENABLED", "true")
    monkeypatch.setenv("IDENTITY_HMAC_PEPPER_B64", base64.b64encode(pepper).decode())
    get_settings.cache_clear()
    try:
        created = client.post(
            "/api/v1/workspaces",
            headers={"X-API-Key": key_a},
            json={"title": "Partner A room", "external_reference": "shared-reference"},
        )
        assert created.status_code == 201, created.text
        workspace_id = created.json()["public_id"]

        partner_b_workspace = client.post(
            "/api/v1/workspaces",
            headers={"X-API-Key": key_b},
            json={"title": "Partner B room", "external_reference": "shared-reference"},
        )
        assert partner_b_workspace.status_code == 201, partner_b_workspace.text
        assert partner_b_workspace.json()["public_id"] != workspace_id

        assert client.get(
            f"/api/v1/workspaces/{workspace_id}", headers={"X-API-Key": key_a}
        ).status_code == 200
        assert client.get(
            f"/api/v1/workspaces/{workspace_id}", headers={"X-API-Key": key_b}
        ).status_code == 404
        assert client.patch(
            f"/api/v1/workspaces/{workspace_id}",
            headers={"X-API-Key": key_b},
            json={"title": "stolen"},
        ).status_code == 404
        partner_b_list = client.get("/api/v1/workspaces", headers={"X-API-Key": key_b}).json()
        assert [item["public_id"] for item in partner_b_list] == [
            partner_b_workspace.json()["public_id"]
        ]

        readiness_a = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": key_a, "Idempotency-Key": "shared-analysis-key"},
            json=READINESS,
        )
        readiness_b = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": key_b, "Idempotency-Key": "shared-analysis-key"},
            json=READINESS,
        )
        assert readiness_a.status_code == readiness_b.status_code == 201
        assert readiness_a.json()["replayed"] is False
        assert readiness_b.json()["replayed"] is False
        assert readiness_a.json()["snapshot"]["public_id"] != readiness_b.json()["snapshot"]["public_id"]

        document_a = client.post(
            "/api/v1/documents/analyze",
            headers={"X-API-Key": key_a},
            files={
                "file": (
                    "partner-a.csv",
                    b"Requirement,Condition\nTurnover,Minimum INR 1 crore\n",
                    "text/csv",
                )
            },
        )
        assert document_a.status_code == 201, document_a.text
        analysis_id = document_a.json()["public_id"]
        assert client.get(
            f"/api/v1/documents/analyses/{analysis_id}",
            headers={"X-API-Key": key_b},
        ).status_code == 404
        stolen_evidence_request = json.loads(json.dumps(READINESS))
        stolen_evidence_request["document_analysis_ids"] = [analysis_id]
        denied_evidence = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": key_b, "Idempotency-Key": "stolen-evidence"},
            json=stolen_evidence_request,
        )
        assert denied_evidence.status_code == 404
        recovered_after_failed_reservation = client.post(
            "/api/v1/analyses/readiness",
            headers={"X-API-Key": key_b, "Idempotency-Key": "stolen-evidence"},
            json=READINESS,
        )
        assert recovered_after_failed_reservation.status_code == 201
    finally:
        get_settings.cache_clear()


def test_oidc_identity_requires_verified_email_and_bound_issuer_subject(client, monkeypatch):
    from app.core.config import Settings
    from app.core.enterprise_auth import _authenticate_oidc

    issuer = "https://identity.example.com"
    subject = "00u-enterprise-user"
    with SessionLocal() as db:
        user = db.scalar(select(User).order_by(User.id))
        assert user is not None
        user.role = "admin"
        user.oidc_issuer = issuer
        user.oidc_subject = subject
        db.commit()
        tenant = db.get(Tenant, user.tenant_id)
        claims = {
            "sub": subject,
            "email": user.email,
            "email_verified": True,
            "tenant_slug": tenant.slug,
            "roles": [user.role],
        }
        settings = Settings(
            environment="test",
            oidc_issuer=issuer,
            oidc_audience="tenderai-api",
            oidc_jwks_url=f"{issuer}/.well-known/jwks.json",
            oidc_allowed_hosts="identity.example.com",
            _env_file=None,
        )

        monkeypatch.setattr("app.core.enterprise_auth._decode_oidc_token", lambda _token, _settings: claims)
        principal = _authenticate_oidc("signed-token", db, settings)
        assert principal.tenant_db_id == tenant.id
        assert principal.authentication_scheme == "oidc"

        monkeypatch.setattr(
            "app.core.enterprise_auth._decode_oidc_token",
            lambda _token, _settings: {**claims, "email_verified": False},
        )
        with pytest.raises(HTTPException) as unverified:
            _authenticate_oidc("signed-token", db, settings)
        assert unverified.value.status_code == 401

        monkeypatch.setattr(
            "app.core.enterprise_auth._decode_oidc_token",
            lambda _token, _settings: {**claims, "sub": "recycled-subject"},
        )
        with pytest.raises(HTTPException) as unbound:
            _authenticate_oidc("signed-token", db, settings)
        assert unbound.value.status_code == 401


def test_widget_origin_rejects_invalid_port_without_server_error():
    from app.services.widget_sessions import canonical_origin

    with pytest.raises(HTTPException) as exc_info:
        canonical_origin("https://partner.example:99999")

    assert exc_info.value.status_code == 422


def test_v1_encrypted_vault_metadata_download_and_expiry_fields(client):
    company_id = client.get("/api/companies").json()[0]["id"]
    expiry = datetime.now(UTC) + timedelta(days=90)
    uploaded = client.post(
        f"/api/v1/companies/{company_id}/documents",
        data={
            "document_type": "GST Registration",
            "issuer": "Government GST Network",
            "document_number_masked": "27AB****1Z5",
            "expires_at": expiry.isoformat(),
        },
        files={"file": ("gst-evidence.txt", b"GST registration evidence", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    payload = uploaded.json()
    assert payload["status"] == "needs_review"
    assert payload["content_sha256"]
    assert payload["stored_object_public_id"].startswith("obj_")

    updated = client.patch(
        f"/api/v1/companies/{company_id}/documents/{payload['public_id']}",
        json={"status": "verified", "confidence": 0.98},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "verified"
    listed = client.get(f"/api/v1/companies/{company_id}/documents")
    assert listed.status_code == 200
    assert listed.json()[0]["document_number_masked"] == "27AB****1Z5"

    downloaded = client.get(
        f"/api/v1/companies/{company_id}/documents/{payload['public_id']}/download"
    )
    assert downloaded.status_code == 200
    assert downloaded.content == b"GST registration evidence"
    assert downloaded.headers["cache-control"] == "private, no-store"


def test_v1_annexure_autofill_is_persisted_metered_and_downloaded(client):
    workspace = client.post(
        "/api/v1/workspaces",
        json={"title": "Annexure bid room", "external_reference": "annexure-room-001"},
    ).json()
    source = io.BytesIO()
    template = Document()
    template.add_paragraph("Bidder: {{company_name}}")
    template.add_table(rows=1, cols=1).cell(0, 0).text = "GST: {{gst}}"
    template.save(source)

    response = client.post(
        f"/api/v1/workspaces/{workspace['public_id']}/annexures/render",
        data={
            "output_filename": "filled-annexure.docx",
            "replacements_json": json.dumps(
                {"company_name": "TenderAI Bidder", "gst": "27ABCDE1234F1Z5"}
            ),
        },
        files={
            "template": (
                "annexure-template.docx",
                source.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["x-tenderai-object-id"].startswith("obj_")
    assert response.headers["x-tenderai-replacements"] == "2"
    rendered = Document(io.BytesIO(response.content))
    assert rendered.paragraphs[0].text == "Bidder: TenderAI Bidder"
    assert rendered.tables[0].cell(0, 0).text == "GST: 27ABCDE1234F1Z5"

    quote = client.get("/api/v1/billing/quote")
    assert quote.status_code == 200, quote.text
    charge = next(item for item in quote.json()["charges"] if item["meter"] == "annexure_export")
    assert charge["quantity"] == 1
    assert quote.json()["monthly_platform_fee_paise"] == 4_900_000
