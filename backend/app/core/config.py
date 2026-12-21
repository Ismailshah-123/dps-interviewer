import os
from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "DPS AI Interview System"
    environment: str = "development"
    debug: bool = False
    secret_key: str = Field(min_length=32)
    database_url: str = "sqlite+aiosqlite:///./dps.db"
    storage_root: str = "./storage"
    # Storage configuration
    storage_provider: str = "local"  # local or r2

    r2_account_id: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: str | None = None
    r2_bucket_name: str | None = None
    r2_endpoint_url: str | None = None
    r2_region: str = "auto"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    max_upload_bytes: int = 524_288_000
    # NoDecode: read comma-separated values from env/.env instead of requiring JSON.
    allowed_audio_mime_types: Annotated[list[str], NoDecode] = ["audio/webm", "audio/wav", "audio/mpeg", "audio/mp4", "audio/ogg", "audio/x-m4a"]
    transcription_provider: str = "unavailable"
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_language: str | None = None  # e.g. "ur" or "en" to force; None = auto-detect
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "gemma3:4b"
    summarization_provider: str = "unavailable"
    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_transcription_model: str = "whisper-large-v3"
    groq_summary_model: str = "openai/gpt-oss-120b"
    groq_max_audio_bytes: int = 26_214_400
    groq_transcription_timeout_seconds: int = 300
    # Language hint. DELIBERATELY EMPTY, and it should normally stay that way.
    #
    # Groq documents that setting `language` "improves accuracy and latency", which is
    # true for audio in ONE language and actively harmful here. A DPS admission interview
    # switches between Urdu and English inside a single sentence; pinning the request to
    # "ur" pushes English answers into Urdu transliteration, and pinning it to "en" does
    # the reverse. Left empty, Whisper detects the language itself and keeps code-switched
    # speech closer to what was actually said.
    #
    # Set it only for a recording known to be entirely in one language.
    groq_transcription_language: str | None = None
    # Whisper's prompt biases spelling and STYLE, not content (Groq caps it at 224
    # tokens). Groq's own guidance is to write the prompt in the same language as the
    # audio, so for bilingual audio this prompt is itself bilingual: it demonstrates the
    # wanted output shape -- Urdu in Urdu script, English words left in Latin letters --
    # rather than describing it.
    #
    # It carries no candidate names, no school-specific facts and no question wording. A
    # prompt is a decoding bias: anything suggestive in it can appear in the transcript as
    # if it had been spoken, which in an admission record would be fabricated evidence.
    groq_transcription_prompt: str | None = (
        "Admission interview at a school in Pakistan. The conversation moves between "
        "Urdu and English. اردو کو اردو رسم الخط میں لکھیں اور English words کو Latin "
        "letters میں رکھیں۔"
    )
    # A Whisper decoder that loses its footing emits the same phrase over and over. It is
    # the documented failure mode on lower-resource languages and it produces fluent,
    # confident nonsense rather than an error. Above this share of repeated segments the
    # transcript is flagged for a human instead of being presented as a clean result.
    transcript_repetition_flag_ratio: float = 0.34
    groq_summary_timeout_seconds: int = 180
    groq_summary_max_tokens: int = 4096
    form_extraction_provider: str = "groq"
    groq_form_model: str = "openai/gpt-oss-120b"  # production tier; was qwen/qwen3.8-27b (preview)
    groq_form_timeout_seconds: int = 180
    groq_form_max_tokens: int = 8192
    # low | medium | high (gpt-oss-120b). Raised from the previously hardcoded "low":
    # this path fills the official DPS form, so extraction accuracy matters more than
    # a few seconds of latency. Set GROQ_FORM_REASONING_EFFORT to tune.
    groq_form_reasoning_effort: str = "medium"
    groq_max_retries: int = 3
    groq_retry_backoff_seconds: int = 5
    # Default organization created at first boot. Must match the values the phase 2
    # backfill migration uses, so a fresh install and a migrated install agree.
    # Rate limiting. slowapi was a shipped dependency that nothing used; these switch it on.
    rate_limit_enabled: bool = True
    rate_limit_default: str = "300/minute"
    rate_limit_login: str = "10/minute"
    rate_limit_refresh: str = "30/minute"
    rate_limit_password_reset: str = "5/hour"
    # in-memory is per-process. With more than one instance, point this at Redis so the
    # limit is shared rather than multiplied by the instance count.
    rate_limit_storage_uri: str = "memory://"
    # Only enable behind a proxy that overwrites X-Forwarded-For (Render does). Enabling
    # it on a directly exposed service lets a caller forge the header and bypass limits.
    trust_forwarded_for: bool = True

    default_organization_slug: str = "dps"
    default_organization_name: str = "Delhi Public School"
    default_school_name: str = "Delhi Public School"
    default_branch_name: str = "Main"
    default_admin_email: str = "admin@dps.edu.pk"
    default_admin_password: str = "change-me-immediately"
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    auto_create_schema: bool = True
    expose_demo_reset_token: bool = True
    processing_max_attempts: int = 3
    processing_batch_size: int = 2
    # Retention. The spec's stated DPS policy is ~1 week for recordings and ~2-3 months
    # for reports; retention_days stays at 365 as the SAFE default until the school
    # administrator signs the policy off, because shortening it deletes real records.
    # Per-organization overrides live on Organization and take precedence.
    retention_days: int = 365
    report_retention_days: int = 365
    transcript_retention_days: int = 365
    # Scheduled purge. Disabled by default: switching it on starts deleting institutional
    # records, which must be a deliberate act, not something a deploy does quietly.
    retention_scheduler_enabled: bool = False
    retention_scheduler_interval_seconds: int = 86400
    # A lock so two workers cannot purge at the same time and double-count or race on the
    # same object.
    retention_lock_key: int = 920141
    processing_retry_backoff_seconds: int = 15
    processing_stale_seconds: int = 1800
    processing_worker_batch_size: int = 2
    max_page_limit: int = 100
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout_seconds: int = 30
    db_pool_recycle_seconds: int = 1800
    worker_poll_seconds: float = 2.0
    inline_worker_enabled: bool = False
    worker_shutdown_seconds: int = 20
    metrics_enabled: bool = True
    pdf_font_path: str | None = None  # TTF with Arabic-script coverage for Urdu in PDFs
    metrics_path: str = "/metrics"
    request_max_body_bytes: int = 550_000_000

    # DPS_ENV_FILE="" disables the .env file (the test suite does this so a developer's secrets never leak in).
    model_config = SettingsConfigDict(env_file=os.environ.get("DPS_ENV_FILE", ".env") or None, env_file_encoding="utf-8", case_sensitive=False, extra="ignore")


    @field_validator("database_url", mode="after")
    @classmethod
    def _require_async_driver(cls, value: str) -> str:
        """Force a PostgreSQL URL onto the asyncpg driver.

        Render, Heroku, Neon and Supabase all hand out "postgresql://..." (Render's
        dashboard labels it Internal Database URL), and the obvious thing to do with it is
        paste it straight into DATABASE_URL. SQLAlchemy maps a bare "postgresql://" to
        psycopg2, which is synchronous, so create_async_engine then raises
        "The asyncio extension requires an async driver" at import time -- the application
        never finishes starting, and on Render that is a crash loop with a stack trace
        rather than a message saying what is wrong.

        The old "postgres://" scheme is handled too: SQLAlchemy removed it outright, so it
        fails with "Can't load plugin", which names nothing the operator can act on.

        Normalising here rather than at the engine means Alembic gets it as well; the
        migration step runs before the server in the Render start command, so an
        unnormalised URL would fail there first.
        """
        if value.startswith("postgres://"):
            return "postgresql+asyncpg://" + value[len("postgres://") :]
        if value.startswith("postgresql://"):
            return "postgresql+asyncpg://" + value[len("postgresql://") :]
        return value

    @model_validator(mode="after")
    def validate_production_safety(self):
        # Deterministic providers return canned text. Allowing them outside automated tests would
        # let a demo show a fabricated transcript or summary as if it were real.
        if "deterministic-test" in (self.transcription_provider, self.summarization_provider) and self.environment != "test":
            raise ValueError("deterministic-test AI providers are only allowed when ENVIRONMENT=test")
        if self.environment == "production":
            if self.auto_create_schema:
                raise ValueError("auto_create_schema must be false in production")
            if self.expose_demo_reset_token:
                raise ValueError("expose_demo_reset_token must be false in production")
            if self.default_admin_password == "change-me-immediately":
                raise ValueError("default_admin_password must be changed in production")
            if not self.database_url.startswith(("postgresql+asyncpg://", "postgresql://")):
                raise ValueError("production requires PostgreSQL")
            if any(origin == "*" for origin in self.cors_origins):
                raise ValueError("wildcard CORS is not allowed in production")
            if self.transcription_provider == "groq" or self.summarization_provider == "groq" or self.form_extraction_provider == "groq":
                if not self.groq_api_key:
                    raise ValueError("groq_api_key is required when a Groq provider is enabled in production")
        if self.groq_form_reasoning_effort not in {"low", "medium", "high"}:
            raise ValueError("groq_form_reasoning_effort must be low, medium or high")
        return self

    @field_validator("allowed_audio_mime_types", "cors_origins", mode="before")
    @classmethod
    def split_csv(cls, value):
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

@lru_cache
def get_settings() -> Settings:
    return Settings()

settings = get_settings()
