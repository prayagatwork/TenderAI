from __future__ import annotations

import asyncio
from collections.abc import Iterable

import httpx
import pytest

from app.services.webhook_delivery import (
    WEBHOOK_ID_HEADER,
    WEBHOOK_SIGNATURE_HEADER,
    WEBHOOK_TIMESTAMP_HEADER,
    WebhookDeliveryError,
    WebhookDeliveryPolicy,
    WebhookSignatureError,
    WebhookTargetError,
    compute_webhook_signature,
    deliver_webhook,
    prepare_webhook,
    validate_webhook_url,
    verify_webhook_signature,
)


PUBLIC_IP = "93.184.216.34"
SECRET = b"a-production-test-secret-with-32-bytes-minimum"


def public_resolver(hostname: str, port: int) -> Iterable[str]:
    assert hostname == "hooks.example.com"
    assert port == 443
    return [PUBLIC_IP]


def test_validate_webhook_url_requires_https_public_dns_and_safe_authority():
    target = validate_webhook_url(
        "https://hooks.example.com/events?tenant=abc",
        resolver=public_resolver,
    )
    assert target.hostname == "hooks.example.com"
    assert target.resolved_ips == (PUBLIC_IP,)
    assert target.pinned_url(PUBLIC_IP) == f"https://{PUBLIC_IP}/events?tenant=abc"
    assert target.host_header == "hooks.example.com"

    unsafe_urls = (
        "http://hooks.example.com/events",
        "https://user:pass@hooks.example.com/events",
        "https://hooks.example.com:8443/events",
        "https://hooks.example.com/events#ignored",
        "https://hooks.example.com\\@attacker.test/events",
        "https://localhost/events",
    )
    for url in unsafe_urls:
        with pytest.raises(WebhookTargetError):
            validate_webhook_url(url, resolver=public_resolver)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.10",
        "169.254.169.254",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fc00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
    ],
)
def test_validate_webhook_url_blocks_non_public_ipv4_and_ipv6(address: str):
    with pytest.raises(WebhookTargetError, match="non-public"):
        validate_webhook_url(
            "https://hooks.example.com/events",
            resolver=lambda _host, _port: [address],
        )


def test_validate_webhook_url_rejects_mixed_public_and_private_dns_and_host_misses():
    with pytest.raises(WebhookTargetError, match="non-public"):
        validate_webhook_url(
            "https://hooks.example.com/events",
            resolver=lambda _host, _port: [PUBLIC_IP, "127.0.0.1"],
        )
    with pytest.raises(WebhookTargetError, match="allowlisted"):
        validate_webhook_url(
            "https://hooks.example.com/events",
            resolver=public_resolver,
            allowed_hosts=frozenset({"different.example.com"}),
        )


def test_hmac_signature_is_deterministic_verifiable_and_replay_bounded():
    prepared = prepare_webhook(
        {"type": "bid.ready", "data": {"score": 91}},
        SECRET,
        event_id="evt_fixed-123",
        timestamp=1_700_000_000,
    )
    expected = compute_webhook_signature(
        prepared.body,
        SECRET,
        event_id="evt_fixed-123",
        timestamp=1_700_000_000,
    )

    assert prepared.headers[WEBHOOK_SIGNATURE_HEADER] == expected
    assert prepared.headers[WEBHOOK_ID_HEADER] == "evt_fixed-123"
    assert prepared.headers[WEBHOOK_TIMESTAMP_HEADER] == "1700000000"
    assert verify_webhook_signature(
        prepared.body,
        SECRET,
        prepared.headers,
        now=1_700_000_100,
    ) == "evt_fixed-123"

    with pytest.raises(WebhookSignatureError, match="invalid"):
        verify_webhook_signature(
            prepared.body + b" ",
            SECRET,
            prepared.headers,
            now=1_700_000_100,
        )
    with pytest.raises(WebhookSignatureError, match="replay"):
        verify_webhook_signature(
            prepared.body,
            SECRET,
            prepared.headers,
            now=1_700_001_000,
        )


def test_signature_rejects_weak_secrets_and_non_json_values():
    with pytest.raises(WebhookSignatureError, match="32"):
        prepare_webhook({"ok": True}, b"weak", event_id="evt_1", timestamp=1)
    with pytest.raises(WebhookSignatureError, match="strict JSON"):
        prepare_webhook({"value": float("nan")}, SECRET, event_id="evt_1", timestamp=1)


def _fast_policy(**changes: object) -> WebhookDeliveryPolicy:
    values: dict[str, object] = {
        "max_attempts": 3,
        "backoff_initial_seconds": 0.0,
        "backoff_max_seconds": 0.0,
        "jitter_ratio": 0.0,
    }
    values.update(changes)
    return WebhookDeliveryPolicy(**values)  # type: ignore[arg-type]


