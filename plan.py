"""
plan.py
=======

This module contains a simple planner that converts a raw transcript
into a film specification (FilmSpec).  In a production system you
would use a large language model (LLM) to generate scene breakdowns,
visual prompts and narration.  For the purposes of this exercise we
provide a deterministic implementation that splits the transcript
into sentences and assigns each sentence to a scene.  Each scene has
its own narration text and a basic visual prompt derived from the
sentence.

The resulting specification is written as JSON to the provided
output path.  The structure roughly follows:

.. code-block:: json

    {
      "title": "Untitled Film",
      "style": "default",
      "scenes": [
        {
          "index": 1,
          "narration": "...",
          "visual_prompt": "...",
          "duration": 5
        },
        ...
      ]
    }

You can adjust the segmentation logic or prompt generation as needed.
"""

from __future__ import annotations

import json
import os
import re
from typing import List, Dict


def _split_sentences(text: str) -> List[str]:
    """Split a block of text into sentences using basic punctuation."""
    # Split on period, exclamation, or question mark followed by a space.
    raw_sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    # Filter out any empty sentences and strip whitespace
    return [s.strip() for s in raw_sentences if s.strip()]


def create_filmspec(
    transcript_path: str,
    output_path: str,
    title: str = "Untitled Film",
    style: str = "default",
    default_duration: int = 5,
) -> Dict[str, any]:
    """
    Read a transcript from ``transcript_path`` and produce a FilmSpec.

    :param transcript_path: Path to a plain text transcript file.
    :param output_path: Where to write the resulting FilmSpec JSON.
    :param title: Title for the film.
    :param style: Name of the visual style to apply.
    :param default_duration: Default duration (in seconds) for each scene.
    :returns: The FilmSpec as a Python dictionary.
    """
    if not os.path.exists(transcript_path):
        raise FileNotFoundError(f"Transcript not found: {transcript_path}")

    with open(transcript_path, "r", encoding="utf-8") as f:
        transcript_text = f.read()

    sentences = _split_sentences(transcript_text)

    scenes: List[Dict[str, any]] = []
    for idx, sentence in enumerate(sentences, start=1):
        scene = {
            "index": idx,
            "narration": sentence,
            # Use the sentence itself as a simple visual prompt.  In a
            # real system this would be a more descriptive prompt.
            "visual_prompt": sentence,
            "duration": default_duration,
            # Placeholder image/audio filenames – will be filled in by the
            # generation stages.
            "image": f"scene_{idx:02d}.png",
            "audio": f"scene_{idx:02d}.wav",
        }
        scenes.append(scene)

    filmspec = {
        "title": title,
        "style": style,
        "scenes": scenes,
    }

    # Write to disk
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(filmspec, f, indent=2)

    return filmspec


if __name__ == "__main__":
    # Example usage: produce a FilmSpec from ``inputs/transcript.txt``
    here = os.path.dirname(__file__)
    transcript_file = os.path.join(here, "inputs", "transcript.txt")
    filmspec_file = os.path.join(here, "filmspec.json")
    spec = create_filmspec(transcript_file, filmspec_file, title="Auto-Generated Film")
    print(f"Generated filmspec with {len(spec['scenes'])} scenes → {filmspec_file}")
