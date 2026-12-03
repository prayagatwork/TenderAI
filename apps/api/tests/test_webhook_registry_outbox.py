from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import Base
from app.models import OutboxEvent, PartnerAccount, Tenant, WebhookEndpoint
from app.services.webhook_delivery import (
    WEBHOOK_ID_HEADER,
    WebhookDeliveryError,
    WebhookDeliveryPolicy,
    WebhookDeliveryResult,
    WebhookTargetError,
    verify_webhook_signature,
)
from app.services.webhook_outbox import (
    WebhookOutboxConfigurationError,
    WebhookOutboxLeaseLost,
    _claim_statement,
    _requeue_unfinished,
    claim_pending_outbox_events,
    deliver_pending_outbox_events,
)
from app.services.webhook_registry import (
    WebhookEndpointConflict,
    WebhookEndpointNotFound,
    WebhookEndpointQuotaExceeded,
    WebhookRegistryConfigurationError,
    WebhookRegistryError,
    disable_webhook_endpoint,
    list_webhook_endpoints,
    register_webhook_endpoint,
)


PUBLIC_IP = "93.184.216.34"
NOW = datetime(2026, 7, 10, 10, 30, tzinfo=UTC)


@pytest.fixture()
def db() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            Tenant.__table__,
            PartnerAccount.__table__,
            WebhookEndpoint.__table__,
            OutboxEvent.__table__,
        ],
    )
    with Session(engine) as session:
        yield session
    engine.dispose()


def settings(*, hosts: str = "hooks.example.com") -> Settings:
    key = base64.b64encode(b"k" * 32).decode("ascii")
    return Settings(
        environment="test",
        database_url="sqlite://",
        webhook_secret_key_b64=key,
        webhook_allowed_hosts=hosts,
    )


def public_resolver(hostname: str, port: int) -> list[str]:
    assert hostname == "hooks.example.com"
    assert port == 443
    return [PUBLIC_IP]


def add_tenant(db: Session, suffix: str) -> Tenant:
    tenant = Tenant(name=f"Tenant {suffix}", slug=f"tenant-{suffix}")
    db.add(tenant)
    db.flush()
    return tenant


def add_partner(db: Session, tenant: Tenant, suffix: str = "one") -> PartnerAccount:
    account = PartnerAccount(
        tenant_id=tenant.id,
        name=f"Partner {suffix}",
        slug=f"partner-{suffix}",
        key_prefix=f"pk_{suffix}",
        key_digest="a" * 64,
        status="active",
    )
    db.add(account)
    db.flush()
    return account


def register(
    db: Session,
    tenant: Tenant,
    *,
    event_types: tuple[str, ...] = ("workspace.created",),
    partner: PartnerAccount | None = None,
    path: str = "tender-events",
    max_active_endpoints: int = 10,
):
    return register_webhook_endpoint(
        db,
        settings=settings(),
        tenant_id=tenant.id,
        partner_account_id=partner.id if partner else None,
        target_url=f"https://hooks.example.com/{path}",
        event_types=event_types,
        created_by="owner@example.com",
        resolver=public_resolver,
        max_active_endpoints=max_active_endpoints,
    )


def test_registration_encrypts_endpoint_bound_secret_and_safe_views_are_tenant_scoped(db: Session):
    tenant = add_tenant(db, "one")
    other_tenant = add_tenant(db, "two")
    partner = add_partner(db, tenant)

    registration = register(
        db,
        tenant,
        event_types=("workspace.created", "workspace.updated", "workspace.created"),
        partner=partner,
    )
    stored = db.scalar(
        select(WebhookEndpoint).where(
            WebhookEndpoint.public_id == registration.endpoint.public_id
        )
    )

    assert stored is not None
    assert len(registration.signing_secret.encode("ascii")) >= 32
    assert registration.signing_secret not in stored.signing_secret_ciphertext
    assert stored.signing_secret_ciphertext.startswith("ta-whsec-v1.")
    assert registration.endpoint.event_types == ("workspace.created", "workspace.updated")
    views = list_webhook_endpoints(db, tenant_id=tenant.id)
    assert views == (registration.endpoint,)
    assert not hasattr(views[0], "signing_secret")
    assert not hasattr(views[0], "signing_secret_ciphertext")
    assert list_webhook_endpoints(db, tenant_id=other_tenant.id) == ()

    with pytest.raises(WebhookEndpointNotFound):
        disable_webhook_endpoint(
            db,
            tenant_id=other_tenant.id,
            endpoint_public_id=registration.endpoint.public_id,
        )
    disabled = disable_webhook_endpoint(
        db,
        tenant_id=tenant.id,
        endpoint_public_id=registration.endpoint.public_id,
        partner_account_id=partner.id,
    )
    assert disabled.status == "disabled"
    assert list_webhook_endpoints(db, tenant_id=tenant.id, include_disabled=False) == ()


