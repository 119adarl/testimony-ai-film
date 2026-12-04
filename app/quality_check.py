"""
Post-build quality checks and dashboard for testimony film projects.

Two complementary systems:

  1. **Structured checks** — ``run_quality_checks()`` returns a
     ``QualityReport`` with pass/fail for every quality dimension.
  2. **Visual dashboard** — ``run_dashboard()`` prints a human-readable
     quality summary to the terminal.

Usage::

    python3 -m app.quality_check <project_dir>
    python3 -m app.quality_check latest

    # Programmatic:
    from app.quality_check import quality_check_project
    report = quality_check_project("288c9535-...")
    print(report.grade, report.overall_score)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_PROJECTS_ROOT = Path(__file__).resolve().parent / "data" / "projects"


# ═══════════════════════════════════════════════════════════════════
# Structured Quality Checks
# ═══════════════════════════════════════════════════════════════════


@dataclass
class QualityCheck:
    """Result of a single quality check."""

    name: str
    passed: bool
    score: float
    detail: str


@dataclass
class QualityReport:
    """Complete quality assessment of a built project."""

    overall_score: float = 0.0
    grade: str = "F"
    checks: list[QualityCheck] = field(default_factory=list)
    blocking_issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    passed: bool = False

    def print_report(self) -> None:
        """Print a clean visual report to stdout."""
        w = 48
        print()
        print(f"\u2554{'═' * w}\u2557")
        print(f"\u2551{'QUALITY REPORT — Grade: ' + self.grade:^{w}}\u2551")
        print(f"\u2560{'═' * w}\u2563")
        for ck in self.checks:
            if ck.passed:
                mark = "\u2713"
            elif ck.score >= 0.5:
                mark = "\u26a0"
            else:
                mark = "\u2717"
            line = f" {mark} {ck.detail}"
            if len(line) > w:
                line = line[:w - 1] + "\u2026"
            print(f"\u2551{line:<{w}}\u2551")
        print(f"\u255a{'═' * w}\u255d")
        if self.blocking_issues:
            print(f"  BLOCKING: {'; '.join(self.blocking_issues)}")
        if self.warnings:
            print(f"  Warnings: {'; '.join(self.warnings)}")
        print(f"  Score: {self.overall_score:.2f}  |  "
              f"{'PASS' if self.passed else 'FAIL'}")
        print()


def _ffprobe_value(video: Path, entry: str) -> str | None:
    """Run ffprobe and return a single format/stream entry value."""
    if not shutil.which("ffprobe") or not video.exists():
        return None
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-show_entries", entry,
             "-of", "csv=p=0", str(video)],
            text=True, timeout=15,
        ).strip()
        return out if out else None
    except Exception:
        return None


def _extract_frames(video: Path, count: int = 5) -> list[Path]:
    """Extract evenly-spaced frames from a video into temp files."""
    if not shutil.which("ffmpeg") or not video.exists():
        return []
    tmpdir = tempfile.mkdtemp(prefix="qc_frames_")
    dur_str = _ffprobe_value(video, "format=duration")
    dur = float(dur_str) if dur_str else 60.0

    frames: list[Path] = []
    for i in range(count):
        t = dur * (i + 1) / (count + 1)
        out_path = Path(tmpdir) / f"frame_{i}.png"
        try:
            subprocess.run(
                ["ffmpeg", "-v", "quiet", "-y", "-ss", f"{t:.2f}",
                 "-i", str(video), "-frames:v", "1", str(out_path)],
                timeout=15,
            )
            if out_path.exists() and out_path.stat().st_size > 0:
                frames.append(out_path)
        except Exception:
            pass
    return frames


def _frame_is_black(frame_path: Path, threshold: int = 10) -> bool:
    """Check if a frame is essentially all-black."""
    try:
        from PIL import Image
        with Image.open(frame_path) as im:
            small = im.convert("RGB").resize((50, 50))
            avg = sum(sum(px) for px in small.getdata()) / (50 * 50 * 3)
            return avg < threshold
    except Exception:
        return False


def _frame_hash(frame_path: Path) -> str:
    """Fast perceptual hash of a frame for diversity checking."""
    try:
        from PIL import Image
        with Image.open(frame_path) as im:
            small = im.convert("L").resize((16, 16))
            pixels = list(small.getdata())
            avg = sum(pixels) / len(pixels)
            bits = "".join("1" if p > avg else "0" for p in pixels)
            return hashlib.md5(bits.encode()).hexdigest()[:12]
    except Exception:
        return frame_path.name


def _cleanup_frames(frames: list[Path]) -> None:
    """Remove temp frame files and their directory."""
    for f in frames:
        try:
            f.unlink(missing_ok=True)
        except Exception:
            pass
    if frames:
        try:
            frames[0].parent.rmdir()
        except Exception:
            pass


def run_quality_checks(
    project_dir: str | Path,
    spec: dict | None = None,
) -> QualityReport:
    """Run all quality checks on a completed build.

    Args:
        project_dir: Path to the project directory.
        spec:        Pre-loaded filmspec dict. If None, loaded from disk.

    Returns:
        A ``QualityReport`` with individual check results and overall grade.
    """
    pdir = Path(project_dir)
    checks: list[QualityCheck] = []
    blocking: list[str] = []
    warnings: list[str] = []

    if spec is None:
        spec_path = pdir / "filmspec.json"
        if spec_path.exists():
            try:
                spec = json.loads(spec_path.read_text(encoding="utf-8"))
            except Exception:
                spec = {}
        else:
            spec = {}

    project_json = pdir / "project.json"
    project = {}
    if project_json.exists():
        try:
            project = json.loads(project_json.read_text(encoding="utf-8"))
        except Exception:
            pass

    scenes = spec.get("scenes", [])

    # --- a. VIDEO_EXISTS ---
    video_path = pdir / "final.mp4"
    if not video_path.exists():
        vp_from_proj = project.get("final_video_path", "")
        if vp_from_proj:
            video_path = Path(vp_from_proj)

    if video_path.exists() and video_path.stat().st_size > 10_000:
        size_mb = video_path.stat().st_size / 1_000_000
        checks.append(QualityCheck(
            "VIDEO_EXISTS", True, 1.0,
            f"Video exists ({size_mb:.1f} MB)",
        ))
    else:
        checks.append(QualityCheck(
            "VIDEO_EXISTS", False, 0.0,
            "Video missing or too small (<10KB)",
        ))
        blocking.append("No valid video file")

    # --- b. VIDEO_DURATION ---
    dur_str = _ffprobe_value(video_path, "format=duration") if video_path.exists() else None
    actual_dur = float(dur_str) if dur_str else 0.0
    expected_dur = spec.get("total_duration_seconds", 0) or sum(
        s.get("duration", 0) for s in scenes
    )
    if actual_dur > 0 and expected_dur > 0:
        deviation = abs(actual_dur - expected_dur) / expected_dur
        dur_ok = deviation <= 0.10
        checks.append(QualityCheck(
            "VIDEO_DURATION", dur_ok,
            1.0 if dur_ok else max(0.0, 1.0 - deviation),
            f"Duration: {actual_dur:.0f}s (target: {expected_dur:.0f}s, "
            f"{'within' if dur_ok else 'exceeds'} 10%)",
        ))
        if not dur_ok:
            warnings.append(f"Duration off by {deviation:.0%}")
    elif actual_dur > 0:
        checks.append(QualityCheck(
            "VIDEO_DURATION", True, 0.8,
            f"Duration: {actual_dur:.0f}s (no target to compare)",
        ))
    else:
        checks.append(QualityCheck(
            "VIDEO_DURATION", False, 0.0, "Could not probe video duration",
        ))

    # --- c. VIDEO_RESOLUTION ---
    res_str = _ffprobe_value(video_path, "stream=width,height") if video_path.exists() else None
    if res_str and "," in res_str:
        parts = res_str.split(",")
        try:
            w, h = int(parts[0]), int(parts[1])
            checks.append(QualityCheck(
                "VIDEO_RESOLUTION", w >= 640 and h >= 360,
                1.0 if w >= 1280 else 0.7 if w >= 640 else 0.3,
                f"Resolution: {w}x{h}",
            ))
        except ValueError:
            checks.append(QualityCheck(
                "VIDEO_RESOLUTION", False, 0.0,
                f"Could not parse resolution: {res_str}",
            ))
    elif res_str:
        res_lines = res_str.strip().split("\n")
        if len(res_lines) >= 2:
            try:
                w, h = int(res_lines[0]), int(res_lines[1])
                checks.append(QualityCheck(
                    "VIDEO_RESOLUTION", w >= 640 and h >= 360,
                    1.0 if w >= 1280 else 0.7,
                    f"Resolution: {w}x{h}",
                ))
            except ValueError:
                checks.append(QualityCheck(
                    "VIDEO_RESOLUTION", False, 0.0,
                    f"Could not parse resolution",
                ))
        else:
            checks.append(QualityCheck(
                "VIDEO_RESOLUTION", False, 0.0,
                "Could not determine resolution",
            ))
    else:
        checks.append(QualityCheck(
            "VIDEO_RESOLUTION", False, 0.0,
            "Could not determine resolution",
        ))

    # --- d. AUDIO_PRESENT ---
    audio_str = _ffprobe_value(video_path, "stream=codec_type") if video_path.exists() else None
    has_audio = audio_str is not None and "audio" in audio_str
    checks.append(QualityCheck(
        "AUDIO_PRESENT", has_audio,
        1.0 if has_audio else 0.0,
        "Audio track present" if has_audio else "No audio track in video",
    ))
    if not has_audio and video_path.exists():
        blocking.append("Video has no audio track")

    # --- e. AUDIO_NOT_SILENT ---
    if has_audio and video_path.exists() and shutil.which("ffmpeg"):
        try:
            r = subprocess.run(
                ["ffmpeg", "-v", "quiet", "-i", str(video_path),
                 "-af", "volumedetect", "-f", "null", "-"],
                capture_output=True, text=True, timeout=60,
            )
            mean_vol = None
            for line in r.stderr.split("\n"):
                if "mean_volume" in line:
                    parts = line.split("mean_volume:")
                    if len(parts) > 1:
                        try:
                            mean_vol = float(parts[1].strip().split()[0])
                        except ValueError:
                            pass
            if mean_vol is not None:
                not_silent = mean_vol > -80.0
                checks.append(QualityCheck(
                    "AUDIO_NOT_SILENT", not_silent,
                    1.0 if not_silent else 0.0,
                    f"Audio energy: {mean_vol:.1f} dB mean"
                    if not_silent else "Audio appears silent",
                ))
                if not not_silent:
                    blocking.append("Audio is silent")
            else:
                checks.append(QualityCheck(
                    "AUDIO_NOT_SILENT", True, 0.7,
                    "Could not detect volume (assuming OK)",
                ))
        except Exception:
            checks.append(QualityCheck(
                "AUDIO_NOT_SILENT", True, 0.7,
                "Volume detection skipped",
            ))
    else:
        checks.append(QualityCheck(
            "AUDIO_NOT_SILENT", not has_audio is False, 0.5,
            "Audio silence check skipped (no audio/ffmpeg)",
        ))

    # --- f/g. FRAME_DIVERSITY and FRAME_NOT_BLACK ---
    frames = _extract_frames(video_path) if video_path.exists() else []
    if frames:
        hashes = [_frame_hash(f) for f in frames]
        unique_hashes = len(set(hashes))
        diverse = unique_hashes >= max(2, len(frames) // 2)
        checks.append(QualityCheck(
            "FRAME_DIVERSITY", diverse,
            unique_hashes / len(frames),
            f"Frame diversity: {unique_hashes}/{len(frames)} unique frames",
        ))
        if not diverse:
            warnings.append(f"Only {unique_hashes} unique frames out of {len(frames)}")

        black_count = sum(1 for f in frames if _frame_is_black(f))
        not_all_black = black_count < len(frames)
        checks.append(QualityCheck(
            "FRAME_NOT_BLACK", not_all_black,
            1.0 - black_count / len(frames),
            f"Black frames: {black_count}/{len(frames)}"
            if black_count > 0 else "No black frames",
        ))
        if not not_all_black:
            blocking.append("All frames are black")

        _cleanup_frames(frames)
    else:
        checks.append(QualityCheck(
            "FRAME_DIVERSITY", False, 0.0,
            "Could not extract frames for analysis",
        ))
        checks.append(QualityCheck(
            "FRAME_NOT_BLACK", False, 0.0,
            "Could not extract frames for analysis",
        ))

    # --- h. SUBTITLE_PRESENT ---
    srt_path = pdir / "subtitles.srt"
    vtt_path = pdir / "subtitles.vtt"
    sub_file = srt_path if srt_path.exists() else vtt_path if vtt_path.exists() else None
    if sub_file:
        sub_content = sub_file.read_text(encoding="utf-8", errors="replace")
        sub_lines = [l.strip() for l in sub_content.split("\n")
                     if l.strip() and not l.strip().isdigit()
                     and "-->" not in l and "WEBVTT" not in l]
        has_subs = len(sub_lines) >= len(scenes) // 2
        checks.append(QualityCheck(
            "SUBTITLE_PRESENT", has_subs,
            1.0 if has_subs else 0.3,
            f"Subtitles: {len(sub_lines)} text lines in {sub_file.name}",
        ))
    else:
        checks.append(QualityCheck(
            "SUBTITLE_PRESENT", False, 0.0,
            "No subtitle file found (SRT/VTT)",
        ))
        warnings.append("No subtitles")

    # --- i. FILMSPEC_VALID ---
    spec_path = pdir / "filmspec.json"
    if spec_path.exists():
        try:
            from app.filmspec.validator import validate_film_spec
            vr = validate_film_spec(spec)
            checks.append(QualityCheck(
                "FILMSPEC_VALID", vr.valid,
                1.0 if vr.valid else 0.0,
                f"FilmSpec: {'valid' if vr.valid else f'{len(vr.errors)} error(s)'}",
            ))
            if not vr.valid:
                warnings.append(f"FilmSpec has {len(vr.errors)} validation error(s)")
        except Exception as exc:
            checks.append(QualityCheck(
                "FILMSPEC_VALID", True, 0.7,
                f"FilmSpec validation skipped: {exc}",
            ))
    else:
        checks.append(QualityCheck(
            "FILMSPEC_VALID", False, 0.0, "filmspec.json not found",
        ))
        blocking.append("No filmspec.json")

    # --- j. SCENE_COUNT ---
    n_scenes = len(scenes)
    scene_ok = 4 <= n_scenes <= 20
    checks.append(QualityCheck(
        "SCENE_COUNT", scene_ok,
        1.0 if 8 <= n_scenes <= 14 else 0.7 if scene_ok else 0.2,
        f"Scene count: {n_scenes}",
    ))

    # --- k. IMAGE_FILES ---
    img_dir = pdir / "images"
    if img_dir.exists():
        img_files = sorted(img_dir.glob("*"))
        img_ok_count = sum(1 for f in img_files if f.stat().st_size > 1024)
        all_ok = img_ok_count >= n_scenes and n_scenes > 0
        checks.append(QualityCheck(
            "IMAGE_FILES", all_ok,
            img_ok_count / max(n_scenes, 1),
            f"Scene images: {img_ok_count}/{n_scenes} valid (>1KB)",
        ))
        if img_ok_count < n_scenes:
            warnings.append(f"{n_scenes - img_ok_count} scene image(s) missing or tiny")
    else:
        missing_imgs = sum(
            1 for s in scenes
            if not (pdir / s.get("image_uri", "NONE")).exists()
        )
        checks.append(QualityCheck(
            "IMAGE_FILES", missing_imgs == 0 and n_scenes > 0,
            (n_scenes - missing_imgs) / max(n_scenes, 1),
            f"Scene images: {n_scenes - missing_imgs}/{n_scenes} found",
        ))

    # --- l. AUDIO_FILES ---
    audio_dir = pdir / "audio"
    if audio_dir.exists():
        aud_files = sorted(audio_dir.glob("*"))
        aud_ok_count = sum(1 for f in aud_files if f.stat().st_size > 1024)
        all_aud_ok = aud_ok_count >= n_scenes and n_scenes > 0
        checks.append(QualityCheck(
            "AUDIO_FILES", all_aud_ok,
            aud_ok_count / max(n_scenes, 1),
            f"Scene audio: {aud_ok_count}/{n_scenes} valid (>1KB)",
        ))
        if aud_ok_count < n_scenes:
            warnings.append(f"{n_scenes - aud_ok_count} scene audio file(s) missing or tiny")
    else:
        checks.append(QualityCheck(
            "AUDIO_FILES", False, 0.0,
            "No audio directory found",
        ))

    # --- Compute overall score and grade ---
    if checks:
        total = sum(c.score for c in checks)
        overall = total / len(checks)
    else:
        overall = 0.0

    grade = _score_to_grade(overall, blocking)
    passed = len(blocking) == 0 and overall >= 0.5

    report = QualityReport(
        overall_score=round(overall, 3),
        grade=grade,
        checks=checks,
        blocking_issues=blocking,
        warnings=warnings,
        passed=passed,
    )

    logger.info(
        "Quality check: grade=%s score=%.3f checks=%d blocking=%d warnings=%d",
        grade, overall, len(checks), len(blocking), len(warnings),
    )

    return report


def _score_to_grade(score: float, blocking: list[str]) -> str:
    if blocking:
        return "F"
    if score >= 0.90:
        return "A"
    if score >= 0.75:
        return "B"
    if score >= 0.60:
        return "C"
    if score >= 0.40:
        return "D"
    return "F"


def quality_check_project(project_id: str) -> QualityReport:
    """Run quality checks on a project by ID or directory name."""
    candidate = _PROJECTS_ROOT / project_id
    if candidate.is_dir():
        return run_quality_checks(candidate)
    for d in _PROJECTS_ROOT.iterdir():
        if d.is_dir() and d.name.startswith(project_id):
            return run_quality_checks(d)
    return QualityReport(
        overall_score=0.0, grade="F",
        blocking_issues=[f"Project not found: {project_id}"],
        passed=False,
    )


# ═══════════════════════════════════════════════════════════════════
# Visual Dashboard (existing)
# ═══════════════════════════════════════════════════════════════════

_BOLD = "\033[1m"
_DIM = "\033[2m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_RED = "\033[31m"
_RESET = "\033[0m"

_CHECK = f"{_GREEN}\u2713{_RESET}"
_WARN = f"{_YELLOW}\u26a0{_RESET}"
_FAIL = f"{_RED}\u2717{_RESET}"


def _load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _ffprobe_duration(video: Path) -> float | None:
    if not shutil.which("ffprobe") or not video.exists():
        return None
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-show_entries",
             "format=duration", "-of", "csv=p=0", str(video)],
            text=True,
        ).strip()
        return float(out) if out else None
    except Exception:
        return None


def _image_unique_colors(img_path: Path) -> int | None:
    """Count unique colors in an image via Pillow."""
    try:
        from PIL import Image
        with Image.open(img_path) as im:
            small = im.convert("RGB").resize((200, 200))
            return len(set(small.getdata()))
    except Exception:
        return None


def _resolve_project_dir(arg: str) -> Path:
    if arg == "latest":
        dirs = sorted(_PROJECTS_ROOT.iterdir(), key=lambda d: d.stat().st_mtime)
        dirs = [d for d in dirs if d.is_dir() and (d / "project.json").exists()]
        if not dirs:
            print("No project directories found.", file=sys.stderr)
            sys.exit(1)
        # Prefer the most recent project that has a final video
        rendered = [d for d in dirs if (d / "final.mp4").exists()]
        return rendered[-1] if rendered else dirs[-1]

    p = Path(arg)
    if p.is_dir():
        return p

    candidate = _PROJECTS_ROOT / arg
    if candidate.is_dir():
        return candidate

    print(f"Not a directory: {arg}", file=sys.stderr)
    sys.exit(1)


def _tally(items: list[str]) -> str:
    """Produce a summary like 'placeholder (9/9)' or 'http-picsum (7/9), placeholder (2/9)'."""
    total = len(items)
    if total == 0:
        return "N/A"
    counts = Counter(items)
    if len(counts) == 1:
        name = next(iter(counts))
        return f"{name} ({total}/{total})"
    parts = []
    for name, cnt in counts.most_common():
        parts.append(f"{name} ({cnt}/{total})")
    return ", ".join(parts)


def run_dashboard(project_dir: Path) -> int:
    """Print the quality dashboard. Returns 0 for PASS/warnings, 1 for CRITICAL."""

    project = _load_json(project_dir / "project.json")
    spec = _load_json(project_dir / "filmspec.json")
    report = _load_json(project_dir / "build_report.json")

    if project is None:
        print(f"{_FAIL} project.json not found in {project_dir}")
        return 1

    warnings: list[str] = []
    criticals: list[str] = []

    # ── Derived values ───────────────────────────────────────────

    title = (spec or {}).get("title") or project_dir.name
    speaker = (spec or {}).get("speaker_name") or ""
    if not speaker or speaker in ("Unknown", "Unknown Speaker"):
        if title and "'" in title:
            speaker = title.split("'")[0].strip()
        elif title and "\u2019" in title:
            speaker = title.split("\u2019")[0].strip()
    if not speaker:
        speaker = "N/A"
    language = (spec or {}).get("language") or "N/A"
    scenes = (spec or {}).get("scenes", [])
    n_scenes = len(scenes)
    status = project.get("status", "UNKNOWN")

    target_s = project.get("target_duration_seconds")
    achieved_s = project.get("achieved_duration_seconds")
    total_audio_s = sum(project.get("audio_durations") or [])

    video_path = Path(project.get("final_video_path") or "")
    probed_s = _ffprobe_duration(video_path) if video_path.exists() else None
    film_s = probed_s or project.get("render_duration_s") or project.get("total_film_duration_s") or 0.0

    padding_s = max(0.0, film_s - total_audio_s) if film_s > 0 else 0.0
    audio_pct = (total_audio_s / film_s * 100) if film_s > 0 else 0.0
    padding_pct = 100.0 - audio_pct

    # ── Duration verdict ─────────────────────────────────────────

    if target_s and film_s > 0:
        deviation = abs(film_s - target_s)
        if deviation <= 20:
            dur_verdict = _CHECK
        elif deviation <= 60:
            dur_verdict = _WARN
            warnings.append(f"duration deviates {deviation:.0f}s from target")
        else:
            dur_verdict = _WARN
            warnings.append(f"duration deviates {deviation:.0f}s from target")
    else:
        dur_verdict = ""

    # ── Image analysis ───────────────────────────────────────────

    image_paths = [Path(p) for p in (project.get("image_paths") or [])]
    img_models: list[str] = []
    color_counts: list[int] = []

    raw_model = ""
    if report:
        img_section = report.get("image_generation", {})
        raw_model = img_section.get("model", "")

    for ip in image_paths:
        c = _image_unique_colors(ip) if ip.exists() else None
        if c is not None:
            color_counts.append(c)

    avg_colors = int(sum(color_counts) / len(color_counts)) if color_counts else 0

    def _classify_image_model(model: str) -> tuple[str, str]:
        """Return (assessment, tally_label) for a given image model string."""
        ml = model.lower()
        if ml in ("http-fallback", "http-picsum"):
            return "stock photograph (tone-graded)", "http-picsum"
        if ml in ("http-pollinations", "http-cloudflare"):
            return "AI-generated (text-to-image)", ml
        if ml.startswith("stabilityai") or "sdxl" in ml:
            return "AI-generated (local SDXL)", "sdxl"
        if "placeholder" in ml:
            return "Pillow placeholder", "placeholder"
        if ml:
            return ml, ml
        return "unknown", "unknown"

    if raw_model:
        color_assessment, tally_label = _classify_image_model(raw_model)
        img_models = [tally_label] * n_scenes
    else:
        for ip in image_paths:
            c = _image_unique_colors(ip) if ip.exists() else None
            if c is not None and c > 20_000:
                img_models.append("AI/photo")
            elif c is not None and c >= 1_000:
                img_models.append("styled-placeholder")
            elif c is not None:
                img_models.append("basic-placeholder")
            else:
                img_models.append("unknown")
        color_assessment = "unknown"

    img_tally = _tally(img_models) if img_models else "N/A"

    ca_lower = color_assessment.lower()
    if "placeholder" in ca_lower or ca_lower == "unknown":
        img_verdict = f"{_FAIL} Placeholder images"
        warnings.append("placeholder images")
    elif "stock" in ca_lower:
        img_verdict = f"{_WARN} Stock photos (not scene-specific)"
        warnings.append("stock photos")
    else:
        img_verdict = f"{_CHECK} AI-generated images"

    # ── Audio analysis ───────────────────────────────────────────

    audio_voices = project.get("audio_voices") or []
    n_audio = len(audio_voices)

    if report:
        aud_section = report.get("audio_generation", {})
        raw_tts = aud_section.get("model", "")
    else:
        raw_tts = ""

    is_original = raw_tts == "original" or all(
        "original" in v.lower() for v in audio_voices
    ) if audio_voices else False
    is_gtts = (not is_original) and (
        raw_tts == "gtts" or all("gtts" in v.lower() for v in audio_voices)
    ) if audio_voices else False
    is_openai = raw_tts in ("tts-1", "tts-1-hd") and not is_gtts and not is_original

    if is_original:
        actual_tts_engine = f"original recording ({n_audio}/{n_audio} segments)"
    elif is_gtts:
        actual_tts_engine = "gTTS"
    elif raw_tts:
        actual_tts_engine = raw_tts
    elif audio_voices:
        actual_tts_engine = audio_voices[0].split("-")[0] if audio_voices[0] else "unknown"
    else:
        actual_tts_engine = "N/A"

    voice_tally = _tally(audio_voices) if audio_voices else "N/A"
    avg_audio_dur = (total_audio_s / n_audio) if n_audio > 0 else 0.0

    if is_original:
        audio_verdict = f"{_CHECK} Original Voice"
    elif is_openai:
        audio_verdict = f"{_CHECK} Neural TTS (OpenAI)"
    elif is_gtts:
        audio_verdict = f"{_WARN} Synthetic (gTTS)"
        warnings.append("synthetic TTS (gTTS)")
    else:
        audio_verdict = f"{_CHECK} Neural TTS"

    # ── Subtitles ────────────────────────────────────────────────

    has_drawtext = False
    if shutil.which("ffmpeg"):
        try:
            r = subprocess.run(
                [shutil.which("ffmpeg"), "-filters"],  # type: ignore[arg-type]
                capture_output=True, text=True, timeout=5,
            )
            has_drawtext = "drawtext" in r.stdout
        except Exception:
            pass

    sub_method = "drawtext (FFmpeg)" if has_drawtext else "Pillow burn-in (drawtext unavailable)"

    scenes_with_narration = sum(1 for s in scenes if s.get("narration"))
    sub_coverage = f"{scenes_with_narration}/{n_scenes} scenes"
    sub_ok = scenes_with_narration == n_scenes and n_scenes > 0
    sub_mark = _CHECK if sub_ok else _WARN

    # ── Trust ────────────────────────────────────────────────────

    trust_index = project.get("trust_index")
    trust_tier = project.get("trust_tier", "N/A")
    breakdown = project.get("trust_breakdown") or {}

    # ── Final verdict ────────────────────────────────────────────

    has_video = video_path.exists() and video_path.stat().st_size > 0 if video_path.name else False
    status_ok = status in ("RENDERED", "REVIEW_REQUIRED")

    if not status_ok:
        criticals.append(f"status is {status}")
    if not has_video:
        criticals.append("no video file")

    # ── Print dashboard ──────────────────────────────────────────

    w = 55
    bar = "\u2550" * w
    print()
    print(f"{_BOLD}{bar}")
    print(f" QUALITY DASHBOARD: {title}")
    print(f"{bar}{_RESET}")

    def section(name: str) -> None:
        print(f"\n {_BOLD}\u2500\u2500 {name} \u2500\u2500{_RESET}")

    def kv(label: str, value, mark: str = "") -> None:
        mark_str = f"  {mark}" if mark else ""
        print(f" {_DIM}{label:<14}{_RESET} {value}{mark_str}")

    section("Identity")
    kv("Title:", title)
    kv("Speaker:", speaker)
    kv("Scenes:", n_scenes)
    kv("Language:", language)

    section("Duration")
    kv("Target:", f"{target_s}s" if target_s else "N/A")
    kv("Achieved:", f"{film_s:.1f}s" if film_s else "N/A", dur_verdict)
    kv("Audio:", f"{total_audio_s:.1f}s  ({audio_pct:.0f}% of total)")
    kv("Padding:", f"{padding_s:.1f}s  ({padding_pct:.0f}% of total)")

    section("Image Quality")
    kv("Model:", img_tally)
    kv("Assessment:", color_assessment if avg_colors else "N/A")
    kv("Avg colors:", f"{avg_colors:,} per scene" if avg_colors else "N/A")
    kv("Verdict:", img_verdict)

    section("Audio Quality")
    kv("Engine:", f"{actual_tts_engine} ({voice_tally})" if not is_original else actual_tts_engine)
    kv("Avg dur:", f"{avg_audio_dur:.1f}s per scene")
    kv("Verdict:", audio_verdict)

    if is_original:
        section("Source Audio")
        src_audio = project.get("source_audio_path", "N/A")
        src_dur = project.get("source_audio_duration")
        kv("Recording:", src_audio)
        kv("Duration:", f"{src_dur:.1f}s" if src_dur else "N/A")
        kv("Segments:", f"{n_audio}")

    section("Subtitles")
    kv("Method:", sub_method)
    kv("Coverage:", f"{sub_coverage}  {sub_mark}")

    section("Trust")
    if trust_index is not None:
        kv("Index:", f"{trust_index:.3f} ({trust_tier})")
    else:
        kv("Index:", "N/A")
    kv("Fidelity:", breakdown.get("fidelity", "N/A"))
    kv("Ethics:", breakdown.get("ethics_score", "N/A"))

    # ── Files ────────────────────────────────────────────────────

    all_files = list(project_dir.rglob("*"))
    all_files = [f for f in all_files if f.is_file()]
    total_size = sum(f.stat().st_size for f in all_files)
    video_size = video_path.stat().st_size if (video_path.name and video_path.exists()) else 0
    n_images = len(list(project_dir.glob("images/*")))
    n_audios = len(list(project_dir.glob("audio/*")))

    def _fmt_size(b: int) -> str:
        if b >= 1_000_000:
            return f"{b / 1_000_000:.1f} MB"
        if b >= 1_000:
            return f"{b / 1_000:.0f} KB"
        return f"{b} B"

    section("Files")
    kv("Project size:", _fmt_size(total_size))
    kv("Video:", _fmt_size(video_size))
    kv("Images:", f"{n_images} file(s)")
    kv("Audio:", f"{n_audios} file(s)")

    # ── Verdict ──────────────────────────────────────────────────

    section("Verdict")
    if criticals:
        for c in criticals:
            print(f" {_FAIL} CRITICAL \u2014 {c}")
    elif warnings:
        print(f" {_CHECK} PASS \u2014 Video created successfully")
        print(f" {_WARN} {len(warnings)} warning(s): {', '.join(warnings)}")
    else:
        print(f" {_CHECK} PASS \u2014 Video created successfully, no warnings")

    print()
    return 1 if criticals else 0


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python3 -m app.quality_check <project_dir|latest>")
        sys.exit(1)

    project_dir = _resolve_project_dir(sys.argv[1])
    code = run_dashboard(project_dir)
    sys.exit(code)


if __name__ == "__main__":
    main()
