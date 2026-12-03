from __future__ import annotations

import base64
import json

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models import Tenant
from app.services.persistent_audit import append_audit_event, verify_persistent_audit


def test_persistent_audit_is_tenant_chained_and_detects_payload_tampering():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        tenant = Tenant(name="Audit Tenant", slug="audit-tenant")
        other = Tenant(name="Other Tenant", slug="other-tenant")
        db.add_all([tenant, other])
        db.flush()
        first = append_audit_event(
            db,
            tenant_id=tenant.id,
            actor="user:one",
            action="workspace.created",
            resource_type="bid_workspace",
            resource_id="bid_001",
            metadata={"status": "draft"},
        )
        second = append_audit_event(
            db,
            tenant_id=tenant.id,
            actor="user:one",
            action="workspace.updated",
            resource_type="bid_workspace",
            resource_id="bid_001",
            metadata={"status": "in_review"},
        )
        append_audit_event(
            db,
            tenant_id=other.id,
            actor="user:two",
            action="workspace.created",
            resource_type="bid_workspace",
            resource_id="bid_002",
        )
        db.commit()

        verified = verify_persistent_audit(db, tenant_id=tenant.id)
        assert verified.valid is True
        assert verified.events_checked == 2
        assert first.sequence == 1
        assert second.sequence == 2
        assert second.previous_hash == first.event_hash
        assert verify_persistent_audit(db, tenant_id=other.id).events_checked == 1

        second.payload_json = second.payload_json.replace("in_review", "approved")
        db.flush()
        tampered = verify_persistent_audit(db, tenant_id=tenant.id)
        assert tampered.valid is False
        assert tampered.reason == "event_hash_mismatch"
    engine.dispose()


def test_persistent_audit_uses_external_key_and_supports_rotation_ring(monkeypatch):
    from app.core.config import get_settings

    key = b"a" * 32
    encoded = base64.b64encode(key).decode()
    monkeypatch.setenv("AUDIT_SIGNING_KEY_B64", encoded)
    monkeypatch.setenv("AUDIT_SIGNING_KEY_ID", "audit-2026-q3")
    monkeypatch.setenv("AUDIT_VERIFICATION_KEYS_JSON", "{}")
    get_settings.cache_clear()

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            tenant = Tenant(name="Keyed Audit Tenant", slug="keyed-audit-tenant")
            db.add(tenant)
            db.flush()
            event = append_audit_event(
                db,
                tenant_id=tenant.id,
                actor="user:one",
                action="snapshot.created",
                resource_type="analysis_snapshot",
                resource_id="snp_001",
                metadata={"event_hash": "f" * 64},
            )
            db.commit()
            assert event.integrity_version == 2
            assert event.signing_key_id == "audit-2026-q3"
            assert verify_persistent_audit(db, tenant_id=tenant.id).valid is True

            event.integrity_version = 1
            downgraded = verify_persistent_audit(db, tenant_id=tenant.id)
            assert downgraded.valid is False
            assert downgraded.reason == "legacy_unkeyed_event_forbidden"
            event.integrity_version = 2

            monkeypatch.delenv("AUDIT_SIGNING_KEY_B64")
            monkeypatch.delenv("AUDIT_SIGNING_KEY_ID")
            get_settings.cache_clear()
            unavailable = verify_persistent_audit(db, tenant_id=tenant.id)
            assert unavailable.valid is False
            assert unavailable.reason == "signing_key_unavailable"

            monkeypatch.setenv(
                "AUDIT_VERIFICATION_KEYS_JSON",
                json.dumps({"audit-2026-q3": encoded}),
            )
            get_settings.cache_clear()
            assert verify_persistent_audit(db, tenant_id=tenant.id).valid is True
    finally:
        get_settings.cache_clear()
        engine.dispose()
