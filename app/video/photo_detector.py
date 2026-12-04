"""Photo and camera-cut detection in source testimony video.

Detects regions where the video shows a still image (photograph,
document, archival footage) and extracts camera-cut timestamps.

Still-frame detection works by comparing consecutive frames at 1 fps
via pixel-level mean absolute difference.  Regions where frames are
nearly identical for at least *min_duration_s* are classified as
photo/document holds.

Camera-cut detection uses FFmpeg's built-in ``select`` scene-change
filter.

Usage::

    from app.video.photo_detector import detect_still_frames, detect_camera_cuts

    regions = detect_still_frames("interview.mp4", output_dir="out/photos")
    cuts = detect_camera_cuts("interview.mp4")
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    from PIL import Image
    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False


@dataclass
class PhotoRegion:
    """A region of the video showing a still image or document."""

    start_time: float
    end_time: float
    duration_s: float
    frame_path: str
    confidence: float


def _check_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise RuntimeError("FFmpeg not found on $PATH.")
    return path


def _frame_similarity(img_a: "Image.Image", img_b: "Image.Image") -> float:
    """Compute normalised similarity (0..1) between two PIL images.

    Uses mean absolute difference on grayscale channels.  A value of
    1.0 means the frames are identical; 0.0 means completely different.
    """
    ga = img_a.convert("L")
    gb = img_b.convert("L")

    if ga.size != gb.size:
        gb = gb.resize(ga.size)

    ba = ga.tobytes()
    bb = gb.tobytes()

    n = len(ba)
    if n == 0:
        return 0.0

    total_diff = sum(abs(a - b) for a, b in zip(ba, bb))
    mean_diff = total_diff / n
    return max(0.0, 1.0 - mean_diff / 255.0)


def detect_still_frames(
    video_path: str | Path,
    output_dir: str | Path | None = None,
    threshold: float = 0.98,
    min_duration_s: float = 1.0,
    fps: int = 1,
) -> list[PhotoRegion]:
    """Detect regions where the video shows a still image.

    A still-frame region is where consecutive frames (sampled at *fps*)
    have a similarity above *threshold* for at least *min_duration_s*.

    Parameters
    ----------
    video_path
        Path to the source video file.
    output_dir
        Directory to write extracted representative frames.  When
        ``None`` a temporary directory is used (frames are cleaned up).
    threshold
        Similarity threshold (0..1).  Higher = stricter.
    min_duration_s
        Minimum duration for a region to be classified as a still hold.
    fps
        Sampling rate for frame extraction (frames per second).

    Returns
    -------
    list[PhotoRegion]
        Detected still-frame regions sorted by start time.
    """
    if not _HAS_PIL:
        logger.warning("Pillow not installed — photo detection unavailable")
        return []

    ffmpeg = _check_ffmpeg()
    video = Path(video_path)
    if not video.exists():
        raise FileNotFoundError(f"Video not found: {video}")

    cleanup = output_dir is None
    if output_dir is None:
        tmp = tempfile.mkdtemp(prefix="photo_detect_")
        frames_dir = Path(tmp)
    else:
        frames_dir = Path(output_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)

    frame_pattern = str(frames_dir / "frame_%06d.png")
    cmd = [
        ffmpeg, "-y",
        "-i", str(video),
        "-vf", f"fps={fps}",
        "-q:v", "2",
        frame_pattern,
    ]

    logger.info(
        "Extracting frames at %d fps from %s", fps, video.name,
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        logger.warning("Frame extraction failed: %s", proc.stderr[-300:])
        return []

    frame_files = sorted(frames_dir.glob("frame_*.png"))
    if len(frame_files) < 2:
        logger.info("Too few frames (%d) for still detection", len(frame_files))
        return []

    logger.info("Comparing %d frames for still regions", len(frame_files))

    similarities: list[float] = []
    prev_img = Image.open(frame_files[0])
    for f in frame_files[1:]:
        cur_img = Image.open(f)
        sim = _frame_similarity(prev_img, cur_img)
        similarities.append(sim)
        prev_img = cur_img

    min_frames = max(1, int(min_duration_s * fps))
    regions: list[PhotoRegion] = []
    run_start: int | None = None
    run_sims: list[float] = []

    for i, sim in enumerate(similarities):
        if sim >= threshold:
            if run_start is None:
                run_start = i
                run_sims = [sim]
            else:
                run_sims.append(sim)
        else:
            if run_start is not None and len(run_sims) >= min_frames:
                start_t = run_start / fps
                end_t = (run_start + len(run_sims) + 1) / fps
                mid_idx = run_start + len(run_sims) // 2
                mid_frame = frame_files[mid_idx] if mid_idx < len(frame_files) else frame_files[run_start]

                if output_dir is not None:
                    rep_path = str(frames_dir / f"photo_{len(regions):02d}.png")
                    if str(mid_frame) != rep_path:
                        shutil.copy2(str(mid_frame), rep_path)
                else:
                    rep_path = str(mid_frame)

                regions.append(PhotoRegion(
                    start_time=start_t,
                    end_time=end_t,
                    duration_s=end_t - start_t,
                    frame_path=rep_path,
                    confidence=sum(run_sims) / len(run_sims),
                ))

            run_start = None
            run_sims = []

    if run_start is not None and len(run_sims) >= min_frames:
        start_t = run_start / fps
        end_t = (run_start + len(run_sims) + 1) / fps
        mid_idx = run_start + len(run_sims) // 2
        mid_frame = frame_files[mid_idx] if mid_idx < len(frame_files) else frame_files[run_start]

        if output_dir is not None:
            rep_path = str(frames_dir / f"photo_{len(regions):02d}.png")
            if str(mid_frame) != rep_path:
                shutil.copy2(str(mid_frame), rep_path)
        else:
            rep_path = str(mid_frame)

        regions.append(PhotoRegion(
            start_time=start_t,
            end_time=end_t,
            duration_s=end_t - start_t,
            frame_path=rep_path,
            confidence=sum(run_sims) / len(run_sims),
        ))

    if cleanup:
        shutil.rmtree(frames_dir, ignore_errors=True)

    logger.info(
        "Detected %d still-frame regions in %s (threshold=%.2f, min=%.1fs)",
        len(regions), video.name, threshold, min_duration_s,
    )
    for r in regions:
        logger.info(
            "  Photo region: %.1f–%.1fs (%.1fs, conf=%.3f)",
            r.start_time, r.end_time, r.duration_s, r.confidence,
        )

    return regions


def detect_camera_cuts(
    video_path: str | Path,
    threshold: float = 0.3,
) -> list[float]:
    """Detect timestamps where camera cuts occur.

    Uses FFmpeg's scene-change detection via the ``select`` filter.

    Parameters
    ----------
    video_path
        Path to the source video file.
    threshold
        Scene-change sensitivity (0..1).  Lower = more sensitive.

    Returns
    -------
    list[float]
        Sorted list of cut timestamps in seconds.
    """
    ffmpeg = _check_ffmpeg()
    video = Path(video_path)
    if not video.exists():
        raise FileNotFoundError(f"Video not found: {video}")

    cmd = [
        ffmpeg,
        "-i", str(video),
        "-vf", f"select='gt(scene,{threshold})',showinfo",
        "-vsync", "vfr",
        "-f", "null",
        "-",
    ]

    logger.info(
        "Detecting camera cuts in %s (threshold=%.2f)", video.name, threshold,
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

    timestamps: list[float] = []
    pts_pattern = re.compile(r"pts_time:\s*([\d.]+)")
    for line in proc.stderr.splitlines():
        if "pts_time:" in line:
            m = pts_pattern.search(line)
            if m:
                timestamps.append(float(m.group(1)))

    timestamps.sort()

    logger.info(
        "Detected %d camera cuts in %s", len(timestamps), video.name,
    )
    return timestamps


def extract_photo_frame(
    video_path: str | Path,
    timestamp_s: float,
    output_path: str | Path,
) -> str:
    """Extract a single high-quality frame at *timestamp_s*.

    Returns the path to the extracted PNG.
    """
    ffmpeg = _check_ffmpeg()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg, "-y",
        "-ss", f"{timestamp_s:.3f}",
        "-i", str(video_path),
        "-frames:v", "1",
        "-q:v", "1",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)

    if proc.returncode != 0:
        raise RuntimeError(
            f"Frame extraction failed at {timestamp_s:.1f}s: "
            f"{proc.stderr[-200:]}"
        )

    return str(out)
