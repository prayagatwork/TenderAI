"""Bounded rate-limiting primitives with HTTP retry semantics.

The in-memory backend is appropriate for a single process and intentionally
fails closed for previously unseen keys when its bounded capacity is exhausted.
Production, multi-instance deployments should implement ``RateLimitBackend``
with an atomic shared store (for example Redis) while retaining this interface.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


_MAX_KEY_LENGTH = 512
_MAX_NAMESPACE_LENGTH = 128


class RateLimitConfigurationError(ValueError):
    """Raised for invalid policy, key, capacity, or clock values."""


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    """A fixed-window quota for one namespace."""

    limit: int
    window_seconds: int
    namespace: str = "default"

    def __post_init__(self) -> None:
        if isinstance(self.limit, bool) or not isinstance(self.limit, int) or self.limit < 1:
            raise RateLimitConfigurationError("limit must be a positive integer.")
        if (
            isinstance(self.window_seconds, bool)
            or not isinstance(self.window_seconds, int)
            or self.window_seconds < 1
            or self.window_seconds > 31_536_000
        ):
            raise RateLimitConfigurationError("window_seconds must be between 1 and 31,536,000.")
        if (
            not isinstance(self.namespace, str)
            or not self.namespace
            or len(self.namespace) > _MAX_NAMESPACE_LENGTH
            or any(ord(char) < 33 or ord(char) > 126 for char in self.namespace)
        ):
            raise RateLimitConfigurationError("namespace must be non-empty printable ASCII.")


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """The quota outcome and values needed to form HTTP response headers.

    ``reset_at`` is a Unix timestamp.  ``Retry-After`` is emitted only for a
    denied request and uses delta-seconds as required for reliable client retry.
    """

    allowed: bool
    limit: int
    remaining: int
    reset_at: int
    observed_at: int
    retry_after_seconds: int | None = None
    reason: str = "quota"

    def __post_init__(self) -> None:
        if self.limit < 1 or not 0 <= self.remaining <= self.limit:
            raise RateLimitConfigurationError("Invalid limit decision values.")
        if self.reset_at < self.observed_at:
            raise RateLimitConfigurationError("reset_at cannot precede observed_at.")
        if self.allowed and self.retry_after_seconds is not None:
            raise RateLimitConfigurationError("Allowed decisions cannot include Retry-After.")
        if not self.allowed and (self.retry_after_seconds is None or self.retry_after_seconds < 1):
            raise RateLimitConfigurationError("Denied decisions require a positive Retry-After.")

    @property
    def headers(self) -> dict[str, str]:
        """Return common quota headers; reset values are documented as epoch seconds."""

        values = {
            "RateLimit-Limit": str(self.limit),
            "RateLimit-Remaining": str(self.remaining),
            "RateLimit-Reset": str(self.reset_at),
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_at),
        }
        if self.retry_after_seconds is not None:
            values["Retry-After"] = str(self.retry_after_seconds)
        return values


@runtime_checkable
class RateLimitBackend(Protocol):
    """Contract for an atomic quota backend."""

    def consume(
        self,
        key: str,
        policy: RateLimitPolicy,
        *,
        now: float | None = None,
    ) -> RateLimitDecision:
        """Atomically consume one unit and return its decision."""

    def clear(self, key: str | None = None, *, namespace: str | None = None) -> int:
        """Clear matching counters and return the number removed."""


@dataclass(slots=True)
class _Counter:
    namespace: str
    key_digest: str
    limit: int
    window_seconds: int
    window_start: int
    count: int

    @property
    def reset_at(self) -> int:
        return self.window_start + self.window_seconds


def _validate_key(key: str) -> str:
    if (
        not isinstance(key, str)
        or not key
        or len(key) > _MAX_KEY_LENGTH
        or any(ord(char) < 32 or ord(char) == 127 for char in key)
    ):
        raise RateLimitConfigurationError(
            f"Rate-limit keys must be 1-{_MAX_KEY_LENGTH} characters without control characters."
        )
    return key


def _key_digest(namespace: str, key: str) -> str:
    # The backend never retains tenant IDs, subject IDs, IP addresses, or API-key
    # fingerprints supplied as quota keys.
    encoded = namespace.encode("utf-8") + b"\x00" + key.encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validate_now(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise RateLimitConfigurationError("The rate-limit clock must return a non-negative finite timestamp.")
    return float(value)


class InMemoryRateLimitBackend:
    """A thread-safe and memory-bounded fixed-window quota backend.

    Counters are retained only until their reset time.  If all ``max_keys`` slots
    are occupied by live counters, a request for a new key is denied rather than
    evicting an active counter and allowing quota bypass.
    """

    def __init__(
        self,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if isinstance(max_keys, bool) or not isinstance(max_keys, int) or max_keys < 1:
            raise RateLimitConfigurationError("max_keys must be a positive integer.")
        self._max_keys = max_keys
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._counters: dict[str, _Counter] = {}

    @property
    def max_keys(self) -> int:
        return self._max_keys

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._counters)

    def _current_time(self, now: float | None) -> float:
        return _validate_now(self._clock() if now is None else now)

    def _purge_expired(self, now: float) -> int:
        expired = [storage_key for storage_key, counter in self._counters.items() if counter.reset_at <= now]
        for storage_key in expired:
            del self._counters[storage_key]
        return len(expired)

    def consume(
        self,
        key: str,
        policy: RateLimitPolicy,
        *,
        now: float | None = None,
    ) -> RateLimitDecision:
        if not isinstance(policy, RateLimitPolicy):
            raise RateLimitConfigurationError("policy must be a RateLimitPolicy.")
        validated_key = _validate_key(key)
        timestamp = self._current_time(now)
        observed_at = math.floor(timestamp)
        storage_key = _key_digest(policy.namespace, validated_key)
        window_start = math.floor(timestamp / policy.window_seconds) * policy.window_seconds

        with self._lock:
            self._purge_expired(timestamp)
            counter = self._counters.get(storage_key)

            # A policy change starts a fresh counter.  This is safer and less
            # surprising than applying a new quota to historical counts.
            if counter is not None and (
                counter.limit != policy.limit or counter.window_seconds != policy.window_seconds
            ):
                del self._counters[storage_key]
                counter = None

            if counter is None:
                if len(self._counters) >= self._max_keys:
                    earliest_reset = min(item.reset_at for item in self._counters.values())
                    retry_after = max(1, math.ceil(earliest_reset - timestamp))
                    return RateLimitDecision(
                        allowed=False,
                        limit=policy.limit,
                        remaining=0,
                        reset_at=max(observed_at, earliest_reset),
                        observed_at=observed_at,
                        retry_after_seconds=retry_after,
                        reason="capacity",
                    )
                counter = _Counter(
                    namespace=policy.namespace,
                    key_digest=storage_key,
                    limit=policy.limit,
                    window_seconds=policy.window_seconds,
                    window_start=window_start,
                    count=0,
                )
                self._counters[storage_key] = counter
            elif window_start < counter.window_start:
                # A wall-clock rollback must not open a fresh quota window.  Keep
                # the later window authoritative and fail closed until it resets.
                return RateLimitDecision(
                    allowed=False,
                    limit=policy.limit,
                    remaining=0,
                    reset_at=counter.reset_at,
                    observed_at=observed_at,
                    retry_after_seconds=max(1, math.ceil(counter.reset_at - timestamp)),
                    reason="clock_rollback",
                )
            elif window_start > counter.window_start:
                counter.window_start = window_start
                counter.count = 0

            reset_at = counter.reset_at
            if counter.count >= policy.limit:
                return RateLimitDecision(
                    allowed=False,
                    limit=policy.limit,
                    remaining=0,
                    reset_at=reset_at,
                    observed_at=observed_at,
                    retry_after_seconds=max(1, math.ceil(reset_at - timestamp)),
                    reason="quota",
                )

            counter.count += 1
            return RateLimitDecision(
                allowed=True,
                limit=policy.limit,
                remaining=policy.limit - counter.count,
                reset_at=reset_at,
                observed_at=observed_at,
            )

    def clear(self, key: str | None = None, *, namespace: str | None = None) -> int:
        """Clear all, one namespace, or one exact namespace/key counter.

        Clearing by key requires a namespace because storage keys are intentionally
        tenant-data-free hashes over both values.
        """

        if key is not None:
            validated_key = _validate_key(key)
            if namespace is None:
                raise RateLimitConfigurationError("namespace is required when clearing a key.")
            RateLimitPolicy(limit=1, window_seconds=1, namespace=namespace)
            storage_key = _key_digest(namespace, validated_key)
            with self._lock:
                return int(self._counters.pop(storage_key, None) is not None)

        if namespace is not None:
            RateLimitPolicy(limit=1, window_seconds=1, namespace=namespace)
            with self._lock:
                matches = [
                    storage_key
                    for storage_key, counter in self._counters.items()
                    if counter.namespace == namespace
                ]
                for storage_key in matches:
                    del self._counters[storage_key]
                return len(matches)

        with self._lock:
            removed = len(self._counters)
            self._counters.clear()
            return removed


class RateLimiter:
    """Small policy-bound facade suitable for dependency injection."""

    def __init__(self, backend: RateLimitBackend, policy: RateLimitPolicy) -> None:
        if not isinstance(backend, RateLimitBackend):
            raise RateLimitConfigurationError("backend does not implement RateLimitBackend.")
        if not isinstance(policy, RateLimitPolicy):
            raise RateLimitConfigurationError("policy must be a RateLimitPolicy.")
        self.backend = backend
        self.policy = policy

    def consume(self, key: str, *, now: float | None = None) -> RateLimitDecision:
        return self.backend.consume(key, self.policy, now=now)


__all__ = [
    "InMemoryRateLimitBackend",
    "RateLimitBackend",
    "RateLimitConfigurationError",
    "RateLimitDecision",
    "RateLimitPolicy",
    "RateLimiter",
]
