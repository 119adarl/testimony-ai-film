"""
generate_audio.py
=================

This module reads a FilmSpec JSON file and generates placeholder
audio narration files for each scene.  The narration text from the
FilmSpec is not actually spoken – instead we generate a simple sine
wave whose duration is proportional to the length of the narration.
This allows us to demonstrate the video assembly pipeline without
introducing external text-to-speech dependencies or network calls.

Each audio file is saved into the project’s ``inputs/audio``
directory, and the FilmSpec is updated on disk to reference the
created files.

Note: In a real application you would use a TTS engine or the
original testimony audio to produce the narration per scene.
"""

from __future__ import annotations

import json
import os
import wave
import struct
from typing import Dict

import numpy as np


SAMPLE_RATE = 44100  # Samples per second
FREQUENCY = 440.0    # Frequency of the tone in Hz
SECONDS_PER_WORD = 0.4  # Approximate duration multiplier per word


def _generate_tone(duration: float) -> bytes:
    """Generate a sine wave tone of ``duration`` seconds and return as bytes."""
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    amplitude = np.iinfo(np.int16).max
    data = (amplitude * np.sin(2 * np.pi * FREQUENCY * t)).astype(np.int16)
    return data.tobytes()


def generate_audio(filmspec_path: str) -> None:
    """
    Generate placeholder audio narration for each scene.

    :param filmspec_path: Path to a FilmSpec JSON file.  The file will be
      updated with the exact filenames of the generated audio files.
    """
    if not os.path.exists(filmspec_path):
        raise FileNotFoundError(f"FilmSpec not found: {filmspec_path}")

    with open(filmspec_path, "r", encoding="utf-8") as f:
        spec: Dict[str, any] = json.load(f)

    project_dir = os.path.dirname(filmspec_path)
    audio_dir = os.path.join(project_dir, "inputs", "audio")
    os.makedirs(audio_dir, exist_ok=True)

    for scene in spec.get("scenes", []):
        narration = scene.get("narration", "")
        num_words = len(narration.split())
        duration = max(1.0, num_words * SECONDS_PER_WORD)  # At least 1 second
        tone_bytes = _generate_tone(duration)

        filename = f"scene_{scene['index']:02d}.wav"
        file_path = os.path.join(audio_dir, filename)
        with wave.open(file_path, 'w') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # 16-bit
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(tone_bytes)

        scene["audio"] = filename

    # Save updated spec
    with open(filmspec_path, "w", encoding="utf-8") as f:
        json.dump(spec, f, indent=2)


if __name__ == "__main__":
    here = os.path.dirname(__file__)
    generate_audio(os.path.join(here, "filmspec.json"))
    print("Generated audio for FilmSpec.")
