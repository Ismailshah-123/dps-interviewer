"""Provider selection for DPS form extraction.

FORM_EXTRACTION_PROVIDER was previously declared in Settings and consulted only by the
production boot validator: the worker constructed DPSFormExtractor() directly, so setting
the value to anything other than "groq" changed nothing. This factory makes the setting
behave like TRANSCRIPTION_PROVIDER and SUMMARIZATION_PROVIDER, which already route through
factories of their own.

The default stays "groq" so existing deployments keep the behaviour they have today.
"""

from app.services.form_extraction import DPSFormExtraction, DPSFormExtractor


class UnavailableFormExtractor:
    """Fails loudly instead of returning fabricated answers.

    Interview rule: AI unavailability must never silently produce content a human would
    mistake for a real extraction.
    """

    name = "unavailable"
    model_name = "unavailable"

    async def extract(self, transcript: str, summary: dict) -> DPSFormExtraction:
        raise RuntimeError(
            "No form extraction provider is configured. "
            "Set FORM_EXTRACTION_PROVIDER=groq and supply GROQ_API_KEY."
        )


def get_form_extraction_provider():
    from app.core.config import settings

    if settings.form_extraction_provider == "groq":
        return DPSFormExtractor()
    return UnavailableFormExtractor()
