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


def test_demo_env_example_pins_lightweight_models():
    """The documented demo configuration must pin small, cheap Groq models.

    This asserts the artifact a demo deployment actually loads (.env.demo.example).
    NOTE: the code defaults in Settings are larger models (whisper-large-v3 and
    openai/gpt-oss-120b). That divergence is deliberate-or-accidental pending an owner
    decision; see docs/PRODUCTION_READINESS_AUDIT.md finding AI-1.
    """
    from pathlib import Path

    env_demo = Path(__file__).resolve().parents[3] / ".env.demo.example"
    assert env_demo.is_file(), f"missing demo env template at {env_demo}"
    content = env_demo.read_text(encoding="utf-8")
    assert "GROQ_SUMMARY_MODEL=openai/gpt-oss-20b" in content
    assert "GROQ_TRANSCRIPTION_MODEL=whisper-large-v3-turbo" in content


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
