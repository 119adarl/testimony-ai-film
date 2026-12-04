#!/usr/bin/env bash
#
# Print a quality dashboard for a completed testimony build.
#
# Usage:
#   scripts/quality_check.sh <project_dir>
#   scripts/quality_check.sh latest          # uses most recent project
#
# Examples:
#   scripts/quality_check.sh app/data/projects/6a884948-7875-4ba5-...
#   scripts/quality_check.sh latest
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ $# -lt 1 ]; then
    echo "Usage: $0 <project_dir|latest>"
    echo ""
    echo "  project_dir   Path to a project directory, or 'latest'"
    exit 1
fi

cd "$REPO_ROOT"

python3 -m app.quality_check "$1"
