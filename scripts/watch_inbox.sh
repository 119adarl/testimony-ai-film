#!/usr/bin/env bash
#
# Watch an inbox folder for new *.txt transcripts and build films
# automatically.  Successfully processed files move to processed/,
# failed ones move to failed/.
#
# Usage:
#   scripts/watch_inbox.sh [inbox_dir] [poll_seconds] [target_seconds]
#
# Defaults:
#   inbox_dir        app/data/inbox
#   poll_seconds     10
#   target_seconds   180
#
# Environment variables:
#   ALLOW_OVERRIDE=1    Append --resource-override (skip resource checks)
#   STRICT_DURATION=1   Append --strict-duration   (fail if target unreachable)
#
# To stop: Ctrl-C
#
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

INBOX="${1:-app/data/inbox}"
POLL="${2:-10}"
TARGET="${3:-180}"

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
if ! command -v ffprobe &>/dev/null; then
    echo "Warning: ffprobe not found — duration reporting will be degraded."
fi
if ! [[ "$TARGET" =~ ^[0-9]+$ ]] || [ "$TARGET" -le 0 ]; then
    echo "Error: target_seconds must be a positive integer, got: '$TARGET'"
    exit 2
fi

cd "$REPO_ROOT"

EXTRA_ARGS=()
if [ "${ALLOW_OVERRIDE:-0}" = "1" ]; then
    EXTRA_ARGS+=(--resource-override)
fi
if [ "${STRICT_DURATION:-0}" = "1" ]; then
    EXTRA_ARGS+=(--strict-duration)
fi

mkdir -p "$INBOX" "$INBOX/processed" "$INBOX/failed"

echo "════════════════════════════════════════════════════════════"
echo "  Testimony Inbox Watcher"
echo "════════════════════════════════════════════════════════════"
echo ""
echo "  Watching:    $INBOX"
echo "  Poll every:  ${POLL}s"
echo "  Target:      ${TARGET}s"
echo "  Processed:   $INBOX/processed/"
echo "  Failed:      $INBOX/failed/"
echo ""
echo "  Drop *.txt files into $INBOX to start building."
echo "  Press Ctrl-C to stop."
echo ""

while true; do
    for txt in "$INBOX"/*.txt; do
        [ -f "$txt" ] || continue

        BASENAME="$(basename "$txt")"
        echo ""
        echo "── Found: $BASENAME ────────────────────────────────────"

        python3 app/main.py \
            --build "$txt" \
            --consent \
            --language en \
            --target-duration-seconds "$TARGET" \
            ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}
        EXIT_CODE=$?

        if [ $EXIT_CODE -eq 0 ]; then
            mv "$txt" "$INBOX/processed/$BASENAME"
            echo "  → Moved to processed/"
        else
            mv "$txt" "$INBOX/failed/$BASENAME"
            echo "  → Moved to failed/"
        fi
    done

    sleep "$POLL"
done
