"""Audio segmenter — splits a recording into scene-aligned clips.

Given an original audio file and a list of scenes with word counts,
the segmenter divides the audio proportionally by word count and
writes one WAV file per scene.

Usage::

    from app.audio.segmenter import segment_audio

    segments = segment_audio(
        audio_path="/path/to/recording.wav",
        scenes=filmspec_scenes,
        output_dir="/path/to/output",
    )
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_BOUNDARY_OVERLAP_S = 0.3
_OUTPUT_SAMPLE_RATE = 24000
_OUTPUT_CHANNELS = 1


@dataclass(frozen=True)
class AudioSegment:
    """Metadata for a single audio segment extracted from the recording."""

    scene_index: int
    start_s: float
    end_s: float
    duration_s: float
    word_count: int
    output_path: str


def _probe_duration(path: str) -> float:
    """Get audio duration in seconds via ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe not found — required for audio segmentation")
    try:
        result = subprocess.run(
            [ffprobe, "-v", "quiet", "-show_entries",
             "format=duration", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=10,
        )
        val = result.stdout.strip()
        return float(val) if val else 0.0
    except Exception as exc:
        logger.warning("ffprobe failed for %s: %s", path, exc)
        return 0.0


def compute_scene_boundaries(
    scenes: list[dict],
    total_duration: float,
) -> list[tuple[float, float]]:
    """Return (start, end) time pairs for each scene.

    Boundaries are proportional to each scene's word count.
    An overlap of ``_BOUNDARY_OVERLAP_S`` is added at each boundary
    to avoid hard cuts mid-word, then clamped to [0, total_duration].
    """
    if not scenes:
        return []

    word_counts = [max(1, len((s.get("narration") or "").split())) for s in scenes]
    total_words = sum(word_counts)

    boundaries: list[tuple[float, float]] = []
    cursor = 0.0

    for i, wc in enumerate(word_counts):
        proportion = wc / total_words
        raw_end = cursor + proportion * total_duration

        if i == len(word_counts) - 1:
            raw_end = total_duration

        start = max(0.0, cursor - _BOUNDARY_OVERLAP_S) if i > 0 else 0.0
        end = min(total_duration, raw_end + _BOUNDARY_OVERLAP_S) if i < len(word_counts) - 1 else total_duration

        boundaries.append((round(start, 3), round(end, 3)))
        cursor = raw_end

    return boundaries


def segment_audio(
    audio_path: str | Path,
    scenes: list[dict],
    output_dir: str | Path,
) -> list[AudioSegment]:
    """Split *audio_path* into one clip per scene.

    The total audio duration is distributed across scenes proportionally
    to each scene's word count (from the ``narration`` field).  Each
    segment is written as a WAV 24 kHz mono file in *output_dir*.

    Returns a list of :class:`AudioSegment` in scene order.

    Raises:
        FileNotFoundError: If *audio_path* does not exist.
        RuntimeError:      If ffmpeg/ffprobe is missing or extraction fails.
        ValueError:        If the audio has zero duration or no scenes given.
    """
    src = Path(audio_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    if not scenes:
        raise ValueError("No scenes provided for segmentation")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found — required for audio segmentation")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    total_duration = _probe_duration(str(src))
    if total_duration <= 0:
        raise ValueError(f"Audio file has zero or negative duration: {src}")

    word_counts = [max(1, len((s.get("narration") or "").split())) for s in scenes]
    boundaries = compute_scene_boundaries(scenes, total_duration)

    segments: list[AudioSegment] = []

    for idx, (start, end) in enumerate(boundaries):
        seg_duration = round(end - start, 3)
        clip_path = out / f"scene_{idx:02d}.wav"

        cmd = [
            ffmpeg, "-y",
            "-ss", f"{start:.3f}",
            "-to", f"{end:.3f}",
            "-i", str(src),
            "-ar", str(_OUTPUT_SAMPLE_RATE),
            "-ac", str(_OUTPUT_CHANNELS),
            "-acodec", "pcm_s16le",
            str(clip_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(
                f"ffmpeg segment {idx} failed (rc={proc.returncode}):\n"
                f"{proc.stderr[-500:]}"
            )

        if not clip_path.exists() or clip_path.stat().st_size == 0:
            raise RuntimeError(f"Segment {idx} output is missing or empty: {clip_path}")

        actual_dur = _probe_duration(str(clip_path))
        if actual_dur <= 0:
            logger.warning(
                "Segment %d: probed duration is %.3fs — expected ~%.3fs",
                idx, actual_dur, seg_duration,
            )

        segments.append(AudioSegment(
            scene_index=idx,
            start_s=start,
            end_s=end,
            duration_s=round(actual_dur if actual_dur > 0 else seg_duration, 3),
            word_count=word_counts[idx],
            output_path=str(clip_path),
        ))

    logger.info(
        "Segmented audio: %d clips from %.1fs recording (%s)",
        len(segments), total_duration, src.name,
    )
    return segments


# ── Whisper-timestamp-driven segmentation ────────────────────────────────


def _normalise(text: str) -> str:
    """Lower-case, collapse whitespace, strip punctuation for matching."""
    import re
    return re.sub(r"[^\w\s]", "", text.lower()).split()


def _match_whisper_to_scene(
    narration_words: list[str],
    whisper_segments: list[dict],
    start_search: int = 0,
) -> tuple[int, int]:
    """Find the range of Whisper segment indices that cover *narration_words*.

    Uses a greedy sliding-window: starting from *start_search*, accumulate
    Whisper segments until ≥80 % of the narration words have been seen.
    Returns ``(first_idx, last_idx)`` inclusive.
    """
    if not narration_words or not whisper_segments:
        return (start_search, start_search)

    target_set = set(narration_words)
    target_count = len(narration_words)
    threshold = 0.80

    best_first = start_search
    best_last = start_search
    best_coverage = 0.0

    for first in range(start_search, len(whisper_segments)):
        seen: list[str] = []
        for last in range(first, len(whisper_segments)):
            seg_words = _normalise(whisper_segments[last].get("text", ""))
            seen.extend(seg_words)

            hits = sum(1 for w in seen if w in target_set)
            coverage = hits / target_count if target_count else 0

            if coverage > best_coverage:
                best_coverage = coverage
                best_first = first
                best_last = last

            if coverage >= threshold:
                return (best_first, best_last)

        if best_coverage >= threshold:
            break

    return (best_first, best_last)


def segment_audio_by_timestamps(
    audio_path: str | Path,
    scenes: list[dict],
    whisper_segments: list[dict],
    output_dir: str | Path,
) -> list[AudioSegment]:
    """Cut audio using Whisper word-level timestamps.

    For each scene, finds the Whisper segments whose text matches the
    scene narration, then uses their ``start``/``end`` times to
    ffmpeg-cut the audio precisely.  Adds 0.3 s padding before/after
    for naturalness.

    When two scenes would claim the same Whisper segment, the boundary
    is split at the midpoint of the overlapping region.

    Parameters
    ----------
    audio_path
        Path to the source audio file.
    scenes
        Scene dicts with ``narration`` text.
    whisper_segments
        Raw Whisper segment dicts with ``start``, ``end``, ``text``.
    output_dir
        Directory for output WAV clips.

    Returns
    -------
    list[AudioSegment]
        One segment per scene with precise timestamp boundaries.
    """
    src = Path(audio_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio file not found: {src}")

    if not scenes:
        raise ValueError("No scenes provided for segmentation")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found — required for audio segmentation")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    total_duration = _probe_duration(str(src))
    if total_duration <= 0:
        raise ValueError(f"Audio file has zero or negative duration: {src}")

    # ── 1. Map each scene to a Whisper segment range ─────────────
    scene_ranges: list[tuple[float, float]] = []
    search_cursor = 0

    for scene in scenes:
        narration = (scene.get("narration") or "").strip()
        words = _normalise(narration)

        if not words:
            scene_ranges.append((-1, -1))
            continue

        first_idx, last_idx = _match_whisper_to_scene(
            words, whisper_segments, start_search=search_cursor,
        )

        start_t = whisper_segments[first_idx].get("start", 0.0)
        end_t = whisper_segments[last_idx].get("end", start_t)
        scene_ranges.append((start_t, end_t))

        search_cursor = last_idx + 1

    # ── 2. Resolve overlaps between consecutive scenes ───────────
    boundaries: list[tuple[float, float]] = []
    for i, (s, e) in enumerate(scene_ranges):
        if s < 0:
            if boundaries:
                s = boundaries[-1][1]
                e = s
            else:
                s = 0.0
                e = 0.0

        if i > 0 and boundaries:
            prev_end = boundaries[-1][1]
            if s < prev_end:
                mid = (s + prev_end) / 2
                boundaries[-1] = (boundaries[-1][0], round(mid, 3))
                s = round(mid, 3)

        start_padded = max(0.0, s - _BOUNDARY_OVERLAP_S) if i > 0 else 0.0
        end_padded = min(total_duration, e + _BOUNDARY_OVERLAP_S) if i < len(scenes) - 1 else total_duration

        boundaries.append((round(start_padded, 3), round(end_padded, 3)))

    # ── 3. Extract clips ─────────────────────────────────────────
    word_counts = [max(1, len((s.get("narration") or "").split())) for s in scenes]
    segments: list[AudioSegment] = []

    for idx, (start, end) in enumerate(boundaries):
        if end <= start:
            end = start + 0.5

        clip_path = out / f"scene_{idx:02d}.wav"
        cmd = [
            ffmpeg, "-y",
            "-ss", f"{start:.3f}",
            "-to", f"{end:.3f}",
            "-i", str(src),
            "-ar", str(_OUTPUT_SAMPLE_RATE),
            "-ac", str(_OUTPUT_CHANNELS),
            "-acodec", "pcm_s16le",
            str(clip_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(
                f"ffmpeg segment {idx} failed (rc={proc.returncode}):\n"
                f"{proc.stderr[-500:]}"
            )

        actual_dur = _probe_duration(str(clip_path))
        seg_duration = round(end - start, 3)

        segments.append(AudioSegment(
            scene_index=idx,
            start_s=start,
            end_s=end,
            duration_s=round(actual_dur if actual_dur > 0 else seg_duration, 3),
            word_count=word_counts[idx],
            output_path=str(clip_path),
        ))

    logger.info(
        "Timestamp-segmented audio: %d clips from %.1fs recording (%s)",
        len(segments), total_duration, src.name,
    )
    return segments
