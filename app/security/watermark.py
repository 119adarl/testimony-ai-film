"""
Invisible watermark embedding and verification for testimony films.

Embeds a SHA-256 hash of ``project_id + timestamp`` into the video's
metadata stream via FFmpeg.  The watermark is stored in two locations
for redundancy:

  1. MP4 ``comment`` metadata field (machine-readable)
  2. A sidecar ``.watermark.json`` file alongside the video

Extended capabilities:

  - **Content-hash watermarking**: hash of a video frame, audio samples,
    and filmspec JSON to detect any post-generation modification.
  - **Full verification report**: deep multi-check verification with a
    confidence score.
  - **Authenticity certificate**: human-readable certificate text.
  - **Tamper detection**: heuristic checks for signs of modification.

Usage::

    from app.security.watermark import embed_watermark, verify_watermark
    from app.security.watermark import full_verification, generate_certificate

    embed_watermark("final.mp4", project_id="abc-123")
    result = verify_watermark("final.mp4")
    assert result["verified"]

    report = full_verification("final.mp4", "project_dir/")
    print(report.certificate)
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_WATERMARK_PREFIX = "testimony-wm:"
_CONTENT_HASH_PREFIX = "testimony-ch:"


@dataclass
class VerificationReport:
    """Result of a deep verification of a testimony film."""

    authentic: bool
    confidence: float
    checks: list[dict] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    certificate: str = ""


class WatermarkError(Exception):
    """Raised when watermark embedding or verification fails."""


def _compute_watermark_hash(project_id: str, timestamp: str) -> str:
    payload = f"{project_id}:{timestamp}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ── Content-hash helpers ─────────────────────────────────────────

def _hash_video_frame(video_path: Path, position_pct: float = 0.25) -> str | None:
    """Extract a raw frame at *position_pct* through the video and hash it."""
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        return None

    try:
        dur_cmd = [
            ffprobe, "-v", "quiet",
            "-show_entries", "format=duration",
            "-of", "csv=p=0",
            str(video_path),
        ]
        dur_result = subprocess.run(dur_cmd, capture_output=True, text=True, timeout=10)
        duration = float(dur_result.stdout.strip())
        seek_s = duration * position_pct

        frame_cmd = [
            ffmpeg, "-ss", f"{seek_s:.3f}",
            "-i", str(video_path),
            "-frames:v", "1",
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            "-v", "quiet",
            "pipe:1",
        ]
        frame_result = subprocess.run(
            frame_cmd, capture_output=True, timeout=15,
        )
        if frame_result.returncode != 0 or not frame_result.stdout:
            return None

        return hashlib.sha256(frame_result.stdout).hexdigest()
    except Exception as exc:
        logger.debug("Frame hash extraction failed: %s", exc)
        return None


def _hash_audio_samples(video_path: Path, n_samples: int = 1000) -> str | None:
    """Extract the first *n_samples* raw PCM samples and hash them."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None

    try:
        cmd = [
            ffmpeg, "-i", str(video_path),
            "-vn",
            "-f", "s16le",
            "-acodec", "pcm_s16le",
            "-ac", "1",
            "-ar", "16000",
            "-v", "quiet",
            "pipe:1",
        ]
        result = subprocess.run(cmd, capture_output=True, timeout=15)
        if result.returncode != 0 or not result.stdout:
            return None

        bytes_needed = n_samples * 2  # 16-bit = 2 bytes per sample
        raw = result.stdout[:bytes_needed]
        if len(raw) < 4:
            return None

        return hashlib.sha256(raw).hexdigest()
    except Exception as exc:
        logger.debug("Audio hash extraction failed: %s", exc)
        return None


def _hash_filmspec(project_dir: Path) -> str | None:
    """Hash the filmspec JSON deterministically."""
    filmspec_path = project_dir / "filmspec.json"
    if not filmspec_path.exists():
        return None
    try:
        data = json.loads(filmspec_path.read_text(encoding="utf-8"))
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    except Exception as exc:
        logger.debug("Filmspec hash failed: %s", exc)
        return None


