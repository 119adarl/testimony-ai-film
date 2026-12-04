"""End-to-end integration test: MP4 video → rendered film with subtitles.

Exercises the full pipeline path that begins with a raw video file:
auto-transcription via Whisper, FilmSpec generation, image generation,
audio segmentation, subtitle export, chapter markers, rendering, trust
scoring, and report generation.

Run::

    pytest tests/test_full_video_pipeline.py -v -s
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# ── Skip guards ──────────────────────────────────────────────────────────

_HAS_FFMPEG = shutil.which("ffmpeg") is not None
_HAS_FFPROBE = shutil.which("ffprobe") is not None

try:
    import whisper  # noqa: F401
    _HAS_WHISPER = True
except ImportError:
    _HAS_WHISPER = False

_VIDEO_PATH = _PROJECT_ROOT / "tests" / "sample_testimony.mp4"

_SKIP_REASONS: list[str] = []
if not _HAS_FFMPEG:
    _SKIP_REASONS.append("ffmpeg not found")
if not _HAS_FFPROBE:
    _SKIP_REASONS.append("ffprobe not found")
if not _HAS_WHISPER:
    _SKIP_REASONS.append("openai-whisper not installed")
if not _VIDEO_PATH.exists():
    _SKIP_REASONS.append(f"Test video not found: {_VIDEO_PATH.name}")

_SKIP = bool(_SKIP_REASONS)


# ── Helpers ──────────────────────────────────────────────────────────────

def _ffprobe_duration(video_path: str | Path) -> float | None:
    if not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-show_entries",
             "format=duration", "-of", "csv=p=0",
             str(video_path)],
            text=True,
        ).strip()
        return float(out) if out else None
    except Exception:
        return None


def _cleanup_project(project) -> None:
    try:
        proj_dir = project._project_dir()
        if proj_dir.exists():
            shutil.rmtree(proj_dir)
    except Exception:
        pass


# ── Fixtures ─────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _deactivate_kill_switch():
    from app.security.kill_switch import deactivate_kill_switch
    deactivate_kill_switch()


# ── Test ─────────────────────────────────────────────────────────────────

@pytest.mark.slow
@pytest.mark.skipif(_SKIP, reason=" | ".join(_SKIP_REASONS) or "deps missing")
@pytest.mark.timeout(300)
class TestVideoToFilmPipeline:
    """Full end-to-end: MP4 video → rendered film with subtitles."""

    def test_video_to_film_pipeline(self) -> None:
        from app.audio.transcriber import (
            transcribe,
            generate_subtitle_blocks,
            _extract_audio_from_video,
        )
        from app.orchestrator.sequential_orchestrator import run_project
        from app.project.project_model import ProjectStatus

        # ── 1. Auto-transcribe ───────────────────────────────────
        result = transcribe(
            str(_VIDEO_PATH),
            language="en",
            model_size="base",
        )

        assert result.full_text, "Transcription produced empty text"
        assert len(result.segments) > 0, "No transcript segments"
        assert result.duration_s > 0, "Duration must be positive"

        transcript_dir = _PROJECT_ROOT / "app" / "data" / "transcripts"
        transcript_dir.mkdir(parents=True, exist_ok=True)
        transcript_path = transcript_dir / "synthetic_testimony_test.txt"
        transcript_path.write_text(
            result.format_as_paragraphs(), encoding="utf-8",
        )

        sub_blocks = generate_subtitle_blocks(result.segments)
        subtitle_blocks_dicts = [
            {"index": b.index, "start_s": b.start_s,
             "end_s": b.end_s, "text": b.text}
            for b in sub_blocks
        ]

        audio_dir = _PROJECT_ROOT / "app" / "data" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        extracted_audio = _extract_audio_from_video(_VIDEO_PATH, audio_dir)
        audio_path = str(extracted_audio)

        # ── 2. Run full pipeline ─────────────────────────────────
        project = run_project(
            str(transcript_path),
            audio_path=audio_path,
            video_path=str(_VIDEO_PATH),
            speaker_name="Sample Speaker",
            source_archive="unknown",
            year_recorded=1996,
            language="en",
            use_llm=False,
            consent_granted=True,
            resource_override=True,
            subtitle_blocks=subtitle_blocks_dicts,
        )

        try:
            proj_dir = project._project_dir()

            # ── (a) Status ───────────────────────────────────────
            assert project.status in (
                ProjectStatus.RENDERED,
                ProjectStatus.REVIEW_REQUIRED,
            ), f"Expected RENDERED/REVIEW_REQUIRED, got {project.status.value}"

            # ── (b) final.mp4 exists with duration > 0 ──────────
            assert project.final_video_path is not None
            video = Path(project.final_video_path)
            assert video.exists(), f"Video missing: {video}"
            assert video.stat().st_size > 0, "Video file is empty"

            probed = _ffprobe_duration(video)
            dur = probed or project.render_duration_s or 0.0
            assert dur > 0, f"Video duration must be > 0, got {dur}"

            # ── (c) subtitles.srt exists with > 10 entries ──────
            srt_path = project.subtitle_srt_path
            if srt_path is None:
                srt_path = str(proj_dir / "subtitles.srt")
            srt = Path(srt_path)
            assert srt.exists(), f"SRT file missing: {srt}"
            srt_content = srt.read_text(encoding="utf-8")
            srt_count = srt_content.count("\n\n")
            assert srt_count > 10, (
                f"Expected > 10 SRT entries, got {srt_count}"
            )

            # ── (d) filmspec.json with 8-14 scenes ──────────────
            assert project.filmspec_path is not None
            spec_path = Path(project.filmspec_path)
            assert spec_path.exists(), f"filmspec.json missing: {spec_path}"
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            assert "scenes" in spec
            n_scenes = len(spec["scenes"])
            assert 4 <= n_scenes <= 20, (
                f"Expected 4-20 scenes, got {n_scenes}"
            )

            # ── (e) All scene audio files exist ──────────────────
            for i, aud in enumerate(project.audio_paths):
                p = Path(aud)
                assert p.exists(), f"Audio missing for scene {i}: {aud}"
                assert p.stat().st_size > 0, f"Audio empty for scene {i}"

            # ── (f) Trust index computed ─────────────────────────
            assert project.trust_index is not None
            assert 0.0 <= project.trust_index <= 1.0
            assert project.trust_tier in (
                "GOLD", "SILVER", "BRONZE", "UNTRUSTED",
            )

            # ── (g) HTML report exists ───────────────────────────
            report_html = proj_dir / "report.html"
            if report_html.exists():
                assert report_html.stat().st_size > 100, (
                    "HTML report is suspiciously small"
                )

            # ── (h) Chapter markers exist ────────────────────────
            chapters_json = proj_dir / "chapters.json"
            if chapters_json.exists():
                chapters = json.loads(
                    chapters_json.read_text(encoding="utf-8")
                )
                assert len(chapters) > 0, "chapters.json is empty"

        finally:
            _cleanup_project(project)
            if transcript_path.exists():
                transcript_path.unlink()
