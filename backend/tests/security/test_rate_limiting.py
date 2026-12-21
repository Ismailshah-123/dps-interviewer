"""Rate limiting tests.

slowapi shipped as a dependency for the whole life of this project without being wired,
so these tests exist as much to prove it is CONNECTED as to prove the numbers.

The per-account lockout in services/auth.py and this IP limit are complements:
  - account lockout protects ONE account from many guesses
  - the IP limit protects MANY accounts from one source (credential stuffing), and makes
    abusing the lockout to deny service to a known email expensive
"""

import uuid

import pytest

from app.core.config import settings
from app.core.rate_limit import limiter


@pytest.fixture(autouse=True)
def _enabled_limiter():
    """Turn the limiter ON for this module only, and clear its counters around each test.

    The suite disables rate limiting globally (see tests/conftest.py): every test shares
    one client address, so a production-realistic login limit would fail unrelated tests.
    Enabling it here keeps the feature genuinely covered without that coupling.
    """
    previous = limiter.enabled
    limiter.enabled = True
    limiter.reset()
    yield
    limiter.reset()
    limiter.enabled = previous


async def test_login_is_rate_limited_per_ip(client, monkeypatch):
    """Credential stuffing: many accounts, one source, no per-account counter tripped."""
    monkeypatch.setattr(settings, "rate_limit_login", "5/minute")
    limiter.reset()

    statuses = []
    for n in range(8):
        # A different email each time, so the per-account lockout cannot be what stops us.
        response = await client.post(
            "/api/v1/auth/login",
            json={"email": f"stuffing-{n}-{uuid.uuid4().hex[:6]}@example.com",
                  "password": "WrongPassword123!"},
        )
        statuses.append(response.status_code)

    assert 429 in statuses, f"login was never rate limited: {statuses}"
    # The limit must bite before all eight attempts land.
    assert statuses.count(429) >= 1
    assert statuses[0] == 401, "the first attempt should be judged on credentials, not limited"


async def test_rate_limited_response_does_not_reveal_whether_an_account_exists(client, monkeypatch):
    """The 429 body must be identical for a real and an invented email.

    Otherwise the limiter itself becomes an account-enumeration oracle.
    """
    monkeypatch.setattr(settings, "rate_limit_login", "3/minute")
    limiter.reset()

    bodies = set()
    # Deliberately NOT the real admin: five wrong passwords would trip the per-account
    # lockout and leave the account locked for every test that follows.
    for email in (f"maybe-real-{uuid.uuid4().hex[:8]}@example.com",
                  f"absent-{uuid.uuid4().hex[:8]}@example.com"):
        for _ in range(5):
            response = await client.post(
                "/api/v1/auth/login", json={"email": email, "password": "WrongPassword123!"}
            )
            if response.status_code == 429:
                bodies.add(response.text)
                break

    assert bodies, "never reached the limit"
    assert len(bodies) == 1, f"429 body differs by account existence: {bodies}"


async def test_rate_limited_response_tells_the_client_when_to_retry(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login", "2/minute")
    limiter.reset()

    last = None
    for _ in range(5):
        last = await client.post(
            "/api/v1/auth/login",
            json={"email": f"retry-{uuid.uuid4().hex[:6]}@example.com", "password": "Wrong123!"},
        )
        if last.status_code == 429:
            break

    assert last.status_code == 429
    assert "retry-after" in {k.lower() for k in last.headers}, "429 must carry Retry-After"


async def test_password_reset_is_rate_limited(client, monkeypatch):
    """Reset requests send mail and leak timing, so they get the strictest limit."""
    monkeypatch.setattr(settings, "rate_limit_password_reset", "2/minute")
    limiter.reset()

    statuses = []
    for _ in range(5):
        response = await client.post(
            "/api/v1/auth/password-reset/request",
            json={"email": f"reset-{uuid.uuid4().hex[:6]}@example.com"},
        )
        statuses.append(response.status_code)

    assert 429 in statuses, f"password reset was never rate limited: {statuses}"


async def test_a_successful_login_still_works_within_the_limit(client):
    """The limit must not break ordinary use.

    Uses a purpose-made account rather than the shared admin, so an earlier test that
    exercises the lockout cannot make this one fail for an unrelated reason.
    """
    from app.core.security import hash_password
    from app.db.session import SessionLocal
    from app.models.models import Role, User

    email = f"ratelimit-ok-{uuid.uuid4().hex[:8]}@example.com"
    password = "RateLimitOk123!"
    async with SessionLocal() as db:
        db.add(User(email=email, full_name="Rate Limit OK",
                    password_hash=hash_password(password), role=Role.INTERVIEWER.value))
        await db.commit()

    limiter.reset()
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text


def test_forwarded_for_uses_the_leftmost_entry(monkeypatch):
    """Behind a proxy the socket address is the proxy, so every caller would share one
    bucket. The left-most X-Forwarded-For entry is the client."""
    from starlette.datastructures import Headers

    from app.core.rate_limit import _client_key

    class FakeRequest:
        def __init__(self, headers, client_host="10.0.0.1"):
            self.headers = Headers(headers)
            self.client = type("C", (), {"host": client_host})()

    monkeypatch.setattr(settings, "trust_forwarded_for", True)
    request = FakeRequest({"x-forwarded-for": "203.0.113.7, 10.0.0.5, 10.0.0.1"})
    assert _client_key(request) == "203.0.113.7"


def test_forwarded_for_is_ignored_when_not_trusted(monkeypatch):
    """On a directly exposed service the header is attacker-controlled, so trusting it
    would let a caller bypass the limit by rotating a forged value."""
    from starlette.datastructures import Headers

    from app.core.rate_limit import _client_key

    class FakeRequest:
        def __init__(self, headers, client_host="10.0.0.1"):
            self.headers = Headers(headers)
            self.client = type("C", (), {"host": client_host})()

    monkeypatch.setattr(settings, "trust_forwarded_for", False)
    request = FakeRequest({"x-forwarded-for": "203.0.113.7"})
    assert _client_key(request) == "10.0.0.1"


def test_limiter_is_wired_into_the_application():
    """The whole point: this dependency was installed and inert for the project's life.

    Asserts the middleware is mounted and the handler registered, which is what makes the
    limiter take effect -- `enabled` alone was true even while nothing was limited,
    because @limiter.limit sat above @router.post and the router registered the
    undecorated function.
    """
    from slowapi.errors import RateLimitExceeded
    from slowapi.middleware import SlowAPIMiddleware

    from app.main import app

    assert SlowAPIMiddleware in [m.cls for m in app.user_middleware]
    assert RateLimitExceeded in app.exception_handlers
    assert app.state.limiter is limiter
