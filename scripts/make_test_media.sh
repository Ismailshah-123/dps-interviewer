#!/usr/bin/env bash
# Build bilingual Urdu/English media for testing the upload and transcription path.
#
# WHAT THIS IS FOR: proving the pipeline works -- upload, storage, signature validation,
# the worker, the transcription call. Run it before a demo to check nothing is broken.
#
# WHAT THIS IS NOT FOR: judging transcription ACCURACY. espeak-ng is a formant
# synthesiser. It does not sound like a child, or like any person. Whisper may score
# badly on it and well on real speech, or the reverse, and neither result tells you
# anything about a real interview. For accuracy, record real interviews and use
# scripts/evaluate_transcription.py.
#
# Requires: espeak-ng, ffmpeg
set -euo pipefail
OUT="${1:-samples}"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

espeak-ng -v en-gb -s 145 -w "$WORK/1.wav" "Good morning. Please tell me your name and which school you attended before."
espeak-ng -v ur    -s 135 -w "$WORK/2.wav" "میرا نام علی حسن ہے۔ میں نے پہلے گورنمنٹ اسکول میں تعلیم حاصل کی ہے۔"
espeak-ng -v en-gb -s 145 -w "$WORK/3.wav" "Which subjects do you enjoy the most?"
espeak-ng -v ur    -s 135 -w "$WORK/4.wav" "مجھے سائنس اور ریاضی بہت پسند ہیں۔"

: > "$WORK/list.txt"
for i in 1 2 3 4; do echo "file '$WORK/$i.wav'" >> "$WORK/list.txt"; done

# 16 kHz mono is what Whisper works at; sending more is wasted bytes.
ffmpeg -y -f concat -safe 0 -i "$WORK/list.txt" -ar 16000 -ac 1 -c:a pcm_s16le "$OUT/interview.wav" 2>/dev/null
ffmpeg -y -i "$OUT/interview.wav" -c:a aac -b:a 64k "$OUT/interview.m4a" 2>/dev/null
# A video file, to check what the server does with a phone camera recording.
ffmpeg -y -f lavfi -i color=c=black:s=320x240:r=5 -i "$OUT/interview.wav" -shortest \
       -c:v libx264 -preset ultrafast -c:a aac -b:a 64k "$OUT/interview.mp4" 2>/dev/null

echo "Written to $OUT:"
ls -la "$OUT"/interview.* | awk '{print "  " $5 " bytes  " $9}'
