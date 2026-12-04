"""
render_test.py
================

This script demonstrates how to assemble a simple video from a
sequence of images and an audio track using ``ffmpeg``.  It reads a
directory of numbered PNG files (e.g. ``scene_01.png``,
``scene_02.png``, …) and stitches them into a slideshow with a
subtle zoom effect.  Afterwards, it overlays an audio file onto the
video and produces a final MP4 file.

Usage::

    python render_test.py

Before running the script you should create the following folder
structure relative to this file::

    testimony/
      inputs/
        images/
          scene_01.png
          scene_02.png
          ...
        audio/
          narration.wav
      outputs/

The script will produce ``outputs/final.mp4``.

Note: This file is intentionally simple and designed for learning
purposes.  Production code should include error handling and
parameterisation.
"""

import os
import subprocess


# Define relative paths.  Modify these if you move your folders.
IMAGES_DIR = os.path.join(os.path.dirname(__file__), "inputs", "images")
AUDIO_FILE = os.path.join(os.path.dirname(__file__), "inputs", "audio", "narration.wav")
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "outputs")
TEMP_VIDEO = os.path.join(OUTPUT_DIR, "temp_video.mp4")
FINAL_VIDEO = os.path.join(OUTPUT_DIR, "final.mp4")


def create_output_dir() -> None:
    """Ensure the outputs directory exists."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)


def create_slideshow() -> None:
    """
    Assemble a video from the images using a zoom effect.

    ``ffmpeg`` is used to read the sequence ``scene_01.png``,
    ``scene_02.png``, etc.  The `zoompan` filter gradually zooms in on
    each image to create a more dynamic slideshow.  Each frame is
    displayed for five seconds.
    """
    # The ``-framerate`` option sets how long each image frame will be
    # displayed.  A value of 1/5 means each frame lasts five seconds.
    # ``zoompan`` uses the expressions documented here:
    # https://ffmpeg.org/ffmpeg-filters.html#zoompan
    cmd = [
        "ffmpeg",
        "-y",  # overwrite output file if it exists
        "-framerate", "1/5",
        "-i", os.path.join(IMAGES_DIR, "scene_%02d.png"),
        "-vf", "zoompan=z='min(zoom+0.0015,1.2)':d=125",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        TEMP_VIDEO,
    ]
    print("Running slideshow generation:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def add_audio() -> None:
    """
    Overlay the narration audio onto the video.

    The video stream is copied without re-encoding (``-c:v copy``),
    while the audio is encoded as AAC.  The ``-shortest`` flag
    instructs ``ffmpeg`` to stop encoding when the shorter of the
    input files ends, preventing extra blank video at the end.
    """
    cmd = [
        "ffmpeg",
        "-y",  # overwrite
        "-i", TEMP_VIDEO,
        "-i", AUDIO_FILE,
        "-c:v", "copy",
        "-c:a", "aac",
        "-shortest",
        FINAL_VIDEO,
    ]
    print("Running audio overlay:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def main() -> None:
    create_output_dir()
    create_slideshow()
    add_audio()
    print(f"\n✅ Video created at {FINAL_VIDEO}\n")


if __name__ == "__main__":
    main()
