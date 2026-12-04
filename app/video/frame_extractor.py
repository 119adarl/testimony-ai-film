"""Frame extraction and visual content classification for testimony video.

Extracts keyframes from the source video, classifies each as
``talking_head``, ``photo``, ``document``, or ``other``, and builds
a timeline that the orchestrator uses to assign ``scene_type="photo"``
when archived photos or documents appear on screen.

Usage::

    from app.video.frame_extractor import (
        extract_keyframes,
        build_visual_timeline,
    )

    frames = extract_keyframes("interview.mp4", "output/frames/")
    timeline = build_visual_timeline("interview.mp4", "output/frames/")
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

try:
    from PIL import Image, ImageStat, ImageFilter
    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False

_SKIN_HUE_RANGE = (5, 50)
_SKIN_SAT_RANGE = (30, 200)
_SKIN_VAL_RANGE = (70, 255)

_FACE_REGION_TOP = 0.0
_FACE_REGION_BOTTOM = 0.55
_FACE_REGION_LEFT = 0.20
_FACE_REGION_RIGHT = 0.80


@dataclass
class FrameInfo:
    """Metadata for a single extracted frame."""

    time_s: float
    frame_path: str
    frame_type: str  # "talking_head", "photo", "document", "other"
    confidence: float = 0.0


def extract_keyframes(
    video_path: str,
    output_dir: str,
    interval_s: float = 5.0,
) -> list[str]:
    """Extract one frame every *interval_s* seconds from the video.

    Returns a list of paths to the extracted PNG frames, ordered by time.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found — required for frame extraction")

    src = Path(video_path)
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    pattern = str(out / "frame_%04d.png")

    cmd = [
        ffmpeg, "-y",
        "-i", str(src),
        "-vf", f"fps=1/{interval_s}",
        "-vsync", "vfr",
        pattern,
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Frame extraction failed (rc={proc.returncode}):\n"
            f"{proc.stderr[-500:]}"
        )

    frames = sorted(out.glob("frame_*.png"))
    paths = [str(f) for f in frames]

    logger.info(
        "Extracted %d keyframes from %s (interval=%.1fs)",
        len(paths), src.name, interval_s,
    )
    return paths


def has_face(image_path: str) -> bool:
    """Heuristic face detection using skin-tone pixel analysis.

    Checks the upper-center region of the image for a cluster of
    skin-tone pixels (HSV-based). Not a substitute for real face
    detection but works for typical interview framing.

    Returns True if a face is likely present.
    """
    if not _HAS_PIL:
        logger.debug("Pillow not available — skipping face detection")
        return False

    try:
        img = Image.open(image_path).convert("RGB")
    except Exception as exc:
        logger.debug("Cannot open %s for face detection: %s", image_path, exc)
        return False

    w, h = img.size
    crop_box = (
        int(w * _FACE_REGION_LEFT),
        int(h * _FACE_REGION_TOP),
        int(w * _FACE_REGION_RIGHT),
        int(h * _FACE_REGION_BOTTOM),
    )
    region = img.crop(crop_box)

    hsv = region.convert("HSV")
    pixels = list(hsv.getdata())
    total = max(len(pixels), 1)

    skin_count = sum(
        1 for hue, sat, val in pixels
        if (_SKIN_HUE_RANGE[0] <= hue <= _SKIN_HUE_RANGE[1]
            and _SKIN_SAT_RANGE[0] <= sat <= _SKIN_SAT_RANGE[1]
            and _SKIN_VAL_RANGE[0] <= val <= _SKIN_VAL_RANGE[1])
    )

    skin_ratio = skin_count / total
    return skin_ratio > 0.08


def _is_grayscale_or_sepia(image_path: str) -> bool:
    """Check if an image is predominantly grayscale or sepia-toned."""
    if not _HAS_PIL:
        return False

    try:
        img = Image.open(image_path).convert("RGB")
    except Exception:
        return False

    stat = ImageStat.Stat(img)
    r_std, g_std, b_std = stat.stddev[:3]

    channel_diff = abs(r_std - g_std) + abs(g_std - b_std) + abs(r_std - b_std)
    return channel_diff < 15.0


def _has_border(image_path: str) -> bool:
    """Check if the image has a visible rectangular border (photo-in-frame)."""
    if not _HAS_PIL:
        return False

    try:
        img = Image.open(image_path).convert("L")
    except Exception:
        return False

    w, h = img.size
    border_width = max(int(min(w, h) * 0.05), 5)

    edges = [
        img.crop((0, 0, w, border_width)),                   # top
        img.crop((0, h - border_width, w, h)),               # bottom
        img.crop((0, 0, border_width, h)),                   # left
        img.crop((w - border_width, 0, w, h)),               # right
    ]

    center = img.crop((
        int(w * 0.25), int(h * 0.25),
        int(w * 0.75), int(h * 0.75),
    ))
    center_mean = ImageStat.Stat(center).mean[0]

    uniform_edges = 0
    for edge in edges:
        edge_stat = ImageStat.Stat(edge)
        if edge_stat.stddev[0] < 20.0 and abs(edge_stat.mean[0] - center_mean) > 30:
            uniform_edges += 1

    return uniform_edges >= 3


def _edge_density(image_path: str) -> float:
    """Compute edge density as a proxy for text/document content."""
    if not _HAS_PIL:
        return 0.0

    try:
        img = Image.open(image_path).convert("L")
    except Exception:
        return 0.0

    edges = img.filter(ImageFilter.FIND_EDGES)
    stat = ImageStat.Stat(edges)
    return stat.mean[0] / 255.0


