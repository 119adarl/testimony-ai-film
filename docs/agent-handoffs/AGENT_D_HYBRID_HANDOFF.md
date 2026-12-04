# Agent D Hybrid Pipeline — Handoff Document

This document describes everything Agent D has built for the hybrid
film pipeline, how the components connect, and what other agents need
to interface with.

## 1. Emotional Classifier — Scene Type Recommendations

**File**: `app/agents/emotional_classifier.py`

The classifier analyzes each scene's narration text and recommends a
`scene_type` based on emotional content:

| Tone / Pattern | Recommendation | Reason |
|---|---|---|
| High intensity + first-person fear/trauma | `talking_head` | Survivor presence grounds the emotion |
| Descriptive / narrative / low intensity | `animated` | Illustration can expand the imagery |
| Moderate / mixed content | `composite` | Crossfade from speaker to illustration |
| Question detected (interviewer) | `talking_head` | Natural conversation on camera |
| Hope / gratitude / closure | `composite` | Blend of presence and artistic uplift |

**API**:
- `classify(scenes=list[dict])` — batch classify, returns structured results
- `classify_text(text: str)` — single-text convenience, returns `{tone, confidence, intensity, scene_type_recommendation, scene_type_reason}`
- `classify_and_apply(scenes=list[dict])` — classify and inject fields in place

**What other agents need**: The `scene_type_recommendation` field in each
scene dict. The orchestrator should call `classify_and_apply()` before
hybrid planning.

## 2. Transcript Integrity with Timestamp Grounding

**File**: `app/agents/transcript_integrity.py`

Validates that the filmspec's narration faithfully represents the
original transcript, with optional timestamp-aware validation.

**Key capabilities**:
- Coverage scoring (what fraction of the transcript appears in scenes)
- Important-omission detection (proper nouns, years, place names)
- Gap detection between timestamped segments
- `visualize_coverage()` — text-based visualization of covered vs. missed segments
- `validate_with_timestamps(original, scenes, segments)` — uses Whisper timestamps for alignment

**What other agents need**: Call `validate()` after scene structuring to
flag missing content before proceeding.

## 3. Dialogue Extraction for Interview Detection

**File**: `app/agents/dialogue_extractor.py`

Detects interviewer questions vs. survivor responses in testimony
transcripts.

**Key capabilities**:
- `extract_dialogue(text)` — returns `{segments: [{role, text, start, end}], speaker_count, survivor_name}`
- `_classify_sentence()` — identifies questions, answers, and narration
- `_track_speakers()` — estimates speaker turns
- `apply_to_scenes(dialogue, scenes)` — overrides scene types based on dialogue content (Q&A scenes become `talking_head`)

**What other agents need**: Run `extract_dialogue()` on the raw transcript,
then `apply_to_scenes()` to refine the hybrid plan.

## 4. Symbolic Restraint Rules for Hybrid Films

**File**: `app/agents/symbolic_restraint.py`

Enforces strict rules about symbol usage in testimony films,
with hybrid-specific constraints.

**Key rules**:
- No symbols in `talking_head` scenes (they show real footage)
- Symbols allowed only in `animated` or `composite` scenes
- Religious/political symbols rejected unless historically grounded
- Per-film symbol budget (max symbols across all scenes)
- Each symbol requires explicit justification

**API**:
- `review(symbols, scene_type=None)` — validate a list of symbols
- `propose_symbol(name, justification, scene_type)` — check a single symbol

**What other agents need**: Call `review()` during filmspec composition
for any scene that includes symbolic elements.

## 5. Agent Contracts for Hybrid Pipeline

**Files**: `app/agents/contract.py`, `app/agents/hybrid_contracts.py`

A contract system that validates pipeline outputs at each stage.

**Contracts**:
- `HybridPipelineContract` — scenes have valid types, first/last show speaker, at least 2 types
- `SceneTypeContract` — all types valid, max 3 consecutive same type
- `VisualPromptContract` — prompt length 20-500 chars, no face descriptions, no anachronisms

**Registry**: `ContractRegistry` holds all contracts; call `registry.check_all(data)` to validate.

**What other agents need**: Import `register_hybrid_contracts()` and call
it once at startup. Then use `registry.check_all()` after filmspec generation.

