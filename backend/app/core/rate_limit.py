"""IP-based rate limiting.

slowapi has been a declared production dependency since the first commit and was never
wired, so the only brute-force defence was the per-ACCOUNT lockout in services/auth.py
(5 failures, 15 minutes). That leaves two holes this closes:

  - Credential stuffing. An attacker spraying one common password across many accounts
    never trips a per-account counter, because each account sees one failure.
  - Targeted denial of service. An attacker who knows a principal's email can lock that
    account out at will. Per-account lockout is the mechanism they abuse; an IP limit is
    what makes abusing it expensive.

So the two layers are complements, not alternatives: the account lockout protects one
account from many guesses, and this protects many accounts from one source.

Behind RATE_LIMIT_ENABLED so a load test or an on-site demo can turn it off deliberately
rather than by editing code.
"""

import logging

from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.config import settings

logger = logging.getLogger(__name__)


def _client_key(request: Request) -> str:
    """Identify the caller for limiting purposes.

    Behind Render the real client address arrives in X-Forwarded-For; the socket address
    is the proxy and would put every user in one bucket. The LEFT-MOST entry is the
    client, and only the number of hops the platform actually adds may be trusted -- a
    header value can otherwise be forged to evade or to frame another address.
    """
    if settings.trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return get_remote_address(request)


limiter = Limiter(
    key_func=_client_key,
    enabled=settings.rate_limit_enabled,
    default_limits=[settings.rate_limit_default],
    headers_enabled=True,
    storage_uri=settings.rate_limit_storage_uri,
)


async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """A 429 that says nothing about which accounts exist.

    The message is deliberately identical whether the email was real, so the limiter
    cannot be used as an account-enumeration oracle.
    """
    logger.warning(
        "rate_limit_exceeded",
        extra={
            "event": "security.rate_limit_exceeded",
            "path": request.url.path,
            "limit": str(exc.detail),
        },
    )
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Please wait and try again."},
        headers={"Retry-After": "60"},
    )