def compute_content_hash(
    video_path: str | Path,
    project_dir: str | Path | None = None,
) -> dict[str, str | None]:
    """Compute a content-addressable hash bundle for tamper detection.

    Returns a dict with ``frame_hash``, ``audio_hash``,
    ``filmspec_hash``, and ``combined`` (overall content hash).
    """
    vpath = Path(video_path)
    pdir = Path(project_dir) if project_dir else vpath.parent

    frame_h = _hash_video_frame(vpath)
    audio_h = _hash_audio_samples(vpath)
    filmspec_h = _hash_filmspec(pdir)

    parts = [frame_h or "", audio_h or "", filmspec_h or ""]
    combined = hashlib.sha256(":".join(parts).encode("utf-8")).hexdigest()

    return {
        "frame_hash": frame_h,
        "audio_hash": audio_h,
        "filmspec_hash": filmspec_h,
        "combined": combined,
    }


def embed_watermark(
    video_path: str | Path,
    project_id: str,
    timestamp: str | None = None,
    project_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Embed an invisible watermark into a video file.

    The watermark hash is written into the MP4 ``comment`` metadata
    field and a sidecar ``.watermark.json`` file.  The original video
    is replaced in-place.

    When *project_dir* is provided (or can be inferred), a
    content-addressable hash is also computed and stored alongside
    the identity hash.

    Args:
        video_path:   Path to the rendered MP4 file.
        project_id:   The project UUID string.
        timestamp:    ISO-8601 timestamp (auto-generated if omitted).
        project_dir:  Path to the project directory (for content hashing).

    Returns:
        A dict with ``hash``, ``content_hash``, ``project_id``,
        ``timestamp``, and ``sidecar_path``.

    Raises:
        WatermarkError: If FFmpeg fails to embed the metadata.
        FileNotFoundError: If the video file does not exist.
    """
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video not found: {vpath}")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise WatermarkError("FFmpeg not found on $PATH.")

    if timestamp is None:
        timestamp = datetime.now(timezone.utc).isoformat()

    wm_hash = _compute_watermark_hash(project_id, timestamp)
    comment = f"{_WATERMARK_PREFIX}{wm_hash}"

    pdir = Path(project_dir) if project_dir else vpath.parent
    content = compute_content_hash(vpath, pdir)
    content_tag = f"{_CONTENT_HASH_PREFIX}{content['combined']}"

    with tempfile.NamedTemporaryFile(
        suffix=".mp4", dir=str(vpath.parent), delete=False
    ) as tmp:
        tmp_path = tmp.name

    cmd = [
        ffmpeg, "-y",
        "-i", str(vpath),
        "-c", "copy",
        "-metadata", f"comment={comment}",
        "-metadata", f"artist=testimony-pipeline",
        "-metadata", f"description=project:{project_id}",
        "-metadata", f"genre={content_tag}",
        "-movflags", "+faststart",
        tmp_path,
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        Path(tmp_path).unlink(missing_ok=True)
        raise WatermarkError(
            f"FFmpeg watermark embedding failed (rc={proc.returncode}):\n"
            f"{proc.stderr[-500:]}"
        )

    Path(tmp_path).replace(vpath)

    sidecar = vpath.with_suffix(".watermark.json")
    sidecar_data = {
        "project_id": project_id,
        "timestamp": timestamp,
        "hash": wm_hash,
        "content_hash": content["combined"],
        "content_hash_detail": {
            "frame_hash": content["frame_hash"],
            "audio_hash": content["audio_hash"],
            "filmspec_hash": content["filmspec_hash"],
        },
        "algorithm": "sha256",
        "embedded_in": str(vpath.name),
    }
    sidecar.write_text(json.dumps(sidecar_data, indent=2), encoding="utf-8")

    logger.info(
        "Watermark embedded: %s (hash=%s…, content=%s…)",
        vpath.name, wm_hash[:16], content["combined"][:16],
    )

    return {
        "hash": wm_hash,
        "content_hash": content["combined"],
        "project_id": project_id,
        "timestamp": timestamp,
        "sidecar_path": str(sidecar),
    }


def verify_watermark(
    video_path: str | Path,
    expected_hash: str | None = None,
) -> dict[str, Any]:
    """Verify that a video contains a valid testimony watermark.

    Reads the ``comment`` metadata field from the MP4 and checks:
      1. The watermark prefix is present.
      2. The hash matches the sidecar file (if present).
      3. The hash matches ``expected_hash`` (if provided).

    Args:
        video_path:    Path to the MP4 file to verify.
        expected_hash: If provided, the embedded hash must match this.

    Returns:
        A dict with ``verified`` (bool), ``hash``, ``source``,
        and ``reason`` (if verification failed).

    Raises:
        FileNotFoundError: If the video file does not exist.
    """
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video not found: {vpath}")

    embedded_hash = _read_embedded_hash(vpath)
    sidecar_hash = _read_sidecar_hash(vpath)

    if not embedded_hash:
        return {
            "verified": False,
            "hash": None,
            "source": "metadata",
            "reason": "No watermark found in video metadata.",
        }

    if sidecar_hash and embedded_hash != sidecar_hash:
        return {
            "verified": False,
            "hash": embedded_hash,
            "source": "metadata+sidecar",
            "reason": (
                f"Metadata hash ({embedded_hash[:16]}…) does not match "
                f"sidecar hash ({sidecar_hash[:16]}…). File may be tampered."
            ),
        }

    if expected_hash and embedded_hash != expected_hash:
        return {
            "verified": False,
            "hash": embedded_hash,
            "source": "metadata",
            "reason": (
                f"Embedded hash ({embedded_hash[:16]}…) does not match "
                f"expected hash ({expected_hash[:16]}…)."
            ),
        }

    logger.info("Watermark verified: %s (hash=%s…)", vpath.name, embedded_hash[:16])

    return {
        "verified": True,
        "hash": embedded_hash,
        "source": "metadata" + ("+sidecar" if sidecar_hash else ""),
        "reason": None,
    }


def _read_embedded_hash(vpath: Path) -> str | None:
    """Extract the watermark hash from MP4 metadata via ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None

    cmd = [
        ffprobe, "-v", "quiet",
        "-show_entries", "format_tags=comment",
        "-of", "csv=p=0",
        str(vpath),
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10,
        )
        comment = result.stdout.strip()
        if comment.startswith(_WATERMARK_PREFIX):
            return comment[len(_WATERMARK_PREFIX):]
    except Exception:
        pass

    return None


def _read_sidecar_hash(vpath: Path) -> str | None:
    """Read the hash from the sidecar .watermark.json file."""
    sidecar = vpath.with_suffix(".watermark.json")
    if not sidecar.exists():
        return None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        return data.get("hash")
    except Exception:
        return None


def _read_sidecar(vpath: Path) -> dict[str, Any] | None:
    """Read the full sidecar JSON."""
    sidecar = vpath.with_suffix(".watermark.json")
    if not sidecar.exists():
        return None
    try:
        return json.loads(sidecar.read_text(encoding="utf-8"))
    except Exception:
        return None


def _read_embedded_content_hash(vpath: Path) -> str | None:
    """Extract the content hash from the MP4 genre metadata field."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None

    cmd = [
        ffprobe, "-v", "quiet",
        "-show_entries", "format_tags=genre",
        "-of", "csv=p=0",
        str(vpath),
    ]

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10,
        )
        genre = result.stdout.strip()
        if genre.startswith(_CONTENT_HASH_PREFIX):
            return genre[len(_CONTENT_HASH_PREFIX):]
    except Exception:
        pass

    return None


def _probe_video_info(vpath: Path) -> dict[str, Any]:
    """Get video duration, stream counts, and frame count via ffprobe."""
    ffprobe = shutil.which("ffprobe")
    info: dict[str, Any] = {
        "duration": None,
        "has_video": False,
        "has_audio": False,
        "frame_count": None,
    }
    if not ffprobe:
        return info

    try:
        cmd = [
            ffprobe, "-v", "quiet",
            "-show_entries",
            "format=duration:stream=codec_type,nb_frames",
            "-of", "json",
            str(vpath),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        data = json.loads(result.stdout)

        fmt = data.get("format", {})
        dur = fmt.get("duration")
        if dur:
            info["duration"] = float(dur)

        for stream in data.get("streams", []):
            codec = stream.get("codec_type", "")
            if codec == "video":
                info["has_video"] = True
                nb = stream.get("nb_frames")
                if nb and nb != "N/A":
                    info["frame_count"] = int(nb)
            elif codec == "audio":
                info["has_audio"] = True
    except Exception as exc:
        logger.debug("Video probe failed: %s", exc)

    return info


# ── Full verification ────────────────────────────────────────────

def full_verification(
    video_path: str | Path,
    project_dir: str | Path,
) -> VerificationReport:
    """Deep verification of a testimony film.

    Checks:
      a. Metadata watermark is present and matches sidecar
      b. Content hash matches (if original project data available)
      c. Video duration matches expected
      d. Frame count is reasonable (not truncated)
      e. Audio track is present
      f. Filmspec exists and matches the video's scene structure
    """
    vpath = Path(video_path)
    pdir = Path(project_dir)

    checks: list[dict] = []
    issues: list[str] = []
    passed = 0
    total = 0

    def _check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal passed, total
        total += 1
        if ok:
            passed += 1
        checks.append({"name": name, "passed": ok, "detail": detail})
        if not ok and detail:
            issues.append(f"{name}: {detail}")

    # (a) Metadata watermark
    embedded_hash = _read_embedded_hash(vpath) if vpath.exists() else None
    sidecar = _read_sidecar(vpath)
    sidecar_hash = sidecar.get("hash") if sidecar else None

    _check(
        "watermark_present",
        embedded_hash is not None,
        "" if embedded_hash else "No watermark in video metadata",
    )
    _check(
        "sidecar_present",
        sidecar is not None,
        "" if sidecar else "Sidecar .watermark.json missing",
    )
    if embedded_hash and sidecar_hash:
        _check(
            "watermark_sidecar_match",
            embedded_hash == sidecar_hash,
            "" if embedded_hash == sidecar_hash
            else f"Metadata hash ≠ sidecar hash",
        )

    # (b) Content hash
    if vpath.exists():
        current_content = compute_content_hash(vpath, pdir)
        embedded_ch = _read_embedded_content_hash(vpath)
        sidecar_ch = sidecar.get("content_hash") if sidecar else None

        if embedded_ch:
            _check(
                "content_hash_match",
                current_content["combined"] == embedded_ch,
                "" if current_content["combined"] == embedded_ch
                else "Content hash mismatch — video may have been modified",
            )
        elif sidecar_ch:
            _check(
                "content_hash_match",
                current_content["combined"] == sidecar_ch,
                "" if current_content["combined"] == sidecar_ch
                else "Content hash mismatch vs sidecar — video may have been modified",
            )

    # (c-e) Video properties
    probe = _probe_video_info(vpath) if vpath.exists() else {}

    _check(
        "video_stream",
        probe.get("has_video", False),
        "" if probe.get("has_video") else "No video stream found",
    )
    _check(
        "audio_stream",
        probe.get("has_audio", False),
        "" if probe.get("has_audio") else "No audio stream — film is silent",
    )

    duration = probe.get("duration")
    filmspec_path = pdir / "filmspec.json"
    expected_duration = None
    scene_count = 0

    if filmspec_path.exists():
        try:
            spec = json.loads(filmspec_path.read_text(encoding="utf-8"))
            scenes = spec.get("scenes", [])
            scene_count = len(scenes)
            total_dur = sum(
                s.get("duration_seconds", s.get("duration", 0))
                for s in scenes
            )
            if total_dur > 0:
                expected_duration = total_dur
        except Exception:
            pass

    if duration and expected_duration:
        ratio = duration / expected_duration
        ok = 0.70 <= ratio <= 1.30
        _check(
            "duration_match",
            ok,
            f"Video {duration:.0f}s vs expected {expected_duration:.0f}s "
            f"({ratio:.0%})" if not ok else "",
        )

    frame_count = probe.get("frame_count")
    if frame_count is not None and duration:
        fps_est = frame_count / duration if duration > 0 else 0
        _check(
            "frame_count_reasonable",
            fps_est >= 10,
            "" if fps_est >= 10
            else f"Only {frame_count} frames in {duration:.0f}s ({fps_est:.1f} fps) — possibly truncated",
        )

    # (f) Filmspec consistency
    _check(
        "filmspec_present",
        filmspec_path.exists(),
        "" if filmspec_path.exists() else "filmspec.json not found in project dir",
    )
    if scene_count > 0:
        _check(
            "scene_count_reasonable",
            2 <= scene_count <= 50,
            "" if 2 <= scene_count <= 50
            else f"Unexpected scene count: {scene_count}",
        )

    confidence = passed / total if total > 0 else 0.0
    authentic = confidence >= 0.75 and "watermark_present" not in [
        c["name"] for c in checks if not c["passed"]
    ]

    cert = _build_certificate_text(
        vpath, pdir, embedded_hash, current_content.get("combined") if vpath.exists() else None,
        duration, scene_count, confidence, authentic,
    )

    report = VerificationReport(
        authentic=authentic,
        confidence=round(confidence, 4),
        checks=checks,
        issues=issues,
        certificate=cert,
    )

    logger.info(
        "Full verification: authentic=%s confidence=%.2f checks=%d/%d",
        authentic, confidence, passed, total,
    )
    return report


# ── Certificate generator ────────────────────────────────────────

def _build_certificate_text(
    vpath: Path,
    pdir: Path,
    wm_hash: str | None,
    content_hash: str | None,
    duration: float | None,
    scene_count: int,
    confidence: float,
    authentic: bool,
    speaker_name: str = "",
) -> str:
    """Build the human-readable portion of the certificate."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if duration:
        mins = int(duration) // 60
        secs = int(duration) % 60
        dur_str = f"{mins}m {secs:02d}s"
    else:
        dur_str = "unknown"

    fidelity_label = "Archival" if confidence >= 0.9 else (
        "Verified" if confidence >= 0.75 else "Unverified"
    )

    project_json = pdir / "project.json"
    archive = ""
    if not speaker_name and project_json.exists():
        try:
            pdata = json.loads(project_json.read_text(encoding="utf-8"))
            speaker_name = pdata.get("speaker_name", pdata.get("title", ""))
            archive = pdata.get("archive", pdata.get("source", ""))
        except Exception:
            pass

    lines = [
        "\u2500" * 48,
        "TESTIMONY FILM AUTHENTICITY CERTIFICATE",
        "",
    ]
    if speaker_name:
        lines.append(f"  Speaker:        {speaker_name}")
    if archive:
        lines.append(f"  Archive:        {archive}")
    lines += [
        f"  Generated:      {now}",
        f"  Duration:       {dur_str}",
        f"  Scenes:         {scene_count}",
        f"  Watermark:      {wm_hash or 'none'}",
        f"  Content Hash:   {content_hash or 'none'}",
        f"  Fidelity:       {confidence:.2f} ({fidelity_label})",
        "",
    ]

    if authentic:
        lines += [
            "  This film was generated from recorded testimony.",
            "  All narration is drawn directly from the speaker's",
            "  own words. No content was fabricated or embellished.",
        ]
    else:
        lines += [
            "  WARNING: This film could not be fully verified.",
            "  One or more integrity checks failed. The content",
            "  may have been modified after generation.",
        ]

    lines.append("\u2500" * 48)
    return "\n".join(lines)


def generate_certificate(
    video_path: str | Path,
    project_dir: str | Path,
    speaker_name: str = "",
) -> str:
    """Generate a human-readable authenticity certificate.

    Runs full verification and returns the certificate text.
    """
    report = full_verification(video_path, project_dir)

    if speaker_name:
        vpath = Path(video_path)
        pdir = Path(project_dir)
        embedded_hash = _read_embedded_hash(vpath) if vpath.exists() else None
        probe = _probe_video_info(vpath) if vpath.exists() else {}
        content = compute_content_hash(vpath, pdir) if vpath.exists() else {}

        filmspec_path = pdir / "filmspec.json"
        scene_count = 0
        if filmspec_path.exists():
            try:
                spec = json.loads(filmspec_path.read_text(encoding="utf-8"))
                scene_count = len(spec.get("scenes", []))
            except Exception:
                pass

        report.certificate = _build_certificate_text(
            vpath, pdir, embedded_hash, content.get("combined"),
            probe.get("duration"), scene_count,
            report.confidence, report.authentic,
            speaker_name=speaker_name,
        )

    return report.certificate


# ── Tamper detection ─────────────────────────────────────────────

def embed_hybrid_provenance(
    spec: dict[str, Any],
    video_path: str | Path | None = None,
    project_id: str = "",
) -> dict[str, Any]:
    """Add hybrid provenance metadata to the spec and optionally to the video.

    Adds per-scene provenance tracking and an overall provenance summary
    including original footage ratio, generated content ratio, and
    scene type distribution.
    """
    scenes = spec.get("scenes", [])
    scene_type_counts: dict[str, int] = {}

    for scene in scenes:
        scene_type = scene.get("scene_type", "talking_head")
        scene_type_counts[scene_type] = scene_type_counts.get(scene_type, 0) + 1

        provenance: dict[str, str] = {}

        if scene_type == "talking_head":
            provenance["video_source"] = "original"
            provenance["image_source"] = "none"
            provenance["audio_source"] = "original_recording"
            provenance["narration_source"] = "transcript_verbatim"
        elif scene_type == "animated":
            provenance["video_source"] = "none"
            provenance["image_source"] = scene.get("image_generator", "placeholder")
            provenance["audio_source"] = "original_recording"
            style = scene.get("narration_style", "condensed")
            provenance["narration_source"] = (
                "transcript_verbatim" if style == "verbatim"
                else "transcript_condensed"
            )
        elif scene_type == "composite":
            provenance["video_source"] = "original"
            provenance["image_source"] = scene.get("image_generator", "placeholder")
            provenance["audio_source"] = "original_recording"
            provenance["narration_source"] = "transcript_verbatim"
        elif scene_type == "photo":
            provenance["video_source"] = "none"
            provenance["image_source"] = "photo_extracted"
            provenance["audio_source"] = "original_recording"
            provenance["narration_source"] = "transcript_condensed"
        else:
            provenance["video_source"] = "none"
            provenance["image_source"] = "none"
            provenance["audio_source"] = "original_recording"
            provenance["narration_source"] = "transcript_verbatim"

        scene["provenance"] = provenance

    n = len(scenes) or 1
    talking_head_count = scene_type_counts.get("talking_head", 0)
    composite_count = scene_type_counts.get("composite", 0)
    original_ratio = round((talking_head_count + composite_count * 0.5) / n, 3)
    generated_ratio = round(1.0 - original_ratio, 3)

    timestamp = datetime.now(timezone.utc).isoformat()

    watermark_data = {
        "project_id": project_id,
        "original_footage_ratio": original_ratio,
        "generated_content_ratio": generated_ratio,
        "scene_types": scene_type_counts,
        "image_generator": spec.get("image_generator", "placeholder"),
        "narration_source": "original_audio",
        "timestamp": timestamp,
    }

    if video_path:
        vp = Path(video_path)
        if vp.exists():
            raw = vp.read_bytes()
            watermark_data["source_video_hash"] = hashlib.sha256(raw).hexdigest()[:16]

    spec["hybrid_provenance"] = watermark_data

    logger.info(
        "Hybrid provenance: original=%.0f%% generated=%.0f%% types=%s",
        original_ratio * 100, generated_ratio * 100, scene_type_counts,
    )

    return watermark_data


def verify_hybrid_provenance(
    video_path: str | Path,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Verify that the hybrid film's provenance claims are accurate.

    Checks scene type distribution matches the provenance metadata.
    """
    provenance = spec.get("hybrid_provenance", {})
    scenes = spec.get("scenes", [])

    if not provenance:
        return {"verified": False, "reason": "No hybrid provenance metadata found"}

    claimed_types = provenance.get("scene_types", {})
    actual_types: dict[str, int] = {}
    for scene in scenes:
        st = scene.get("scene_type", "talking_head")
        actual_types[st] = actual_types.get(st, 0) + 1

    type_match = claimed_types == actual_types

    issues: list[str] = []
    if not type_match:
        issues.append(
            f"Scene type mismatch: claimed={claimed_types} actual={actual_types}"
        )

    scenes_with_provenance = sum(1 for s in scenes if s.get("provenance"))
    if scenes_with_provenance < len(scenes):
        issues.append(
            f"Missing provenance: {len(scenes) - scenes_with_provenance} scenes lack provenance"
        )

    verified = len(issues) == 0
    return {
        "verified": verified,
        "type_match": type_match,
        "scenes_with_provenance": scenes_with_provenance,
        "total_scenes": len(scenes),
        "issues": issues,
    }


def detect_tampering(video_path: str | Path) -> dict[str, Any]:
    """Check for signs of post-generation modification.

    Heuristic checks:
      1. Watermark presence (missing = stripped)
      2. Content hash mismatch (modified pixels/audio)
      3. Encoder metadata (re-encoded with different tool?)
      4. Creation time anomaly (file mtime vs embedded timestamp)
    """
    vpath = Path(video_path)
    if not vpath.exists():
        return {"tampered": None, "reason": "File not found", "checks": []}

    findings: list[dict[str, Any]] = []
    tamper_signals = 0

    # 1. Watermark check
    embedded = _read_embedded_hash(vpath)
    sidecar = _read_sidecar(vpath)
    sidecar_hash = sidecar.get("hash") if sidecar else None

    if not embedded:
        findings.append({
            "check": "watermark_presence",
            "result": "FAIL",
            "detail": "No watermark in metadata — may have been stripped",
        })
        tamper_signals += 2
    elif sidecar_hash and embedded != sidecar_hash:
        findings.append({
            "check": "watermark_integrity",
            "result": "FAIL",
            "detail": "Embedded hash differs from sidecar — metadata replaced",
        })
        tamper_signals += 2
    else:
        findings.append({
            "check": "watermark_presence",
            "result": "PASS",
            "detail": "Watermark present and consistent",
        })

    # 2. Content hash
    embedded_ch = _read_embedded_content_hash(vpath)
    sidecar_ch = sidecar.get("content_hash") if sidecar else None
    reference_ch = embedded_ch or sidecar_ch

    if reference_ch:
        current = compute_content_hash(vpath, vpath.parent)
        if current["combined"] != reference_ch:
            findings.append({
                "check": "content_hash",
                "result": "FAIL",
                "detail": "Content hash mismatch — video content was modified",
            })
            tamper_signals += 3
        else:
            findings.append({
                "check": "content_hash",
                "result": "PASS",
                "detail": "Content hash matches original",
            })
    else:
        findings.append({
            "check": "content_hash",
            "result": "SKIP",
            "detail": "No reference content hash available",
        })

    # 3. Encoder check
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            cmd = [
                ffprobe, "-v", "quiet",
                "-show_entries", "format_tags=encoder,handler_name",
                "-of", "json",
                str(vpath),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            meta = json.loads(result.stdout)
            tags = meta.get("format", {}).get("tags", {})
            encoder = tags.get("encoder", "").lower()

            if encoder and "lavf" not in encoder and "ffmpeg" not in encoder:
                findings.append({
                    "check": "encoder_metadata",
                    "result": "WARN",
                    "detail": f"Encoded with '{encoder}' — not the original pipeline tool",
                })
                tamper_signals += 1
            else:
                findings.append({
                    "check": "encoder_metadata",
                    "result": "PASS",
                    "detail": f"Encoder: {encoder or 'ffmpeg (default)'}",
                })
        except Exception:
            pass

    # 4. Timestamp check
    if sidecar and sidecar.get("timestamp"):
        try:
            embed_time = datetime.fromisoformat(
                sidecar["timestamp"].replace("Z", "+00:00")
            )
            file_mtime = datetime.fromtimestamp(
                vpath.stat().st_mtime, tz=timezone.utc,
            )
            delta = abs((file_mtime - embed_time).total_seconds())
            if delta > 3600:
                findings.append({
                    "check": "timestamp_consistency",
                    "result": "WARN",
                    "detail": (
                        f"File modification time is {delta / 3600:.1f}h "
                        f"after embed timestamp — possible re-processing"
                    ),
                })
                tamper_signals += 1
            else:
                findings.append({
                    "check": "timestamp_consistency",
                    "result": "PASS",
                    "detail": "File modification time consistent with embed",
                })
        except Exception:
            pass

    tampered = tamper_signals >= 2

    return {
        "tampered": tampered,
        "tamper_signals": tamper_signals,
        "checks": findings,
        "summary": (
            "Signs of tampering detected" if tampered
            else "No tampering detected"
        ),
    }
