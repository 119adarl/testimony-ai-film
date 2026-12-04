#!/usr/bin/env bash
#
# Build testimony films for every *.txt in a directory.
#
# Usage:
#   scripts/run_batch_builds.sh <input_dir> [target_seconds]
#
# Examples:
#   scripts/run_batch_builds.sh app/data/transcripts
#   scripts/run_batch_builds.sh app/data/transcripts 180
#   scripts/run_batch_builds.sh /tmp/my_scripts 120
#
# Environment variables:
#   ALLOW_OVERRIDE=1    Append --resource-override (skip resource checks)
#   STRICT_DURATION=1   Append --strict-duration   (fail if target unreachable)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ $# -lt 1 ]; then
    echo "Usage: $0 <input_dir> [target_seconds]"
    echo ""
    echo "  input_dir        Directory containing *.txt transcript files"
    echo "  target_seconds   Target film duration in seconds (default: 180)"
    exit 1
fi

INPUT_DIR="$1"
TARGET="${2:-180}"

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
if [ ! -d "$INPUT_DIR" ]; then
    echo "Error: not a directory: $INPUT_DIR"
    exit 1
fi

FILE_COUNT=$(find "$INPUT_DIR" -maxdepth 1 -name '*.txt' -type f | wc -l | tr -d ' ')

echo "════════════════════════════════════════════════════════════"
echo "  Testimony Batch Builder"
echo "════════════════════════════════════════════════════════════"
echo ""
echo "  Input dir:     $INPUT_DIR"
echo "  Transcripts:   $FILE_COUNT file(s)"
echo "  Target:        ${TARGET}s"
echo "  Repo root:     $REPO_ROOT"
echo ""

cd "$REPO_ROOT"

EXTRA_ARGS=()
if [ "${ALLOW_OVERRIDE:-0}" = "1" ]; then
    EXTRA_ARGS+=(--resource-override)
fi
if [ "${STRICT_DURATION:-0}" = "1" ]; then
    EXTRA_ARGS+=(--strict-duration)
fi

python3 app/main.py \
    --build-batch "$INPUT_DIR" \
    --consent \
    --language en \
    --target-duration-seconds "$TARGET" \
    ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}
EXIT_CODE=$?

MANIFEST="app/data/output/batch_manifest.json"
if [ -f "$MANIFEST" ]; then
    echo ""
    echo "── Manifest summary ──────────────────────────────────────"
    python3 -c "
import json, sys
m = json.load(open('$MANIFEST'))
_OK = {'RENDERED', 'REVIEW_REQUIRED'}
ok = sum(1 for e in m if e['status'] in _OK and e.get('final_video_path'))
fail = len(m) - ok
print(f'  Completed: {ok}')
print(f'  Failed:    {fail}')
print(f'  Total:     {len(m)}')
print()
for e in m:
    has_vid = e['status'] in _OK and e.get('final_video_path')
    tag = 'OK' if has_vid else 'FAIL'
    dur = f\"{e['duration_s']:.1f}s\" if e.get('duration_s') else '—'
    warns = e.get('warning_count', 0)
    warn_tag = f'  ({warns} warn)' if warns else ''
    print(f\"  [{tag}]  {e['filename']:<30s}  {dur:<10s}  {e.get('project_id','—')}{warn_tag}\")
"
    echo ""
fi

exit $EXIT_CODE
