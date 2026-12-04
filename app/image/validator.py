"""Image quality validation for testimony documentary films.

Validates generated images before they enter the rendering pipeline.
Rejects images that are too dark, too bright, nearly monochrome,
corrupt, undersized, or contain unwanted text artifacts.

Usage::

    from app.image.validator import validate_image, ImageValidation

    result = validate_image("output/scene_03.png")
    if not result.passed:
        print(result.issues)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_MIN_RESOLUTION = 512
_MIN_FILE_BYTES = 10_240
_MIN_BRIGHTNESS = 30
_MAX_BRIGHTNESS = 225
_MIN_COLOR_DIVERSITY = 50
_MIN_ASPECT = 0.4
_MAX_ASPECT = 2.5
_TEXT_EDGE_DENSITY_THRESHOLD = 0.12


@dataclass
class ImageValidation:
    """Result of a single image quality check."""

    passed: bool
    resolution: tuple[int, int]
    brightness: float
    color_diversity: int
    issues: list[str] = field(default_factory=list)
    has_text: bool = False
    file_size_bytes: int = 0

    def summary(self, scene_index: int | None = None) -> str:
        label = f"scene_{scene_index:02d}" if scene_index is not None else "image"
        status = "PASS" if self.passed else "FAIL"
        detail = (
            f"{self.resolution[0]}x{self.resolution[1]}, "
            f"brightness={self.brightness:.0f}, "
            f"{self.color_diversity} colors"
        )
        if self.passed:
            return f"Image {label}: {status} ({detail})"
        reasons = ", ".join(self.issues)
        return f"Image {label}: {status} ({reasons}) — ({detail})"


def validate_image(
    image_path: str,
    expected_content: str = "",
) -> ImageValidation:
    """Check image quality and content.

    Checks:
      - File exists and is > 10 KB (not corrupt)
      - Resolution: at least 512x512
      - Not all-black or all-white
      - Color diversity: > 50 unique colors
      - Brightness: avg > 30 (not too dark) and < 225 (not too bright)
      - Aspect ratio: within 0.4 - 2.5
      - Text detection: high-contrast small regions (possible DALL-E text)
    """
    path = Path(image_path)
    issues: list[str] = []

    if not path.exists():
        return ImageValidation(
            passed=False,
            resolution=(0, 0),
            brightness=0.0,
            color_diversity=0,
            issues=["file not found"],
        )

    file_size = path.stat().st_size
    if file_size < _MIN_FILE_BYTES:
        return ImageValidation(
            passed=False,
            resolution=(0, 0),
            brightness=0.0,
            color_diversity=0,
            issues=[f"file too small ({file_size} bytes, min {_MIN_FILE_BYTES})"],
            file_size_bytes=file_size,
        )

    try:
        from PIL import Image
        img = Image.open(str(path)).convert("RGB")
    except Exception as exc:
        return ImageValidation(
            passed=False,
            resolution=(0, 0),
            brightness=0.0,
            color_diversity=0,
            issues=[f"cannot open image: {exc}"],
            file_size_bytes=file_size,
        )

    width, height = img.size

    if width < _MIN_RESOLUTION or height < _MIN_RESOLUTION:
        issues.append(
            f"resolution too low ({width}x{height}, min {_MIN_RESOLUTION}x{_MIN_RESOLUTION})"
        )

    aspect = width / max(height, 1)
    if aspect < _MIN_ASPECT or aspect > _MAX_ASPECT:
        issues.append(f"aspect ratio out of bounds ({aspect:.2f})")

    brightness = _average_brightness(img)
    if brightness < _MIN_BRIGHTNESS:
        issues.append(f"too dark (brightness={brightness:.0f}, min {_MIN_BRIGHTNESS})")
    elif brightness > _MAX_BRIGHTNESS:
        issues.append(f"too bright (brightness={brightness:.0f}, max {_MAX_BRIGHTNESS})")

    color_diversity = _count_unique_colors(img)
    if color_diversity < _MIN_COLOR_DIVERSITY:
        issues.append(
            f"low color diversity ({color_diversity} colors, min {_MIN_COLOR_DIVERSITY})"
        )

    has_text = _detect_text_regions(img)
    if has_text:
        issues.append("possible text detected in image")

    return ImageValidation(
        passed=len(issues) == 0,
        resolution=(width, height),
        brightness=round(brightness, 1),
        color_diversity=color_diversity,
        issues=issues,
        has_text=has_text,
        file_size_bytes=file_size,
    )


def _average_brightness(img: Any) -> float:
    """Compute average pixel brightness (0-255) from a PIL RGB image."""
    pixels = img.resize((64, 64)).getdata()
    total = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pixels)
    return total / max(len(pixels), 1)


def _count_unique_colors(img: Any, sample_size: int = 128) -> int:
    """Count unique RGB colors in a downsampled version of the image."""
    small = img.resize((sample_size, sample_size))
    return len(set(small.getdata()))


def _detect_text_regions(img: Any) -> bool:
    """Heuristic text detection via high-contrast edge density.

    Downsample, convert to grayscale, apply edge detection, and measure
    the fraction of high-contrast edge pixels. Dense, regular edges in
    small clusters suggest rendered text (a common DALL-E artifact).
    """
    try:
        from PIL import ImageFilter

        grey = img.convert("L").resize((256, 256))
        edges = grey.filter(ImageFilter.FIND_EDGES)

        pixels = list(edges.getdata())
        total = len(pixels)
        high_contrast = sum(1 for p in pixels if p > 100)

        density = high_contrast / max(total, 1)

        if density > _TEXT_EDGE_DENSITY_THRESHOLD:
            _check_clusters = _has_text_like_clusters(edges)
            return _check_clusters

        return False
    except Exception:
        return False


def _has_text_like_clusters(edge_img: Any) -> bool:
    """Check whether high-contrast edges cluster in horizontal bands.

    Text tends to appear in horizontally aligned rows of small, dense
    high-contrast patches. We scan row-by-row for bands where many
    consecutive rows have high edge activity.
    """
    width, height = edge_img.size
    pixels = list(edge_img.getdata())

    row_activity = []
    for y in range(height):
        row_start = y * width
        row_pixels = pixels[row_start: row_start + width]
        active = sum(1 for p in row_pixels if p > 100)
        row_activity.append(active / max(width, 1))

    text_bands = 0
    consecutive = 0
    for activity in row_activity:
        if activity > 0.15:
            consecutive += 1
        else:
            if 3 <= consecutive <= 30:
                text_bands += 1
            consecutive = 0
    if 3 <= consecutive <= 30:
        text_bands += 1

    return text_bands >= 2


def modify_prompt_for_retry(
    prompt: str,
    validation: ImageValidation,
) -> str:
    """Adjust the prompt based on validation failures for a retry attempt."""
    additions: list[str] = []

    if validation.has_text:
        additions.append("Absolutely no text, no letters, no words, no writing")

    if any("too dark" in i for i in validation.issues):
        additions.append("Brighter lighting, more visible detail, lighter tones")

    if any("too bright" in i for i in validation.issues):
        additions.append("Darker tones, more shadow, less glare, muted lighting")

    if any("color diversity" in i.lower() for i in validation.issues):
        additions.append("Rich variety of tones and colors, textured surface")

    if not additions:
        return prompt

    suffix = ". ".join(additions)
    return f"{prompt}. {suffix}"
