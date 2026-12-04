#!/usr/bin/env bash
#
# Generate synthetic test audio from a transcript using gTTS + ffmpeg.
#
# Usage:
#   bash scripts/generate_test_audio.sh [transcript_path]
#
# Default transcript: app/data/transcripts/test_3min.txt
# Output:            app/data/audio/<basename>_recording.wav
#
# Also generates:
#   app/data/audio/test_short.wav  — 5 seconds of silence (edge case)
#
# These files are SYNTHETIC test data, not real recordings.
#
# Prerequisites: python3, gTTS (pip), ffmpeg
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$REPO_ROOT"

TRANSCRIPT="${1:-app/data/transcripts/test_3min.txt}"
BASENAME="$(basename "$TRANSCRIPT" .txt)"
AUDIO_DIR="app/data/audio"
MP3_OUT="$AUDIO_DIR/${BASENAME}_recording.mp3"
WAV_OUT="$AUDIO_DIR/${BASENAME}_recording.wav"
SHORT_OUT="$AUDIO_DIR/test_short.wav"

# ── Preflight ────────────────────────────────────────────────
if [ ! -f "$TRANSCRIPT" ]; then
    echo "Error: transcript not found: $TRANSCRIPT"
    exit 1
fi
if ! command -v python3 &>/dev/null; then
    echo "Error: python3 not found"
    exit 2
fi
if ! command -v ffmpeg &>/dev/null; then
    echo "Error: ffmpeg not found"
    exit 2
fi
python3 -c "import gtts" 2>/dev/null || {
    echo "Error: gTTS not installed. Run: pip3 install gTTS"
    exit 2
}

mkdir -p "$AUDIO_DIR"

WORD_COUNT=$(wc -w < "$TRANSCRIPT" | tr -d ' ')

echo "════════════════════════════════════════════════════════════"
echo "  Generate Test Audio"
echo "════════════════════════════════════════════════════════════"
echo ""
echo "  Transcript: $TRANSCRIPT ($WORD_COUNT words)"
echo ""

# ── Step 1: gTTS → MP3 ──────────────────────────────────────
echo "  [1/4] Generating MP3 via gTTS..."
python3 -c "
from gtts import gTTS
text = open('$TRANSCRIPT').read()
tts = gTTS(text=text, lang='en', slow=False)
tts.save('$MP3_OUT')
"
echo "        → $MP3_OUT ($(du -h "$MP3_OUT" | cut -f1 | tr -d ' '))"

# ── Step 2: MP3 → WAV (24kHz mono 16-bit PCM) ───────────────
echo "  [2/4] Converting to WAV (24kHz, mono, 16-bit PCM)..."
ffmpeg -y -i "$MP3_OUT" -ar 24000 -ac 1 -sample_fmt s16 "$WAV_OUT" 2>/dev/null
echo "        → $WAV_OUT ($(du -h "$WAV_OUT" | cut -f1 | tr -d ' '))"

# ── Step 3: Generate 5s silence WAV ──────────────────────────
echo "  [3/4] Generating 5-second silence WAV..."
python3 -c "
import wave
with wave.open('$SHORT_OUT', 'w') as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(24000)
    w.writeframes(b'\x00\x00' * 24000 * 5)
"
echo "        → $SHORT_OUT ($(du -h "$SHORT_OUT" | cut -f1 | tr -d ' '))"

# ── Step 4: Report ───────────────────────────────────────────
echo "  [4/4] Verifying..."
echo ""

if command -v ffprobe &>/dev/null; then
    DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$WAV_OUT")
    SHORT_DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$SHORT_OUT")
    echo "  Results:"
    echo "    ${BASENAME}_recording.wav: ${DUR}s"
    echo "    test_short.wav:            ${SHORT_DUR}s"
else
    echo "  (ffprobe not found — skipping duration report)"
fi

WAV_SIZE=$(wc -c < "$WAV_OUT" | tr -d ' ')
if [ "$WAV_SIZE" -gt 100000 ]; then
    echo "    Size check: PASS (${WAV_SIZE} bytes > 100KB)"
else
    echo "    Size check: FAIL (${WAV_SIZE} bytes < 100KB)"
    exit 1
fi

echo ""
echo "  Done. Audio: $WAV_OUT"
echo ""
