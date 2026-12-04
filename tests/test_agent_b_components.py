"""
Smoke tests for all Agent B component modifications.

Verifies imports, basic function signatures, and core logic
for every module Agent B modified during prompts 1–15.

Run with:
    python3 -m pytest tests/test_agent_b_components.py -v
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


# ── Helpers ──────────────────────────────────────────────────────

def _load_transcript() -> str:
    path = ROOT / "app" / "data" / "transcripts" / "synthetic_testimony.txt"
    if path.exists():
        return path.read_text()
    return (
        "My name is Ruth Feldmann. I was born in Moravia in 1931. "
        "I remember the day we were put on a train at night. It was cold. "
        "I kept my name. I survived and came to Canada."
    )


def _load_project_spec() -> dict | None:
    projects = ROOT / "app" / "data" / "projects"
    if not projects.exists():
        return None
    for d in sorted(projects.iterdir()):
        fs = d / "filmspec.json"
        if fs.exists():
            return json.loads(fs.read_text())
    return None


def _make_test_spec(n_scenes: int = 10) -> dict:
    tones = ["neutral", "fear", "grief", "despair", "survival",
             "confusion", "loss", "resilience", "reflection", "neutral"]
    scenes = []
    for i in range(n_scenes):
        scenes.append({
            "index": i,
            "id": f"scene_{i + 1:02d}",
            "narration": f"The witness describes scene {i + 1} events in detail.",
            "visual_prompt": f"Documentary visual for scene {i + 1}",
            "tone": tones[i % len(tones)],
            "duration": 15.0,
            "confidence": 0.8,
            "image_uri": f"output/scene_{i + 1:02d}.png",
            "audio_uri": f"output/scene_{i + 1:02d}.wav",
            "qa_status": "pending",
        })
    return {
        "version": "v1",
        "created_at": "2025-01-01T00:00:00Z",
        "source_archive": "vha",
        "speaker_name": "Test Speaker",
        "year_recorded": 1996,
        "language": "en",
        "consent": {"rights_granted": True},
        "qa_status": "draft",
        "scenes": scenes,
    }


# ══════════════════════════════════════════════════════════════════
# 1. FilmSpec Generator
# ══════════════════════════════════════════════════════════════════

class TestFilmSpecGenerator:
    def test_import(self):
        from app.filmspec.generator import generate_film_spec
        assert callable(generate_film_spec)

    def test_generate_mock(self):
        from app.filmspec.generator import generate_film_spec
        transcript = _load_transcript()
        spec = generate_film_spec(transcript, speaker_name="Test")
        assert "scenes" in spec
        assert len(spec["scenes"]) >= 4


# ══════════════════════════════════════════════════════════════════
# 2. Image Prompt Engineer
# ══════════════════════════════════════════════════════════════════

class TestPromptEngineer:
    def test_import(self):
        from app.image.prompt_engineer import craft_visual_prompt
        assert callable(craft_visual_prompt)

    def test_craft_prompt(self):
        from app.image.prompt_engineer import craft_visual_prompt
        result = craft_visual_prompt("We arrived at Auschwitz.", "fear", "1940s")
        assert isinstance(result, str)
        assert len(result) > 20

    def test_tone_affects_output(self):
        from app.image.prompt_engineer import craft_visual_prompt
        narr = "The children played in the yard."
        p_fear = craft_visual_prompt(narr, "fear", "1940s")
        p_hope = craft_visual_prompt(narr, "resilience", "1940s")
        assert p_fear != p_hope


# ══════════════════════════════════════════════════════════════════
# 3. Image Generator
# ══════════════════════════════════════════════════════════════════

class TestImageGenerator:
    def test_import(self):
        from app.image.generator import ImageGenerator, ImageResult
        assert callable(ImageGenerator)

    def test_generate_placeholder(self):
        from app.image.generator import ImageGenerator
        gen = ImageGenerator()
        with tempfile.TemporaryDirectory() as td:
            result = gen.generate(
                prompt="Dark street, muted tones, documentary style",
                output_dir=td,
                scene_index=0,
            )
            assert Path(result.image_path).exists()
            assert result.generation_time_ms > 0

    def test_empty_prompt_raises(self):
        from app.image.generator import ImageGenerator
        gen = ImageGenerator()
        with pytest.raises(ValueError):
            gen.generate(prompt="", output_dir="/tmp")


# ══════════════════════════════════════════════════════════════════
# 4. Video Resolution
# ══════════════════════════════════════════════════════════════════

class TestVideoResolution:
    def test_import(self):
        from app.video.resolution import (
            detect_source_resolution, choose_output_format,
            build_scale_filter, OutputFormat,
        )
        assert callable(choose_output_format)

    def test_choose_format(self):
        from app.video.resolution import choose_output_format
        fmt = choose_output_format(1920, 1080)
        assert fmt.width >= 640
        assert fmt.height >= 360


# ══════════════════════════════════════════════════════════════════
# 5. Editor Analyzer
# ══════════════════════════════════════════════════════════════════

class TestEditorAnalyzer:
    def test_import(self):
        from app.editor.analyzer import analyze_scenes, SceneProfile
        assert callable(analyze_scenes)

    def test_scene_profile_fields(self):
        from app.editor.analyzer import SceneProfile
        p = SceneProfile(scene_index=0, word_count=10, sentence_count=2)
        assert hasattr(p, "is_memory")
        assert hasattr(p, "is_reflection")
        assert hasattr(p, "dominant_tone")

    def test_analyze_returns_profiles(self):
        from app.editor.analyzer import analyze_scenes
        spec = _make_test_spec(5)
        result = analyze_scenes(spec["scenes"])
        assert hasattr(result, "profiles")
        assert len(result.profiles) == 5
        for p in result.profiles:
            assert hasattr(p, "dominant_tone")


# ══════════════════════════════════════════════════════════════════
# 6. Editor Engine
# ══════════════════════════════════════════════════════════════════

class TestEditorEngine:
    def test_import(self):
        from app.editor.engine import EditorEngine
        assert callable(EditorEngine)

    def test_create_edit_plan(self):
        from app.editor.engine import EditorEngine
        spec = _make_test_spec(8)
        engine = EditorEngine()
        plan = engine.create_edit_plan(spec["scenes"], has_video=True)
        assert plan.strategy in ("chronological", "thematic", "emotional", "documentary")
        assert len(plan.scene_edits) == 8

    def test_renderer_params(self):
        from app.editor.engine import EditorEngine
        spec = _make_test_spec(5)
        engine = EditorEngine()
        plan = engine.create_edit_plan(spec["scenes"], has_video=True)
        params = plan.to_renderer_params()
        assert len(params) == 5
        assert "zoom_intensity" in params[0]
        assert "color_temperature" in params[0]
        assert "grain_intensity" in params[0]


# ══════════════════════════════════════════════════════════════════
# 7. Edit Plan
# ══════════════════════════════════════════════════════════════════

class TestEditPlan:
    def test_import(self):
        from app.editor.edit_plan import EditPlan, SceneEdit
        assert callable(EditPlan)

    def test_scene_edit_new_fields(self):
        from app.editor.edit_plan import SceneEdit
        se = SceneEdit(
            scene_index=0, original_position=0, display_position=0,
            head_ratio=0.5, broll_style="ken_burns", transition_in="fade",
            transition_out="fade", pacing="normal", silence_before_s=0.0,
            silence_after_s=0.0, emphasis=0.5, subtitle_style="normal",
            editorial_note="test", image_direction="test",
        )
        assert hasattr(se, "zoom_intensity")
        assert hasattr(se, "color_temperature")
        assert hasattr(se, "vignette_intensity")
        assert hasattr(se, "grain_intensity")
        assert hasattr(se, "subtitle_position")

    def test_to_dict(self):
        from app.editor.edit_plan import SceneEdit
        se = SceneEdit(
            scene_index=0, original_position=0, display_position=0,
            head_ratio=0.5, broll_style="ken_burns", transition_in="fade",
            transition_out="fade", pacing="normal", silence_before_s=0.0,
            silence_after_s=0.0, emphasis=0.5, subtitle_style="normal",
            editorial_note="test", image_direction="test",
        )
        d = se.to_dict()
        assert "zoom_intensity" in d
        assert "color_temperature" in d


# ══════════════════════════════════════════════════════════════════
# 8. FilmSpec Validator
# ══════════════════════════════════════════════════════════════════

class TestFilmSpecValidator:
    def test_import(self):
        from app.filmspec.validator import (
            validate_film_spec, validate_content_quality,
            validate_full, ContentReport,
        )
        assert callable(validate_film_spec)

    def test_validate_valid_spec(self):
        from app.filmspec.validator import validate_film_spec
        spec = _make_test_spec()
        result = validate_film_spec(spec)
        assert hasattr(result, "valid") or isinstance(result, dict)

    def test_content_quality(self):
        from app.filmspec.validator import validate_content_quality
        spec = _make_test_spec()
        transcript = _load_transcript()
        report = validate_content_quality(spec, transcript)
        assert hasattr(report, "score")
        assert hasattr(report, "issues")
        assert 0.0 <= report.score <= 1.0


# ══════════════════════════════════════════════════════════════════
# 9. Hallucination Guard
# ══════════════════════════════════════════════════════════════════

class TestHallucinationGuard:
    def test_import(self):
        from app.filmspec.hallucination_guard import check_hallucinations
        assert callable(check_hallucinations)

    def test_check_returns_dict(self):
        from app.filmspec.hallucination_guard import check_hallucinations
        transcript = _load_transcript()
        spec = _make_test_spec(3)
        result = check_hallucinations(transcript, spec)
        assert isinstance(result, dict)
        assert "narration_issues" in result
        assert "visual_issues" in result
        assert "factual_issues" in result


# ══════════════════════════════════════════════════════════════════
# 10. Character Lock
# ══════════════════════════════════════════════════════════════════

class TestCharacterLock:
    def test_import(self):
        from app.filmspec.character_lock import (
            lock_visual_entities, compile_visual_prompts,
            verify_visual_consistency,
        )
        assert callable(lock_visual_entities)

    def test_lock_entities(self):
        from app.filmspec.character_lock import lock_visual_entities
        spec = _make_test_spec(5)
        spec["scenes"][0]["narration"] = "We arrived at Auschwitz. My mother was with us."
        spec["scenes"][2]["narration"] = "In Auschwitz the conditions were terrible."
        transcript = _load_transcript()
        entities = lock_visual_entities(spec, transcript)
        assert isinstance(entities, list)


# ══════════════════════════════════════════════════════════════════
# 11. Emotional Arc
# ══════════════════════════════════════════════════════════════════

class TestEmotionalArc:
    def test_import(self):
        from app.filmspec.emotional_arc import (
            analyze_emotional_arc, analyze_narrative_arc,
        )
        assert callable(analyze_emotional_arc)

    def test_narrative_arc(self):
        from app.filmspec.emotional_arc import analyze_narrative_arc
        spec = _make_test_spec(10)
        report = analyze_narrative_arc(spec)
        assert hasattr(report, "hook_strength")
        assert hasattr(report, "overall_score")
        assert hasattr(report, "suggestions")

    def test_emotional_arc_integration(self):
        from app.filmspec.emotional_arc import analyze_emotional_arc
        spec = _make_test_spec(8)
        result = analyze_emotional_arc(spec)
        assert isinstance(result, dict)
        assert "narrative_arc" in result


# ══════════════════════════════════════════════════════════════════
# 12. Scene Structurer
# ══════════════════════════════════════════════════════════════════

class TestSceneStructurer:
    def test_import(self):
        from app.agents.scene_structurer import SceneStructurer
        assert callable(SceneStructurer)

    def test_segment(self):
        from app.agents.scene_structurer import SceneStructurer
        transcript = _load_transcript()
        structurer = SceneStructurer()
        result = structurer.segment(transcript)
        scenes = result.get("scenes", [])
        assert len(scenes) >= 1
        for s in scenes:
            assert "text" in s

    def test_target_scenes(self):
        from app.agents.scene_structurer import SceneStructurer
        transcript = _load_transcript()
        structurer = SceneStructurer()
        result = structurer.segment(transcript, target_scenes=4)
        scenes = result.get("scenes", [])
        assert len(scenes) >= 1


# ══════════════════════════════════════════════════════════════════
# 13. Quality Check
# ══════════════════════════════════════════════════════════════════

class TestQualityCheck:
    def test_import(self):
        from app.quality_check import (
            quality_check_project, run_quality_checks,
            QualityCheck, QualityReport,
        )
        assert callable(quality_check_project)

    def test_report_structure(self):
        from app.quality_check import QualityReport, QualityCheck
        check = QualityCheck(name="TEST", passed=True, score=1.0, detail="ok")
        report = QualityReport(
            overall_score=0.9, grade="A",
            checks=[check], passed=True,
        )
        assert report.grade == "A"
        assert len(report.checks) == 1

    def test_quality_check_real_project(self):
        projects = ROOT / "app" / "data" / "projects"
        if not projects.exists():
            pytest.skip("No projects directory")
        dirs = [d for d in projects.iterdir() if d.is_dir() and not d.name.startswith(".")]
        if not dirs:
            pytest.skip("No project directories found")
        from app.quality_check import quality_check_project
        report = quality_check_project(dirs[0].name)
        assert report.grade in ("A", "B", "C", "D", "F")


# ══════════════════════════════════════════════════════════════════
# 14. FilmSpec Composer
# ══════════════════════════════════════════════════════════════════

class TestFilmSpecComposer:
    def test_import(self):
        from app.agents.filmspec_composer import FilmSpecComposer
        assert callable(FilmSpecComposer)

    def test_compose_from_spec(self):
        from app.agents.filmspec_composer import FilmSpecComposer
        composer = FilmSpecComposer()
        spec = _make_test_spec(10)
        result = composer.compose_from_spec(spec=spec)
        assert "scenes" in result
        assert len(result["scenes"]) <= 14

    def test_curate_merges_excess_scenes(self):
        from app.agents.filmspec_composer import FilmSpecComposer
        composer = FilmSpecComposer()
        spec = _make_test_spec(10)
        scenes = spec["scenes"]
        for s in scenes:
            s["narration"] = f"Unique narration {s['index']} with distinct content here."
        extra = []
        for i in range(6):
            extra.append({
                "index": 10 + i,
                "id": f"scene_{11 + i:02d}",
                "narration": f"Extra scene {i} narration is also distinct enough.",
                "visual_prompt": f"Extra visual {i}",
                "tone": "neutral",
                "duration": 10.0,
                "confidence": 0.5,
                "image_uri": f"output/scene_{11 + i:02d}.png",
                "audio_uri": f"output/scene_{11 + i:02d}.wav",
                "qa_status": "pending",
            })
        all_scenes = scenes + extra
        result = composer.curate_scenes(all_scenes)
        assert len(result) <= 14

    def test_verify(self):
        from app.agents.filmspec_composer import FilmSpecComposer
        composer = FilmSpecComposer()
        spec = _make_test_spec(10)
        result = composer.compose_from_spec(spec=spec)
        issues = composer.verify(result)
        assert isinstance(issues, list)

    def test_generate_title(self):
        from app.agents.filmspec_composer import FilmSpecComposer
        composer = FilmSpecComposer()
        transcript = _load_transcript()
        spec = _make_test_spec()
        title = composer.generate_title(spec, transcript)
        assert isinstance(title, str)
        assert len(title) > 0

    def test_closing_enforcement(self):
        from app.agents.filmspec_composer import FilmSpecComposer
        composer = FilmSpecComposer()
        _s = lambda n, t: {"narration": n, "tone": t, "duration": 10,
                           "visual_prompt": "v", "confidence": 0.5,
                           "image_uri": "x.png", "audio_uri": "x.wav",
                           "qa_status": "pending"}
        scenes = [
            _s("Opening.", "neutral"),
            _s("Fear scene.", "fear"),
            _s("Grief scene.", "grief"),
            _s("Reflection scene.", "reflection"),
            _s("Another fear scene.", "fear"),
            _s("Bad ending.", "despair"),
        ]
        result = composer.curate_scenes(scenes)
        assert result[-1]["tone"] in ("reflection", "resilience", "survival")


# ══════════════════════════════════════════════════════════════════
# 15. LLM Client
# ══════════════════════════════════════════════════════════════════

class TestLLMClient:
    def test_import(self):
        from app.llm.client import LLMClient, LLMResponse
        assert callable(LLMClient)

    def test_llm_response_fields(self):
        from app.llm.client import LLMResponse, TokenUsage
        r = LLMResponse(
            raw_text="test", parsed_json=None,
            token_usage=TokenUsage(), model_version="gpt-4",
        )
        assert hasattr(r, "cost_usd")
        assert hasattr(r, "latency_ms")
