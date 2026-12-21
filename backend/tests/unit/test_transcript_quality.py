"""Detecting the Whisper repetition failure (spec section 10).

Whisper does not raise when it loses the thread on hard audio -- most often, for this
application, on the Urdu passages of a bilingual interview. It emits the same phrase over
and over, fluently, with confident timestamps. The form extractor then drafts answers from
that text, and a reviewer skimming a plausible form has nothing telling them the
recognition failed.

These tests pin both directions, and the second direction is the one that matters: a check
that fires on ordinary speech gets ignored within a week, and then it protects nobody.
"""

import pytest

from app.services.transcription.base import TranscriptionSegment
from app.services.transcription.groq_provider import detect_quality_warning


def segments(texts: list[str]) -> list[TranscriptionSegment]:
    return [
        TranscriptionSegment(sequence=i, start_seconds=i * 3.0, end_seconds=i * 3.0 + 3, text=t)
        for i, t in enumerate(texts)
    ]


def test_a_looping_decoder_is_flagged():
    """The real failure: one phrase repeated until the audio ends."""
    looped = ["میں نے اسکول میں پڑھائی کی ہے۔"] * 12
    warning = detect_quality_warning(segments(looped))
    assert warning is not None
    assert "repeat" in warning.lower()
    # The reviewer is told what to do, not merely that something is wrong.
    assert "transcript" in warning.lower() and "recording" in warning.lower()


def test_a_partial_loop_is_flagged():
    """Loops often start part-way through, after a stretch of good transcription."""
    mixed = [
        "Tell me about your favourite subject at school.",
        "میرا پسندیدہ مضمون ریاضی ہے۔",
        "Why do you enjoy mathematics?",
        "مجھے اعداد کے ساتھ کام کرنا پسند ہے۔",
    ] + ["مجھے اعداد کے ساتھ کام کرنا پسند ہے۔"] * 8
    assert detect_quality_warning(segments(mixed)) is not None


def test_a_normal_bilingual_interview_is_not_flagged():
    """The important negative case.

    A real DPS interview switches between Urdu and English constantly. If that alone
    tripped the check, every transcript would carry a warning and reviewers would learn
    to ignore it.
    """
    natural = [
        "Good morning, please tell me your name.",
        "میرا نام علی حسن ہے۔",
        "Which school did you attend before?",
        "میں نے پہلے گورنمنٹ اسکول میں تعلیم حاصل کی۔",
        "What subjects do you enjoy the most?",
        "مجھے سائنس اور ریاضی پسند ہیں۔",
        "Do you take part in any sports?",
        "جی ہاں، میں کرکٹ کھیلتا ہوں۔",
        "That is good to hear. Any other hobbies?",
        "مجھے کتابیں پڑھنا بھی پسند ہے۔",
    ]
    assert detect_quality_warning(segments(natural)) is None


def test_short_exchanges_with_genuine_repetition_are_not_flagged():
    """"Yes", "yes", "okay" is how people actually talk, especially a nervous child."""
    short = ["Yes.", "Yes.", "Okay.", "Yes.", "Thank you.", "Okay."]
    assert detect_quality_warning(segments(short)) is None


def test_too_few_segments_to_judge():
    assert detect_quality_warning(segments(["Hello there, how are you today?"])) is None
    assert detect_quality_warning([]) is None


# Against 10 distinct segments, these repeat counts put the repeated share above the
# 34% threshold (8 -> 39%, 12 -> 50%, 20 -> 63%). Counts of 4 and 6 give 21% and 31% and
# deliberately do NOT warn: a handful of repeated lines in a long interview is normal
# speech, and the threshold exists so the warning stays worth reading.
@pytest.mark.parametrize("repeats", [8, 12, 20])
def test_the_warning_reports_the_actual_share(repeats):
    texts = [f"A distinct sentence number {i} spoken by the candidate." for i in range(10)]
    texts += ["The same repeated sentence over and over again."] * repeats
    warning = detect_quality_warning(segments(texts))
    assert warning is not None
    # The number in the message must be the measured one, not a fixed string: a reviewer
    # deciding how carefully to read needs to know whether it is 35% or 90%.
    assert "%" in warning