## 6. Schema Changes for Hybrid Fields

**Files**: `schema/filmspec_schema.json`, `app/filmspec/schema.json`, `app/filmspec/validator.py`

**Scene-level additions**:
- `scene_type` — enum: `talking_head`, `animated`, `composite`, `photo`
- `head_ratio` — float 0.0-1.0 (for composite scenes)
- `transition_type` — enum: `fade`, `dissolve`, `cut`, `fadeblack`
- `visual_mode` — enum: `illustrated`, `footage`, `photo`, `mixed`
- `provenance` — object with `video`, `image`, `audio`, `narration` source labels

**Top-level additions**:
- `hybrid_metadata` — `{mode, source_video_duration_s, animation_ratio, talking_head_ratio, photo_count}`

**Conditional validation**: When `hybrid_metadata.mode == "hybrid"`, `scene_type`
becomes required on every scene.

**Pydantic models**: `VisualMode`, `HybridMode`, `Provenance`, `HybridMetadata` in `validator.py`.

## 7. Configuration System for Hybrid Mode

**Files**: `app/config.py`, `config/default_config.yaml`

**Settings** (all overridable via env vars):

| Setting | Default | Env Var |
|---|---|---|
| `hybrid_mode` | `True` | `HYBRID_MODE` |
| `hybrid_target_animation_ratio` | `0.50` | `HYBRID_TARGET_ANIMATION_RATIO` |
| `hybrid_min_animation_ratio` | `0.25` | `HYBRID_MIN_ANIMATION_RATIO` |
| `hybrid_max_animation_ratio` | `0.75` | `HYBRID_MAX_ANIMATION_RATIO` |
| `hybrid_default_head_ratio` | `0.40` | `HYBRID_DEFAULT_HEAD_RATIO` |
| `hybrid_photo_detection` | `True` | `HYBRID_PHOTO_DETECTION` |
| `hybrid_color_grade` | `"testimony"` | `HYBRID_COLOR_GRADE` |
| `hybrid_transition_duration_s` | `1.0` | `HYBRID_TRANSITION_DURATION_S` |
| `hybrid_illustration_hold_s` | `2.0` | `HYBRID_ILLUSTRATION_HOLD_S` |
| `hybrid_max_consecutive_same_type` | `3` | `HYBRID_MAX_CONSECUTIVE_SAME_TYPE` |

**Profiles**: `apply_hybrid_profile(settings, "documentary" | "artistic" | "balanced")`

**Validation**: `validate_hybrid_config(settings)` checks min/max ratio consistency.

## 8. State Machine — Hybrid States

**File**: `workflow/state_machine.py`

New states added to `SimplePipelineState`:

```
CREATED → TRANSCRIBING → TRANSCRIBED → SCENE_STRUCTURING →
HYBRID_PLANNING → PHOTO_DETECTING → GENERATING_IMAGES →
SEGMENTING_VIDEO → GENERATING_AUDIO → RENDERING →
COLOR_GRADING → RENDERED → REVIEWING → PUBLISHED
```

`HybridHook` provides contextual log messages for each transition and
emits a `pipeline_complete` event when entering `RENDERED`.

**What other agents need**: Use `project.advance(ProjectStatus.STATE)` to
move through the pipeline. Invalid transitions raise `ValueError`.

## 9. API Endpoints for Hybrid Builds

