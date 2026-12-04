"""Generate and embed chapter markers for testimony videos.

Derives chapter titles from scene narration and writes FFMETADATA1
files that ffmpeg can mux into the final MP4, enabling viewer
navigation.

Usage::

    from app.render.chapters import generate_chapters, write_ffmetadata

    chapters = generate_chapters(scenes, scene_timings)
    write_ffmetadata(chapters, "metadata.txt")
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_TONE_EMOJI: dict[str, str] = {
    "somber": "\u2b1b",
    "reflective": "\U0001f4ad",
    "hopeful": "\u2728",
    "defiant": "\u270a",
    "tender": "\U0001f495",
    "neutral": "\u25aa",
    "traumatic": "\U0001f5a4",
    "resilient": "\U0001f4aa",
    "nostalgic": "\U0001f343",
    "angry": "\U0001f525",
    "joyful": "\u2600\ufe0f",
    "mournful": "\U0001f54a\ufe0f",
}

_TITLE_WORD_LIMIT = 6


@dataclass
class Chapter:
    """A navigable chapter marker in the output video."""

    title: str
    start_s: float
    end_s: float


def _extract_chapter_title(narration: str, tone: str = "neutral") -> str:
    """Build a short chapter title from narration text and tone.

    Takes the first *_TITLE_WORD_LIMIT* meaningful words, appends a
    tone emoji, and strips trailing punctuation for a clean label.
    """
    words = narration.split()
    title_words = words[:_TITLE_WORD_LIMIT]
    title = " ".join(title_words)

    if title and title[-1] in ".,;:":
        title = title[:-1]

    if len(words) > _TITLE_WORD_LIMIT:
        title += "\u2026"

    if not title:
        return "Untitled"

    emoji = _TONE_EMOJI.get(tone.lower(), "")
    if emoji:
        title = f"{emoji} {title}"

    return title


def generate_chapters(
    scenes: list[dict[str, Any]],
    scene_timings: list[dict[str, Any]],
    title_card_duration: float = 5.0,
) -> list[Chapter]:
    """Generate chapter markers from scene metadata.

    Parameters
    ----------
    scenes
        Scene dicts from the FilmSpec (must have ``narration`` and
        optionally ``tone``).
    scene_timings
        Timing dicts with ``index``, ``start_time``, ``end_time``,
        ``duration`` — as produced by ``compute_scene_timings``.
    title_card_duration
        Duration of the title card prepended before scenes. If the
        first timing entry looks like a title card (index 0 with a
        start near 0 and very short duration), it's labeled
        "Introduction" rather than being derived from narration.
    """
    if not scenes or not scene_timings:
        return []

    chapters: list[Chapter] = []

    has_title_card = (
        len(scene_timings) > len(scenes)
        or (
            scene_timings
            and scene_timings[0].get("start_time", 0) == 0
            and scene_timings[0].get("duration", 0) <= title_card_duration + 1
            and len(scene_timings) > 1
        )
    )

    timing_offset = 0
    if has_title_card:
        tc = scene_timings[0]
        chapters.append(Chapter(
            title="Introduction",
            start_s=tc.get("start_time", 0.0),
            end_s=tc.get("end_time", title_card_duration),
        ))
        timing_offset = 1

    for i, scene in enumerate(scenes):
        timing_idx = i + timing_offset
        if timing_idx >= len(scene_timings):
            break

        timing = scene_timings[timing_idx]
        narration = (scene.get("narration") or "").strip()
        tone = scene.get("tone", "neutral")

        if narration:
            title = _extract_chapter_title(narration, tone)
        else:
            title = f"Scene {i + 1}"

        chapters.append(Chapter(
            title=title,
            start_s=timing.get("start_time", 0.0),
            end_s=timing.get("end_time", 0.0),
        ))

    logger.info("Generated %d chapter markers", len(chapters))
    return chapters


def write_ffmetadata(
    chapters: list[Chapter],
    output_path: str | Path,
) -> str:
    """Write an FFMETADATA1 file for ffmpeg chapter embedding.

    The file format is::

        ;FFMETADATA1

        [CHAPTER]
        TIMEBASE=1/1000
        START=<ms>
        END=<ms>
        title=<text>

    Returns the path written.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    lines = [";FFMETADATA1", ""]

    for ch in chapters:
        start_ms = int(ch.start_s * 1000)
        end_ms = int(ch.end_s * 1000)
        safe_title = ch.title.replace("=", " ").replace(";", " ").replace("#", " ")
        lines.append("[CHAPTER]")
        lines.append("TIMEBASE=1/1000")
        lines.append(f"START={start_ms}")
        lines.append(f"END={end_ms}")
        lines.append(f"title={safe_title}")
        lines.append("")

    out.write_text("\n".join(lines), encoding="utf-8")
    logger.info("FFMETADATA1 written: %d chapters → %s", len(chapters), out)
    return str(out)


