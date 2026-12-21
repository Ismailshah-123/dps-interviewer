import pytest
from pydantic import ValidationError

from app.core.config import Settings


def base(**overrides):
    values = {
        "secret_key": "x" * 64,
        "environment": "development",
        "database_url": "sqlite+aiosqlite:///./dps.db",
        "auto_create_schema": True,
        "expose_demo_reset_token": True,
        "default_admin_password": "change-me-immediately",
        "cors_origins": ["http://localhost:5173"],
    }
    values.update(overrides)
    return values


def test_production_rejects_auto_schema():
    with pytest.raises(ValidationError):
        Settings(**base(environment="production", auto_create_schema=True, expose_demo_reset_token=False, default_admin_password="StrongPassword123!", database_url="postgresql+asyncpg://u:p@db/app"))


def test_production_requires_postgres():
    with pytest.raises(ValidationError):
        Settings(**base(environment="production", auto_create_schema=False, expose_demo_reset_token=False, default_admin_password="StrongPassword123!"))


def test_production_rejects_demo_reset_token_and_default_password():
    with pytest.raises(ValidationError):
        Settings(**base(environment="production", auto_create_schema=False, expose_demo_reset_token=True, default_admin_password="StrongPassword123!", database_url="postgresql+asyncpg://u:p@db/app"))
    with pytest.raises(ValidationError):
        Settings(**base(environment="production", auto_create_schema=False, expose_demo_reset_token=False, default_admin_password="change-me-immediately", database_url="postgresql+asyncpg://u:p@db/app"))


def test_production_valid_configuration_is_accepted():
    # form_extraction_provider defaults to "groq", so a complete production configuration
    # must also carry the Groq credential.
    settings = Settings(**base(environment="production", auto_create_schema=False, expose_demo_reset_token=False, default_admin_password="StrongPassword123!", database_url="postgresql+asyncpg://u:p@db/app", groq_api_key="gsk-synthetic-test-key"))
    assert settings.environment == "production"


def test_production_rejects_groq_provider_without_api_key():
    """A production boot must fail loudly rather than start with an unusable AI provider."""
    with pytest.raises(ValidationError):
        Settings(**base(environment="production", auto_create_schema=False, expose_demo_reset_token=False, default_admin_password="StrongPassword123!", database_url="postgresql+asyncpg://u:p@db/app", form_extraction_provider="groq", groq_api_key=None))


def test_production_without_any_groq_provider_needs_no_key():
    """Turning every Groq provider off must not keep demanding a Groq credential."""
    settings = Settings(**base(environment="production", auto_create_schema=False, expose_demo_reset_token=False, default_admin_password="StrongPassword123!", database_url="postgresql+asyncpg://u:p@db/app", form_extraction_provider="unavailable", transcription_provider="unavailable", summarization_provider="unavailable", groq_api_key=None))
    assert settings.form_extraction_provider == "unavailable"


def test_deterministic_providers_refused_outside_test_environment():
    import pytest

    from app.core.config import Settings
    with pytest.raises(ValueError):
        Settings(secret_key="x" * 40, environment="development", transcription_provider="deterministic-test")
    assert Settings(secret_key="x" * 40, environment="test", transcription_provider="deterministic-test").transcription_provider == "deterministic-test"


def test_list_settings_accept_comma_separated_env(monkeypatch):
    from app.core.config import Settings
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173, https://interviews.example.org")
    monkeypatch.setenv("ALLOWED_AUDIO_MIME_TYPES", "audio/webm,audio/ogg")
    s = Settings(secret_key="x" * 40)
    assert s.cors_origins == ["http://localhost:5173", "https://interviews.example.org"]
    assert s.allowed_audio_mime_types == ["audio/webm", "audio/ogg"]


def test_invalid_form_reasoning_effort_is_rejected_at_startup():
    """Catch a bad value at boot rather than as a Groq 400 part-way through an interview."""
    with pytest.raises(ValidationError):
        Settings(**base(groq_form_reasoning_effort="extreme"))


def test_valid_form_reasoning_efforts_are_accepted():
    for effort in ("low", "medium", "high"):
        assert Settings(**base(groq_form_reasoning_effort=effort)).groq_form_reasoning_effort == effort