**Files**: `api/main.py`, `api/models.py`

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/builds/hybrid` | Start a hybrid build |
| `GET` | `/api/builds/{id}/status` | Build status + progress |
| `GET` | `/api/builds/{id}/preview` | Stream the rendered video |
| `GET` | `/api/builds/{id}/timeline` | Scene-by-scene timeline |

**Request model** (`HybridBuildRequest`):
```json
{
  "video_path": "path/to/video.mp4",
  "speaker_name": "Name",
  "consent_granted": true,
  "profile": "balanced",
  "options": {
    "target_animation_ratio": 0.5,
    "color_grade": "testimony"
  }
}
```

## 10. Project Model — Hybrid Metadata

**File**: `app/project/project_model.py`

New fields on `Project`:
- `hybrid_mode` — `Optional[str]` (animation_only / hybrid / footage_only)
- `hybrid_profile` — `Optional[str]` (documentary / artistic / balanced)
- `hybrid_plan` — `Optional[dict]` (full timeline plan)
- `scene_types` — `list[str]` (per-scene type assignments)
- `animation_ratio` — `Optional[float]`
- `original_footage_ratio` — `Optional[float]`
- `color_grade_applied` — `Optional[str]`
- `whisper_segments` — `Optional[list]`

All optional for backward compatibility with existing animation-only projects.

**Methods**:
- `hybrid_summary()` — returns `{mode, scene_count, talking_head, animated, composite, photo, animation_ratio, original_footage_ratio}`
- `validate_hybrid()` — consistency checks (types match plan, ratios valid)

## 11. Deterministic Build Fingerprinting

**File**: `app/utils/deterministic.py`

- `compute_hybrid_build_fingerprint(video_path, transcript, config)` — SHA-256 fingerprint from video content + transcript + config
- `deterministic_image_seed(scene_id, video_hash, transcript_hash)` — reproducible seeds for image generation
- `verify_determinism(project_a, project_b)` — compare two builds for equivalence
- Build manifest system: `create_build_manifest()`, `save_build_manifest()`, `load_build_manifest()`, `should_rebuild()`

**What other agents need**: Call `should_rebuild()` before starting a
pipeline run to skip unnecessary rebuilds.

## 12. What Other Agents Need from Agent D

### Agent A (Scene Structuring / Planning)
- Use the `Tone` enum from `app/filmspec/validator.py` (includes `hope`, `gratitude`)
- Scene dicts should include `narration`, `tone`, `duration` at minimum
- The hybrid planner will inject `scene_type`, `transition_type`, `visual_mode`

### Agent B (Image Generation / Visual)
- Check `scene_type` before generating: only `animated` and `composite` scenes need images
- Use `deterministic_image_seed()` when `DETERMINISTIC_MODE=1`
- Respect `VisualPromptContract` (20-500 chars, no face descriptions)
- Set `provenance.image` on scenes where images are generated

### Agent C (Audio / TTS / Rendering)
- `talking_head` scenes use original audio from the video — do not synthesize
- `animated` scenes need TTS from the narration text
- `composite` scenes: TTS for the animated portion, original audio for the head portion
- Respect `head_ratio` for composite scene timing
- Apply `transition_type` between scenes (fade/dissolve/cut/fadeblack)
- Apply `hybrid_color_grade` during rendering

### Orchestrator
- Call `project.advance()` through the state machine at each stage
- Use `HybridHook` for transition logging
- After filmspec generation, run `registry.check_all()` for contract validation
- Save build manifest after successful render

## 13. Celery Tasks for Parallel Processing

**File**: `app/tasks/pipeline.py`

Tasks (require `celery` package + broker):
- `task_transcribe` — Whisper transcription
- `task_hybrid_plan` — scene type classification
- `task_generate_scene_image` — single image (parallelizable)
- `task_segment_video_scene` — single clip (parallelizable)
- `task_collect_results` — aggregate parallel results

`build_hybrid_async()` chains the full pipeline using `celery.chord` for
parallel image generation and video segmentation.

Individual scene task failures are isolated — they don't halt the pipeline.

## 14. Project Management Utilities

**File**: `app/utils/project_manager.py`

- `list_projects(filter_mode="hybrid"|"animation"|"all")` — list with hybrid metadata
- `compare_projects(id_a, id_b)` — detailed hybrid-aware comparison
- `export_project(id, include_assets=True)` — zip export with optional media
- `cleanup_projects(keep_rendered=True, older_than_days=30, dry_run=False)` — old/failed project cleanup

## Test Coverage

All Agent D components are tested in:
- `tests/test_agent_d.py` — 36+ unit tests covering classifier, integrity, dialogue, symbolic restraint, contracts, config, state machine, schema, project model, deterministic utils, project manager
- `tests/test_hybrid_pipeline.py` — 40+ tests covering scene assignment, narration adaptation, duration planning, transitions, fidelity scoring, provenance, structural critique, tone mapping, pipeline logging, propaganda guard

Run: `python3 -m pytest tests/test_agent_d.py tests/test_hybrid_pipeline.py -v`
