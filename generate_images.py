"""
generate_images.py
===================

This module reads a FilmSpec JSON file and generates placeholder
images for each scene.  In a real application you would call a
machine-learning model (e.g. Stable Diffusion) or an image synthesis
service to produce visuals that match the "visual_prompt" of each
scene.  Here, we generate simple coloured images with descriptive
text overlays using Pillow as a stand-in.

The generated images are saved into the project’s ``inputs/images``
directory and the FilmSpec is updated on disk to reference the
created files.  The colour of each image is derived from the scene
index to give them unique appearances.
"""

from __future__ import annotations

import json
import os
import random
from typing import Dict

from PIL import Image, ImageDraw, ImageFont


def _generate_colour(seed: int) -> tuple:
    """Generate a pseudo-random RGB colour based on a seed."""
    random.seed(seed)
    return (
        random.randint(50, 200),
        random.randint(50, 200),
        random.randint(50, 200),
    )


def generate_images(filmspec_path: str) -> None:
    """
    Generate placeholder images for each scene described in ``filmspec_path``.

    :param filmspec_path: Path to a FilmSpec JSON file.  The file will be
      updated with the exact filenames of the generated images.
    """
    if not os.path.exists(filmspec_path):
        raise FileNotFoundError(f"FilmSpec not found: {filmspec_path}")

    with open(filmspec_path, "r", encoding="utf-8") as f:
        spec: Dict[str, any] = json.load(f)

    project_dir = os.path.dirname(filmspec_path)
    images_dir = os.path.join(project_dir, "inputs", "images")
    os.makedirs(images_dir, exist_ok=True)

    for scene in spec.get("scenes", []):
        idx = scene["index"]
        colour = _generate_colour(idx)
        width, height = 1280, 720
        img = Image.new("RGB", (width, height), colour)
        draw = ImageDraw.Draw(img)

        # Draw the scene number and a truncated visual prompt for reference
        prompt = scene.get("visual_prompt", "")
        text = f"Scene {idx}\n{prompt[:60]}..." if len(prompt) > 60 else f"Scene {idx}\n{prompt}"
        try:
            # Try to load a basic system font; fallback if unavailable
            font = ImageFont.truetype("DejaVuSans.ttf", 40)
        except Exception:
            font = ImageFont.load_default()
        # Determine text size via bounding box
        bbox = draw.multiline_textbbox((0, 0), text, font=font, align="center")
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        # Center the text
        x = (width - text_width) / 2
        y = (height - text_height) / 2
        draw.multiline_text((x, y), text, fill=(255, 255, 255), font=font, align="center")

        filename = f"scene_{idx:02d}.png"
        file_path = os.path.join(images_dir, filename)
        img.save(file_path)
        scene["image"] = filename

    # Save updated spec
    with open(filmspec_path, "w", encoding="utf-8") as f:
        json.dump(spec, f, indent=2)


if __name__ == "__main__":
    here = os.path.dirname(__file__)
    generate_images(os.path.join(here, "filmspec.json"))
    print("Generated images for FilmSpec.")
