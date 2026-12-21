"""The DATABASE_URL an operator is actually given must work.

Render, Heroku, Neon and Supabase all present a "postgresql://..." connection string.
Pasted verbatim into DATABASE_URL it used to reach create_async_engine unchanged, which
fails with "No module named 'psycopg2'" -- an error that names neither the real problem
(a synchronous driver) nor the fix. On Render that is a crash loop.

These tests pin the normalisation, and assert that the resulting URL genuinely produces an
async engine rather than merely looking right.
"""

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings

BASE = {
    "secret_key": "test-only-secret-key-with-more-than-thirty-two-characters",
    "environment": "test",
}


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        # What Render's dashboard shows as the Internal Database URL.
        ("postgresql://user:pw@dpg-abc123-a/dps", "postgresql+asyncpg://user:pw@dpg-abc123-a/dps"),
        # The legacy scheme SQLAlchemy removed; Heroku and some tooling still emit it.
        ("postgres://user:pw@host:5432/dps", "postgresql+asyncpg://user:pw@host:5432/dps"),
        # Already correct: must pass through untouched, not get a second suffix.
        ("postgresql+asyncpg://user:pw@host/dps", "postgresql+asyncpg://user:pw@host/dps"),
        # SQLite is left alone entirely.
        ("sqlite+aiosqlite:///./dps.db", "sqlite+aiosqlite:///./dps.db"),
    ],
)
def test_postgres_urls_are_normalized_to_asyncpg(given: str, expected: str) -> None:
    assert Settings(database_url=given, **BASE).database_url == expected


def test_query_parameters_and_credentials_survive() -> None:
    """Normalisation replaces the scheme only.

    A managed provider often appends ?sslmode=require, and passwords contain punctuation.
    Rebuilding the URL by parsing it would be an opportunity to mangle both.
    """
    url = "postgresql://u:p%40ss%2Fword@host.example.com:5432/dps?sslmode=require"
    normalized = Settings(database_url=url, **BASE).database_url
    assert normalized == (
        "postgresql+asyncpg://u:p%40ss%2Fword@host.example.com:5432/dps?sslmode=require"
    )


def test_normalized_url_actually_builds_an_async_engine() -> None:
    """The point of the exercise: the URL must work, not just look plausible.

    Without normalisation this call raises ModuleNotFoundError for psycopg2, which is how
    the production deploy failed.
    """
    settings = Settings(database_url="postgresql://user:pw@dpg-abc123-a/dps", **BASE)
    engine = create_async_engine(settings.database_url)
    assert engine.dialect.driver == "asyncpg"


def test_production_still_rejects_sqlite() -> None:
    """Normalisation must not become a way past the production database check."""
    with pytest.raises(ValueError, match="production requires PostgreSQL"):
        Settings(
            secret_key="test-only-secret-key-with-more-than-thirty-two-characters",
            environment="production",
            database_url="sqlite+aiosqlite:///./dps.db",
            auto_create_schema=False,
            expose_demo_reset_token=False,
            default_admin_password="a-real-password",
            cors_origins=["https://dps.example.com"],
            # Not the deterministic-test providers: those are rejected outside
            # ENVIRONMENT=test by an earlier check, which would mask the one under test.
            transcription_provider="groq",
            summarization_provider="groq",
            form_extraction_provider="groq",
            groq_api_key="gsk-not-a-real-key",
        )
