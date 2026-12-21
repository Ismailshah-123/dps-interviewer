"""Generate the synthetic interview audio Playwright feeds to Chromium's fake microphone.

Cross-platform replacement for make_synthetic_interview.ps1, which is Windows-only and
therefore could not run on Linux CI -- the reason the Playwright suite had never been
executed in the pipeline.

The CONTENT does not matter. scripts/e2e_backend.py runs deterministic AI providers that
return fixed text, so this only has to be a valid WAV long enough for MediaRecorder to
capture a few seconds. It is deliberately synthetic tones rather than speech: a real
recording of a real person has no place in a test fixture.

Standard library only, so CI needs nothing installed to produce it.

Run: python scripts/make_synthetic_interview.py
"""

import math
import pathlib
import struct
import wave

OUTPUT = pathlib.Path(__file__).resolve().parents[1] / "samples" / "synthetic" / "english_interview.wav"

SAMPLE_RATE = 16_000       # what speech pipelines expect
AMPLITUDE = 0.25           # well below clipping

# Total duration is the sum of the segments below (12s).
# Alternating tones, so the waveform varies rather than being one flat sine. Loosely
# suggests turn-taking between two speakers without pretending to be speech.
SEGMENTS = [
    (220.0, 2.0),
    (330.0, 2.5),
    (220.0, 1.5),
    (440.0, 3.0),
    (330.0, 3.0),
]


def _samples():
    for frequency, seconds in SEGMENTS:
        count = int(SAMPLE_RATE * seconds)
        for n in range(count):
            t = n / SAMPLE_RATE
            # Fade each segment in and out so there are no clicks at the boundaries.
            fade = min(1.0, t / 0.05, (seconds - t) / 0.05)
            value = AMPLITUDE * fade * math.sin(2 * math.pi * frequency * t)
            yield int(max(-1.0, min(1.0, value)) * 32767)


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    frames = b"".join(struct.pack("<h", s) for s in _samples())

    with wave.open(str(OUTPUT), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(frames)

    seconds = len(frames) / 2 / SAMPLE_RATE
    print(f"wrote {OUTPUT.relative_to(OUTPUT.parents[1])}: {seconds:.1f}s, {len(frames) / 1024:.0f} KiB")


if __name__ == "__main__":
    main()
