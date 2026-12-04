#!/usr/bin/env bash
#
# Install dependencies for higher-quality video output.
#
# What this installs:
#   - pillow, numpy        (Pillow subtitle burn-in, placeholder images)
#   - requests             (HTTP image fallback via pollinations.ai)
#   - torch                (SDXL local image generation)
#   - diffusers, transformers, accelerate, safetensors  (Stable Diffusion)
#   - gTTS, pydub          (spoken audio fallback)
#
# After installing, it checks whether FFmpeg supports the drawtext filter.
#
# Usage:
#   scripts/setup_quality_deps.sh          # install everything
#   scripts/setup_quality_deps.sh --light  # skip torch/diffusers (faster)
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

LIGHT=false
if [[ "${1:-}" == "--light" ]]; then
    LIGHT=true
fi

echo "════════════════════════════════════════════════════════════"
echo "  Testimony — Quality Dependencies Setup"
echo "════════════════════════════════════════════════════════════"
echo ""

echo "── Core (always installed) ─────────────────────────────────"
pip3 install pillow numpy requests gTTS pydub
echo ""

if [ "$LIGHT" = false ]; then
    echo "── SDXL / Diffusion (heavy, ~2 GB) ─────────────────────────"
    pip3 install torch diffusers transformers accelerate safetensors
    echo ""
else
    echo "── Skipping torch/diffusers (--light mode) ─────────────────"
    echo ""
fi

echo "── FFmpeg filter check ─────────────────────────────────────"
if command -v ffmpeg &>/dev/null; then
    FFMPEG_PATH="$(which ffmpeg)"
    echo "  FFmpeg found: $FFMPEG_PATH"

    if ffmpeg -filters 2>/dev/null | grep -q drawtext; then
        echo "  drawtext filter: AVAILABLE"
        echo "  → Subtitles will use FFmpeg drawtext (best quality)"
    else
        echo "  drawtext filter: NOT AVAILABLE"
        echo "  → Subtitles will use Pillow burn-in (good fallback)"
        echo ""
        echo "  To enable drawtext, install FFmpeg with freetype support:"
        echo "    macOS:  brew install ffmpeg"
        echo "    Ubuntu: sudo apt install ffmpeg libfreetype6-dev"
    fi

    if ffmpeg -filters 2>/dev/null | grep -q zoompan; then
        echo "  zoompan filter:  AVAILABLE (Ken Burns effect)"
    else
        echo "  zoompan filter:  NOT AVAILABLE"
    fi
else
    echo "  FFmpeg: NOT FOUND"
    echo "  Install FFmpeg to render videos."
    echo "    macOS:  brew install ffmpeg"
    echo "    Ubuntu: sudo apt install ffmpeg"
fi

echo ""
echo "── Image backend check ─────────────────────────────────────"

python3 -c "
import sys
sys.path.insert(0, '$REPO_ROOT')

backends = []

try:
    import torch
    backends.append('SDXL (torch available)')
except ImportError:
    pass

try:
    import diffusers
    backends.append('diffusers available')
except ImportError:
    pass

try:
    import requests
    backends.append('HTTP fallback (requests available)')
except ImportError:
    pass

try:
    from PIL import Image
    backends.append('Pillow placeholder (always available)')
except ImportError:
    pass

if not backends:
    print('  WARNING: no image backends available')
else:
    for b in backends:
        print(f'  ✓ {b}')
"

echo ""
echo "── Done ────────────────────────────────────────────────────"
echo ""
