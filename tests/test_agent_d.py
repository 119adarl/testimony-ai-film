"""Comprehensive tests for all Agent D components.

Runs without API keys, GPU, or a Celery broker.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest


# ── Fixtures ──────────────────────────────────────────────────────


@pytest.fixture
def sample_transcript() -> str:
    path = Path("app/data/transcripts/synthetic_testimony.txt")
    if path.exists():
        return path.read_text(encoding="utf-8")
    return (
        "I remember the day the soldiers came. We were so afraid, hiding "
        "in the cellar. My mother said run and don't look back. I survived "
        "but I lost everyone. Years later I am grateful to be alive. "
        "I still think about the old suitcase we carried."
    )


@pytest.fixture
def grief_scenes() -> list[dict[str, Any]]:
    return [
        {"id": "scene_01", "narration": "She died in the winter. We buried her in silence."},
        {"id": "scene_02", "narration": "I remember the day the soldiers came. We were so afraid."},
    ]


@pytest.fixture
def sample_scenes(sample_transcript: str) -> list[dict[str, Any]]:
    sentences = [s.strip() for s in sample_transcript.split(".") if s.strip()]
    scenes = []
    for i, sent in enumerate(sentences[:6]):
        scenes.append({
            "id": f"scene_{i:02d}",
            "index": i,
            "narration": sent + ".",
            "tone": "neutral",
            "duration": 15,
            "visual_prompt": "A quiet scene.",
        })
    return scenes


# ── a. Emotional Classifier ──────────────────────────────────────


class TestEmotionalClassifier:
    def test_classify_known_tone(self, grief_scenes: list[dict]) -> None:
        from app.agents.emotional_classifier import EmotionalClassifier

        classifier = EmotionalClassifier()
        result = classifier.classify(scenes=grief_scenes)
        tones = [c["dominant_tone"] for c in result["classifications"]]
        assert "grief" in tones or "fear" in tones

    def test_negation_awareness(self) -> None:
        from app.agents.emotional_classifier import EmotionalClassifier

        scenes = [{"id": "s1", "narration": "I was not afraid at all. Everything was calm."}]
        classifier = EmotionalClassifier()
        result = classifier.classify(scenes=scenes)
        classification = result["classifications"][0]
        assert classification["dominant_tone"] != "fear"

    def test_empty_text_zero_confidence(self) -> None:
        from app.agents.emotional_classifier import EmotionalClassifier

        scenes = [{"id": "s1", "narration": ""}]
        classifier = EmotionalClassifier()
        result = classifier.classify(scenes=scenes)
        assert result["classifications"][0]["tone_confidence_score"] == 0.0

    def test_tone_enum_includes_hope_and_gratitude(self) -> None:
        from app.agents.emotional_classifier import TONE_ENUM

        assert "hope" in TONE_ENUM
        assert "gratitude" in TONE_ENUM
        assert len(TONE_ENUM) == 11

    def test_secondary_tone_detection(self) -> None:
        from app.agents.emotional_classifier import EmotionalClassifier

        scenes = [{
            "id": "s1",
            "narration": (
                "I was afraid and hiding. We ran and fled from the soldiers. "
                "We survived and escaped across the border. We kept going. "
                "We endured and managed to find shelter."
            ),
        }]
        classifier = EmotionalClassifier()
        result = classifier.classify(scenes=scenes)
        c = result["classifications"][0]
        assert "secondary_tone" in c
        assert "mixed_tone" in c


# ── b. Transcript Integrity ──────────────────────────────────────


class TestTranscriptIntegrity:
    def test_verbatim_full_score(self) -> None:
        from app.agents.transcript_integrity import TranscriptIntegrityValidator

        transcript = "The sky was dark. We hid under the table."
        scenes = [
            {"id": "s1", "narration": "The sky was dark."},
            {"id": "s2", "narration": "We hid under the table."},
        ]
        validator = TranscriptIntegrityValidator()
        result = validator.validate(scenes=scenes, transcript=transcript)
        assert result["integrity_score"] == 1.0

    def test_invented_text_low_score(self) -> None:
        from app.agents.transcript_integrity import TranscriptIntegrityValidator

        transcript = "The sky was dark."
        scenes = [{"id": "s1", "narration": "Unicorns danced in the moonlight."}]
        validator = TranscriptIntegrityValidator()
        result = validator.validate(scenes=scenes, transcript=transcript)
        assert result["integrity_score"] < 0.5

    def test_mixed_partial_score(self) -> None:
        from app.agents.transcript_integrity import TranscriptIntegrityValidator

        transcript = "The sky was dark. We hid under the table."
        scenes = [
            {"id": "s1", "narration": "The sky was dark."},
            {"id": "s2", "narration": "Unicorns danced in the moonlight."},
        ]
        validator = TranscriptIntegrityValidator()
        result = validator.validate(scenes=scenes, transcript=transcript)
        assert 0.0 < result["integrity_score"] < 1.0

    def test_tolerance_modes(self) -> None:
        from app.agents.transcript_integrity import TranscriptIntegrityValidator

        transcript = "The sky was dark."
        scenes = [{"id": "s1", "narration": "The sky was dark."}]
        validator = TranscriptIntegrityValidator()
        for mode in ("strict", "normal", "relaxed"):
            result = validator.validate(scenes=scenes, transcript=transcript, tolerance=mode)
            assert result["integrity_score"] == 1.0

    def test_statistics_present(self) -> None:
        from app.agents.transcript_integrity import TranscriptIntegrityValidator

        transcript = "Word one two three."
        scenes = [{"id": "s1", "narration": "Word one two three."}]
        validator = TranscriptIntegrityValidator()
        result = validator.validate(scenes=scenes, transcript=transcript)
        assert "total_words_in_narration" in result
        assert "total_words_in_transcript" in result
        assert "coverage_ratio" in result
        assert "verbatim_ratio" in result


# ── c. Dialogue Extractor ────────────────────────────────────────


class TestDialogueExtractor:
    def test_extract_quoted_speech(self, sample_transcript: str) -> None:
        from app.agents.dialogue_extractor import DialogueExtractor

        scenes = [{"id": "s1", "narration": 'She said, "Run and hide!" We all ran.'}]
        extractor = DialogueExtractor()
        result = extractor.extract(scenes=scenes, transcript='She said, "Run and hide!" We all ran.')
        quotes = result["scene_quotes"][0]["direct_quotes"]
        assert len(quotes) >= 1

    def test_no_quotes_empty(self) -> None:
        from app.agents.dialogue_extractor import DialogueExtractor

        scenes = [{"id": "s1", "narration": "The sun was setting over the hills."}]
        extractor = DialogueExtractor()
        result = extractor.extract(
            scenes=scenes, transcript="The sun was setting over the hills.",
        )
        quotes = result["scene_quotes"][0]["direct_quotes"]
        assert len(quotes) == 0

    def test_fabricated_quotes_rejected(self) -> None:
        from app.agents.dialogue_extractor import DialogueExtractor

        transcript = "We walked through the forest."
        scenes = [{"id": "s1", "narration": '"I love pancakes!" she yelled.'}]
        extractor = DialogueExtractor()
        result = extractor.extract(scenes=scenes, transcript=transcript)
        quotes = result["scene_quotes"][0]["direct_quotes"]
        validated = [q for q in quotes if q.get("in_transcript")]
        assert len(validated) == 0

    def test_speaker_map_present(self, sample_transcript: str) -> None:
        from app.agents.dialogue_extractor import DialogueExtractor

        scenes = [{"id": "s1", "narration": 'My mother said "run and don\'t look back."'}]
        extractor = DialogueExtractor()
        result = extractor.extract(
            scenes=scenes,
            transcript='My mother said "run and don\'t look back."',
        )
        assert "speaker_map" in result

    def test_dialogue_ratio_present(self) -> None:
        from app.agents.dialogue_extractor import DialogueExtractor

        scenes = [{"id": "s1", "narration": "No dialogue here at all."}]
        extractor = DialogueExtractor()
        result = extractor.extract(scenes=scenes, transcript="No dialogue here at all.")
        assert "dialogue_ratio" in result


# ── d. Symbolic Restraint ────────────────────────────────────────


class TestSymbolicRestraint:
    def _make_plan(self, n_scenes: int, symbols: list[str | None]) -> dict:
        plans = []
        for i in range(n_scenes):
            sym = symbols[i] if i < len(symbols) else None
            entry: dict[str, Any] = {"scene_id": f"scene_{i:02d}", "visual_prompt": "A quiet room."}
            if sym:
                entry["symbolic_elements"] = [sym]
            else:
                entry["symbolic_elements"] = []
            plans.append(entry)
        return {"visual_plans": plans}

    def _make_scenes(self, n: int) -> list[dict]:
        return [
            {"id": f"scene_{i:02d}", "narration": f"Scene {i} narration with suitcase and bread.", "tone": "neutral"}
            for i in range(n)
        ]

    def test_over_symbolized_trimmed(self) -> None:
        from app.agents.symbolic_restraint import SymbolicRestraintPlanner

        symbols = ["a suitcase"] * 12
        plan = self._make_plan(12, symbols)
        scenes = self._make_scenes(12)
        transcript = "suitcase " * 20

        planner = SymbolicRestraintPlanner()
        result = planner.review(visual_plan=plan, scenes=scenes, transcript=transcript)
        approved = sum(1 for d in result["decisions"] if d.get("approved_symbol"))
        assert approved <= result["symbol_budget"]["total"]

    def test_abstract_symbol_rejected(self) -> None:
        from app.agents.symbolic_restraint import SymbolicRestraintPlanner

        plan = self._make_plan(6, [None, None, None, "hope", None, None])
        scenes = self._make_scenes(6)
        transcript = "hope " * 10

        planner = SymbolicRestraintPlanner()
        result = planner.review(visual_plan=plan, scenes=scenes, transcript=transcript)
        scene3 = [d for d in result["decisions"] if d["scene_id"] == "scene_03"][0]
        assert scene3["approved_symbol"] is None

    def test_ungrounded_symbol_rejected(self) -> None:
        from app.agents.symbolic_restraint import SymbolicRestraintPlanner

        plan = self._make_plan(6, [None, None, None, "a crystal vase", None, None])
        scenes = self._make_scenes(6)
        transcript = "We had bread and water."

        planner = SymbolicRestraintPlanner()
        result = planner.review(visual_plan=plan, scenes=scenes, transcript=transcript)
        scene3 = [d for d in result["decisions"] if d["scene_id"] == "scene_03"][0]
        assert scene3["approved_symbol"] is None

    def test_grounded_symbol_approved(self) -> None:
        from app.agents.symbolic_restraint import SymbolicRestraintPlanner

        plan = self._make_plan(6, [None, None, None, "a suitcase", None, None])
        scenes = self._make_scenes(6)
        transcript = "We carried the old suitcase across the border. The suitcase held everything."

        planner = SymbolicRestraintPlanner()
        result = planner.review(visual_plan=plan, scenes=scenes, transcript=transcript)
        approved_any = any(d.get("approved_symbol") for d in result["decisions"])
        assert approved_any


# ── e. Agent Contracts ───────────────────────────────────────────


class TestAgentContracts:
    def test_emotional_classifier_via_contract(self) -> None:
        from app.agents.emotional_classifier_contract import EmotionalClassifierContract

        contract = EmotionalClassifierContract()
        result = contract.run({
            "scenes": [{"id": "s1", "narration": "We mourned their death with tears."}],
        })
        assert 0.0 <= result.confidence <= 1.0
        assert result.model_version

    def test_bad_input_raises_violation(self) -> None:
        from app.agents.contract import ContractViolation
        from app.agents.emotional_classifier_contract import EmotionalClassifierContract

        contract = EmotionalClassifierContract()
        with pytest.raises(ContractViolation):
            contract.run({"wrong_key": 123})

    def test_registry_lists_agents(self) -> None:
        from app.agents.registry import list_agents

        agents = list_agents()
        assert "emotional_classifier" in agents
        assert "transcript_integrity" in agents
        assert "dialogue_extractor" in agents
        assert "symbolic_restraint" in agents

    def test_run_agent_emotional_classifier(self) -> None:
        from app.agents.registry import run_agent

        result = run_agent("emotional_classifier", {
            "scenes": [{"id": "s1", "narration": "We survived the long winter."}],
        })
        assert result.output
        assert result.confidence >= 0.0

    def test_run_agent_transcript_integrity(self) -> None:
        from app.agents.registry import run_agent

        result = run_agent("transcript_integrity", {
            "scenes": [{"id": "s1", "narration": "Hello world."}],
            "transcript": "Hello world.",
        })
        assert result.output["integrity_score"] == 1.0

    def test_run_agent_dialogue_extractor(self) -> None:
        from app.agents.registry import run_agent

        result = run_agent("dialogue_extractor", {
            "scenes": [{"id": "s1", "narration": "No quotes here."}],
            "transcript": "No quotes here.",
        })
        assert "scene_quotes" in result.output


# ── f. Schema Validation ─────────────────────────────────────────


class TestSchemaValidation:
    def test_minimal_valid_filmspec(self) -> None:
        from app.utils.schema_validator import validate_filmspec

        spec = {
            "scenes": [{
                "index": 0,
                "id": "s1",
                "narration": "Test.",
                "tone": "neutral",
                "duration": 10,
            }],
        }
        valid, errors = validate_filmspec(spec)
        assert valid, f"Expected valid, got errors: {errors}"

    def test_missing_required_field(self) -> None:
        from app.utils.schema_validator import validate_filmspec

        spec = {"scenes": [{"index": 0}]}
        valid, errors = validate_filmspec(spec)
        assert not valid
        assert len(errors) > 0

    def test_invalid_tone_fails(self) -> None:
        from app.utils.schema_validator import validate_filmspec

        spec = {
            "scenes": [{
                "index": 0,
                "id": "s1",
                "narration": "Test.",
                "tone": "INVALID_TONE",
                "duration": 10,
            }],
        }
        valid, errors = validate_filmspec(spec)
        assert not valid

    def test_valid_tones_pass(self) -> None:
        from app.utils.schema_validator import validate_filmspec

        for tone in ("grief", "hope", "gratitude", "neutral"):
            spec = {
                "scenes": [{
                    "index": 0,
                    "id": "s1",
                    "narration": "Test.",
                    "tone": tone,
                    "duration": 10,
                }],
            }
            valid, errors = validate_filmspec(spec)
            assert valid, f"Tone '{tone}' should be valid, got: {errors}"


# ── g. Config Loader ─────────────────────────────────────────────


class TestConfigLoader:
    def test_load_has_expected_fields(self) -> None:
        from app.utils.config_loader import PipelineConfig

        cfg = PipelineConfig.load()
        assert cfg.paths
        assert cfg.active_profile

    def test_validate_warns_missing_keys(self) -> None:
        from app.utils.config_loader import PipelineConfig

        cfg = PipelineConfig.load()
        warnings = cfg.validate()
        assert isinstance(warnings, list)


# ── h. State Machine ─────────────────────────────────────────────


class TestStateMachine:
    def test_valid_transitions(self) -> None:
        from workflow.state_machine import PipelineStateTracker, SimplePipelineState

        tracker = PipelineStateTracker("test-h")
        tracker.transition_to(SimplePipelineState.INGESTED)
        tracker.transition_to(SimplePipelineState.PLANNING)
        assert tracker.current_state() == SimplePipelineState.PLANNING

    def test_invalid_transition_raises(self) -> None:
        from workflow.state_machine import (
            InvalidTransition,
            PipelineStateTracker,
            SimplePipelineState,
        )

        tracker = PipelineStateTracker("test-h2")
        with pytest.raises(InvalidTransition):
            tracker.transition_to(SimplePipelineState.PUBLISHED)

    def test_history_recorded(self) -> None:
        from workflow.state_machine import PipelineStateTracker, SimplePipelineState

        tracker = PipelineStateTracker("test-h3")
        tracker.transition_to(SimplePipelineState.INGESTED)
        tracker.transition_to(SimplePipelineState.PLANNING)
        history = tracker.history()
        assert len(history) == 2
        assert history[0]["from"] == "created"
        assert history[0]["to"] == "ingested"
        assert "duration_ms" in history[0]

    def test_timing_tracked(self) -> None:
        from workflow.state_machine import PipelineStateTracker, SimplePipelineState, TimingHook

        hook = TimingHook()
        tracker = PipelineStateTracker("test-h4", hooks=[hook])
        time.sleep(0.02)
        tracker.transition_to(SimplePipelineState.INGESTED)
        assert "test-h4" in hook.durations
        assert hook.durations["test-h4"]["created"] >= 0.01

    def test_persistence_roundtrip(self) -> None:
        from workflow.state_machine import PipelineStateTracker, SimplePipelineState

        with tempfile.TemporaryDirectory() as td:
            t1 = PipelineStateTracker("test-h5", project_dir=td)
            t1.transition_to(SimplePipelineState.INGESTED)

            t2 = PipelineStateTracker("test-h5", project_dir=td)
            assert t2.current_state() == SimplePipelineState.INGESTED


# ── i. Project Manager ───────────────────────────────────────────


class TestProjectManager:
    def test_list_projects(self) -> None:
        from app.utils.project_manager import ProjectManager

        pm = ProjectManager()
        projects = pm.list_projects()
        assert isinstance(projects, list)

    def test_disk_usage(self) -> None:
        from app.utils.project_manager import ProjectManager

        pm = ProjectManager()
        usage = pm.disk_usage()
        assert "total_mb" in usage
        assert "projects" in usage
        assert isinstance(usage["total_mb"], float)

    def test_search(self) -> None:
        from app.utils.project_manager import ProjectManager

        pm = ProjectManager()
        results = pm.search_projects("rendered")
        assert isinstance(results, list)

    def test_delete_requires_confirm(self) -> None:
        from app.utils.project_manager import ProjectManager

        pm = ProjectManager()
        with pytest.raises(ValueError, match="confirm=True"):
            pm.delete_project("nonexistent-id", confirm=False)


# ── j. Deterministic ─────────────────────────────────────────────


class TestDeterministic:
    def test_same_transcript_same_hash(self) -> None:
        from app.utils.deterministic import compute_transcript_hash

        h1 = compute_transcript_hash("hello")
        h2 = compute_transcript_hash("hello")
        assert h1 == h2

    def test_same_scene_same_seed(self) -> None:
        from app.utils.deterministic import compute_transcript_hash, deterministic_seed

        h = compute_transcript_hash("hello")
        s1 = deterministic_seed("scene_01", h)
        s2 = deterministic_seed("scene_01", h)
        assert s1 == s2

    def test_different_scene_different_seed(self) -> None:
        from app.utils.deterministic import compute_transcript_hash, deterministic_seed

        h = compute_transcript_hash("hello")
        s1 = deterministic_seed("scene_01", h)
        s2 = deterministic_seed("scene_02", h)
        assert s1 != s2

    def test_context_temperature(self) -> None:
        from app.utils.deterministic import DeterministicContext

        with DeterministicContext("test") as ctx:
            assert ctx.llm_temperature() == 0.0
            assert ctx.tts_speed() == 1.0

    def test_context_scene_seed_stable(self) -> None:
        from app.utils.deterministic import DeterministicContext

        with DeterministicContext("test") as ctx:
            s1 = ctx.scene_seed("scene_01")
            s2 = ctx.scene_seed("scene_01")
            assert s1 == s2

    def test_build_fingerprint_deterministic(self) -> None:
        from app.utils.deterministic import compute_build_fingerprint

        fp1 = compute_build_fingerprint("t", {"scenes": []}, {"model": "x"})
        fp2 = compute_build_fingerprint("t", {"scenes": []}, {"model": "x"})
        assert fp1 == fp2

    def test_random_choice_stable(self) -> None:
        from app.utils.deterministic import DeterministicContext

        with DeterministicContext("test") as ctx:
            c1 = ctx.random_choice(["a", "b", "c"], "key1")
            c2 = ctx.random_choice(["a", "b", "c"], "key1")
            assert c1 == c2


# ── k. Celery Tasks ──────────────────────────────────────────────

_celery_available = True
try:
    import celery as _celery_mod  # noqa: F401
except ModuleNotFoundError:
    _celery_available = False


@pytest.mark.skipif(not _celery_available, reason="celery not installed")
class TestCeleryTasks:
    def test_task_names(self) -> None:
        from app.tasks.pipeline import (
            generate_audio,
            generate_filmspec,
            generate_images,
            render_film,
        )

        assert generate_filmspec.name == "testimony.generate_filmspec"
        assert generate_images.name == "testimony.generate_images"
        assert generate_audio.name == "testimony.generate_audio"
        assert render_film.name == "testimony.render_film"

    def test_halt_mechanism(self) -> None:
        from app.tasks.halt import check_halt, clear_halt, halt_reason, set_halt

        assert not check_halt()
        set_halt("test halt")
        assert check_halt()
        assert halt_reason() == "test halt"
        clear_halt()
        assert not check_halt()

    def test_per_project_halt(self) -> None:
        from app.tasks.halt import (
            check_project_halt,
            halt_project,
            list_halted_projects,
            resume_project,
        )

        halt_project("proj-test", "testing")
        assert check_project_halt("proj-test")
        assert "proj-test" in list_halted_projects()
        resume_project("proj-test")
        assert not check_project_halt("proj-test")

    def test_imports_without_broker(self) -> None:
        from app.tasks.celery_app import celery_app
        from app.tasks.monitor import get_active_tasks, get_task_history
        from app.tasks.pipeline import build_project_async, check_progress

        assert celery_app.main == "testimony"
        assert callable(build_project_async)
        assert callable(check_progress)
        assert callable(get_active_tasks)
        assert callable(get_task_history)
