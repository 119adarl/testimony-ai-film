"""Comprehensive tests for hybrid film pipeline components.

Covers:
  - Scene type assignment rules
  - Narration adaptation per scene_type
  - Duration planning per scene_type
  - Transition validation for hybrid films
  - Fidelity scoring with hybrid metrics
  - Provenance metadata
"""

from __future__ import annotations

import pytest
from typing import Any


# ── Test fixtures ─────────────────────────────────────────────────

SAMPLE_TRANSCRIPT = (
    "I was born in Vienna in 1930. We lived in a small apartment "
    "on Taborstrasse. I remember the smell of my mother's cooking. "
    "One morning the soldiers came. They took us to the train station. "
    "The train was dark and cold. We did not know where we were going. "
    "We arrived at Theresienstadt. After the war, I came to America. "
    "I married and had children. I still remember everything. "
    "I believe people should learn from what happened."
)


def _make_scenes(n: int = 8) -> list[dict[str, Any]]:
    """Generate test scenes with alternating scene_types."""
    types = ["talking_head", "animated", "composite", "animated",
             "talking_head", "animated", "composite", "talking_head"]
    tones = ["neutral", "fear", "grief", "despair",
             "survival", "resilience", "reflection", "reflection"]
    narrations = [
        "I was born in Vienna in 1930.",
        "We lived in a small apartment on Taborstrasse.",
        "I remember the smell of my mother's cooking.",
        "One morning the soldiers came.",
        "They took us to the train station.",
        "The train was dark and cold.",
        "We did not know where we were going.",
        "I still remember everything. I believe people should learn from what happened.",
    ]

    scenes = []
    for i in range(min(n, len(types))):
        scenes.append({
            "scene_id": f"scene_{i + 1:02d}",
            "scene_type": types[i],
            "tone": tones[i],
            "narration": narrations[i],
            "duration": 10 + i * 2,
            "confidence": 0.85,
        })
    return scenes


def _make_spec(n: int = 8) -> dict[str, Any]:
    return {
        "scenes": _make_scenes(n),
        "title": "Test Testimony",
        "speaker_name": "Test Speaker",
    }


# ── 1. Scene type assignment ──────────────────────────────────────

class TestSceneTypeAssignment:
    def test_first_scene_is_speaking(self):
        scenes = _make_scenes()
        assert scenes[0]["scene_type"] in ("composite", "talking_head")

    def test_last_scene_is_talking_head(self):
        scenes = _make_scenes()
        assert scenes[-1]["scene_type"] == "talking_head"

    def test_scene_type_distribution(self):
        scenes = _make_scenes()
        types = [s["scene_type"] for s in scenes]
        assert types.count("animated") >= 1
        assert types.count("talking_head") >= 1

    def test_all_scene_types_valid(self):
        scenes = _make_scenes()
        valid = {"talking_head", "animated", "composite", "photo"}
        for s in scenes:
            assert s["scene_type"] in valid


# ── 2. Narration adaptation ──────────────────────────────────────

class TestNarrationAdaptation:
    def test_narration_verbatim_for_talking_head(self):
        from app.agents.narration_composer import NarrationComposer

        composer = NarrationComposer()
        spec = _make_spec()
        result = composer.compose_and_apply(spec=spec, transcript=SAMPLE_TRANSCRIPT)

        for scene in result["scenes"]:
            if scene["scene_type"] == "talking_head":
                assert scene.get("narration_style") == "verbatim"

    def test_narration_condensed_for_animated(self):
        from app.agents.narration_composer import NarrationComposer

        composer = NarrationComposer()
        spec = _make_spec()
        result = composer.compose_and_apply(spec=spec, transcript=SAMPLE_TRANSCRIPT)

        for scene in result["scenes"]:
            if scene["scene_type"] == "animated":
                assert scene.get("narration_style") == "condensed"

    def test_narration_style_field_present(self):
        from app.agents.narration_composer import NarrationComposer

        composer = NarrationComposer()
        spec = _make_spec()
        result = composer.compose_and_apply(spec=spec, transcript=SAMPLE_TRANSCRIPT)

        for scene in result["scenes"]:
            assert "narration_style" in scene
            assert scene["narration_style"] in (
                "verbatim", "condensed", "transitional", "caption",
            )

    def test_photo_narration_short(self):
        from app.agents.narration_composer import NarrationComposer

        composer = NarrationComposer()
        spec = _make_spec()
        spec["scenes"][1]["scene_type"] = "photo"
        result = composer.compose_and_apply(spec=spec, transcript=SAMPLE_TRANSCRIPT)

        photo_scene = result["scenes"][1]
        assert photo_scene.get("narration_style") == "caption"
        assert len(photo_scene["narration"].split()) <= 15


