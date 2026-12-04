#!/usr/bin/env bash
#
# Build a testimony film from a transcript text file.
#
# Usage:
#   scripts/build_from_script.sh <path-to-txt> [target-seconds] [audio-file]
#
# Examples:
#   scripts/build_from_script.sh app/data/transcripts/test1.txt
#   scripts/build_from_script.sh app/data/transcripts/test1.txt 180
#   scripts/build_from_script.sh app/data/transcripts/test1.txt 0 app/data/audio/test1_recording.wav
#
# Defaults:
#   --consent              (always set — required for pipeline)
#   --language en
#   --archive "Testimony Archive"
#
# Environment variables:
#   ALLOW_OVERRIDE=1    Append --resource-override (skip resource checks)
#   STRICT_DURATION=1   Append --strict-duration   (fail if target unreachable)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ $# -lt 1 ]; then
    echo "Usage: $0 <path-to-txt> [target-seconds] [audio-file]"
    echo ""
    echo "  path-to-txt      Path to the transcript .txt file"
    echo "  target-seconds   (optional) Expected film duration in seconds (0 = use audio length)"
    echo "  audio-file       (optional) Path to original audio recording (.wav/.mp3)"
    exit 1
fi

TRANSCRIPT="$1"
TARGET="${2:-180}"
AUDIO_FILE="${3:-}"

# ── Preflight checks ──────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
    echo "Error: python3 is not installed or not in PATH."
    echo "       Install Python 3.9+ and try again."
    exit 2
fi
if ! command -v ffmpeg &>/dev/null; then
    echo "Error: ffmpeg is not installed or not in PATH."
    echo "       Install ffmpeg (https://ffmpeg.org) and try again."
    exit 2
fi
if ! [[ "$TARGET" =~ ^[0-9]+$ ]]; then
    echo "Error: target-seconds must be a non-negative integer, got: '$TARGET'"
    exit 2
fi
if [ ! -f "$TRANSCRIPT" ]; then
    echo "Error: transcript file not found: $TRANSCRIPT"
    exit 1
fi
if [ ! -s "$TRANSCRIPT" ]; then
    echo "Error: transcript file is empty: $TRANSCRIPT"
    exit 1
fi

EXTRA_ARGS=()
if [ "$TARGET" -gt 0 ] 2>/dev/null; then
    EXTRA_ARGS+=(--target-duration-seconds "$TARGET")
fi
if [ "${ALLOW_OVERRIDE:-0}" = "1" ]; then
    EXTRA_ARGS+=(--resource-override)
fi
if [ "${STRICT_DURATION:-0}" = "1" ]; then
    EXTRA_ARGS+=(--strict-duration)
fi
if [ -n "$AUDIO_FILE" ]; then
    if [ ! -f "$AUDIO_FILE" ]; then
        echo "Error: audio file not found: $AUDIO_FILE"
        exit 1
    fi
    EXTRA_ARGS+=(--audio "$AUDIO_FILE")
fi

echo "════════════════════════════════════════════════════════════"
echo "  Testimony Pipeline — Build from Script"
echo "════════════════════════════════════════════════════════════"
echo ""
echo "  Transcript:  $TRANSCRIPT"
if [ -n "${2:-}" ]; then
    _TGT_LABEL="$TARGET (user-specified)"
else
    _TGT_LABEL="$TARGET (default)"
fi
echo "  Target:      $_TGT_LABEL"
if [ -n "$AUDIO_FILE" ]; then
    echo "  Audio:       $AUDIO_FILE"
fi
echo "  Repo root:   $REPO_ROOT"
echo ""

cd "$REPO_ROOT"

python3 app/main.py \
    --build "$TRANSCRIPT" \
    --consent \
    --language en \
    ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}

EXIT_CODE=$?

PROJECT_DIR=$(find app/data/projects -mindepth 1 -maxdepth 1 -type d | sort -t/ -k5 | tail -1)

if [ -n "$PROJECT_DIR" ] && [ -f "$PROJECT_DIR/final.mp4" ]; then
    echo ""
    echo "── Result ────────────────────────────────────────────────"
    echo "  Project dir:  $PROJECT_DIR"
    echo "  Video file:   $PROJECT_DIR/final.mp4"
    if command -v ffprobe &>/dev/null; then
        DUR=$(ffprobe -v quiet -show_entries format=duration -of csv=p=0 "$PROJECT_DIR/final.mp4" 2>/dev/null || echo "?")
        echo "  Duration:     ${DUR}s"
    fi
    echo ""
fi

exit $EXIT_CODE
