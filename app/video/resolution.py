"""Smart resolution and aspect ratio handling for testimony films.

Detects source video resolution, chooses the best output format
(never upscaling beyond 2x), and builds ffmpeg scale+pad filter
strings for clean letterboxing/pillarboxing.

Usage::

    from app.video.resolution import detect_source_resolution, choose_output_format

    w, h = detect_source_resolution("interview.mp4")
    fmt = choose_output_format(w, h)
    print(f"{w}x{h} → {fmt.width}x{fmt.height} ({fmt.name})")
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from math import gcd
from pathlib import Path

logger = logging.getLogger(__name__)

_TESTIMONY_BG_COLOR = "0x1a1410"


@dataclass(frozen=True)
class OutputFormat:
    """Target output resolution and aspect ratio."""

    width: int
    height: int
    name: str
    aspect_ratio: str


FORMATS: dict[str, OutputFormat] = {
    "4k":       OutputFormat(3840, 2160, "4K UHD",   "16:9"),
    "1080p":    OutputFormat(1920, 1080, "Full HD",   "16:9"),
    "720p":     OutputFormat(1280,  720, "HD",        "16:9"),
    "480p":     OutputFormat(  854, 480, "SD",        "16:9"),
    "square":   OutputFormat(1024, 1024, "Square",    "1:1"),
    "vertical": OutputFormat(1080, 1920, "Vertical",  "9:16"),
}

_ASPECT_16_9 = 16 / 9
_ASPECT_1_1 = 1.0
_ASPECT_9_16 = 9 / 16
_MAX_UPSCALE = 2.0


def _simplify_ratio(w: int, h: int) -> str:
    """Return the aspect ratio as a simplified string like '16:9'."""
    d = gcd(w, h) or 1
    return f"{w // d}:{h // d}"


def detect_source_resolution(video_path: str | Path) -> tuple[int, int]:
    """Probe source video resolution using ffprobe.

    Returns ``(width, height)`` in pixels.  Raises ``RuntimeError``
    if ffprobe is not found or the probe fails.
    """
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe not found — required for resolution detection")

    path = str(video_path)
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0:s=x",
        path,
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10,
        )
        output = result.stdout.strip()
        if not output or "x" not in output:
            raise RuntimeError(
                f"ffprobe returned no resolution for {path}: "
                f"stdout={output!r}, stderr={result.stderr[:200]!r}"
            )
        parts = output.split("x")
        w, h = int(parts[0]), int(parts[1])
        logger.debug("Source resolution: %dx%d (%s)", w, h, path)
        return w, h
    except (ValueError, IndexError) as exc:
        raise RuntimeError(
            f"Could not parse ffprobe resolution output: {exc}"
        ) from exc


def choose_output_format(
    source_width: int,
    source_height: int,
    target_format: str = "auto",
) -> OutputFormat:
    """Choose the best output format for the given source dimensions.

    When *target_format* is ``"auto"``, selects the highest standard
    resolution that does not exceed 2x upscale in either dimension
    while matching the source aspect ratio.

    Explicit format names (``"1080p"``, ``"720p"``, ``"square"``,
    ``"vertical"``, ``"4k"``) are returned directly, but a warning
    is logged if the upscale factor exceeds 2x.
    """
    if target_format != "auto":
        fmt = FORMATS.get(target_format)
        if not fmt:
            raise ValueError(
                f"Unknown output format {target_format!r}. "
                f"Options: {', '.join(FORMATS)} or 'auto'."
            )
        scale_x = fmt.width / max(source_width, 1)
        scale_y = fmt.height / max(source_height, 1)
        if scale_x > _MAX_UPSCALE or scale_y > _MAX_UPSCALE:
            logger.warning(
                "Requested %s (%dx%d) requires %.1fx/%.1fx upscale from "
                "%dx%d — quality may degrade (max recommended: %.0fx)",
                target_format, fmt.width, fmt.height,
                scale_x, scale_y, source_width, source_height,
                _MAX_UPSCALE,
            )
        return fmt

    source_ar = source_width / max(source_height, 1)

    if abs(source_ar - _ASPECT_9_16) < 0.15:
        candidates = [FORMATS["vertical"]]
    elif abs(source_ar - _ASPECT_1_1) < 0.15:
        candidates = [FORMATS["square"]]
    else:
        candidates = [
            FORMATS["4k"],
            FORMATS["1080p"],
            FORMATS["720p"],
            FORMATS["480p"],
        ]

    max_w = source_width * _MAX_UPSCALE
    max_h = source_height * _MAX_UPSCALE

    for fmt in candidates:
        if fmt.width <= max_w and fmt.height <= max_h:
            logger.info(
                "Auto-selected %s (%dx%d) for source %dx%d (%.1fx upscale)",
                fmt.name, fmt.width, fmt.height,
                source_width, source_height,
                fmt.width / max(source_width, 1),
            )
            return fmt

    return OutputFormat(
        width=source_width,
        height=source_height,
        name="Native",
        aspect_ratio=_simplify_ratio(source_width, source_height),
    )


def build_scale_filter(
    source_w: int,
    source_h: int,
    target_w: int,
    target_h: int,
    method: str = "lanczos",
    bg_color: str = _TESTIMONY_BG_COLOR,
) -> str:
    """Build an ffmpeg scale+pad filter string.

    Scales the source to fit inside the target dimensions while
    preserving aspect ratio, then pads with dark bars
    (letterbox/pillarbox) to fill the target exactly.

    The default background colour is ``#1a1410`` (dark warm brown)
    to match the testimony film aesthetic.

    Args:
        source_w:  Source width in pixels.
        source_h:  Source height in pixels.
        target_w:  Target width in pixels.
        target_h:  Target height in pixels.
        method:    Scaling algorithm (``lanczos``, ``bicubic``, etc.).
        bg_color:  Hex background colour for padding bars.

    Returns:
        An ffmpeg ``-vf`` filter string.
    """
    source_ar = source_w / max(source_h, 1)
    target_ar = target_w / max(target_h, 1)

    if source_ar > target_ar:
        scale_w = target_w
        scale_h = -2
    else:
        scale_w = -2
        scale_h = target_h

    flags = f"flags={method}"
    scale = f"scale={scale_w}:{scale_h}:{flags}"
    pad = f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color={bg_color}"

    return f"{scale},{pad}"


def build_ffmpeg_output_args(
    source_w: int,
    source_h: int,
    fmt: OutputFormat,
    method: str = "lanczos",
) -> list[str]:
    """Build a list of ffmpeg arguments for resolution conversion.

    Returns args suitable for inserting into an ffmpeg command,
    including ``-vf`` with the scale+pad filter.
    """
    if source_w == fmt.width and source_h == fmt.height:
        return []

    vf = build_scale_filter(
        source_w, source_h, fmt.width, fmt.height, method=method,
    )
    return ["-vf", vf]
