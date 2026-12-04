#!/usr/bin/env bash
# One-command demo: scripts/demo.sh [transcript.txt] [recording.wav]
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

TRANSCRIPT="${1:-app/data/transcripts/test1.txt}"
AUDIO="${2:-}"
if [ ! -f "$TRANSCRIPT" ]; then echo "Error: file not found: $TRANSCRIPT"; exit 1; fi
WORDS=$(wc -w < "$TRANSCRIPT" | tr -d ' ')
BASENAME=$(basename "$TRANSCRIPT")

echo ""
echo "  ┌─────────────────────────────────────────────┐"
echo "  │         Testimony — Demo Build              │"
echo "  └─────────────────────────────────────────────┘"
echo ""
echo "  Transcript:      $BASENAME ($WORDS words)"
if [ -n "$AUDIO" ]; then
    if [ ! -f "$AUDIO" ]; then echo "Error: audio file not found: $AUDIO"; exit 1; fi
    echo "  Audio:           $(basename "$AUDIO") (original voice)"
else
    echo "  Audio:           gTTS (synthesized)"
fi
echo "  Estimated time:  ~90 seconds"
echo ""

BUILD_ARGS=(bash scripts/build_from_script.sh "$TRANSCRIPT")
if [ -n "$AUDIO" ]; then
    BUILD_ARGS+=(0 "$AUDIO")
else
    BUILD_ARGS+=(180)
fi

export ALLOW_OVERRIDE=1
export FILM_GRAIN=0
"${BUILD_ARGS[@]}"

PROJECT_DIR=$(ls -dt app/data/projects/*/ 2>/dev/null | head -1)
PROJECT_DIR="${PROJECT_DIR%/}"

if [ -n "$PROJECT_DIR" ] && [ -f "$PROJECT_DIR/final.mp4" ]; then
    echo ""
    python3 -m app.quality_check "$PROJECT_DIR" 2>/dev/null || true
    VIDEO="$PROJECT_DIR/final.mp4"
    echo "  Video ready: $VIDEO"
    echo ""
    if [ -t 0 ]; then
        read -r -p "  Open video? [Y/n] " REPLY
    else
        REPLY="n"
    fi
    if [[ "${REPLY:-Y}" =~ ^[Yy]?$ ]]; then
        if command -v open &>/dev/null; then open "$VIDEO"
        elif command -v xdg-open &>/dev/null; then xdg-open "$VIDEO"
        else echo "  (no viewer found — open manually)"; fi
    fi
fi
