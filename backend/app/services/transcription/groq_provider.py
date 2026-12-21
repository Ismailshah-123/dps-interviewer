import time
from pathlib import Path

import httpx

from app.core.config import settings
from app.core.observability import ai_duration, ai_failures, ai_requests
from app.services.groq import GroqProviderError

from .base import TranscriptionProvider, TranscriptionResult, TranscriptionSegment


class GroqTranscriptionProvider(TranscriptionProvider):
    name = "groq"
    model_version = None

    def __init__(self):
        if not settings.groq_api_key:
            raise RuntimeError("GROQ_API_KEY is required when TRANSCRIPTION_PROVIDER=groq")
        self.model_name = settings.groq_transcription_model
        self.model_version = self.model_name

    async def transcribe(self, audio_path: Path) -> TranscriptionResult:
        started = time.monotonic()
        data = audio_path.read_bytes()
        if len(data) > settings.groq_max_audio_bytes:
            raise RuntimeError(
                f"Audio file exceeds Groq upload limit ({settings.groq_max_audio_bytes} bytes). "
                "Configure server-side audio chunking for larger recordings."
            )

        headers = {"Authorization": f"Bearer {settings.groq_api_key}"}
        files = {"file": (audio_path.name, data, _content_type(audio_path))}
        form = {
            "model": self.model_name,
            "response_format": "verbose_json",
            # Groq recommends the default of 0, and it matters more here than usual:
            # a higher temperature raises the chance of the decoder inventing fluent
            # text when the audio is unclear, which in an admission record is worse
            # than a gap.
            "temperature": "0",
            "timestamp_granularities[]": "segment",
        }
        # Both are omitted unless configured. See config.py for why a language hint is
        # the wrong default for bilingual Urdu/English interviews.
        if settings.groq_transcription_language:
            form["language"] = settings.groq_transcription_language
        if settings.groq_transcription_prompt:
            form["prompt"] = settings.groq_transcription_prompt
        started = time.monotonic()
        ai_requests.labels(self.name, "transcription", self.model_name).inc()
        try:
            async with httpx.AsyncClient(timeout=settings.groq_transcription_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.groq_base_url.rstrip('/')}/audio/transcriptions",
                    headers=headers,
                    files=files,
                    data=form,
                )
        except Exception:
            ai_failures.labels(self.name, "transcription", "transport").inc()
            raise
        finally:
            ai_duration.labels(self.name, "transcription").observe(time.monotonic() - started)
        if response.status_code >= 400:
            ai_failures.labels(self.name, "transcription", str(response.status_code)).inc()
            detail = response.text[:500]
            retry_after = response.headers.get("retry-after")
            try:
                retry_after_value = float(retry_after) if retry_after else None
            except ValueError:
                retry_after_value = None
            raise GroqProviderError(response.status_code, f"Groq transcription failed with HTTP {response.status_code}: {detail}", retry_after_value)
        body = response.json()
        segments = [
            TranscriptionSegment(
                sequence=index,
                start_seconds=float(item.get("start", 0)),
                end_seconds=float(item.get("end", 0)),
                text=str(item.get("text", "")).strip(),
                confidence=None,
            )
            for index, item in enumerate(body.get("segments") or [])
            if str(item.get("text", "")).strip()
        ]
        elapsed = int(time.monotonic() - started)
        return TranscriptionResult(
            text=str(body.get("text", "")).strip(),
            language=body.get("language"),
            model_name=self.model_name,
            model_version=self.model_version,
            segments=segments,
            processing_seconds=elapsed,
            quality_warning=detect_quality_warning(segments),
        )


def detect_quality_warning(segments: list[TranscriptionSegment]) -> str | None:
    """Flag a transcript that shows the Whisper repetition failure.

    When Whisper loses the thread -- most often on lower-resource languages, which for
    this application means the Urdu passages -- it does not error. It emits the same
    phrase again and again, fluently and with confident timestamps. Downstream, the form
    extractor reads that as genuine speech and drafts answers from it, and a reviewer
    skimming a plausible-looking form has no signal that anything went wrong.

    So the check is deliberately crude and cheap: repeated segment text. It cannot tell
    whether a transcript is CORRECT -- nothing automatic can -- it only catches the one
    failure that produces confident nonsense. A warning means "a person should read this
    before trusting the draft", never "this is wrong".
    """
    meaningful = [s.text.strip().lower() for s in segments if len(s.text.strip()) > 8]
    if len(meaningful) < 6:
        # Too short to judge: a genuinely repetitive exchange ("yes", "yes") would trip
        # a ratio test on a handful of segments.
        return None
    unique = len(set(meaningful))
    repeated_share = 1 - (unique / len(meaningful))
    if repeated_share >= settings.transcript_repetition_flag_ratio:
        return (
            f"{repeated_share:.0%} of transcript segments repeat earlier text. This can "
            "indicate a speech-recognition failure rather than genuine repetition. "
            "Please read the transcript against the recording before relying on the "
            "drafted form."
        )
    return None


def _content_type(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        ".wav": "audio/wav",
        ".webm": "audio/webm",
        ".mp3": "audio/mpeg",
        ".mpeg": "audio/mpeg",
        ".mpga": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".ogg": "audio/ogg",
        ".flac": "audio/flac",
    }.get(suffix, "application/octet-stream")
