"""In-memory sliding-window IP rate limiter for API endpoint defense."""

import ipaddress
import time
import threading
from typing import Dict, List, Tuple
from fastapi import Request

from backend.app.core.config import settings


class SlidingWindowRateLimiter:
    """Thread-safe sliding window rate limiter per client IP."""

    def __init__(self) -> None:
        self._requests: Dict[str, List[float]] = {}
        self._lock = threading.Lock()
        self._checks = 0

    def is_allowed(self, client_ip: str, limit: int, window_seconds: int = 60) -> Tuple[bool, int]:
        """Check if request is allowed under sliding window limit."""
        now = time.time()
        cutoff = now - window_seconds
        with self._lock:
            timestamps = self._requests.get(client_ip, [])
            valid_timestamps = [t for t in timestamps if t > cutoff]
            if len(valid_timestamps) >= limit:
                retry_after = int(valid_timestamps[0] - cutoff) + 1
                self._requests[client_ip] = valid_timestamps
                return False, max(1, retry_after)
            valid_timestamps.append(now)
            self._requests[client_ip] = valid_timestamps
            # Periodically evict stale buckets so the store cannot grow forever.
            self._checks += 1
            if self._checks % 1000 == 0:
                self.cleanup_locked()
            return True, 0

    def cleanup_locked(self, max_age_seconds: int = 300) -> None:
        """Evict stale client entries. Caller must hold `self._lock`."""
        cutoff = time.time() - max_age_seconds
        stale_ips = [ip for ip, ts in self._requests.items() if not ts or ts[-1] < cutoff]
        for ip in stale_ips:
            del self._requests[ip]

    def cleanup(self, max_age_seconds: int = 300) -> None:
        """Public eviction helper (safe to call from outside)."""
        with self._lock:
            self.cleanup_locked(max_age_seconds)


rate_limiter = SlidingWindowRateLimiter()


def resolve_client_ip(request: Request) -> str:
    """Resolve the rate-limit key without trusting caller-supplied headers by default.

    `X-Forwarded-For` is consulted only when the deployment explicitly opts in
    via `TRUST_PROXY_HEADERS` (i.e. a trusted proxy overwrites it). The leftmost
    syntactically valid address is the originating client.
    """
    direct = request.client.host if request.client else "unknown"
    if not settings.TRUST_PROXY_HEADERS:
        return direct
    forwarded = request.headers.get("x-forwarded-for", "")
    for candidate in forwarded.split(","):
        candidate = candidate.strip()
        try:
            ipaddress.ip_address(candidate)
            return candidate
        except ValueError:
            continue
    return direct


def _policy() -> Dict[str, Tuple[int, int]]:
    """Build endpoint policies from configuration (single source of truth)."""
    return {
        "/api/v1/auth/login": (settings.RATE_LIMIT_LOGIN_PER_MINUTE, 60),
        "/api/v1/auth/register": (settings.RATE_LIMIT_REGISTER_PER_MINUTE, 60),
        "/api/v1/reports": (settings.RATE_LIMIT_REPORTS_PER_MINUTE, 60),
        # Legacy alias must share the same bucket policy, otherwise it is a bypass.
        "/api/v1/reports/submit": (settings.RATE_LIMIT_REPORTS_PER_MINUTE, 60),
        "/api/v1/voice/transcribe": (settings.RATE_LIMIT_VOICE_PER_MINUTE, 60),
    }


RATE_LIMIT_POLICIES: Dict[str, Tuple[int, int]] = _policy()