def test_registration_fails_closed_for_key_allowlist_dns_and_partner_scope(db: Session):
    tenant = add_tenant(db, "one")
    other_tenant = add_tenant(db, "two")
    other_partner = add_partner(db, other_tenant, "other")
    resolver_called = False

    def resolver(_hostname: str, _port: int) -> list[str]:
        nonlocal resolver_called
        resolver_called = True
        return [PUBLIC_IP]

    with pytest.raises(WebhookRegistryConfigurationError, match="WEBHOOK_SECRET_KEY_B64"):
        register_webhook_endpoint(
            db,
            settings=Settings(webhook_allowed_hosts="hooks.example.com"),
            tenant_id=tenant.id,
            target_url="https://hooks.example.com/events",
            event_types=["workspace.created"],
            created_by="owner",
            resolver=resolver,
        )
    assert resolver_called is False

    with pytest.raises(WebhookRegistryConfigurationError, match="WEBHOOK_ALLOWED_HOSTS"):
        register_webhook_endpoint(
            db,
            settings=settings(hosts=""),
            tenant_id=tenant.id,
            target_url="https://hooks.example.com/events",
            event_types=["workspace.created"],
            created_by="owner",
            resolver=resolver,
        )
    with pytest.raises(WebhookTargetError, match="allowlisted"):
        register_webhook_endpoint(
            db,
            settings=settings(hosts="different.example.com"),
            tenant_id=tenant.id,
            target_url="https://hooks.example.com/events",
            event_types=["workspace.created"],
            created_by="owner",
            resolver=resolver,
        )
    with pytest.raises(WebhookTargetError, match="non-public"):
        register_webhook_endpoint(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            target_url="https://hooks.example.com/events",
            event_types=["workspace.created"],
            created_by="owner",
            resolver=lambda _host, _port: ["127.0.0.1"],
        )
    with pytest.raises(WebhookRegistryError, match="Partner account"):
        register_webhook_endpoint(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            partner_account_id=other_partner.id,
            target_url="https://hooks.example.com/events",
            event_types=["workspace.created"],
            created_by="owner",
            resolver=public_resolver,
        )


def test_claim_is_bounded_ready_and_tenant_event_filtered(db: Session):
    tenant = add_tenant(db, "one")
    other_tenant = add_tenant(db, "two")
    ready = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    wrong_type = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.updated",
        payload_json='{"workspace_id":"w_2"}',
        available_at=NOW,
    )
    future = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_3"}',
        available_at=NOW + timedelta(seconds=1),
    )
    other = OutboxEvent(
        tenant_id=other_tenant.id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_4"}',
        available_at=NOW,
    )
    db.add_all([ready, wrong_type, future, other])
    db.commit()

    claims = asyncio.run(
        claim_pending_outbox_events(
            db,
            tenant_id=tenant.id,
            event_types=["workspace.created"],
            limit=1,
            now=NOW,
        )
    )

    assert [claim.event_id for claim in claims] == [ready.public_id]
    assert db.get(OutboxEvent, ready.id).status == "processing"
    assert db.get(OutboxEvent, wrong_type.id).status == "pending"
    assert db.get(OutboxEvent, future.id).status == "pending"
    assert db.get(OutboxEvent, other.id).status == "pending"


def test_claim_statement_uses_skip_locked_only_for_capable_dialects():
    locked = _claim_statement(
        now=NOW,
        lease_cutoff=NOW - timedelta(minutes=30),
        tenant_id=7,
        event_types=("workspace.created",),
        limit=10,
        use_skip_locked=True,
    )
    unlocked = _claim_statement(
        now=NOW,
        lease_cutoff=NOW - timedelta(minutes=30),
        tenant_id=7,
        event_types=("workspace.created",),
        limit=10,
        use_skip_locked=False,
    )

    postgres_sql = str(locked.compile(dialect=postgresql.dialect())).upper()
    sqlite_sql = str(unlocked.compile(dialect=sqlite.dialect())).upper()
    assert "FOR UPDATE SKIP LOCKED" in postgres_sql
    assert "FOR UPDATE" not in sqlite_sql