# ── 3. Duration planning ─────────────────────────────────────────

class TestDurationPlanning:
    def test_animated_scene_has_hold_time(self):
        from app.agents.duration_planner import DurationPlanner

        planner = DurationPlanner()
        scenes = _make_scenes()
        result = planner.plan_hybrid(scenes=scenes)

        for i, scene in enumerate(scenes):
            if scene["scene_type"] == "animated":
                entry = result["durations"][i]
                assert entry.get("illustration_hold_s", 0) > 0

    def test_talking_head_no_hold(self):
        from app.agents.duration_planner import DurationPlanner

        planner = DurationPlanner()
        scenes = _make_scenes()
        result = planner.plan_hybrid(scenes=scenes)

        for i, scene in enumerate(scenes):
            if scene["scene_type"] == "talking_head":
                entry = result["durations"][i]
                assert entry.get("illustration_hold_s", 0) == 0

    def test_photo_scene_min_duration(self):
        from app.agents.duration_planner import DurationPlanner

        planner = DurationPlanner()
        scenes = _make_scenes()
        scenes[1]["scene_type"] = "photo"
        result = planner.plan_hybrid(scenes=scenes)

        entry = result["durations"][1]
        assert entry["estimated_duration_seconds"] >= 5.0

    def test_rhythm_pattern_check(self):
        from app.agents.duration_planner import DurationPlanner

        planner = DurationPlanner()
        scenes = _make_scenes()
        result = planner.plan_hybrid(scenes=scenes)

        assert "rhythm_flags" in result


# ── 4. Transition validation ─────────────────────────────────────

class TestTransitionValidation:
    def test_no_jarring_transitions(self):
        from app.agents.scene_transition import SceneTransitionValidator

        validator = SceneTransitionValidator()
        scenes = _make_scenes()
        result = validator.validate_hybrid(scenes=scenes)

        assert "hybrid_transitions" in result
        for t in result["hybrid_transitions"]:
            assert 0.0 <= t["score"] <= 1.0

    def test_emotional_continuity(self):
        from app.agents.scene_transition import SceneTransitionValidator

        validator = SceneTransitionValidator()
        scenes = _make_scenes()
        result = validator.validate_hybrid(scenes=scenes)

        for t in result["hybrid_transitions"]:
            assert "emotional" in t["detail"]

    def test_hybrid_hard_breaks_listed(self):
        from app.agents.scene_transition import SceneTransitionValidator

        validator = SceneTransitionValidator()
        scenes = _make_scenes()
        result = validator.validate_hybrid(scenes=scenes)

        assert "hard_breaks_hybrid" in result
        assert isinstance(result["hard_breaks_hybrid"], list)


# ── 5. Fidelity scoring ──────────────────────────────────────────

class TestFidelityScoring:
    def test_hybrid_fidelity_grade(self):
        from app.agents.fidelity_scorecard import FidelityScorecard

        fs = FidelityScorecard()
        scenes = _make_scenes()
        result = fs.audit_hybrid(scenes=scenes, transcript=SAMPLE_TRANSCRIPT)

        assert "hybrid_fidelity" in result
        assert result["hybrid_fidelity"]["grade"] in ("A", "B", "C", "D")
        assert 0.0 <= result["hybrid_fidelity"]["score"] <= 1.0

    def test_hybrid_fidelity_breakdown(self):
        from app.agents.fidelity_scorecard import FidelityScorecard

        fs = FidelityScorecard()
        scenes = _make_scenes()
        result = fs.audit_hybrid(scenes=scenes, transcript=SAMPLE_TRANSCRIPT)

        hf = result["hybrid_fidelity"]
        for key in ("footage_fidelity", "animation_fidelity",
                     "narration_fidelity", "temporal_fidelity",
                     "representation_coverage"):
            assert key in hf
            assert 0.0 <= hf[key] <= 1.0


# ── 6. Provenance metadata ───────────────────────────────────────

