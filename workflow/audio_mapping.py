"""
audio_mapping.py

This module provides a simple utility to map emotional tones to
text‑to‑speech (TTS) parameters such as voice speed, pitch,
pause length and background music. It reads configuration from
``config/tone_mapping.yaml`` and exposes a function
``map_tone_to_audio_params``.

Usage:

    from workflow.audio_mapping import map_tone_to_audio_params
    params = map_tone_to_audio_params("somber")
    # params -> {'speed': 0.85, 'pitch': -2, 'pause_length': 1.5, 'music': 'soft piano'}

If the supplied tone is not defined in the configuration, the
fallback values are returned. All lookups are case‑insensitive.
"""

from __future__ import annotations

import yaml
from pathlib import Path
from typing import Dict, Any

# Determine the path to the configuration file relative to this module
CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "tone_mapping.yaml"

# Load configuration once at import time
try:
    with CONFIG_PATH.open() as f:
        _CONFIG = yaml.safe_load(f) or {}
except FileNotFoundError:
    _CONFIG = {}


def map_tone_to_audio_params(tone: str) -> Dict[str, Any]:
    """Return TTS parameters for the given emotional tone.

    Parameters
    ----------
    tone : str
        The emotional tone associated with a scene (e.g. "somber",
        "hopeful", "tense", "reflective", "neutral"). The lookup is
        case‑insensitive and whitespace is stripped.

    Returns
    -------
    Dict[str, Any]
        A dictionary with keys ``speed``, ``pitch``, ``pause_length`` and
        ``music``. If the tone is not found, fallback values are used.
    """
    # Normalise input
    tone_key = (tone or "").strip().lower()
    tone_map = _CONFIG.get("tone_map", {})
    fallback = _CONFIG.get("fallback", {})

    # Look up tone; fall back to fallback
    params = tone_map.get(tone_key, fallback)
    # Ensure all required keys exist
    return {
        "speed": params.get("speed", fallback.get("speed", 1.0)),
        "pitch": params.get("pitch", fallback.get("pitch", 0)),
        "pause_length": params.get("pause_length", fallback.get("pause_length", 1.2)),
        "music": params.get("music", fallback.get("music", "ambient")),
    }


if __name__ == "__main__":
    # Simple CLI for testing
    import sys
    tone_input = sys.argv[1] if len(sys.argv) > 1 else "neutral"
    print(map_tone_to_audio_params(tone_input))