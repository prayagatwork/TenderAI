from __future__ import annotations

import hashlib
import math
import time
from functools import lru_cache

from fastapi import Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.enterprise_auth import RequestPrincipal, authenticate_request
from app.core.rate_limit import (
    InMemoryRateLimitBackend,
    RateLimitBackend,
    RateLimitDecision,
    RateLimitPolicy,
)
from app.db.session import get_db
from app.models import PartnerAccount


_CONSUME_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('PTTL', KEYS[1])
return {current, ttl}
"""


class RedisRateLimitBackend:
    """Atomic, shared fixed-window quotas backed by Redis."""

    def __init__(self, redis_url: str, *, prefix: str = "tenderai:rate:v1") -> None:
        try:
            import redis
        except ImportError as exc:
            raise RuntimeError("Distributed rate limiting requires redis-py.") from exc
        self.client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
            health_check_interval=30,
            decode_responses=False,
        )
        self.prefix = prefix
        self.script = self.client.register_script(_CONSUME_SCRIPT)

    def _key(self, key: str, namespace: str) -> str:
        digest = hashlib.sha256(f"{namespace}\x00{key}".encode("utf-8")).hexdigest()
        return f"{self.prefix}:{namespace}:{digest}"

    def consume(self, key: str, policy: RateLimitPolicy, *, now: float | None = None) -> RateLimitDecision:
        timestamp = time.time() if now is None else float(now)
        observed = math.floor(timestamp)
        try:
            current, ttl_ms = self.script(
                keys=[self._key(key, policy.namespace)],
                args=[policy.window_seconds * 1000],
            )
            current = int(current)
            ttl_ms = max(1, int(ttl_ms))
        except Exception:
            # Quota backend failures are fail-closed; callers receive a bounded
            # retry rather than silently bypassing tenant limits.
            return RateLimitDecision(
                allowed=False,
                limit=policy.limit,
                remaining=0,
                reset_at=observed + 5,
                observed_at=observed,
                retry_after_seconds=5,
                reason="backend_unavailable",
            )
        reset_at = observed + max(1, math.ceil(ttl_ms / 1000))
        if current > policy.limit:
            return RateLimitDecision(
                allowed=False,
                limit=policy.limit,
                remaining=0,
                reset_at=reset_at,
                observed_at=observed,
                retry_after_seconds=max(1, math.ceil(ttl_ms / 1000)),
            )
        return RateLimitDecision(
            allowed=True,
            limit=policy.limit,
            remaining=max(0, policy.limit - current),
            reset_at=reset_at,
            observed_at=observed,
        )

    def clear(self, key: str | None = None, *, namespace: str | None = None) -> int:
        if key is not None and namespace is not None:
            return int(self.client.delete(self._key(key, namespace)))
        # Broad scans are deliberately unsupported on the request path.
        return 0


_development_backend = InMemoryRateLimitBackend(max_keys=50_000)


@lru_cache(maxsize=4)
def _redis_backend(redis_url: str) -> RedisRateLimitBackend:
    return RedisRateLimitBackend(redis_url)


def rate_limit_backend() -> RateLimitBackend:
    settings = get_settings()
    if settings.redis_url:
        return _redis_backend(settings.redis_url)
    return _development_backend


def enforce_rate_limit(
    response: Response,
    principal: RequestPrincipal = Depends(authenticate_request),
    db: Session = Depends(get_db),
) -> RequestPrincipal:
    settings = get_settings()
    limit = settings.default_requests_per_minute
    if principal.partner_account_id is not None:
        account = db.get(PartnerAccount, principal.partner_account_id)
        if account is None or account.tenant_id != principal.tenant_db_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication failed.")
        limit = account.requests_per_minute
    policy = RateLimitPolicy(limit=limit, window_seconds=60, namespace="api-v1")
    decision = rate_limit_backend().consume(
        f"tenant:{principal.tenant_db_id}:subject:{principal.subject_id}",
        policy,
    )
    for name, value in decision.headers.items():
        response.headers[name] = value
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded.",
            headers=decision.headers,
        )
    return principal


__all__ = ["RedisRateLimitBackend", "enforce_rate_limit", "rate_limit_backend"]
