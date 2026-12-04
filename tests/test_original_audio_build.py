"""Integration tests for the original-audio build pipeline.

Verifies that the orchestrator correctly uses a pre-recorded audio file
instead of TTS, and that the TTS fallback still works when no audio is
provided.

Run::

    pytest tests/test_original_audio_build.py -v
    pytest tests/test_original_audio_build.py -v -k test_build_with_original_audio
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

_HAS_FFMPEG = shutil.which("ffmpeg") is not None
_HAS_FFPROBE = shutil.which("ffprobe") is not None
_SKIP = not (_HAS_FFMPEG and _HAS_FFPROBE)
_REASON = "ffmpeg/ffprobe required"

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_TEST1_PATH = _PROJECT_ROOT / "app" / "data" / "transcripts" / "test1.txt"
_RECORDING_PATH = _PROJECT_ROOT / "app" / "data" / "audio" / "test1_recording.wav"


def _cleanup_project(project) -> None:
    try:
        proj_dir = project._project_dir()
        if proj_dir.exists():
            shutil.rmtree(proj_dir)
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _deactivate_kill_switch():
    from app.security.kill_switch import deactivate_kill_switch
    deactivate_kill_switch()


# ── Test 1: Build with original audio ────────────────────────────────────


@pytest.mark.slow
@pytest.mark.skipif(_SKIP, reason=_REASON)
@pytest.mark.timeout(180)
class TestBuildWithOriginalAudio:
    def test_build_with_original_audio(self) -> None:
        if not _TEST1_PATH.exists():
            pytest.skip(f"test1.txt not found at {_TEST1_PATH}")
        if not _RECORDING_PATH.exists():
            pytest.skip(f"test1_recording.wav not found at {_RECORDING_PATH}")

        from app.orchestrator.sequential_orchestrator import run_project
        from app.project.project_model import ProjectStatus

        project = run_project(
            str(_TEST1_PATH),
            audio_path=str(_RECORDING_PATH),
            speaker_name="Original Audio Test",
            source_archive="test",
            year_recorded=2024,
            language="en",
            use_llm=False,
            consent_granted=True,
            resource_override=True,
        )

        try:
            # Status
            assert project.status in (
                ProjectStatus.RENDERED,
                ProjectStatus.REVIEW_REQUIRED,
            ), f"Expected RENDERED/REVIEW_REQUIRED, got {project.status.value}"

            # Build report
            report_path = project._project_dir() / "build_report.json"
            assert report_path.exists(), "build_report.json missing"
            report = json.loads(report_path.read_text(encoding="utf-8"))

            audio_gen = report["audio_generation"]
            assert audio_gen["model"] == "original", (
                f"Expected model='original', got '{audio_gen['model']}'"
            )

            voices = audio_gen.get("voices", [])
            assert any("original-recording" in (v or "") for v in voices), (
                f"Expected 'original-recording' in voices, got {voices}"
            )

            # Source audio metadata
            assert project.source_audio_path is not None, (
                "source_audio_path should be set"
            )
            assert project.source_audio_duration is not None, (
                "source_audio_duration should be set"
            )
            assert project.source_audio_duration > 0, (
                f"source_audio_duration should be >0, got {project.source_audio_duration}"
            )

            # Final video
            assert project.final_video_path is not None
            video = Path(project.final_video_path)
            assert video.exists(), f"final.mp4 missing: {video}"
            assert video.stat().st_size > 0

        finally:
            _cleanup_project(project)


# ── Test 2: TTS fallback when no audio provided ─────────────────────────


@pytest.mark.slow
@pytest.mark.skipif(_SKIP, reason=_REASON)
@pytest.mark.timeout(180)
class TestBuildTTSFallback:
    def test_build_tts_fallback_when_no_audio(self) -> None:
        if not _TEST1_PATH.exists():
            pytest.skip(f"test1.txt not found at {_TEST1_PATH}")

        from app.orchestrator.sequential_orchestrator import run_project
        from app.project.project_model import ProjectStatus

        project = run_project(
            str(_TEST1_PATH),
            speaker_name="TTS Fallback Test",
            source_archive="test",
            year_recorded=2024,
            language="en",
            use_llm=False,
            consent_granted=True,
            resource_override=True,
            target_duration_seconds=60,
        )

        try:
            assert project.status in (
                ProjectStatus.RENDERED,
                ProjectStatus.REVIEW_REQUIRED,
            ), f"Expected RENDERED/REVIEW_REQUIRED, got {project.status.value}"

            report_path = project._project_dir() / "build_report.json"
            assert report_path.exists(), "build_report.json missing"
            report = json.loads(report_path.read_text(encoding="utf-8"))

            audio_gen = report["audio_generation"]
            assert audio_gen["model"] != "original", (
                f"Without --audio, model should not be 'original', "
                f"got '{audio_gen['model']}'"
            )
            assert audio_gen["model"] in ("gtts", "tts-1-hd"), (
                f"Expected 'gtts' or 'tts-1-hd', got '{audio_gen['model']}'"
            )

            voices = audio_gen.get("voices", [])
            assert not any("original-recording" in (v or "") for v in voices), (
                f"Should not contain 'original-recording', got {voices}"
            )

        finally:
            _cleanup_project(project)
