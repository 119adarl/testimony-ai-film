"""Video segmenter — splits a recording into scene-aligned clips.

Two segmentation strategies:

  **Proportional** (default fallback):
    Divides the video proportionally by word count.  Fast, no extra
    data required, but does not align with where the speaker actually
    says the words.

  **Timestamp-based** (when Whisper segments are available):
    Uses exact word-level timestamps from Whisper to find where each
    scene's narration appears in the recording and cuts at those
    positions.  Much more accurate.

Usage::

    from app.video.segmenter import segment_video, extract_audio

    audio_path = extract_audio("interview.mp4", "output_dir/")
    segments = segment_video(
        video_path="interview.mp4",
        scenes=filmspec_scenes,
        output_dir="output_dir/video_clips",
    )

    # With Whisper timestamps for precise alignment
    from app.video.segmenter import segment_video_by_timestamps
    segments = segment_video_by_timestamps(
        video_path="interview.mp4",
        scene_narrations=[s["narration"] for s in scenes],
        transcript_segments=[{"start": s.start, "end": s.end, "text": s.text} for s in whisper_segs],
        output_dir="output_dir/video_clips",
    )
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_BOUNDARY_OVERLAP_S = 0.3
_OUTPUT_FPS = 25


@dataclass(frozen=True)
class VideoSegment:
    """Metadata for a single video segment extracted from the recording."""

    scene_index: int
    start_s: float
    end_s: float
    duration_s: float
    word_count: int
    video_path: str
    audio_path: str


def _probe_duration(path: str) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe not found — required for video segmentation")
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


def _has_video_stream(path: str) -> bool:
    """Return True if the file contains at least one video stream."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return False
    try:
        result = subprocess.run(
            [ffprobe, "-v", "quiet", "-select_streams", "v",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=10,
        )
        return "video" in result.stdout.lower()
    except Exception:
        return False


def extract_audio(video_path: str | Path, output_dir: str | Path) -> str:
    """Extract audio from a video file as WAV 24 kHz mono.

    Returns the path to the extracted WAV file.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found")

    src = Path(video_path)
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    audio_out = out / "extracted_audio.wav"

    cmd = [
        ffmpeg, "-y",
        "-i", str(src),
        "-vn",
        "-ar", "24000",
        "-ac", "1",
        "-acodec", "pcm_s16le",
        str(audio_out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Audio extraction failed (rc={proc.returncode}):\n"
            f"{proc.stderr[-500:]}"
        )

    dur = _probe_duration(str(audio_out))
    logger.info("Extracted audio: %s (%.1fs)", audio_out.name, dur)
    return str(audio_out)


def _normalise(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    text = re.sub(r"[^\w\s]", "", text.lower())
    return " ".join(text.split())


def _word_overlap_ratio(a: str, b: str) -> float:
    """Compute Jaccard-like word overlap between two strings."""
    words_a = set(_normalise(a).split())
    words_b = set(_normalise(b).split())
    if not words_a or not words_b:
        return 0.0
    intersection = words_a & words_b
    return len(intersection) / len(words_a)


def match_narration_to_segments(
    narration: str,
    segments: list[dict[str, Any]],
    threshold: float = 0.3,
) -> tuple[float, float]:
    """Find the start/end time of narration text in transcript segments.

    Uses a sliding window over the segment list to find the contiguous
    group of segments with the highest word overlap to the narration.
    Returns ``(start_s, end_s)`` of the best match, or ``(-1.0, -1.0)``
    if no match exceeds the threshold.

    Args:
        narration:  The scene's narration text.
        segments:   List of dicts with ``start``, ``end``, ``text`` keys
                    (from Whisper's transcript segments).
        threshold:  Minimum word overlap ratio to accept a match.
    """
    if not narration or not segments:
        return (-1.0, -1.0)

    narration_words = set(_normalise(narration).split())
    if not narration_words:
        return (-1.0, -1.0)

    best_score = 0.0
    best_start = -1.0
    best_end = -1.0

    n = len(segments)
    for window_size in range(1, min(n + 1, 20)):
        for i in range(n - window_size + 1):
            window_segs = segments[i:i + window_size]
            window_text = " ".join(s.get("text", "") for s in window_segs)
            window_words = set(_normalise(window_text).split())

            if not window_words:
                continue

            overlap = len(narration_words & window_words) / len(narration_words)

            if overlap > best_score:
                best_score = overlap
                best_start = window_segs[0].get("start", 0.0)
                best_end = window_segs[-1].get("end", 0.0)

            if overlap > 0.9:
                break
        if best_score > 0.9:
            break

    if best_score < threshold:
        return (-1.0, -1.0)

    return (best_start, best_end)


def _find_natural_pause(
    segments: list[dict[str, Any]],
    target_time: float,
    search_window_s: float = 1.5,
    min_gap_s: float = 0.3,
) -> float | None:
    """Find the nearest natural pause (silence gap) near *target_time*.

    Scans transcript segments for gaps >= *min_gap_s* within
    *search_window_s* of the target.  Returns the midpoint of the
    best gap, or ``None`` if no suitable pause exists.
    """
    if not segments:
        return None

    best_gap_mid: float | None = None
    best_distance = float("inf")

    for i in range(len(segments) - 1):
        seg_end = segments[i].get("end", 0.0)
        next_start = segments[i + 1].get("start", 0.0)
        gap = next_start - seg_end

        if gap < min_gap_s:
            continue

        gap_mid = seg_end + gap / 2.0
        distance = abs(gap_mid - target_time)
        if distance <= search_window_s and distance < best_distance:
            best_distance = distance
            best_gap_mid = gap_mid

    return best_gap_mid


def _compute_boundaries_from_timestamps(
    scene_narrations: list[str],
    transcript_segments: list[dict[str, Any]],
    total_duration: float,
    padding_s: float = 0.5,
) -> list[tuple[float, float]]:
    """Compute scene boundaries using Whisper timestamps.

    Falls back to proportional timing for scenes where no match is
    found.  Resolves overlaps by splitting at midpoints.  When a
    natural speech pause (gap > 0.3s) exists near a boundary, the
    cut point snaps to the pause for cleaner transitions.
    """
    n = len(scene_narrations)
    raw_bounds: list[tuple[float, float]] = []

    total_words = sum(max(1, len(nar.split())) for nar in scene_narrations)
    cursor = 0.0
    proportional: list[tuple[float, float]] = []
    for i, nar in enumerate(scene_narrations):
        wc = max(1, len(nar.split()))
        raw_end = cursor + (wc / total_words) * total_duration
        if i == n - 1:
            raw_end = total_duration
        proportional.append((cursor, raw_end))
        cursor = raw_end

    for i, narration in enumerate(scene_narrations):
        start, end = match_narration_to_segments(
            narration, transcript_segments, threshold=0.3,
        )
        if start < 0 or end < 0:
            logger.debug(
                "Scene %d: no timestamp match — using proportional", i,
            )
            start, end = proportional[i]
        raw_bounds.append((start, end))

    # Snap boundaries to natural pauses when possible
    for i in range(1, n):
        boundary_time = raw_bounds[i][0]
        pause_point = _find_natural_pause(
            transcript_segments, boundary_time,
            search_window_s=1.5, min_gap_s=0.3,
        )
        if pause_point is not None:
            logger.debug(
                "Scene %d: snapped boundary %.3fs → pause at %.3fs",
                i, boundary_time, pause_point,
            )
            prev_start = raw_bounds[i - 1][0]
            raw_bounds[i - 1] = (prev_start, pause_point)
            raw_bounds[i] = (pause_point, raw_bounds[i][1])

    bounds: list[tuple[float, float]] = []
    for i, (start, end) in enumerate(raw_bounds):
        padded_start = max(0.0, start - padding_s) if i > 0 else 0.0
        padded_end = min(total_duration, end + padding_s) if i < n - 1 else total_duration
        bounds.append((padded_start, padded_end))

    resolved: list[tuple[float, float]] = []
    for i in range(n):
        s, e = bounds[i]
        if i > 0 and s < resolved[-1][1]:
            mid = (resolved[-1][0] + resolved[-1][1] + s + e) / 4
            mid = max(resolved[-1][0] + 0.1, min(e - 0.1, mid))
            prev_s, _ = resolved[-1]
            resolved[-1] = (prev_s, round(mid, 3))
            s = round(mid, 3)
        if i == 0:
            s = 0.0
        if i == n - 1:
            e = total_duration
        resolved.append((round(s, 3), round(e, 3)))

    return resolved


def compute_scene_boundaries(
    scenes: list[dict],
    total_duration: float,
    transcript_segments: list[dict[str, Any]] | None = None,
    padding_s: float = 0.5,
) -> list[tuple[float, float]]:
    """Return (start, end) time pairs for each scene.

    When *transcript_segments* are provided (list of dicts with
    ``start``, ``end``, ``text``), uses timestamp-based matching for
    accurate alignment.  Falls back to proportional word-count
    splitting when segments are not available or for individual
    scenes that fail to match.
    """
    if not scenes:
        return []

    if transcript_segments:
        narrations = [s.get("narration", "") for s in scenes]
        return _compute_boundaries_from_timestamps(
            narrations, transcript_segments, total_duration,
            padding_s=padding_s,
        )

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


def segment_video(
    video_path: str | Path,
    scenes: list[dict],
    output_dir: str | Path,
) -> list[VideoSegment]:
    """Split *video_path* into one clip per scene.

    Each segment is re-encoded to MP4 (libx264 ultrafast) and the
    audio is also extracted as WAV in parallel.

    Returns a list of :class:`VideoSegment` in scene order.
    """
    src = Path(video_path)
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found")

    if not scenes:
        raise ValueError("No scenes provided for segmentation")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    total_duration = _probe_duration(str(src))
    if total_duration <= 0:
        raise ValueError(f"Video has zero or negative duration: {src}")

    word_counts = [max(1, len((s.get("narration") or "").split())) for s in scenes]
    boundaries = compute_scene_boundaries(scenes, total_duration)

    segments: list[VideoSegment] = []

    for idx, (start, end) in enumerate(boundaries):
        seg_duration = round(end - start, 3)
        clip_video = out / f"head_{idx:02d}.mp4"
        clip_audio = out / f"head_{idx:02d}.wav"

        vid_cmd = [
            ffmpeg, "-y",
            "-ss", f"{start:.3f}",
            "-to", f"{end:.3f}",
            "-i", str(src),
            "-c:v", "copy",
            "-an",
            str(clip_video),
        ]
        aud_cmd = [
            ffmpeg, "-y",
            "-ss", f"{start:.3f}",
            "-to", f"{end:.3f}",
            "-i", str(src),
            "-vn",
            "-ar", "24000",
            "-ac", "1",
            "-acodec", "pcm_s16le",
            str(clip_audio),
        ]

        vid_proc = subprocess.run(vid_cmd, capture_output=True, text=True, timeout=120)
        if vid_proc.returncode != 0:
            logger.debug(
                "Stream copy failed for segment %d — re-encoding", idx,
            )
            vid_cmd_reencode = [
                ffmpeg, "-y",
                "-ss", f"{start:.3f}",
                "-to", f"{end:.3f}",
                "-i", str(src),
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "18",
                "-pix_fmt", "yuv420p",
                "-an",
                str(clip_video),
            ]
            vid_proc = subprocess.run(
                vid_cmd_reencode, capture_output=True, text=True, timeout=120,
            )
            if vid_proc.returncode != 0:
                raise RuntimeError(
                    f"Video segment {idx} failed (rc={vid_proc.returncode}):\n"
                    f"{vid_proc.stderr[-500:]}"
                )

        aud_proc = subprocess.run(aud_cmd, capture_output=True, text=True, timeout=60)
        if aud_proc.returncode != 0:
            raise RuntimeError(
                f"Audio segment {idx} failed (rc={aud_proc.returncode}):\n"
                f"{aud_proc.stderr[-500:]}"
            )

        actual_dur = _probe_duration(str(clip_video))
        if actual_dur <= 0:
            logger.warning(
                "Segment %d: probed video duration is %.3fs — expected ~%.3fs",
                idx, actual_dur, seg_duration,
            )

        segments.append(VideoSegment(
            scene_index=idx,
            start_s=start,
            end_s=end,
            duration_s=round(actual_dur if actual_dur > 0 else seg_duration, 3),
            word_count=word_counts[idx],
            video_path=str(clip_video),
            audio_path=str(clip_audio),
        ))

    logger.info(
        "Segmented video: %d clips from %.1fs recording (%s)",
        len(segments), total_duration, src.name,
    )

    verify_segments(segments, total_duration)

    return segments


def segment_video_by_timestamps(
    video_path: str | Path,
    scene_narrations: list[str],
    transcript_segments: list[dict[str, Any]],
    output_dir: str | Path,
    padding_s: float = 0.5,
) -> list[VideoSegment]:
    """Split video using actual Whisper timestamps.

    For each scene narration, finds where its text appears in the
    transcript segments (fuzzy word overlap match), then cuts the
    video at those exact timestamps with padding for smooth
    transitions.

    Falls back to proportional timing for individual scenes where
    no match is found.

    Args:
        video_path:           Path to the source video.
        scene_narrations:     List of narration strings, one per scene.
        transcript_segments:  List of dicts with ``start``, ``end``,
                              ``text`` keys (from Whisper).
        output_dir:           Directory for output clips.
        padding_s:            Seconds of padding around each cut point.

    Returns:
        A list of :class:`VideoSegment` in scene order.
    """
    src = Path(video_path)
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found")

    if not scene_narrations:
        raise ValueError("No scene narrations provided for segmentation")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    total_duration = _probe_duration(str(src))
    if total_duration <= 0:
        raise ValueError(f"Video has zero or negative duration: {src}")

    boundaries = _compute_boundaries_from_timestamps(
        scene_narrations, transcript_segments, total_duration,
        padding_s=padding_s,
    )

    segments: list[VideoSegment] = []

    for idx, (start, end) in enumerate(boundaries):
        seg_duration = round(end - start, 3)
        clip_video = out / f"head_{idx:02d}.mp4"
        clip_audio = out / f"head_{idx:02d}.wav"

        vid_cmd = [
            ffmpeg, "-y",
            "-ss", f"{start:.3f}",
            "-to", f"{end:.3f}",
            "-i", str(src),
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            "-r", str(_OUTPUT_FPS),
            "-an",
            str(clip_video),
        ]
        aud_cmd = [
            ffmpeg, "-y",
            "-ss", f"{start:.3f}",
            "-to", f"{end:.3f}",
            "-i", str(src),
            "-vn",
            "-ar", "24000",
            "-ac", "1",
            "-acodec", "pcm_s16le",
            str(clip_audio),
        ]

        vid_proc = subprocess.run(vid_cmd, capture_output=True, text=True, timeout=120)
        if vid_proc.returncode != 0:
            raise RuntimeError(
                f"Video segment {idx} failed (rc={vid_proc.returncode}):\n"
                f"{vid_proc.stderr[-500:]}"
            )

        aud_proc = subprocess.run(aud_cmd, capture_output=True, text=True, timeout=60)
        if aud_proc.returncode != 0:
            raise RuntimeError(
                f"Audio segment {idx} failed (rc={aud_proc.returncode}):\n"
                f"{aud_proc.stderr[-500:]}"
            )

        actual_dur = _probe_duration(str(clip_video))
        wc = max(1, len(scene_narrations[idx].split()))

        segments.append(VideoSegment(
            scene_index=idx,
            start_s=start,
            end_s=end,
            duration_s=round(actual_dur if actual_dur > 0 else seg_duration, 3),
            word_count=wc,
            video_path=str(clip_video),
            audio_path=str(clip_audio),
        ))

    logger.info(
        "Timestamp-segmented video: %d clips from %.1fs recording (%s)",
        len(segments), total_duration, src.name,
    )

    verify_segments(segments, total_duration)

    return segments


def verify_segments(
    segments: list[VideoSegment],
    total_duration: float,
) -> list[str]:
    """Verify segment quality after cutting.

    Checks:
      - Individual clip duration (warn if < 1s or > 60s)
      - Total coverage of the source video
      - Gaps between consecutive clips

    Returns a list of warning strings (empty = all ok).
    """
    warnings: list[str] = []

    for seg in segments:
        if seg.duration_s < 1.0:
            msg = (
                f"Scene {seg.scene_index}: clip is very short "
                f"({seg.duration_s:.2f}s < 1s)"
            )
            warnings.append(msg)
            logger.warning("VERIFY: %s", msg)
        elif seg.duration_s > 60.0:
            msg = (
                f"Scene {seg.scene_index}: clip is very long "
                f"({seg.duration_s:.2f}s > 60s)"
            )
            warnings.append(msg)
            logger.warning("VERIFY: %s", msg)

    if segments:
        covered = sum(seg.end_s - seg.start_s for seg in segments)
        coverage_ratio = covered / total_duration if total_duration > 0 else 0.0

        if coverage_ratio < 0.9:
            msg = (
                f"Clips cover only {coverage_ratio:.1%} of the "
                f"{total_duration:.1f}s source video"
            )
            warnings.append(msg)
            logger.warning("VERIFY: %s", msg)

        for i in range(len(segments) - 1):
            gap = segments[i + 1].start_s - segments[i].end_s
            if gap > 2.0:
                msg = (
                    f"Gap of {gap:.2f}s between scene {segments[i].scene_index} "
                    f"and scene {segments[i + 1].scene_index}"
                )
                warnings.append(msg)
                logger.warning("VERIFY: %s", msg)

    return warnings
