import os

os.environ["DPS_ENV_FILE"] = ""  # never read the developer's backend/.env during tests
os.environ["SECRET_KEY"] = "test-secret-key-that-is-long-enough-for-tests-123456"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./test_dps.db"
os.environ["STORAGE_ROOT"] = "./test_storage"
# Pin BOTH halves of the seeded admin identity. Previously only the password was pinned,
# so commit 2730ae3 (production default email -> admin@dps.edu.pk) silently broke every
# test that logged in as the admin.
os.environ["DEFAULT_ADMIN_EMAIL"] = "admin@dps.example.com"
os.environ["DEFAULT_ADMIN_PASSWORD"] = "TestPassword123!"
# Rate limiting is disabled for the suite: every test shares one client address, so a
# production-realistic login limit would fail unrelated tests. tests/security/
# test_rate_limiting.py re-enables the limiter explicitly for its own cases.
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["TRANSCRIPTION_PROVIDER"] = "unavailable"
os.environ["SUMMARIZATION_PROVIDER"] = "unavailable"
import pytest


@pytest.fixture(scope="session", autouse=True)
def _fresh_database():
    """Start every run from an empty database.

    The SQLite file and the storage directory used to survive between runs, so rows
    committed by one run were still there for the next. The symptom was never a clear
    one: an unrelated test would fail with "Email already exists" because a user it
    expected to create had been left behind by a previous run, and the failure moved
    around depending on test order. Several minutes were lost to it more than once.

    Deleted before the session rather than after, so a failed run's database is still
    there to inspect.
    """
    import pathlib
    import shutil

    for path in (pathlib.Path("./test_dps.db"), pathlib.Path("./test_dps.db-journal")):
        path.unlink(missing_ok=True)
    shutil.rmtree("./test_storage", ignore_errors=True)
    yield


@pytest.fixture
async def client():
    from httpx import ASGITransport, AsyncClient

    from app.main import app
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c


# Single source of truth for the seeded admin, matching the env vars pinned above.
ADMIN_EMAIL = "admin@dps.example.com"
ADMIN_PASSWORD = "TestPassword123!"
ADMIN_CREDENTIALS = {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
