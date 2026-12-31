"""Per-user request limits for the API, added as middleware in ``app.main``.

Counters live in memory: they reset on restart and are not shared between processes.
The limits per minute come from the settings; login and AI routes have their own, lower limits.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings
from app.core.security import COOKIE_NAME, decode_access_token


class SlidingWindowLimiter:
    """In-process sliding window limiter. Safe for the single-node local deployment."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, int]:
        """Count one request for ``key``. Returns (allowed, seconds to wait before retrying)."""
        now = time.monotonic()
        bucket = self._hits[key]
        cutoff = now - window_seconds
        # Forget requests that are older than the window.
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            # A slot opens when the oldest request leaves the window. Blocked requests are not counted.
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            return False, retry_after
        bucket.append(now)
        return True, 0


# Shared instance. The tests import it to clear the counters.
limiter = SlidingWindowLimiter()


def _identity(request: Request) -> str:
    """Who to count the request against: the signed-in user, otherwise the client IP.

    The token is verified first, so a made-up token cannot be used to get a fresh counter.
    """
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    if token:
        uid = decode_access_token(token)
        if uid:
            return f"user:{uid}"
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


# Rejects a request with 429 before it reaches the route. Each group of paths has its own counter,
# so heavy use of the chat does not block the normal pages.
class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        # CORS preflight requests and non-API paths such as /health are not limited.
        if request.method == "OPTIONS" or not path.startswith("/api/"):
            return await call_next(request)

        limit = settings.rate_limit_general
        bucket = "general"
        if path.startswith("/api/v1/auth/"):
            limit, bucket = settings.rate_limit_auth, "auth"
        elif path.startswith("/api/v1/assistant") or path.startswith("/api/v1/ai") or path.endswith("/summarize"):
            limit, bucket = settings.rate_limit_ai, "ai"
        elif path.startswith("/api/v1/integrations/gmail"):
            limit, bucket = settings.rate_limit_ai, "integrations"

        allowed, retry_after = limiter.allow(f"{bucket}:{_identity(request)}", limit)
        if not allowed:
            # Built by hand: an AppError raised in middleware would not reach the handlers in app.main.
            return JSONResponse(
                status_code=429,
                content={"error": {"code": "rate_limited", "message": "Too many requests. Please slow down.",
                                   "details": {"retry_after_seconds": retry_after}}},
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)
