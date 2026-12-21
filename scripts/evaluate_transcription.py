#!/usr/bin/env python3
"""Measure transcription accuracy on real recordings (spec section 10).

Spec section 10 asks for a quality claim about Urdu and English transcription. No such
claim can honestly be made from published benchmarks: they cover single-language,
read-aloud speech, and a DPS admission interview is a child switching between Urdu and
English in one sentence, in a room with background noise. The only way to know is to
measure it on real recordings.

    python scripts/evaluate_transcription.py samples/evaluation

The folder holds pairs that share a stem:

    interview-01.wav   interview-01.txt     what a person heard, typed by that person
    interview-02.m4a   interview-02.txt
    interview-03.wav   interview-03.txt     optional: interview-03.lang -> ur | en | mixed

Reports WER and CER per file and overall, grouped by language.

WHY BOTH: word error rate is the usual measure, but it punishes Urdu unfairly, because
Urdu orthography allows the same word to be written with or without spaces and with
optional diacritics. Character error rate is the fairer signal for Urdu, and WER is the
fairer one for English. Reading only one of them will mislead you.

WHAT THIS CANNOT TELL YOU: whether the FORM DRAFT is right. A transcript can score well
and still produce a wrong answer in the form, and the reverse. This measures recognition
only.

PRIVACY: these are recordings of children. Use recordings the school is permitted to
process for this purpose, keep them out of the repository (samples/ is gitignored), and
delete them when the evaluation is done.
"""

import asyncio
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac", ".mp4", ".mpga"}

# Urdu diacritics (zabar, zer, pesh and friends) are optional in writing. A transcript
# that omits them is not wrong, so they are removed from both sides before comparison.
ARABIC_DIACRITICS = re.compile(r"[\u064B-\u0652\u0670\u0640]")


def normalize(text: str) -> str:
    """Make two spellings of the same utterance comparable.

    Unicode normalisation matters more than usual here: Urdu text from different sources
    uses different code points for visually identical characters, and without NFC a
    correct transcript can score as entirely wrong.
    """
    text = unicodedata.normalize("NFC", text)
    text = ARABIC_DIACRITICS.sub("", text)
    # Urdu full stop and comma, and the Latin punctuation around them.
    text = re.sub(r"[۔،؟!.,؛:\"'()\[\]{}«»\u200c\u200d]", " ", text)
    text = text.casefold()
    return re.sub(r"\s+", " ", text).strip()


def edit_distance(a: list, b: list) -> int:
    """Levenshtein, two rows rather than a full matrix."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, item_a in enumerate(a, 1):
        current = [i]
        for j, item_b in enumerate(b, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (item_a != item_b))
            )
        previous = current
    return previous[-1]


def error_rate(reference: str, hypothesis: str, *, by_character: bool) -> tuple[float, int]:
    ref = list(reference) if by_character else reference.split()
    hyp = list(hypothesis) if by_character else hypothesis.split()
    if not ref:
        return (0.0 if not hyp else 1.0), 0
    return edit_distance(ref, hyp) / len(ref), len(ref)


async def main(folder: Path) -> int:
    from app.services.transcription.factory import get_transcription_provider

    pairs = []
    for audio in sorted(folder.iterdir()):
        if audio.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        reference = audio.with_suffix(".txt")
        if not reference.exists():
            print(f"  skipping {audio.name}: no {reference.name} beside it")
            continue
        language_file = audio.with_suffix(".lang")
        language = language_file.read_text().strip().lower() if language_file.exists() else "unknown"
        pairs.append((audio, reference, language))

    if not pairs:
        print(f"No audio/transcript pairs found in {folder}.")
        print("Place recordings and matching .txt files there, then run again.")
        return 1

    provider = get_transcription_provider()
    print(f"Provider: {provider.name}  model: {provider.model_name}")
    print(f"Files: {len(pairs)}\n")

    results = []
    for audio, reference_path, language in pairs:
        reference = normalize(reference_path.read_text())
        try:
            transcription = await provider.transcribe(audio)
        except Exception as exc:  # noqa: BLE001 -- one bad file must not end the run
            print(f"{audio.name:28s} FAILED  {type(exc).__name__}: {exc}")
            continue

        hypothesis = normalize(transcription.text)
        wer, words = error_rate(reference, hypothesis, by_character=False)
        cer, _ = error_rate(reference, hypothesis, by_character=True)
        results.append((audio.name, language, wer, cer, words, transcription))

        flag = "  ⚠ " + (transcription.quality_warning or "") if transcription.quality_warning else ""
        print(
            f"{audio.name:28s} {language:7s} WER {wer:6.1%}  CER {cer:6.1%}  "
            f"({words} words, detected={transcription.language}){flag}"
        )

    if not results:
        return 1

    print("\n" + "=" * 72)
    for group in ("en", "ur", "mixed", "unknown"):
        rows = [r for r in results if r[1] == group]
        if not rows:
            continue
        # Weighted by reference length: a 300-word interview should count for more than
        # a 20-word one, which a plain mean would ignore.
        total_words = sum(r[4] for r in rows)
        wer = sum(r[2] * r[4] for r in rows) / total_words
        cer = sum(r[3] * r[4] for r in rows) / total_words
        print(f"{group:8s} n={len(rows):3d}  WER {wer:6.1%}   CER {cer:6.1%}")

    total_words = sum(r[4] for r in results)
    overall_wer = sum(r[2] * r[4] for r in results) / total_words
    overall_cer = sum(r[3] * r[4] for r in results) / total_words
    print("-" * 72)
    print(f"{'OVERALL':8s} n={len(results):3d}  WER {overall_wer:6.1%}   CER {overall_cer:6.1%}")
    flagged = sum(1 for r in results if r[5].quality_warning)
    if flagged:
        print(f"\n{flagged} of {len(results)} transcripts raised a quality warning.")
    print(
        "\nRead these numbers next to the recordings, not instead of them. A low error "
        "rate\non ten quiet recordings says nothing about a noisy classroom."
    )
    return 0


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("samples/evaluation")
    if not target.is_dir():
        print(f"Not a directory: {target}")
        print(__doc__)
        raise SystemExit(1)
    raise SystemExit(asyncio.run(main(target)))
