"""
build_film.py
==============

End-to-end assembly script for producing a short film from a
transcript.  This script orchestrates the entire pipeline:

1. Plan the film by reading a transcript and producing a FilmSpec
   (`plan.create_filmspec`).
2. Generate placeholder images for each scene
   (`generate_images.generate_images`).
3. Generate placeholder audio narration for each scene
   (`generate_audio.generate_audio`).
4. Assemble the images into a video using FFmpeg, applying a simple
   zoom effect.
5. Concatenate the audio tracks and overlay them onto the video.
6. Write the final MP4 into the ``outputs`` directory.

To run the pipeline:

```
python build_film.py
```

This will read ``inputs/transcript.txt``, produce ``filmspec.json``,
generate images and audio in ``inputs/images`` and ``inputs/audio``,
and create ``outputs/final.mp4``.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from typing import Dict, List

import plan
import generate_images
import generate_audio

# Paths relative to this script
HERE = os.path.dirname(__file__)
TRANSCRIPT_FILE = os.path.join(HERE, "inputs", "transcript.txt")
FILMSPEC_FILE = os.path.join(HERE, "filmspec.json")
IMAGES_DIR = os.path.join(HERE, "inputs", "images")
AUDIO_DIR = os.path.join(HERE, "inputs", "audio")
OUTPUT_DIR = os.path.join(HERE, "outputs")
TEMP_VIDEO = os.path.join(OUTPUT_DIR, "temp_video.mp4")
TEMP_AUDIO = os.path.join(OUTPUT_DIR, "temp_audio.wav")
FINAL_VIDEO = os.path.join(OUTPUT_DIR, "final.mp4")


def _assemble_video(spec: Dict[str, any]) -> None:
    """
    Create a video from scene images according to durations in the spec.

    Uses the FFmpeg concat demuxer with per-file durations.  Each scene
    must have an ``image`` key and ``duration`` key.
    """
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as list_file:
        for scene in spec["scenes"]:
            img_path = os.path.join(IMAGES_DIR, scene["image"])
            duration = scene.get("duration", 5)
            # Write file and duration lines; the last duration is ignored by ffmpeg
            list_file.write(f"file '{img_path}'\n")
            list_file.write(f"duration {duration}\n")
        # FFmpeg ignores the duration for the last file unless file is repeated
        # Workaround: repeat last file
        last_img = os.path.join(IMAGES_DIR, spec["scenes"][-1]["image"])
        list_file.write(f"file '{last_img}'\n")
        list_file.flush()

        cmd = [
            "ffmpeg",
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", list_file.name,
            "-vsync", "vfr",
            "-pix_fmt", "yuv420p",
            TEMP_VIDEO,
        ]
        print("Running video assembly:", " ".join(cmd))
        subprocess.run(cmd, check=True)



def _assemble_audio(spec: Dict[str, any]) -> None:
    """
    Concatenate per-scene audio files into a single audio track.

    Uses the FFmpeg concat demuxer.  Each scene must have an ``audio`` key.
    """
    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as list_file:
        for scene in spec["scenes"]:
            audio_path = os.path.join(AUDIO_DIR, scene["audio"])
            list_file.write(f"file '{audio_path}'\n")
        list_file.flush()

        cmd = [
            "ffmpeg",
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", list_file.name,
            "-c", "copy",
            TEMP_AUDIO,
        ]
        print("Running audio concatenation:", " ".join(cmd))
        subprocess.run(cmd, check=True)



def _overlay_audio() -> None:
    """
    Overlay the concatenated audio onto the assembled video.

    Copies the video stream without re-encoding and encodes the audio to AAC.
    """
    cmd = [
        "ffmpeg",
        "-y",
        "-i", TEMP_VIDEO,
        "-i", TEMP_AUDIO,
        "-c:v", "copy",
        "-c:a", "aac",
        "-shortest",
        FINAL_VIDEO,
    ]
    print("Running final muxing:", " ".join(cmd))
    subprocess.run(cmd, check=True)



def build_film() -> None:
    """Execute the entire film creation pipeline."""
    # Step 1: Plan the film
    print("Planning film...")
    spec = plan.create_filmspec(TRANSCRIPT_FILE, FILMSPEC_FILE, title="My First Auto Film")

    # Step 2: Generate images
    print("Generating images...")
    generate_images.generate_images(FILMSPEC_FILE)

    # Step 3: Generate audio
    print("Generating audio...")
    generate_audio.generate_audio(FILMSPEC_FILE)

    # Reload updated spec
    with open(FILMSPEC_FILE, "r", encoding="utf-8") as f:
        spec = json.load(f)

    # Step 4: Assemble video and audio
    print("Assembling video...")
    _assemble_video(spec)
    print("Concatenating audio...")
    _assemble_audio(spec)
    print("Muxing video and audio...")
    _overlay_audio()
    print(f"\n🎬 Film created at {FINAL_VIDEO}\n")


if __name__ == "__main__":
    build_film()