def write_chapters_json(
    chapters: list[Chapter],
    output_path: str | Path,
) -> str:
    """Write chapters as a JSON file for programmatic access."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = [asdict(ch) for ch in chapters]
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("chapters.json written: %d chapters → %s", len(chapters), out)
    return str(out)


def generate_hybrid_chapters(
    scenes: list[dict[str, Any]],
    scene_timings: list[dict[str, Any]],
    title_card_duration: float = 5.0,
) -> list[Chapter]:
    """Generate content-driven chapter markers for hybrid films.

    Groups consecutive same-type scenes into single chapters with
    content-derived titles. Adds chapter descriptions for player UIs.
    """
    if not scenes or not scene_timings:
        return []

    chapters: list[Chapter] = []
    n = min(len(scenes), len(scene_timings))

    has_title_card = (
        len(scene_timings) > len(scenes)
        or (
            scene_timings
            and scene_timings[0].get("start_time", 0) == 0
            and scene_timings[0].get("duration", 0) <= title_card_duration + 1
        )
    )

    timing_offset = 0
    if has_title_card:
        tc = scene_timings[0]
        chapters.append(Chapter(
            title="Introduction",
            start_s=tc.get("start_time", 0.0),
            end_s=tc.get("end_time", title_card_duration),
        ))
        timing_offset = 1

    groups = _group_hybrid_scenes(scenes, n)

    for group in groups:
        first_idx = group[0]
        last_idx = group[-1]
        timing_first = first_idx + timing_offset
        timing_last = last_idx + timing_offset

        if timing_first >= len(scene_timings) or timing_last >= len(scene_timings):
            break

        start = scene_timings[timing_first].get("start_time", 0.0)
        end = scene_timings[timing_last].get("end_time", 0.0)

        title = _derive_chapter_title(scenes, group)

        chapters.append(Chapter(
            title=title,
            start_s=start,
            end_s=end,
        ))

    logger.info("Generated %d hybrid chapter markers", len(chapters))
    return chapters


def _group_hybrid_scenes(
    scenes: list[dict[str, Any]],
    n: int,
) -> list[list[int]]:
    """Group consecutive same-type scenes into chapter groups.

    A single talking_head between animated scenes gets its own chapter.
    """
    groups: list[list[int]] = []
    current_group: list[int] = [0]

    for i in range(1, n):
        prev_type = scenes[i - 1].get("scene_type", "talking_head")
        curr_type = scenes[i].get("scene_type", "talking_head")

        if curr_type == prev_type:
            current_group.append(i)
        elif curr_type == "talking_head" and prev_type != "talking_head":
            groups.append(current_group)
            current_group = [i]
        else:
            groups.append(current_group)
            current_group = [i]

    if current_group:
        groups.append(current_group)

    return groups


def _derive_chapter_title(
    scenes: list[dict[str, Any]],
    group_indices: list[int],
) -> str:
    """Derive a content-driven chapter title from scene narration.

    Uses the first few meaningful words from the first scene's
    narration, or thematic labels if available.
    """
    first_scene = scenes[group_indices[0]]

    theme = first_scene.get("theme", "")
    if theme:
        return theme

    narration = (first_scene.get("narration") or "").strip()
    if not narration:
        scene_type = first_scene.get("scene_type", "scene")
        return f"Scene {group_indices[0] + 1}"

    words = narration.split()
    title_words = words[:5]
    title = " ".join(title_words)

    if title and title[-1] in ".,;:":
        title = title[:-1]
    if len(words) > 5:
        title += "\u2026"

    return title or f"Scene {group_indices[0] + 1}"


def format_hybrid_chapter_plan(
    chapters: list[Chapter],
    scenes: list[dict[str, Any]],
) -> str:
    """Format a human-readable hybrid chapter plan."""
    lines: list[str] = []
    for i, ch in enumerate(chapters):
        start_m = int(ch.start_s) // 60
        start_s = int(ch.start_s) % 60
        end_m = int(ch.end_s) // 60
        end_s = int(ch.end_s) % 60

        lines.append(
            f'Chapter {i + 1}: "{ch.title}" '
            f'[{start_m}:{start_s:02d}-{end_m}:{end_s:02d}]'
        )

    return "\n".join(lines)


def embed_chapters(
    video_path: str | Path,
    metadata_path: str | Path,
    output_path: str | Path | None = None,
) -> str:
    """Mux chapter metadata into an MP4 file (copy codecs, no re-encode).

    If *output_path* is ``None``, the original file is replaced
    in-place via a temporary rename.

    Returns the final video path.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("ffmpeg not found — cannot embed chapters")
        return str(video_path)

    src = Path(video_path)
    meta = Path(metadata_path)

    if output_path is None:
        tmp_out = src.with_suffix(".chapters.mp4")
    else:
        tmp_out = Path(output_path)

    cmd = [
        ffmpeg, "-y",
        "-i", str(src),
        "-i", str(meta),
        "-map_metadata", "1",
        "-codec", "copy",
        "-movflags", "+faststart",
        str(tmp_out),
    ]

    logger.info("Embedding chapters: %s + %s → %s", src.name, meta.name, tmp_out.name)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)

    if proc.returncode != 0:
        logger.warning(
            "Chapter embedding failed (rc=%d): %s",
            proc.returncode, proc.stderr[-300:],
        )
        return str(video_path)

    if output_path is None:
        tmp_out.replace(src)
        logger.info("Chapters embedded in-place: %s", src.name)
        return str(src)

    logger.info("Chapters embedded: %s", tmp_out.name)
    return str(tmp_out)