def test_delivery_pins_public_ip_keeps_host_and_retries_same_signed_body():
    requests: list[httpx.Request] = []
    bodies: list[bytes] = []
    statuses = iter([503, 204])

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        bodies.append(await request.aread())
        return httpx.Response(next(statuses), request=request)

    result = asyncio.run(
        deliver_webhook(
            "https://hooks.example.com/deliver",
            {"type": "tender.updated", "data": {"id": "tdr_1"}},
            SECRET,
            event_id="evt_delivery-1",
            timestamp=1_700_000_000,
            policy=_fast_policy(),
            resolver=public_resolver,
            transport=httpx.MockTransport(handler),
        )
    )

    assert result.status_code == 204
    assert result.attempts == 2
    assert result.event_id == "evt_delivery-1"
    assert len(requests) == 2
    assert all(request.url.host == PUBLIC_IP for request in requests)
    assert all(request.headers["host"] == "hooks.example.com" for request in requests)
    assert all(request.extensions["sni_hostname"] == "hooks.example.com" for request in requests)
    assert bodies[0] == bodies[1]
    assert requests[0].headers[WEBHOOK_SIGNATURE_HEADER] == requests[1].headers[
        WEBHOOK_SIGNATURE_HEADER
    ]


def test_delivery_never_follows_redirects_or_retries_permanent_failures():
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(
            302,
            headers={"Location": "https://127.0.0.1/admin"},
            request=request,
        )

    with pytest.raises(WebhookDeliveryError, match="redirect") as error:
        asyncio.run(
            deliver_webhook(
                "https://hooks.example.com/deliver",
                {"type": "test"},
                SECRET,
                event_id="evt_redirect",
                timestamp=1,
                policy=_fast_policy(),
                resolver=public_resolver,
                transport=httpx.MockTransport(handler),
            )
        )
    assert requests == 1
    assert error.value.attempts == 1
    assert error.value.status_code == 302


def test_delivery_bounds_retries_and_response_body_size():
    attempts = 0

    def transient_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503, request=request)

    with pytest.raises(WebhookDeliveryError) as exhausted:
        asyncio.run(
            deliver_webhook(
                "https://hooks.example.com/deliver",
                {"type": "test"},
                SECRET,
                event_id="evt_retry",
                timestamp=1,
                policy=_fast_policy(max_attempts=2),
                resolver=public_resolver,
                transport=httpx.MockTransport(transient_handler),
            )
        )
    assert attempts == 2
    assert exhausted.value.attempts == 2

    def oversized_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 33, request=request)

    with pytest.raises(WebhookDeliveryError, match="response exceeds") as oversized:
        asyncio.run(
            deliver_webhook(
                "https://hooks.example.com/deliver",
                {"type": "test"},
                SECRET,
                event_id="evt_large-response",
                timestamp=1,
                policy=_fast_policy(max_response_bytes=32),
                resolver=public_resolver,
                transport=httpx.MockTransport(oversized_handler),
            )
        )
    assert oversized.value.event_id == "evt_large-response"
    assert oversized.value.attempts == 1


def test_delivery_revalidates_dns_and_aborts_on_rebinding():
    resolutions = iter([[PUBLIC_IP], ["127.0.0.1"]])

    def rebinding_resolver(_host: str, _port: int) -> Iterable[str]:
        return next(resolutions)

    with pytest.raises(WebhookTargetError, match="non-public"):
        asyncio.run(
            deliver_webhook(
                "https://hooks.example.com/deliver",
                {"type": "test"},
                SECRET,
                event_id="evt_rebind",
                timestamp=1,
                policy=_fast_policy(max_attempts=1),
                resolver=rebinding_resolver,
                transport=httpx.MockTransport(lambda request: httpx.Response(204, request=request)),
            )
        )


def test_delivery_rejects_public_dns_answer_drift_when_stability_is_required():
    resolutions = iter([[PUBLIC_IP], ["93.184.216.35"]])

    def drifting_resolver(_host: str, _port: int) -> Iterable[str]:
        return next(resolutions)

    with pytest.raises(WebhookTargetError, match="DNS answers changed"):
        asyncio.run(
            deliver_webhook(
                "https://hooks.example.com/deliver",
                {"type": "test"},
                SECRET,
                event_id="evt_drift",
                timestamp=1,
                policy=_fast_policy(max_attempts=1),
                resolver=drifting_resolver,
                transport=httpx.MockTransport(lambda request: httpx.Response(204, request=request)),
            )
        )
