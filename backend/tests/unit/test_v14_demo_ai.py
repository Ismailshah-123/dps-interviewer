import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.services.groq import GroqProviderError
from app.services.summarization.groq_provider import GroqSummarizationProvider
from app.services.transcription.groq_provider import GroqTranscriptionProvider


class DummyResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.headers = headers or {}

    def json(self):
        return self._payload


def test_model_configuration_agrees_across_all_sources():
    """The three places that set Groq models must not drift apart again.

    They previously disagreed: code defaults and docker-compose.yml specified
    whisper-large-v3 + openai/gpt-oss-120b while .env.demo.example specified
    whisper-large-v3-turbo + openai/gpt-oss-20b. The owner confirmed the larger pair
    is intended, so this pins all three to it (audit finding AI-1, resolved).
    """
    from pathlib import Path

    expected_transcription = "whisper-large-v3"
    expected_summary = "openai/gpt-oss-120b"
    expected_form = "openai/gpt-oss-120b"

    # 1. Code defaults
    assert settings.groq_transcription_model == expected_transcription
    assert settings.groq_summary_model == expected_summary
    assert settings.groq_form_model == expected_form

    repo_root = Path(__file__).resolve().parents[3]

    # 2. Demo environment template
    env_demo = repo_root / ".env.demo.example"
    assert env_demo.is_file(), f"missing demo env template at {env_demo}"
    demo = env_demo.read_text(encoding="utf-8")
    assert f"GROQ_TRANSCRIPTION_MODEL={expected_transcription}" in demo
    assert f"GROQ_SUMMARY_MODEL={expected_summary}" in demo

    # 3. Compose file
    compose = repo_root / "docker-compose.yml"
    assert compose.is_file(), f"missing compose file at {compose}"
    text = compose.read_text(encoding="utf-8")
    assert f"GROQ_TRANSCRIPTION_MODEL:-{expected_transcription}" in text
    assert f"GROQ_SUMMARY_MODEL:-{expected_summary}" in text
    assert f"GROQ_FORM_MODEL:-{expected_form}" in text


def test_groq_429_exposes_retry_after(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "groq_api_key", "test-key")
    path = tmp_path / "sample.wav"
    path.write_bytes(b"RIFF synthetic audio")

    async def fake_post(self, *args, **kwargs):
        return DummyResponse({"error": {"message": "rate limited"}}, 429, {"retry-after": "12"})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with pytest.raises(GroqProviderError) as exc:
        asyncio.run(GroqTranscriptionProvider().transcribe(path))
    assert exc.value.status_code == 429
    assert exc.value.retryable is True
    assert exc.value.retry_after_seconds == 12


def test_groq_server_error_is_retryable(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "test-key")

    async def fake_post(self, *args, **kwargs):
        return DummyResponse({"error": {"message": "temporary"}}, 503)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with pytest.raises(GroqProviderError) as exc:
        asyncio.run(GroqSummarizationProvider().summarize("text", []))
    assert exc.value.retryable is True


def test_groq_auth_error_is_not_retryable(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "test-key")

    async def fake_post(self, *args, **kwargs):
        return DummyResponse({"error": {"message": "unauthorized"}}, 401)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with pytest.raises(GroqProviderError) as exc:
        asyncio.run(GroqSummarizationProvider().summarize("text", []))
    assert exc.value.retryable is False


def test_free_demo_audio_guard_is_25_mib():
    assert settings.groq_max_audio_bytes == 26_214_400


def test_groq_models_are_production_tier_not_preview():
    """Every configured Groq model must be on Groq's PRODUCTION tier.

    Groq's own documentation states preview models "are intended for evaluation purposes
    only and should not be used in production environments as they may be discontinued at
    short notice". The form extraction model was previously qwen/qwen3.8-27b, which is
    preview tier, on the path that fills the official DPS interview form. Groq's Qwen line
    has been deprecated repeatedly (qwen3-32b -> qwen3.6-27b -> shutdown), with
    openai/gpt-oss-120b named as the migration target.

    Verified against https://console.groq.com/docs/models on 2026-12-21. Re-check when
    upgrading, since Groq's lineup changes.
    """
    groq_production_tier = {
        "llama-3.1-8b-instant",
        "llama-3.3-70b-versatile",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "whisper-large-v3",
        "whisper-large-v3-turbo",
    }

    configured = {
        "transcription": settings.groq_transcription_model,
        "summary": settings.groq_summary_model,
        "form": settings.groq_form_model,
    }

    for purpose, model in configured.items():
        assert model in groq_production_tier, (
            f"{purpose} model {model!r} is not on Groq's production tier. "
            "Preview models may be discontinued at short notice."
        )
