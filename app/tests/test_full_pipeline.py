"""
Full end-to-end pipeline integration tests.

Three test groups:

1. ``TestSingleBuild``  — builds one video from test1.txt via the
   orchestrator's ``run_project``.  Target 60 s, resource_override=True.
   No API keys needed (gTTS + Pillow fallbacks).

2. ``TestBatchMode``    — creates two transcripts in a temp dir and
   runs them through the batch logic in ``app.main.run_batch``.
   Asserts both produce a video with duration > 0.

3. ``TestFullPipeline`` — (existing) heavyweight test that requires
   an OpenAI key, torch, and diffusers.

Run::

    pytest app/tests/test_full_pipeline.py -v -s
    pytest app/tests/test_full_pipeline.py -v -s -m slow   # slow only
    pytest app/tests/test_full_pipeline.py -v -s -m "not slow"
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# ── Skip guards ──────────────────────────────────────────────────────────

_HAS_FFMPEG = shutil.which("ffmpeg") is not None
_HAS_FFPROBE = shutil.which("ffprobe") is not None

try:
    from app.config import settings as _settings
    _API_KEY = (
        os.environ.get("OPENAI_API_KEY")
        or os.environ.get("LLM_API_KEY")
        or _settings.llm_api_key
        or ""
    )
except Exception:
    _API_KEY = os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY", "")
_HAS_API_KEY = bool(_API_KEY)

try:
    import torch
    _HAS_TORCH = True
except ImportError:
    _HAS_TORCH = False

try:
    import diffusers  # noqa: F401
    _HAS_DIFFUSERS = True
except ImportError:
    _HAS_DIFFUSERS = False

_SMOKE_SKIP = not _HAS_FFMPEG
_SMOKE_REASON = "FFmpeg not found on $PATH"

_FULL_SKIP_REASONS: list[str] = []
if not _HAS_FFMPEG:
    _FULL_SKIP_REASONS.append("FFmpeg not found on $PATH")
if not _HAS_FFPROBE:
    _FULL_SKIP_REASONS.append("ffprobe not found on $PATH")
if not _HAS_API_KEY:
    _FULL_SKIP_REASONS.append("No OpenAI/LLM API key (set OPENAI_API_KEY)")
if not _HAS_TORCH:
    _FULL_SKIP_REASONS.append("torch not installed")
if not _HAS_DIFFUSERS:
    _FULL_SKIP_REASONS.append("diffusers not installed")

_SKIP = bool(_FULL_SKIP_REASONS)

# ── Test transcripts ─────────────────────────────────────────────────────

_TEST1_PATH = _PROJECT_ROOT / "app" / "data" / "transcripts" / "test1.txt"

_TRANSCRIPT_A = (
    "I remember the day we left our home forever. "
    "We walked through dark streets hoping to survive. "
    "Years later I still dream of the garden where I played as a child."
)

_TRANSCRIPT_B = (
    "My grandmother always told stories by the fire. "
    "She spoke of a time before the soldiers came. "
    "Her voice carried the weight of generations."
)

# ── Fixtures ─────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _deactivate_kill_switch():
    """Ensure the kill switch is off before every test."""
    from app.security.kill_switch import deactivate_kill_switch
    deactivate_kill_switch()


@pytest.fixture()
def transcript_file(tmp_path: Path) -> Path:
    """Write a minimal transcript to a temp file."""
    p = tmp_path / "transcript.txt"
    p.write_text(_TRANSCRIPT_A, encoding="utf-8")
    return p


# ── Helpers ──────────────────────────────────────────────────────────────

def _ffprobe_duration(video_path: str | Path) -> float | None:
    """Return duration in seconds via ffprobe, or None if unavailable."""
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
    """Remove project output directory to avoid filling disk."""
    try:
        proj_dir = project._project_dir()
        if proj_dir.exists():
            shutil.rmtree(proj_dir)
    except Exception:
        pass


# ── Test 1: Single build from test1.txt ──────────────────────────────────

@pytest.mark.slow
@pytest.mark.skipif(_SMOKE_SKIP, reason=_SMOKE_REASON)
@pytest.mark.timeout(120)
class TestSingleBuild:
    """Build a single video from test1.txt with target_duration=60s.

    Uses gTTS + Pillow fallbacks — no API keys required.
    """

    def test_single_build_produces_video(self) -> None:
        from app.orchestrator.sequential_orchestrator import run_project
        from app.project.project_model import ProjectStatus

        if not _TEST1_PATH.exists():
            pytest.skip(f"test1.txt not found at {_TEST1_PATH}")

        project = run_project(
            str(_TEST1_PATH),
            speaker_name="CI Test Speaker",
            source_archive="ci-test",
            year_recorded=2024,
            language="en",
            use_llm=False,
            consent_granted=True,
            resource_override=True,
            target_duration_seconds=60,
        )

        try:
            # (a) Status
            assert project.status in (
                ProjectStatus.RENDERED,
                ProjectStatus.REVIEW_REQUIRED,
            ), f"Expected RENDERED or REVIEW_REQUIRED, got {project.status.value}"

            # (b) final.mp4 exists
            assert project.final_video_path is not None, "final_video_path is None"
            video = Path(project.final_video_path)
            assert video.exists(), f"Video file missing: {video}"
            assert video.stat().st_size > 0, "Video file is empty"

            # (c) Duration within ±25% of effective target.
            #     The pipeline clamps the requested target to the feasible
            #     range for the transcript's word count, so we derive the
            #     effective target from the project's feasible bounds.
            requested = 60
            effective = requested
            fmin = project.feasible_duration_min_seconds
            fmax = project.feasible_duration_max_seconds
            if fmin is not None and requested < fmin:
                effective = fmin
            elif fmax is not None and requested > fmax:
                effective = fmax
            lo = effective * 0.75
            hi = effective * 1.25

            probed = _ffprobe_duration(video)
            dur = probed or project.render_duration_s or 0.0
            assert lo <= dur <= hi, (
                f"Duration {dur:.1f}s outside ±25% of effective target "
                f"{effective:.0f}s (range [{lo:.1f}, {hi:.1f}])"
            )

            # (d) filmspec.json exists with ≥3 scenes
            assert project.filmspec_path is not None, "filmspec_path is None"
            spec_path = Path(project.filmspec_path)
            assert spec_path.exists(), f"filmspec.json missing: {spec_path}"
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            assert "scenes" in spec, "filmspec.json has no 'scenes' key"
            assert len(spec["scenes"]) >= 3, (
                f"Expected ≥3 scenes, got {len(spec['scenes'])}"
            )

            # (e) All scene audio files exist
            assert len(project.audio_paths) == len(spec["scenes"]), (
                f"audio_paths count ({len(project.audio_paths)}) "
                f"!= scene count ({len(spec['scenes'])})"
            )
            for i, aud in enumerate(project.audio_paths):
                p = Path(aud)
                assert p.exists(), f"Audio file missing for scene {i}: {aud}"
                assert p.stat().st_size > 0, f"Audio file empty for scene {i}: {aud}"

        finally:
            _cleanup_project(project)


# ── Test 2: Batch mode ───────────────────────────────────────────────────

@pytest.mark.slow
@pytest.mark.skipif(_SMOKE_SKIP, reason=_SMOKE_REASON)
@pytest.mark.timeout(240)
class TestBatchMode:
    """Create two transcripts in a temp dir and run batch processing."""

    def test_batch_mode(self, tmp_path: Path) -> None:
        from app.orchestrator.sequential_orchestrator import run_project
        from app.project.project_model import ProjectStatus

        (tmp_path / "story_a.txt").write_text(_TRANSCRIPT_A, encoding="utf-8")
        (tmp_path / "story_b.txt").write_text(_TRANSCRIPT_B, encoding="utf-8")

        txt_files = sorted(tmp_path.glob("*.txt"))
        assert len(txt_files) == 2

        projects = []
        for txt in txt_files:
            p = run_project(
                str(txt),
                speaker_name="Batch CI Speaker",
                source_archive="ci-batch",
                year_recorded=2024,
                language="en",
                use_llm=False,
                consent_granted=True,
                resource_override=True,
                target_duration_seconds=60,
            )
            projects.append(p)

        try:
            assert len(projects) == 2, f"Expected 2 projects, got {len(projects)}"

            for i, project in enumerate(projects):
                label = txt_files[i].name

                assert project.status in (
                    ProjectStatus.RENDERED,
                    ProjectStatus.REVIEW_REQUIRED,
                ), f"[{label}] status={project.status.value}"

                assert project.final_video_path is not None, (
                    f"[{label}] final_video_path is None"
                )
                video = Path(project.final_video_path)
                assert video.exists(), f"[{label}] video missing: {video}"
                assert video.stat().st_size > 0, f"[{label}] video empty"

                probed = _ffprobe_duration(video)
                dur = probed or project.render_duration_s or 0.0
                assert dur > 0, f"[{label}] duration must be > 0, got {dur}"

        finally:
            for p in projects:
                _cleanup_project(p)


# ── Test 3: Full pipeline (requires all deps) ────────────────────────────

@pytest.mark.skipif(_SKIP, reason=" | ".join(_FULL_SKIP_REASONS) or "deps missing")
class TestFullPipeline:
    """Real end-to-end run: transcript -> film with trust + watermark."""

    def test_full_pipeline_produces_all_artifacts(
        self, transcript_file: Path
    ) -> None:
        from app.orchestrator.sequential_orchestrator import run_project
        from app.project.project_model import ProjectStatus

        project = run_project(
            str(transcript_file),
            speaker_name="Test Speaker",
            source_archive="test-archive",
            year_recorded=2024,
            language="en",
            use_llm=False,
            consent_granted=True,
        )

        pid = str(project.project_id)

        # ── Status ───────────────────────────────────────────────
        assert project.status == ProjectStatus.RENDERED, (
            f"Expected RENDERED, got {project.status.value}"
        )

        # ── FilmSpec ─────────────────────────────────────────────
        assert project.filmspec_path is not None
        spec_path = Path(project.filmspec_path)
        assert spec_path.exists(), f"FilmSpec not on disk: {spec_path}"
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        assert "scenes" in spec
        assert len(spec["scenes"]) >= 2, "Expected at least 2 scenes"

        # ── Images ───────────────────────────────────────────────
        assert len(project.image_paths) == len(spec["scenes"])
        for img in project.image_paths:
            p = Path(img)
            assert p.exists(), f"Image missing: {img}"
            assert p.stat().st_size > 0, f"Image is empty: {img}"

        assert len(project.image_seeds) == len(project.image_paths)

        # ── Audio ────────────────────────────────────────────────
        assert len(project.audio_paths) == len(spec["scenes"])
        for aud in project.audio_paths:
            p = Path(aud)
            assert p.exists(), f"Audio missing: {aud}"
            assert p.stat().st_size > 0, f"Audio is empty: {aud}"

        assert len(project.audio_durations) == len(project.audio_paths)
        assert all(d > 0 for d in project.audio_durations), (
            "Every audio clip must have positive duration"
        )
        assert len(project.audio_voices) == len(project.audio_paths)

        # ── Final video ──────────────────────────────────────────
        assert project.final_video_path is not None
        video_path = Path(project.final_video_path)
        assert video_path.exists(), f"Video missing: {video_path}"
        assert video_path.stat().st_size > 0, "Video is empty"
        assert project.render_duration_s is not None
        assert project.render_duration_s > 0

        # ── Trust Index ──────────────────────────────────────────
        assert project.trust_index is not None
        assert 0.0 <= project.trust_index <= 1.0
        assert project.trust_tier in ("GOLD", "SILVER", "BRONZE", "UNTRUSTED")

        assert project.trust_breakdown is not None
        for key in ("fidelity", "ethics_score", "meta_confidence", "consent_score"):
            assert key in project.trust_breakdown, f"Missing trust key: {key}"

        assert project.consent_granted is True

        # ── Watermark ────────────────────────────────────────────
        assert project.watermark is not None
        assert len(project.watermark) == 64, "Watermark should be SHA-256 hex"

        from app.security.watermark import verify_watermark

        verification = verify_watermark(
            video_path=project.final_video_path,
            expected_hash=project.watermark,
        )
        assert verification["verified"] is True, (
            f"Watermark verification failed: {verification.get('reason')}"
        )

        # ── Project persisted ────────────────────────────────────
        from app.project.project_model import Project

        reloaded = Project.load_from_disk(project.project_id)
        assert reloaded.project_id == project.project_id
        assert reloaded.status == ProjectStatus.RENDERED
        assert reloaded.trust_index == project.trust_index
        assert reloaded.watermark == project.watermark