def classify_frame(image_path: str) -> tuple[str, float]:
    """Classify a frame as talking_head, photo, document, or other.

    Heuristics:
      - **talking_head**: face detected in center, typical interview framing
      - **photo**: rectangular border or sepia/grayscale look without face
        in interview position (archived photo shown on screen)
      - **document**: high edge density (lots of text/lines)
      - **other**: anything that doesn't match the above

    Returns a tuple of ``(frame_type, confidence)``.
    """
    if not _HAS_PIL:
        return ("other", 0.0)

    face_present = has_face(image_path)
    grayscale = _is_grayscale_or_sepia(image_path)
    bordered = _has_border(image_path)
    edges = _edge_density(image_path)

    if edges > 0.25:
        return ("document", min(0.5 + edges, 0.95))

    if bordered and grayscale and not face_present:
        return ("photo", 0.85)

    if bordered and not face_present:
        return ("photo", 0.70)

    if grayscale and not face_present:
        return ("photo", 0.60)

    if face_present and not bordered and not grayscale:
        return ("talking_head", 0.80)

    if face_present:
        return ("talking_head", 0.65)

    return ("other", 0.40)


def build_visual_timeline(
    video_path: str,
    output_dir: str,
    interval_s: float = 5.0,
) -> list[dict[str, Any]]:
    """Build a frame-by-frame visual content timeline.

    Extracts keyframes at the given interval and classifies each one.
    Consecutive frames of the same type are merged into regions.

    Returns a list of dicts::

        [
            {
                "time_s": 10.5,
                "type": "photo",
                "frame_path": "/path/to/frame_0003.png",
                "confidence": 0.85,
            },
            ...
        ]
    """
    frames = extract_keyframes(video_path, output_dir, interval_s=interval_s)

    timeline: list[dict[str, Any]] = []

    for i, frame_path in enumerate(frames):
        time_s = round(i * interval_s, 2)
        frame_type, confidence = classify_frame(frame_path)

        timeline.append({
            "time_s": time_s,
            "type": frame_type,
            "frame_path": frame_path,
            "confidence": confidence,
        })

    type_counts: dict[str, int] = {}
    for entry in timeline:
        t = entry["type"]
        type_counts[t] = type_counts.get(t, 0) + 1

    logger.info(
        "Visual timeline: %d frames analyzed — %s",
        len(timeline),
        ", ".join(f"{k}={v}" for k, v in sorted(type_counts.items())),
    )
    return timeline


def find_photo_regions(
    timeline: list[dict[str, Any]],
    min_duration_s: float = 3.0,
    interval_s: float = 5.0,
) -> list[dict[str, Any]]:
    """Identify contiguous regions where photos/documents appear.

    Merges consecutive frames of the same non-talking-head type into
    regions with start/end times and the best frame path.

    Only returns regions lasting at least *min_duration_s*.

    Returns::

        [
            {
                "start_s": 10.0,
                "end_s": 25.0,
                "type": "photo",
                "best_frame": "/path/to/frame_0003.png",
                "confidence": 0.85,
            },
            ...
        ]
    """
    if not timeline:
        return []

    regions: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for entry in timeline:
        etype = entry["type"]

        if etype in ("photo", "document"):
            if current and current["type"] == etype:
                current["end_s"] = entry["time_s"] + interval_s
                if entry["confidence"] > current["confidence"]:
                    current["confidence"] = entry["confidence"]
                    current["best_frame"] = entry["frame_path"]
            else:
                if current:
                    regions.append(current)
                current = {
                    "start_s": entry["time_s"],
                    "end_s": entry["time_s"] + interval_s,
                    "type": etype,
                    "best_frame": entry["frame_path"],
                    "confidence": entry["confidence"],
                }
        else:
            if current:
                regions.append(current)
                current = None

    if current:
        regions.append(current)

    filtered = [
        r for r in regions
        if (r["end_s"] - r["start_s"]) >= min_duration_s
    ]

    logger.info(
        "Photo regions: %d found (%d after min-duration filter of %.1fs)",
        len(regions), len(filtered), min_duration_s,
    )
    return filtered


def correlate_scenes_with_photos(
    scenes: list[dict[str, Any]],
    photo_regions: list[dict[str, Any]],
    scene_boundaries: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    """Match scenes to photo regions and recommend scene_type overrides.

    If *scene_boundaries* are provided (list of ``(start_s, end_s)``
    tuples per scene), uses those for precise overlap calculation.
    Otherwise falls back to proportional estimation.

    Returns a list of override recommendations::

        [
            {
                "scene_index": 3,
                "scene_type": "photo",
                "photo_frame": "/path/to/frame.png",
                "confidence": 0.85,
                "overlap_ratio": 0.72,
            },
            ...
        ]
    """
    if not photo_regions or not scenes:
        return []

    overrides: list[dict[str, Any]] = []

    if scene_boundaries and len(scene_boundaries) == len(scenes):
        for i, (s_start, s_end) in enumerate(scene_boundaries):
            scene_dur = max(s_end - s_start, 0.01)

            best_overlap = 0.0
            best_region: dict[str, Any] | None = None

            for region in photo_regions:
                overlap_start = max(s_start, region["start_s"])
                overlap_end = min(s_end, region["end_s"])
                overlap = max(0.0, overlap_end - overlap_start)
                ratio = overlap / scene_dur

                if ratio > best_overlap:
                    best_overlap = ratio
                    best_region = region

            if best_overlap >= 0.3 and best_region is not None:
                overrides.append({
                    "scene_index": i,
                    "scene_type": best_region["type"],
                    "photo_frame": best_region["best_frame"],
                    "confidence": best_region["confidence"],
                    "overlap_ratio": round(best_overlap, 3),
                })
    else:
        logger.debug(
            "No scene boundaries — skipping photo/scene correlation"
        )

    if overrides:
        logger.info(
            "Photo correlation: %d scene(s) matched to photo regions",
            len(overrides),
        )

    return overrides
