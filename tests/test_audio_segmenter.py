"""Integration tests for the audio segmenter.

Tests cover proportional splitting, boundary overlap, single-scene edge
case, error handling, and the underlying boundary math.

Run::

    pytest tests/test_audio_segmenter.py -v
"""

from __future__ import annotations

import shutil
import wave
from pathlib import Path

import pytest

_HAS_FFMPEG = shutil.which("ffmpeg") is not None
_HAS_FFPROBE = shutil.which("ffprobe") is not None
_SKIP = not (_HAS_FFMPEG and _HAS_FFPROBE)
_REASON = "ffmpeg/ffprobe required"


def _make_silent_wav(path: Path, duration_s: float, sample_rate: int = 24000) -> None:
    """Write a silent mono 16-bit WAV file."""
    n_frames = int(duration_s * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / wf.getframerate()


def _make_scenes(word_counts: list[int]) -> list[dict]:
    """Build minimal scene dicts with narrations of the given word counts."""
    scenes = []
    for i, wc in enumerate(word_counts):
        narration = " ".join(f"word{j}" for j in range(wc))
        scenes.append({"index": i, "narration": narration, "tone": "neutral"})
    return scenes


# ── Tests ────────────────────────────────────────────────────────────────


@pytest.mark.skipif(_SKIP, reason=_REASON)
class TestSegmentProportionalSplit:
    def test_segment_proportional_split(self, tmp_path: Path) -> None:
        from app.audio.segmenter import segment_audio

        audio_file = tmp_path / "input.wav"
        _make_silent_wav(audio_file, 60.0)

        scenes = _make_scenes([10, 20, 30])
        out_dir = tmp_path / "segments"

        segments = segment_audio(
            audio_path=str(audio_file),
            scenes=scenes,
            output_dir=str(out_dir),
        )

        assert len(segments) == 3

        expected_durations = [10.0, 20.0, 30.0]
        for seg, expected in zip(segments, expected_durations):
            assert abs(seg.duration_s - expected) < 2.0, (
                f"Scene {seg.scene_index}: expected ~{expected}s, got {seg.duration_s}s"
            )

            clip = Path(seg.output_path)
            assert clip.exists(), f"Segment file missing: {clip}"
            assert clip.stat().st_size > 0
            assert clip.suffix == ".wav"

            dur = _wav_duration(clip)
            assert dur > 0, f"WAV has zero duration: {clip}"


@pytest.mark.skipif(_SKIP, reason=_REASON)
class TestSegmentBoundaryOverlap:
    def test_segment_boundary_overlap(self, tmp_path: Path) -> None:
        from app.audio.segmenter import segment_audio

        audio_file = tmp_path / "input.wav"
        _make_silent_wav(audio_file, 60.0)

        scenes = _make_scenes([10, 20, 30])
        out_dir = tmp_path / "segments"

        segments = segment_audio(
            audio_path=str(audio_file),
            scenes=scenes,
            output_dir=str(out_dir),
        )

        assert len(segments) == 3

        for i in range(len(segments) - 1):
            current_end = segments[i].end_s
            next_start = segments[i + 1].start_s
            overlap = current_end - next_start
            assert overlap == pytest.approx(0.6, abs=0.1), (
                f"Boundary {i}/{i + 1}: expected ~0.6s overlap "
                f"(2 × 0.3s), got {overlap:.3f}s "
                f"(end={current_end:.3f}, start={next_start:.3f})"
            )


@pytest.mark.skipif(_SKIP, reason=_REASON)
class TestSegmentSingleScene:
    def test_segment_single_scene(self, tmp_path: Path) -> None:
        from app.audio.segmenter import segment_audio

        audio_file = tmp_path / "input.wav"
        _make_silent_wav(audio_file, 30.0)

        scenes = _make_scenes([50])
        out_dir = tmp_path / "segments"

        segments = segment_audio(
            audio_path=str(audio_file),
            scenes=scenes,
            output_dir=str(out_dir),
        )

        assert len(segments) == 1
        seg = segments[0]
        assert seg.start_s == pytest.approx(0.0, abs=0.01)
        assert seg.end_s == pytest.approx(30.0, abs=0.5)
        assert seg.duration_s == pytest.approx(30.0, abs=0.5)
        assert Path(seg.output_path).exists()


class TestSegmentEmptyScenesRaises:
    def test_segment_empty_scenes_raises(self, tmp_path: Path) -> None:
        from app.audio.segmenter import segment_audio

        audio_file = tmp_path / "input.wav"
        _make_silent_wav(audio_file, 10.0)

        with pytest.raises(ValueError, match="No scenes"):
            segment_audio(
                audio_path=str(audio_file),
                scenes=[],
                output_dir=str(tmp_path / "out"),
            )


class TestSegmentMissingAudioRaises:
    def test_segment_missing_audio_raises(self, tmp_path: Path) -> None:
        from app.audio.segmenter import segment_audio

        with pytest.raises(FileNotFoundError, match="not found"):
            segment_audio(
                audio_path=str(tmp_path / "nonexistent.wav"),
                scenes=_make_scenes([10]),
                output_dir=str(tmp_path / "out"),
            )


class TestComputeBoundariesMath:
    def test_compute_boundaries_math(self) -> None:
        from app.audio.segmenter import compute_scene_boundaries

        scenes = _make_scenes([100, 200, 100])
        total_duration = 100.0

        boundaries = compute_scene_boundaries(scenes, total_duration)

        assert len(boundaries) == 3

        # Scene 0: 100/400 = 25% → raw 0–25, no left overlap (first), right +0.3
        s0_start, s0_end = boundaries[0]
        assert s0_start == pytest.approx(0.0, abs=0.01)
        assert s0_end == pytest.approx(25.3, abs=0.1)

        # Scene 1: 200/400 = 50% → raw 25–75, left −0.3, right +0.3
        s1_start, s1_end = boundaries[1]
        assert s1_start == pytest.approx(24.7, abs=0.1)
        assert s1_end == pytest.approx(75.3, abs=0.1)

        # Scene 2: 100/400 = 25% → raw 75–100, left −0.3, no right overlap (last)
        s2_start, s2_end = boundaries[2]
        assert s2_start == pytest.approx(74.7, abs=0.1)
        assert s2_end == pytest.approx(100.0, abs=0.01)
