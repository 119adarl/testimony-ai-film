"""End-to-end integration test: transcript text → rendered film with TTS.

Exercises the standard pipeline path using a plain text transcript
(no audio/video input).  Uses gTTS fallback so no API keys are needed.

Run::

    pytest tests/test_transcript_only_pipeline.py -v -s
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

_SKIP = not _HAS_FFMPEG
_REASON = "ffmpeg not found"

_TEST1_PATH = _PROJECT_ROOT / "app" / "data" / "transcripts" / "test1.txt"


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
@pytest.mark.skipif(_SKIP, reason=_REASON)
@pytest.mark.timeout(300)
class TestTranscriptToFilm:
    """Transcript-only input → rendered film with TTS audio."""

    def test_transcript_to_film(self) -> None:
        if not _TEST1_PATH.exists():
            pytest.skip(f"test1.txt not found at {_TEST1_PATH}")

        from app.orchestrator.sequential_orchestrator import run_project
        from app.project.project_model import ProjectStatus

        project = run_project(
            str(_TEST1_PATH),
            speaker_name="Eva Goldstein",
            source_archive="Test Archive",
            year_recorded=2024,
            language="en",
            use_llm=False,
            consent_granted=True,
            resource_override=True,
            target_duration_seconds=60,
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
            assert video.stat().st_size > 0, "Video is empty"

            probed = _ffprobe_duration(video)
            dur = probed or project.render_duration_s or 0.0
            assert dur > 0, f"Duration must be > 0, got {dur}"

            # ── (c) filmspec.json with scenes ────────────────────
            assert project.filmspec_path is not None
            spec_path = Path(project.filmspec_path)
            assert spec_path.exists(), f"filmspec.json missing: {spec_path}"
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            assert "scenes" in spec
            n_scenes = len(spec["scenes"])
            assert n_scenes >= 3, f"Expected >= 3 scenes, got {n_scenes}"

            # ── (d) All scene audio files exist ──────────────────
            assert len(project.audio_paths) == n_scenes, (
                f"audio count ({len(project.audio_paths)}) != "
                f"scene count ({n_scenes})"
            )
            for i, aud in enumerate(project.audio_paths):
                p = Path(aud)
                assert p.exists(), f"Audio missing for scene {i}: {aud}"
                assert p.stat().st_size > 0, f"Audio empty for scene {i}"

            # ── (e) All scene image files exist ──────────────────
            assert len(project.image_paths) == n_scenes
            for i, img in enumerate(project.image_paths):
                p = Path(img)
                assert p.exists(), f"Image missing for scene {i}: {img}"

            # ── (f) Trust index computed ─────────────────────────
            assert project.trust_index is not None
            assert 0.0 <= project.trust_index <= 1.0
            assert project.trust_tier in (
                "GOLD", "SILVER", "BRONZE", "UNTRUSTED",
            )

            # ── (g) Watermark present ────────────────────────────
            assert project.watermark is not None
            assert len(project.watermark) == 64

            # ── (h) HTML report ──────────────────────────────────
            report_html = proj_dir / "report.html"
            if report_html.exists():
                assert report_html.stat().st_size > 100

            # ── (i) Build report JSON ────────────────────────────
            build_report = proj_dir / "build_report.json"
            assert build_report.exists(), "build_report.json missing"

        finally:
            _cleanup_project(project)
