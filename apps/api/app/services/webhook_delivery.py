"""Secure webhook signing, destination validation, and bounded delivery.

Delivery resolves and validates every address, then connects to one of those
validated IPs directly while preserving the original hostname for HTTP Host,
TLS SNI, and certificate verification.  This closes the usual DNS-rebinding
gap between an SSRF check and the outbound connection.  Redirects and ambient
proxy configuration are disabled.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import math
import random
import re
import socket
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, TypeAlias
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx


WEBHOOK_ID_HEADER: Final = "X-TenderAI-Webhook-Id"
WEBHOOK_TIMESTAMP_HEADER: Final = "X-TenderAI-Webhook-Timestamp"
WEBHOOK_SIGNATURE_HEADER: Final = "X-TenderAI-Webhook-Signature"
WEBHOOK_USER_AGENT: Final = "TenderAI-Webhooks/1.0"

_EVENT_ID_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SIGNATURE_RE: Final = re.compile(r"^v1=([0-9a-f]{64})$")
_CONTROL_OR_SPACE_RE: Final = re.compile(r"[\x00-\x20\x7f]")
_BLOCKED_HOST_SUFFIXES: Final = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)

ResolverResult: TypeAlias = Iterable[str | tuple[Any, ...]]
Resolver: TypeAlias = Callable[[str, int], ResolverResult]
Sleep: TypeAlias = Callable[[float], Awaitable[None]]


class WebhookError(ValueError):
    """Base error for webhook validation, signing, and delivery."""


class WebhookTargetError(WebhookError):
    """Raised when a webhook URL or its resolved destination is unsafe."""


class WebhookSignatureError(WebhookError):
    """Raised when signature material is malformed, stale, or invalid."""


class WebhookDeliveryError(WebhookError):
    """Raised when a webhook cannot be delivered within the retry policy."""

    def __init__(
        self,
        message: str,
        *,
        event_id: str,
        attempts: int,
        status_code: int | None = None,
    ) -> None:
        self.event_id = event_id
        self.attempts = attempts
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class WebhookDeliveryPolicy:
    """Strict resource, network, and retry bounds for webhook delivery."""

    max_attempts: int = 3
    dns_timeout_seconds: float = 3.0
    connect_timeout_seconds: float = 3.0
    read_timeout_seconds: float = 5.0
    write_timeout_seconds: float = 5.0
    pool_timeout_seconds: float = 2.0
    attempt_timeout_seconds: float = 15.0
    backoff_initial_seconds: float = 0.25
    backoff_max_seconds: float = 2.0
    jitter_ratio: float = 0.2
    max_payload_bytes: int = 1024 * 1024
    max_response_bytes: int = 64 * 1024
    allowed_ports: frozenset[int] = field(default_factory=lambda: frozenset({443}))
    retry_statuses: frozenset[int] = field(
        default_factory=lambda: frozenset({408, 425, 429, 500, 502, 503, 504})
    )
    require_stable_dns: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.max_attempts, bool) or not isinstance(self.max_attempts, int):
            raise ValueError("max_attempts must be an integer")
        if not 1 <= self.max_attempts <= 5:
            raise ValueError("max_attempts must be between 1 and 5")
        for name, upper in (
            ("dns_timeout_seconds", 10.0),
            ("connect_timeout_seconds", 10.0),
            ("read_timeout_seconds", 30.0),
            ("write_timeout_seconds", 30.0),
            ("pool_timeout_seconds", 10.0),
            ("attempt_timeout_seconds", 60.0),
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 < value <= upper
            ):
                raise ValueError(f"{name} must be finite, positive, and no greater than {upper:g}")
        for name in ("backoff_initial_seconds", "backoff_max_seconds"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 <= value <= 30
            ):
                raise ValueError(f"{name} must be finite and between 0 and 30")
        if self.backoff_initial_seconds > self.backoff_max_seconds:
            raise ValueError("backoff_initial_seconds cannot exceed backoff_max_seconds")
        if (
            isinstance(self.jitter_ratio, bool)
            or not isinstance(self.jitter_ratio, (int, float))
            or not math.isfinite(self.jitter_ratio)
            or not 0 <= self.jitter_ratio <= 1
        ):
            raise ValueError("jitter_ratio must be between 0 and 1")
        for name in ("max_payload_bytes", "max_response_bytes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10 * 1024 * 1024:
                raise ValueError(f"{name} must be between 1 and 10485760 bytes")
        ports = frozenset(self.allowed_ports)
        if not ports or any(isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535 for port in ports):
            raise ValueError("allowed_ports must contain valid TCP ports")
        object.__setattr__(self, "allowed_ports", ports)
        statuses = frozenset(self.retry_statuses)
        if any(isinstance(status, bool) or not isinstance(status, int) or not 400 <= status <= 599 for status in statuses):
            raise ValueError("retry_statuses must contain HTTP error status codes")
        object.__setattr__(self, "retry_statuses", statuses)
        if not isinstance(self.require_stable_dns, bool):
            raise ValueError("require_stable_dns must be boolean")

    @property
    def timeout(self) -> httpx.Timeout:
        return httpx.Timeout(
            connect=float(self.connect_timeout_seconds),
            read=float(self.read_timeout_seconds),
            write=float(self.write_timeout_seconds),
            pool=float(self.pool_timeout_seconds),
        )


DEFAULT_WEBHOOK_POLICY: Final = WebhookDeliveryPolicy()


@dataclass(frozen=True, slots=True)
class ValidatedWebhookTarget:
    url: str
    hostname: str
    port: int
    path: str
    query: str
    resolved_ips: tuple[str, ...]

    @property
    def host_header(self) -> str:
        host = f"[{self.hostname}]" if ":" in self.hostname else self.hostname
        return host if self.port == 443 else f"{host}:{self.port}"

    def pinned_url(self, address: str) -> str:
        """Return a request URL that cannot trigger a second DNS lookup."""

        parsed_address = ipaddress.ip_address(address)
        host = f"[{parsed_address.compressed}]" if parsed_address.version == 6 else parsed_address.compressed
        netloc = host if self.port == 443 else f"{host}:{self.port}"
        return urlunsplit(("https", netloc, self.path, self.query, ""))


@dataclass(frozen=True, slots=True)
class PreparedWebhook:
    event_id: str
    timestamp: int
    body: bytes = field(repr=False)
    headers: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class WebhookDeliveryResult:
    event_id: str
    attempts: int
    status_code: int
    delivered_at: int
    target_host: str


def _default_resolver(hostname: str, port: int) -> ResolverResult:
    return socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)


def _canonical_hostname(hostname: str) -> str:
    if not hostname or len(hostname) > 253 or "%" in hostname or hostname.endswith("."):
        raise WebhookTargetError("Webhook hostname is malformed")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            canonical = hostname.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise WebhookTargetError("Webhook hostname cannot be IDNA-normalized") from exc
        labels = canonical.split(".")
        if any(not label or len(label) > 63 for label in labels):
            raise WebhookTargetError("Webhook hostname contains an invalid DNS label")
        if canonical == "localhost" or canonical.endswith(_BLOCKED_HOST_SUFFIXES):
            raise WebhookTargetError("Local and internal webhook hostnames are blocked")
        return canonical
    return address.compressed


def _split_webhook_url(url: str, allowed_ports: frozenset[int]) -> tuple[SplitResult, str, int]:
    if not isinstance(url, str) or not 1 <= len(url) <= 2048:
        raise WebhookTargetError("Webhook URL must contain 1 to 2048 characters")
    if url != url.strip() or _CONTROL_OR_SPACE_RE.search(url) or "\\" in url:
        raise WebhookTargetError("Webhook URL contains whitespace, controls, or backslashes")
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port or 443
    except ValueError as exc:
        raise WebhookTargetError("Webhook URL authority is malformed") from exc
    if parsed.scheme.lower() != "https" or parsed.scheme != "https":
        raise WebhookTargetError("Webhook targets must use lowercase https:// URLs")
    if not parsed.netloc or hostname is None:
        raise WebhookTargetError("Webhook URL must include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise WebhookTargetError("Webhook URLs must not contain user information")
    if parsed.fragment:
        raise WebhookTargetError("Webhook URLs must not contain fragments")
    if port not in allowed_ports:
        raise WebhookTargetError("Webhook target port is not allowlisted")
    canonical_hostname = _canonical_hostname(hostname)
    return parsed, canonical_hostname, port


def _extract_resolved_address(item: str | tuple[Any, ...]) -> str:
    if isinstance(item, str):
        return item
    if not isinstance(item, tuple):
        raise WebhookTargetError("DNS resolver returned an unsupported address record")
    if len(item) >= 5 and isinstance(item[4], tuple) and item[4]:
        return str(item[4][0])
    if item:
        return str(item[0])
    raise WebhookTargetError("DNS resolver returned an empty address record")


def _public_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError as exc:
        raise WebhookTargetError("Webhook hostname resolved to an invalid IP address") from exc
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if (
        not address.is_global
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        raise WebhookTargetError("Webhook hostname resolved to a non-public IP address")
    return address


def validate_webhook_url(
    url: str,
    *,
    resolver: Resolver = _default_resolver,
    allowed_ports: frozenset[int] = frozenset({443}),
    allowed_hosts: frozenset[str] | None = None,
) -> ValidatedWebhookTarget:
    """Validate HTTPS syntax and require every DNS result to be globally routable."""

    ports = frozenset(allowed_ports)
    if not ports:
        raise WebhookTargetError("At least one webhook port must be allowlisted")
    parsed, hostname, port = _split_webhook_url(url, ports)
    if allowed_hosts is not None:
        canonical_allowed = frozenset(_canonical_hostname(host) for host in allowed_hosts)
        if hostname not in canonical_allowed:
            raise WebhookTargetError("Webhook hostname is not allowlisted")

    try:
        raw_results = tuple(resolver(hostname, port))
    except WebhookTargetError:
        raise
    except (OSError, socket.gaierror, TimeoutError, ValueError) as exc:
        raise WebhookTargetError("Webhook hostname could not be resolved safely") from exc
    if not raw_results or len(raw_results) > 64:
        raise WebhookTargetError("Webhook hostname returned an invalid number of addresses")
    addresses = tuple(
        sorted({_public_address(_extract_resolved_address(item)).compressed for item in raw_results})
    )
    if not addresses:
        raise WebhookTargetError("Webhook hostname did not resolve to a public address")

    path = parsed.path or "/"
    canonical_host_for_url = f"[{hostname}]" if ":" in hostname else hostname
    netloc = canonical_host_for_url if port == 443 else f"{canonical_host_for_url}:{port}"
    canonical_url = urlunsplit(("https", netloc, path, parsed.query, ""))
    return ValidatedWebhookTarget(
        url=canonical_url,
        hostname=hostname,
        port=port,
        path=path,
        query=parsed.query,
        resolved_ips=addresses,
    )


def _normalise_secret(secret: bytes | str) -> bytes:
    if isinstance(secret, str):
        try:
            value = secret.encode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise WebhookSignatureError("Webhook signing secret is not valid UTF-8") from exc
    elif isinstance(secret, bytes):
        value = secret
    else:
        raise WebhookSignatureError("Webhook signing secret must be bytes or text")
    if not 32 <= len(value) <= 4096:
        raise WebhookSignatureError("Webhook signing secret must contain 32 to 4096 bytes")
    return value


def _validate_event_id(event_id: str) -> str:
    if not isinstance(event_id, str) or not _EVENT_ID_RE.fullmatch(event_id):
        raise WebhookSignatureError("Webhook event ID is malformed")
    return event_id


def canonical_json_bytes(payload: Mapping[str, object], *, max_bytes: int = 1024 * 1024) -> bytes:
    """Serialize a JSON object deterministically for stable signing and retries."""

    if not isinstance(payload, Mapping):
        raise WebhookSignatureError("Webhook payload must be a JSON object")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise WebhookSignatureError("Webhook payload limit must be a positive integer")
    stack: list[tuple[object, int]] = [(payload, 0)]
    node_count = 0
    while stack:
        value, depth = stack.pop()
        node_count += 1
        if node_count > 100_000:
            raise WebhookSignatureError("Webhook payload contains too many JSON values")
        if depth > 32:
            raise WebhookSignatureError("Webhook payload nesting exceeds the configured limit")
        if isinstance(value, Mapping):
            for key, child in value.items():
                if not isinstance(key, str):
                    raise WebhookSignatureError("Webhook JSON object keys must be strings")
                stack.append((child, depth + 1))
        elif isinstance(value, (list, tuple)):
            stack.extend((child, depth + 1) for child in value)
        elif value is None or isinstance(value, (str, bool, int)):
            continue
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise WebhookSignatureError("Webhook payload is not strict JSON")
        else:
            raise WebhookSignatureError("Webhook payload is not strict JSON")
    try:
        body = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise WebhookSignatureError("Webhook payload is not strict JSON") from exc
    if len(body) > max_bytes:
        raise WebhookSignatureError("Webhook payload exceeds the configured limit")
    return body


def compute_webhook_signature(
    body: bytes,
    secret: bytes | str,
    *,
    event_id: str,
    timestamp: int,
) -> str:
    """Return ``v1=<hex>`` over ``timestamp.event_id.body`` using HMAC-SHA256."""

    if not isinstance(body, bytes):
        raise WebhookSignatureError("Webhook body must be bytes")
    event_id = _validate_event_id(event_id)
    if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp < 0:
        raise WebhookSignatureError("Webhook timestamp must be a non-negative integer")
    key = _normalise_secret(secret)
    signed = f"{timestamp}.{event_id}.".encode("ascii") + body
    return "v1=" + hmac.new(key, signed, hashlib.sha256).hexdigest()


def prepare_webhook(
    payload: Mapping[str, object],
    secret: bytes | str,
    *,
    event_id: str | None = None,
    timestamp: int | None = None,
    max_payload_bytes: int = 1024 * 1024,
) -> PreparedWebhook:
    """Create one immutable body/header set that is reused across all attempts."""

    selected_id = _validate_event_id(event_id or f"evt_{uuid.uuid4().hex}")
    selected_timestamp = int(time.time()) if timestamp is None else timestamp
    body = canonical_json_bytes(payload, max_bytes=max_payload_bytes)
    signature = compute_webhook_signature(
        body,
        secret,
        event_id=selected_id,
        timestamp=selected_timestamp,
    )
    headers = MappingProxyType(
        {
            "Content-Type": "application/json",
            "User-Agent": WEBHOOK_USER_AGENT,
            WEBHOOK_ID_HEADER: selected_id,
            WEBHOOK_TIMESTAMP_HEADER: str(selected_timestamp),
            WEBHOOK_SIGNATURE_HEADER: signature,
        }
    )
    return PreparedWebhook(
        event_id=selected_id,
        timestamp=selected_timestamp,
        body=body,
        headers=headers,
    )


def verify_webhook_signature(
    body: bytes,
    secret: bytes | str,
    headers: Mapping[str, str],
    *,
    tolerance_seconds: int = 300,
    now: int | None = None,
) -> str:
    """Verify signature and replay window; return the authenticated event ID."""

    if not isinstance(body, bytes):
        raise WebhookSignatureError("Webhook body must be bytes")
    if not isinstance(headers, Mapping):
        raise WebhookSignatureError("Webhook headers must be a mapping")
    if (
        isinstance(tolerance_seconds, bool)
        or not isinstance(tolerance_seconds, int)
        or not 1 <= tolerance_seconds <= 3600
    ):
        raise WebhookSignatureError("Signature tolerance must be between 1 and 3600 seconds")
    lower_headers = {str(key).lower(): str(value) for key, value in headers.items()}
    try:
        event_id = lower_headers[WEBHOOK_ID_HEADER.lower()]
        raw_timestamp = lower_headers[WEBHOOK_TIMESTAMP_HEADER.lower()]
        supplied_signature = lower_headers[WEBHOOK_SIGNATURE_HEADER.lower()]
    except KeyError as exc:
        raise WebhookSignatureError("Required webhook signature headers are missing") from exc
    event_id = _validate_event_id(event_id)
    if not _SIGNATURE_RE.fullmatch(supplied_signature):
        raise WebhookSignatureError("Webhook signature header is malformed")
    try:
        timestamp = int(raw_timestamp)
    except ValueError as exc:
        raise WebhookSignatureError("Webhook timestamp header is malformed") from exc
    current = int(time.time()) if now is None else now
    if isinstance(current, bool) or not isinstance(current, int) or current < 0:
        raise WebhookSignatureError("Current signature-verification time is invalid")
    if timestamp < 0 or abs(current - timestamp) > tolerance_seconds:
        raise WebhookSignatureError("Webhook signature timestamp is outside the replay window")
    expected = compute_webhook_signature(body, secret, event_id=event_id, timestamp=timestamp)
    if not hmac.compare_digest(expected, supplied_signature):
        raise WebhookSignatureError("Webhook signature is invalid")
    return event_id


async def _validate_target_async(
    url: str,
    *,
    resolver: Resolver,
    policy: WebhookDeliveryPolicy,
    allowed_hosts: frozenset[str] | None,
) -> ValidatedWebhookTarget:
    try:
        async with asyncio.timeout(policy.dns_timeout_seconds):
            return await asyncio.to_thread(
                validate_webhook_url,
                url,
                resolver=resolver,
                allowed_ports=policy.allowed_ports,
                allowed_hosts=allowed_hosts,
            )
    except TimeoutError as exc:
        raise WebhookTargetError("Webhook DNS resolution exceeded its timeout") from exc


async def _read_bounded_response(response: httpx.Response, maximum: int) -> None:
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError:
            declared_length = 0
        if declared_length > maximum:
            raise WebhookDeliveryError(
                "Webhook response exceeds the configured limit",
                event_id="unknown",
                attempts=0,
                status_code=response.status_code,
            )
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > maximum:
            raise WebhookDeliveryError(
                "Webhook response exceeds the configured limit",
                event_id="unknown",
                attempts=0,
                status_code=response.status_code,
            )


def _backoff_delay(policy: WebhookDeliveryPolicy, attempt: int, random_value: float) -> float:
    base = min(
        float(policy.backoff_max_seconds),
        float(policy.backoff_initial_seconds) * (2 ** max(attempt - 1, 0)),
    )
    if base == 0:
        return 0.0
    bounded_random = min(max(float(random_value), 0.0), 1.0)
    multiplier = 1 - policy.jitter_ratio + (2 * policy.jitter_ratio * bounded_random)
    return base * multiplier


async def deliver_webhook(
    target_url: str,
    payload: Mapping[str, object],
    secret: bytes | str,
    *,
    event_id: str | None = None,
    timestamp: int | None = None,
    policy: WebhookDeliveryPolicy = DEFAULT_WEBHOOK_POLICY,
    resolver: Resolver = _default_resolver,
    allowed_hosts: frozenset[str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Sleep = asyncio.sleep,
    random_source: Callable[[], float] = random.random,
) -> WebhookDeliveryResult:
    """Deliver a signed webhook with pinned public IPs and bounded retries.

    Only network errors and explicit transient statuses are retried.  Redirects,
    other 3xx responses, and permanent 4xx responses fail immediately.
    """

    if not isinstance(policy, WebhookDeliveryPolicy):
        raise WebhookDeliveryError("A valid webhook delivery policy is required", event_id="unknown", attempts=0)
    prepared = prepare_webhook(
        payload,
        secret,
        event_id=event_id,
        timestamp=timestamp,
        max_payload_bytes=policy.max_payload_bytes,
    )
    initial_target = await _validate_target_async(
        target_url,
        resolver=resolver,
        policy=policy,
        allowed_hosts=allowed_hosts,
    )
    initial_addresses = frozenset(initial_target.resolved_ips)
    last_status: int | None = None
    last_error = "Webhook delivery failed"

    async with httpx.AsyncClient(
        transport=transport,
        timeout=policy.timeout,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        for attempt in range(1, policy.max_attempts + 1):
            current_target = await _validate_target_async(
                target_url,
                resolver=resolver,
                policy=policy,
                allowed_hosts=allowed_hosts,
            )
            if current_target.hostname != initial_target.hostname or current_target.port != initial_target.port:
                raise WebhookTargetError("Webhook destination changed after validation")
            current_addresses = frozenset(current_target.resolved_ips)
            if policy.require_stable_dns and current_addresses != initial_addresses:
                raise WebhookTargetError("Webhook DNS answers changed after validation")
            candidate_addresses = tuple(sorted(initial_addresses & current_addresses))
            if not candidate_addresses:
                raise WebhookTargetError("Webhook destination no longer has a validated public address")
            address = candidate_addresses[(attempt - 1) % len(candidate_addresses)]

            request_headers = dict(prepared.headers)
            request_headers["Host"] = current_target.host_header
            request = client.build_request(
                "POST",
                current_target.pinned_url(address),
                headers=request_headers,
                content=prepared.body,
                timeout=policy.timeout,
            )
            # httpcore uses this extension for both SNI and certificate hostname
            # verification while the TCP origin remains the validated IP.
            request.extensions["sni_hostname"] = current_target.hostname

            response: httpx.Response | None = None
            retryable = False
            try:
                async with asyncio.timeout(policy.attempt_timeout_seconds):
                    response = await client.send(request, stream=True, follow_redirects=False)
                    try:
                        await _read_bounded_response(response, policy.max_response_bytes)
                    finally:
                        await response.aclose()
                last_status = response.status_code
                if 200 <= response.status_code < 300:
                    return WebhookDeliveryResult(
                        event_id=prepared.event_id,
                        attempts=attempt,
                        status_code=response.status_code,
                        delivered_at=int(time.time()),
                        target_host=current_target.hostname,
                    )
                if 300 <= response.status_code < 400:
                    last_error = "Webhook redirect response was refused"
                else:
                    last_error = f"Webhook endpoint returned HTTP {response.status_code}"
                retryable = response.status_code in policy.retry_statuses
            except WebhookDeliveryError as exc:
                if response is not None and not response.is_closed:
                    await response.aclose()
                raise WebhookDeliveryError(
                    str(exc),
                    event_id=prepared.event_id,
                    attempts=attempt,
                    status_code=exc.status_code,
                ) from exc
            except (httpx.RequestError, TimeoutError) as exc:
                if response is not None and not response.is_closed:
                    await response.aclose()
                last_error = "Webhook transport failed within its timeout"
                retryable = True
                last_status = None

            if not retryable or attempt >= policy.max_attempts:
                raise WebhookDeliveryError(
                    last_error,
                    event_id=prepared.event_id,
                    attempts=attempt,
                    status_code=last_status,
                )
            delay = _backoff_delay(policy, attempt, random_source())
            if delay:
                await sleep(delay)

    raise WebhookDeliveryError(
        last_error,
        event_id=prepared.event_id,
        attempts=policy.max_attempts,
        status_code=last_status,
    )