def test_outbox_delivers_hmac_envelope_over_injected_resolver_and_transport(db: Session):
    tenant = add_tenant(db, "one")
    registration = register(db, tenant)
    endpoint = db.scalar(
        select(WebhookEndpoint).where(
            WebhookEndpoint.public_id == registration.endpoint.public_id
        )
    )
    assert endpoint is not None
    event = OutboxEvent(
        tenant_id=tenant.id,
        endpoint_id=endpoint.id,
        event_type="workspace.created",
        aggregate_type="bid_workspace",
        aggregate_id="w_1",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    db.add(event)
    db.commit()
    requests: list[httpx.Request] = []
    bodies: list[bytes] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        bodies.append(await request.aread())
        return httpx.Response(204, request=request)

    batch = asyncio.run(
        deliver_pending_outbox_events(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            limit=10,
            now=NOW,
            policy=WebhookDeliveryPolicy(
                max_attempts=1,
                backoff_initial_seconds=0,
                backoff_max_seconds=0,
                jitter_ratio=0,
            ),
            resolver=public_resolver,
            transport=httpx.MockTransport(handler),
        )
    )

    db.refresh(event)
    assert (batch.claimed, batch.delivered, batch.pending, batch.failed) == (1, 1, 0, 0)
    assert event.status == "delivered"
    assert event.attempts == 1
    assert event.locked_at is None
    assert event.last_error == ""
    assert len(requests) == 1
    assert requests[0].headers[WEBHOOK_ID_HEADER] == event.public_id
    body = json.loads(bodies[0])
    assert body == {
        "created_at": body["created_at"],
        "data": {"workspace_id": "w_1"},
        "id": event.public_id,
        "type": "workspace.created",
    }
    signature_now = int(requests[0].headers["X-TenderAI-Webhook-Timestamp"])
    assert (
        verify_webhook_signature(
            bodies[0],
            registration.signing_secret,
            requests[0].headers,
            now=signature_now,
        )
        == event.public_id
    )


def test_outbox_injected_delivery_filters_subscriptions_and_keeps_event_id_stable(db: Session):
    tenant = add_tenant(db, "one")
    other_tenant = add_tenant(db, "two")
    registration = register(db, tenant, event_types=("workspace.created",))
    register(db, tenant, event_types=("comment.created",))
    register(db, other_tenant, event_types=("workspace.created",))
    matching = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    filtered = OutboxEvent(
        tenant_id=tenant.id,
        event_type="comment.created",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    db.add_all([matching, filtered])
    db.commit()
    calls: list[tuple[str, dict[str, object], bytes, str]] = []

    async def fake_delivery(
        target_url: str,
        payload: dict[str, object],
        secret: bytes,
        **kwargs: object,
    ) -> WebhookDeliveryResult:
        event_id = str(kwargs["event_id"])
        calls.append((target_url, payload, secret, event_id))
        return WebhookDeliveryResult(
            event_id=event_id,
            attempts=2,
            status_code=204,
            delivered_at=1,
            target_host="hooks.example.com",
        )

    batch = asyncio.run(
        deliver_pending_outbox_events(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            event_types=["workspace.created"],
            now=NOW,
            delivery=fake_delivery,
        )
    )

    db.refresh(matching)
    db.refresh(filtered)
    assert len(calls) == 1
    assert calls[0][2] == registration.signing_secret.encode("ascii")
    assert calls[0][3] == matching.public_id
    assert calls[0][1]["id"] == matching.public_id
    assert batch.results[0].http_attempts == 2
    assert matching.status == "delivered"
    assert matching.attempts == 1
    assert filtered.status == "pending"


def test_outbox_retries_with_sanitised_errors_then_exhausts_same_event_id(db: Session):
    tenant = add_tenant(db, "one")
    registration = register(db, tenant)
    event = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.created",
        payload_json='{"private_marker":"do-not-store-in-error"}',
        available_at=NOW,
    )
    db.add(event)
    db.commit()
    event_ids: list[str] = []

    async def failing_delivery(
        _target_url: str,
        _payload: dict[str, object],
        _secret: bytes,
        **kwargs: object,
    ) -> WebhookDeliveryResult:
        event_id = str(kwargs["event_id"])
        event_ids.append(event_id)
        raise WebhookDeliveryError(
            f"leaked={registration.signing_secret}; do-not-store-in-error",
            event_id=event_id,
            attempts=2,
            status_code=503,
        )

    first = asyncio.run(
        deliver_pending_outbox_events(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            now=NOW,
            max_event_attempts=2,
            retry_base_seconds=10,
            retry_max_seconds=10,
            delivery=failing_delivery,
        )
    )
    db.refresh(event)
    assert first.pending == 1
    assert first.results[0].http_attempts == 2
    assert event.status == "pending"
    assert event.attempts == 1
    assert event.available_at.replace(tzinfo=UTC) == NOW + timedelta(seconds=10)
    assert event.last_error == "Webhook delivery failed with HTTP 503"
    assert registration.signing_secret not in event.last_error
    assert "do-not-store-in-error" not in event.last_error

    second = asyncio.run(
        deliver_pending_outbox_events(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            now=NOW + timedelta(seconds=10),
            max_event_attempts=2,
            retry_base_seconds=10,
            retry_max_seconds=10,
            delivery=failing_delivery,
        )
    )
    db.refresh(event)
    assert second.failed == 1
    assert event.status == "failed"
    assert event.attempts == 2
    assert event_ids == [event.public_id, event.public_id]


def test_outbox_rejects_unsafe_config_before_claim_and_detects_ciphertext_rebinding(db: Session):
    tenant = add_tenant(db, "one")
    first = register(db, tenant)
    second = register(db, tenant, path="tender-events-two")
    endpoints = db.scalars(
        select(WebhookEndpoint).order_by(WebhookEndpoint.id)
    ).all()
    endpoints[1].signing_secret_ciphertext = endpoints[0].signing_secret_ciphertext
    event = OutboxEvent(
        tenant_id=tenant.id,
        endpoint_id=endpoints[1].id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    db.add(event)
    db.commit()

    with pytest.raises(WebhookOutboxConfigurationError):
        asyncio.run(
            deliver_pending_outbox_events(
                db,
                settings=settings(hosts=""),
                tenant_id=tenant.id,
                now=NOW,
            )
        )
    db.refresh(event)
    assert event.status == "pending"

    called = False

    async def must_not_deliver(*_args: object, **_kwargs: object) -> WebhookDeliveryResult:
        nonlocal called
        called = True
        raise AssertionError("delivery must not run for rebound ciphertext")

    batch = asyncio.run(
        deliver_pending_outbox_events(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            now=NOW,
            delivery=must_not_deliver,
        )
    )
    db.refresh(event)
    assert first.signing_secret != second.signing_secret
    assert called is False
    assert batch.failed == 1
    assert event.status == "failed"
    assert event.last_error == "Webhook signing secret is unavailable"


def test_registry_deduplicates_caps_and_paginates_each_endpoint_owner(db: Session):
    tenant = add_tenant(db, "one")
    partner = add_partner(db, tenant, "one")
    other_partner = add_partner(db, tenant, "two")

    first = register(
        db,
        tenant,
        partner=partner,
        event_types=("workspace.created", "workspace.updated"),
        path="one",
        max_active_endpoints=2,
    )
    with pytest.raises(WebhookEndpointConflict):
        register(
            db,
            tenant,
            partner=partner,
            event_types=("workspace.updated", "workspace.created"),
            path="one",
            max_active_endpoints=2,
        )

    second = register(
        db,
        tenant,
        partner=partner,
        path="two",
        max_active_endpoints=2,
    )
    with pytest.raises(WebhookEndpointQuotaExceeded):
        register(
            db,
            tenant,
            partner=partner,
            path="three",
            max_active_endpoints=2,
        )

    # Quotas and duplicate detection are scoped to the exact endpoint owner.
    register(
        db,
        tenant,
        partner=other_partner,
        event_types=("workspace.created", "workspace.updated"),
        path="one",
        max_active_endpoints=1,
    )
    page = list_webhook_endpoints(
        db,
        tenant_id=tenant.id,
        partner_account_id=partner.id,
        limit=1,
        offset=1,
    )
    assert tuple(view.public_id for view in page) == (second.endpoint.public_id,)
    assert first.endpoint.public_id != second.endpoint.public_id
    with pytest.raises(WebhookRegistryError, match="limit"):
        list_webhook_endpoints(db, tenant_id=tenant.id, limit=101)


def test_outbox_fanout_is_fail_closed_across_partner_ownership(db: Session):
    tenant = add_tenant(db, "one")
    other_tenant = add_tenant(db, "other")
    partner_a = add_partner(db, tenant, "a")
    partner_b = add_partner(db, tenant, "b")
    outside_partner = add_partner(db, other_tenant, "outside")
    global_registration = register(db, tenant, path="global")
    partner_a_registration = register(db, tenant, partner=partner_a, path="partner-a")
    partner_b_registration = register(db, tenant, partner=partner_b, path="partner-b")
    partner_b_endpoint = db.scalar(
        select(WebhookEndpoint).where(
            WebhookEndpoint.public_id == partner_b_registration.endpoint.public_id
        )
    )
    assert partner_b_endpoint is not None

    partner_event = OutboxEvent(
        tenant_id=tenant.id,
        partner_account_id=partner_a.id,
        event_type="workspace.created",
        payload_json='{"scope":"partner-a"}',
        available_at=NOW,
    )
    global_event = OutboxEvent(
        tenant_id=tenant.id,
        partner_account_id=None,
        event_type="workspace.created",
        payload_json='{"scope":"tenant-global"}',
        available_at=NOW,
    )
    mismatched_target = OutboxEvent(
        tenant_id=tenant.id,
        partner_account_id=partner_a.id,
        endpoint_id=partner_b_endpoint.id,
        event_type="workspace.created",
        payload_json='{"scope":"wrong-partner"}',
        available_at=NOW,
    )
    global_to_partner_target = OutboxEvent(
        tenant_id=tenant.id,
        partner_account_id=None,
        endpoint_id=partner_b_endpoint.id,
        event_type="workspace.created",
        payload_json='{"scope":"global-to-partner"}',
        available_at=NOW,
    )
    cross_tenant_owner = OutboxEvent(
        tenant_id=tenant.id,
        partner_account_id=outside_partner.id,
        event_type="workspace.created",
        payload_json='{"scope":"cross-tenant-owner"}',
        available_at=NOW,
    )
    db.add_all(
        [
            partner_event,
            global_event,
            mismatched_target,
            global_to_partner_target,
            cross_tenant_owner,
        ]
    )
    db.commit()
    calls: list[tuple[str, str]] = []

    async def fake_delivery(
        target_url: str,
        _payload: dict[str, object],
        _secret: bytes,
        **kwargs: object,
    ) -> WebhookDeliveryResult:
        event_id = str(kwargs["event_id"])
        calls.append((event_id, target_url))
        return WebhookDeliveryResult(
            event_id=event_id,
            attempts=1,
            status_code=204,
            delivered_at=1,
            target_host="hooks.example.com",
        )

    batch = asyncio.run(
        deliver_pending_outbox_events(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            now=NOW,
            delivery=fake_delivery,
        )
    )
    db.refresh(partner_event)
    db.refresh(global_event)
    db.refresh(mismatched_target)
    db.refresh(global_to_partner_target)
    db.refresh(cross_tenant_owner)

    by_event: dict[str, set[str]] = {}
    for event_id, target_url in calls:
        by_event.setdefault(event_id, set()).add(target_url)
    assert by_event[partner_event.public_id] == {
        global_registration.endpoint.target_url,
        partner_a_registration.endpoint.target_url,
    }
    assert by_event[global_event.public_id] == {
        global_registration.endpoint.target_url,
    }
    assert partner_b_registration.endpoint.target_url not in {
        url for urls in by_event.values() for url in urls
    }
    assert (batch.delivered, batch.failed) == (2, 3)
    assert partner_event.status == "delivered"
    assert global_event.status == "delivered"
    assert mismatched_target.status == "failed"
    assert mismatched_target.last_error == "Webhook endpoint ownership is invalid"
    assert global_to_partner_target.status == "failed"
    assert global_to_partner_target.last_error == "Webhook endpoint ownership is invalid"
    assert cross_tenant_owner.status == "failed"
    assert cross_tenant_owner.last_error == "Webhook endpoint ownership is invalid"


def test_stale_processing_lease_is_reclaimed_and_old_owner_cannot_requeue(db: Session):
    tenant = add_tenant(db, "one")
    event = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    db.add(event)
    db.commit()

    first = asyncio.run(
        claim_pending_outbox_events(db, tenant_id=tenant.id, now=NOW, lease_seconds=30)
    )[0]
    assert first.reclaimed is False
    assert first.lease_token not in repr(first)
    assert (
        asyncio.run(
            claim_pending_outbox_events(
                db,
                tenant_id=tenant.id,
                now=NOW + timedelta(seconds=29),
                lease_seconds=30,
            )
        )
        == ()
    )

    second = asyncio.run(
        claim_pending_outbox_events(
            db,
            tenant_id=tenant.id,
            now=NOW + timedelta(seconds=31),
            lease_seconds=30,
        )
    )[0]
    assert second.reclaimed is True
    assert second.lease_token != first.lease_token

    _requeue_unfinished(db, [(event.id, first.lease_token)])
    db.expire_all()
    stored = db.get(OutboxEvent, event.id)
    assert stored is not None
    assert stored.status == "processing"
    assert stored.lock_token == second.lease_token

    _requeue_unfinished(db, [(event.id, second.lease_token)])
    db.expire_all()
    stored = db.get(OutboxEvent, event.id)
    assert stored is not None
    assert stored.status == "pending"
    assert stored.lock_token is None
    assert stored.locked_at is None


def test_reclaimed_lease_prevents_stale_worker_from_recording_delivery(db: Session):
    tenant = add_tenant(db, "one")
    register(db, tenant)
    event = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    db.add(event)
    db.commit()
    reclaimed_token = ""

    async def reclaim_during_delivery(
        _target_url: str,
        _payload: dict[str, object],
        _secret: bytes,
        **kwargs: object,
    ) -> WebhookDeliveryResult:
        nonlocal reclaimed_token
        claims = await claim_pending_outbox_events(
            db,
            tenant_id=tenant.id,
            now=NOW + timedelta(seconds=103),
            lease_seconds=102,
        )
        assert len(claims) == 1
        assert claims[0].reclaimed is True
        reclaimed_token = claims[0].lease_token
        return WebhookDeliveryResult(
            event_id=str(kwargs["event_id"]),
            attempts=1,
            status_code=204,
            delivered_at=1,
            target_host="hooks.example.com",
        )

    with pytest.raises(WebhookOutboxLeaseLost):
        asyncio.run(
            deliver_pending_outbox_events(
                db,
                settings=settings(),
                tenant_id=tenant.id,
                now=NOW,
                lease_seconds=102,
                max_fanout=1,
                delivery=reclaim_during_delivery,
            )
        )

    db.expire_all()
    stored = db.get(OutboxEvent, event.id)
    assert stored is not None
    assert stored.status == "processing"
    assert stored.lock_token == reclaimed_token
    assert stored.attempts == 0


def test_outbox_rejects_unbounded_fanout_before_network_delivery(db: Session):
    tenant = add_tenant(db, "one")
    for number in range(3):
        register(
            db,
            tenant,
            path=f"fanout-{number}",
            max_active_endpoints=5,
        )
    event = OutboxEvent(
        tenant_id=tenant.id,
        event_type="workspace.created",
        payload_json='{"workspace_id":"w_1"}',
        available_at=NOW,
    )
    db.add(event)
    db.commit()
    called = False

    async def must_not_deliver(*_args: object, **_kwargs: object) -> WebhookDeliveryResult:
        nonlocal called
        called = True
        raise AssertionError("delivery must not run beyond the fan-out bound")

    batch = asyncio.run(
        deliver_pending_outbox_events(
            db,
            settings=settings(),
            tenant_id=tenant.id,
            now=NOW,
            max_fanout=2,
            delivery=must_not_deliver,
        )
    )
    db.refresh(event)
    assert called is False
    assert batch.failed == 1
    assert event.status == "failed"
    assert event.last_error == "Webhook endpoint fan-out limit exceeded"
