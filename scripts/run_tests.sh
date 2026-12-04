#!/usr/bin/env bash
# Run integration tests and report pass/fail with timing.
# Exit non-zero on any failure.
#
# Usage:
#   ./scripts/run_tests.sh              # run both integration tests
#   ./scripts/run_tests.sh --fast       # transcript-only test (faster)

set -euo pipefail

cd "$(dirname "$0")/.."

PASS=0
FAIL=0
TOTAL_START=$(date +%s)

run_test() {
    local label="$1"
    local path="$2"

    echo ""
    echo "════════════════════════════════════════════════════════════"
    echo "  $label"
    echo "════════════════════════════════════════════════════════════"

    local start
    start=$(date +%s)

    if python3 -m pytest "$path" -v -s --tb=short -x 2>&1; then
        local end
        end=$(date +%s)
        echo "  PASS  ($((end - start))s)"
        PASS=$((PASS + 1))
    else
        local end
        end=$(date +%s)
        echo "  FAIL  ($((end - start))s)"
        FAIL=$((FAIL + 1))
    fi
}

if [[ "${1:-}" == "--fast" ]]; then
    run_test "Transcript → Film (TTS)" "tests/test_transcript_only_pipeline.py"
else
    run_test "Transcript → Film (TTS)" "tests/test_transcript_only_pipeline.py"
    run_test "Video → Film (Whisper + Subtitles)" "tests/test_full_video_pipeline.py"
fi

TOTAL_END=$(date +%s)
ELAPSED=$((TOTAL_END - TOTAL_START))

echo ""
echo "════════════════════════════════════════════════════════════"
echo "  RESULTS: $PASS passed, $FAIL failed  |  Total: ${ELAPSED}s"
echo "════════════════════════════════════════════════════════════"

if [[ $FAIL -gt 0 ]]; then
    exit 1
fi