class TestProvenance:
    def test_provenance_metadata(self):
        from app.security.watermark import embed_hybrid_provenance

        spec = _make_spec()
        result = embed_hybrid_provenance(spec, project_id="test-001")

        assert "original_footage_ratio" in result
        assert "generated_content_ratio" in result
        assert "scene_types" in result

        for scene in spec["scenes"]:
            assert "provenance" in scene
            prov = scene["provenance"]
            assert "video_source" in prov
            assert "image_source" in prov
            assert "audio_source" in prov
            assert "narration_source" in prov

    def test_provenance_talking_head(self):
        from app.security.watermark import embed_hybrid_provenance

        spec = _make_spec()
        embed_hybrid_provenance(spec, project_id="test-002")

        for scene in spec["scenes"]:
            if scene["scene_type"] == "talking_head":
                assert scene["provenance"]["video_source"] == "original"
                assert scene["provenance"]["audio_source"] == "original_recording"

    def test_provenance_verification(self):
        from app.security.watermark import (
            embed_hybrid_provenance, verify_hybrid_provenance,
        )

        spec = _make_spec()
        embed_hybrid_provenance(spec, project_id="test-003")

        result = verify_hybrid_provenance("dummy.mp4", spec)
        assert result["verified"] is True


# ── 7. Structural critique ────────────────────────────────────────

class TestStructuralCritique:
    def test_hybrid_structural_score(self):
        from app.agents.structural_critic import StructuralCritic

        critic = StructuralCritic()
        spec = _make_spec()
        result = critic.critique_hybrid(spec=spec, transcript=SAMPLE_TRANSCRIPT)

        assert "hybrid_structural_score" in result
        assert 0.0 <= result["hybrid_structural_score"] <= 1.0

    def test_hybrid_first_scene_rule(self):
        from app.agents.structural_critic import StructuralCritic

        critic = StructuralCritic()
        spec = _make_spec()
        spec["scenes"][0]["scene_type"] = "animated"
        result = critic.critique_hybrid(spec=spec, transcript=SAMPLE_TRANSCRIPT)

        assert any(
            "HYBRID_OPENING_FAIL" in f
            for f in result.get("hybrid_findings", [])
        )


# ── 8. Tone mapping ──────────────────────────────────────────────

class TestToneMapping:
    def test_hybrid_tone_mapping(self):
        from app.agents.tone_mapper import ToneMappingAgent

        mapper = ToneMappingAgent()
        spec = _make_spec()
        mapper.map_filmspec_hybrid(spec)

        for scene in spec["scenes"]:
            tp = scene.get("tone_parameters", {})
            assert "ambient_audio" in tp
            assert "transition_mood" in tp

    def test_talking_head_uses_original_audio(self):
        from app.agents.tone_mapper import ToneMappingAgent

        mapper = ToneMappingAgent()
        spec = _make_spec()
        mapper.map_filmspec_hybrid(spec)

        for scene in spec["scenes"]:
            if scene["scene_type"] == "talking_head":
                tp = scene.get("tone_parameters", {})
                assert tp.get("use_original_audio") is True


# ── 9. Pipeline logging ──────────────────────────────────────────

class TestPipelineLogging:
    def test_pipeline_profiler(self):
        import time
        from app.pipeline_logging.system_logger import PipelineProfiler

        with PipelineProfiler(project_id="test") as profiler:
            with profiler.stage("test_stage"):
                time.sleep(0.01)

        assert "test_stage" in profiler.stage_times
        assert profiler.stage_times["test_stage"] >= 0.01

    def test_hybrid_event_logging(self):
        from app.pipeline_logging.system_logger import syslog

        entry = syslog.log_hybrid_event(
            event="scene_type_assigned",
            scene_index=0,
            scene_type="talking_head",
            reason="test",
        )
        assert entry["event"] == "scene_type_assigned"

    def test_hybrid_summary_logging(self):
        from app.pipeline_logging.system_logger import syslog

        entry = syslog.log_hybrid_summary(
            stage_times={"transcription": 1.0, "rendering": 2.0},
            scene_types={"talking_head": 3, "animated": 2},
            images_generated=2,
            images_skipped=3,
        )
        assert entry["event"] == "hybrid_build_summary"
        assert entry["bottleneck"] == "rendering"


# ── 10. Propaganda guard visual checks ────────────────────────────

class TestPropagandaGuardVisual:
    def test_aestheticized_suffering_flagged(self):
        from app.agents.propaganda_guard import PropagandaGuard

        guard = PropagandaGuard()
        scenes = [{
            "index": 0,
            "visual_prompt": "beautiful sunset over the camp with dramatic light",
            "narration": "We arrived at the camp.",
        }]
        flags = guard.check_visual_prompts(scenes=scenes)
        assert any(f["type"] == "AESTHETICIZED_SUFFERING" for f in flags)

    def test_clean_visual_passes(self):
        from app.agents.propaganda_guard import PropagandaGuard

        guard = PropagandaGuard()
        scenes = [{
            "index": 0,
            "visual_prompt": "A small apartment building on a quiet street in Vienna, 1930s",
            "narration": "We lived in a small apartment.",
        }]
        flags = guard.check_visual_prompts(scenes=scenes)
        assert len(flags) == 0
