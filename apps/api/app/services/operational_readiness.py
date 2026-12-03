from __future__ import annotations

import socket
import threading
import time
from dataclasses import dataclass

from app.core.config import Settings


@dataclass(frozen=True, slots=True)
class DependencyReadiness:
    ready: bool
    checks: dict[str, bool]


_CACHE_LOCK = threading.Lock()
_CACHE_KEY: tuple[str, ...] | None = None
_CACHE_AT = 0.0
_CACHE_VALUE: DependencyReadiness | None = None


def _redis_ready(settings: Settings) -> bool:
    try:
        import redis

        client = redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
            decode_responses=False,
        )
        return bool(client.ping())
    except Exception:
        return False


def _clamav_ready(settings: Settings) -> bool:
    try:
        with socket.create_connection((settings.clamav_host, settings.clamav_port), timeout=2) as connection:
            connection.settimeout(2)
            connection.sendall(b"zPING\0")
            response = connection.recv(64).split(b"\0", 1)[0].strip()
        return response == b"PONG"
    except (OSError, TimeoutError):
        return False


def _object_store_ready(settings: Settings) -> bool:
    if settings.storage_backend != "s3":
        return not settings.is_deployed
    try:
        import boto3
        from botocore.config import Config

        client = boto3.client(
            "s3",
            region_name=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url or None,
            config=Config(connect_timeout=2, read_timeout=2, retries={"max_attempts": 1}),
        )
        client.head_bucket(Bucket=settings.s3_bucket)
        return True
    except Exception:
        return False


def _probe(settings: Settings) -> DependencyReadiness:
    checks = {
        "redis": bool(settings.redis_url) and _redis_ready(settings),
        "malware_scanner": settings.malware_scanner == "clamav" and _clamav_ready(settings),
        "object_store": _object_store_ready(settings),
    }
    return DependencyReadiness(ready=all(checks.values()), checks=checks)


def operational_dependency_readiness(
    settings: Settings,
    *,
    cache_seconds: float = 10.0,
) -> DependencyReadiness:
    """Probe production data-plane dependencies with a short process-local TTL.

    Readiness responses expose only booleans; connection details and exception
    text never cross the trust boundary.
    """

    global _CACHE_AT, _CACHE_KEY, _CACHE_VALUE
    key = (
        settings.redis_url,
        settings.malware_scanner,
        settings.clamav_host,
        str(settings.clamav_port),
        settings.storage_backend,
        settings.s3_bucket,
        settings.s3_region,
        settings.s3_endpoint_url,
    )
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE_KEY == key and _CACHE_VALUE is not None and now - _CACHE_AT < cache_seconds:
            return _CACHE_VALUE
        value = _probe(settings)
        _CACHE_KEY = key
        _CACHE_AT = now
        _CACHE_VALUE = value
        return value


__all__ = ["DependencyReadiness", "operational_dependency_readiness"]
