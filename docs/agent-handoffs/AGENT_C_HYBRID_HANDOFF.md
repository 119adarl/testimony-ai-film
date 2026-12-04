# Agent C — Hybrid Film Pipeline Handoff

## Overview

Agent C adds **hybrid film** capabilities to the Testimony pipeline. A hybrid film interleaves **original footage** (talking-head interview) with **AI-generated illustrations** (animated scenes), **composite overlays**, and **archival photos** to create a richer documentary experience — while keeping the survivor's voice as the sole audio source.

All hybrid additions are backward-compatible: existing non-hybrid pipelines continue to work unchanged.

---

## 1. Narration Composition (scene-type-aware)

**File:** `app/agents/narration_composer.py`  
**Method:** `compose_and_apply()` → calls `_adapt_for_scene_type()`

| scene_type   | narration_style | word limit          | behavior                              |
|--------------|-----------------|---------------------|---------------------------------------|
| talking_head | verbatim        | no limit            | exact transcript, natural pause marks |
| animated     | condensed       | 80% of original     | shortened, pause markers inserted     |
| composite    | transitional    | 90% of original     | bridge phrases added between segments |
| photo        | caption         | 15 words max        | first sentence fragment only          |

Each scene gets a `narration_style` field after composition.

---

## 2. Tone Mapping (hybrid-aware)

**File:** `app/agents/tone_mapper.py`  
**Method:** `map_filmspec_hybrid()`

- Extends base `map_filmspec_with_position` with scene-type-specific parameters.
- Adds `ambient_audio` selection per tone (e.g., `low_cello_drone` for grief, `soft_piano` for resilience).
- Computes `transition_mood` between consecutive scenes using tone valence distances:
  - `steady` — same emotional register
  - `rising` — moving toward positive
  - `falling` — moving toward negative
  - `contrast` — large emotional shift (adds hold time)
- Sets `use_original_audio = True` for talking_head and composite scenes.

---

## 3. Duration Planning (per scene_type)

**File:** `app/agents/duration_planner.py`  
**Methods:** `plan_hybrid()`, `plan_hybrid_and_apply()`

| scene_type   | formula                                    | extra fields                           |
|--------------|--------------------------------------------|----------------------------------------|
| talking_head | exact audio length + 0.5s pause            | `pause_after_seconds`                  |
| animated     | base duration + 1.0–2.0s illustration hold | `illustration_hold_s` (action vs desc) |
| composite    | base duration + 0.5s transition buffer     | —                                      |
| photo        | max(5.0s, base + 3.0s contemplation)       | `contemplation_time_s`                 |

Includes `_check_rhythm_pattern()` that flags monotonous sequences (3+ consecutive scenes within 3s of each other).

---

## 4. Structural Critique (hybrid structure)

**File:** `app/agents/structural_critic.py`  
**Method:** `critique_hybrid()`

Four scoring dimensions (equal weight):
1. **Distribution** — animated 20–80%, talking_head 20–80%, photo ≤15%
2. **Alternation** — no more than 3 consecutive same-type scenes
3. **Arc alignment** — opening scenes should be talking_head/composite, closing must be talking_head
4. **Transition quality** — emotional shifts at type boundaries must be smooth

Outputs `hybrid_structural_score` (0–1) and specific `hybrid_findings` / `hybrid_recommendations`.

---

## 5. Meta Reviewer (hybrid quality)

**File:** `app/agents/meta_reviewer.py`  
**Method:** `review_hybrid()`

Five dimensions with weighted scoring:
- Visual coherence (0.20) — consistent scene_type references
- Audio continuity (0.20) — original audio usage, ambient consistency
- Narrative flow (0.25) — narration style transitions, topic continuity
- Emotional impact (0.20) — tone variety, arc shape
- Duration appropriateness (0.15) — hold times, pacing rhythm

Result: `publish_readiness_hybrid` score → `PUBLISH_READY` / `REVIEW_REQUIRED` / `REJECT`.

---

## 6. Fidelity Scorecard (hybrid metrics)

**File:** `app/agents/fidelity_scorecard.py`  
**Method:** `audit_hybrid()`

| dimension               | weight | what it measures                              |
|--------------------------|--------|-----------------------------------------------|
| footage_fidelity         | 0.30   | talking_head/composite scenes have video ref  |
| animation_fidelity       | 0.20   | animated scenes have visual_prompt + generator |
| narration_fidelity       | 0.25   | word overlap with transcript (existing)        |
| temporal_fidelity        | 0.10   | chronological ordering of events               |
| representation_coverage  | 0.15   | theme/keyword coverage from transcript         |

Grade tiers: A (≥ 0.85), B (≥ 0.70), C (≥ 0.55), D (< 0.55).

---

## 7. Scene Transition Validation

**File:** `app/agents/scene_transition.py`  
**Method:** `validate_hybrid()`

Scores each transition on four axes:
- **Visual** (0.30) — type-to-type compatibility (e.g., same→same is 1.0, talking_head↔animated is 0.6)
- **Content** (0.30) — narration continuity across the cut
- **Emotional** (0.25) — tone valence distance (large shifts penalized)
- **Pacing** (0.15) — duration ratio between adjacent scenes

Transitions scoring < 0.4 are flagged as `hard_breaks_hybrid` with fix suggestions.

---

## 8. Simple Renderer (hybrid preview)

**File:** `app/render/simple_renderer.py`  
**Method:** `render_hybrid_preview()`

Generates a fast, low-quality preview (<30s for 10 scenes):
- 3-second clips per scene, 480p, no audio, no subtitles
- Color bar at top: blue (talking_head), orange (animated), green (composite), yellow (photo)
- Scene type label overlay
- Outputs `timeline.png` — horizontal bar chart of scene layout

---

## 9. Provenance & Watermark

**File:** `app/security/watermark.py`  
**Functions:** `embed_hybrid_provenance()`, `verify_hybrid_provenance()`

Per-scene provenance tracking:
```
scene["provenance"] = {
    "video_source": "original" | "none",
    "image_source": "dall-e-3" | "placeholder" | "photo_extracted" | "none",
    "audio_source": "original_recording" | "tts",
    "narration_source": "transcript_verbatim" | "transcript_condensed",
}
```

Overall provenance summary in `spec["hybrid_provenance"]` includes `original_footage_ratio`, `generated_content_ratio`, scene type counts, and timestamp.

---

## 10. Pipeline Logging & Profiling

**File:** `app/pipeline_logging/system_logger.py`

- `syslog.log_hybrid_event()` — scene-level event logging (type assigned, image generated, etc.)
- `syslog.log_hybrid_summary()` — end-of-pipeline summary with bottleneck identification
- `PipelineProfiler` — context-manager-based per-stage timer:
  ```python
  with PipelineProfiler(project_id=pid) as profiler:
      with profiler.stage("image_generation"):
          images = generate(...)
  profiler.print_summary()
  ```

---

## 11. Chapter Markers

**File:** `app/render/chapters.py`  
**Function:** `generate_hybrid_chapters()`

- Groups consecutive same-type scenes into chapters
- Derives titles from narration content (first meaningful words)
- Outputs `Chapter` objects with `title`, `start_s`, `end_s`
- `format_hybrid_chapter_plan()` produces human-readable plan text

---

## 12. Propaganda Guard (visual prompts)

**File:** `app/agents/propaganda_guard.py`  
**Methods:** `check_visual_prompts()`, `check_all()`

Four visual bias categories:
- `AESTHETICIZED_SUFFERING` — making atrocity look beautiful
- `DEHUMANIZATION` — reducing people to faceless masses
- `HEROIC_FRAMING` — imposing narrative onto experience
- `GRATUITOUS_DETAIL` — exploitative depiction

`check_all()` runs both narration integrity check and visual prompt check.

---

## 13. Location & Temporal Extractors (hybrid context)

**File:** `app/agents/location_extractor.py`  
**Method:** `extract_with_scene_hints()`
- Each location gets a `scene_type` hint: visual potential → animated, abstract/interview → talking_head

**File:** `app/agents/temporal_extractor.py`  
**Method:** `extract_with_era_guide()`
- Maps years to visual cues (e.g., 1938 → "pre-war Vienna, cobblestones, trams")
- Inject into DALL-E prompts for historically accurate illustrations

---

## What Agent A Needs from Agent C

1. **Duration plans per scene_type** — call `plan_hybrid_and_apply()` instead of `plan()` to get hold times, contemplation times, and rhythm checks written into each scene.
2. **Hybrid preview** — call `render_hybrid_preview()` for a quick visual check before full rendering.
3. **Chapter markers** — call `generate_hybrid_chapters()` to produce chapter metadata for the final video.
4. **Provenance metadata** — call `embed_hybrid_provenance()` before final render to tag each scene's content origin.

## What Agent B Needs from Agent C

1. **Narration style hints** — after `compose_and_apply()`, each scene has `narration_style` (verbatim/condensed/transitional/caption). Use this to decide how much text to display in subtitles.
2. **Scene type distribution** — from `critique_hybrid()`, get the `hybrid_structural_score` and `hybrid_findings` to decide if scene type assignments need rebalancing before image generation.
3. **Visual prompt flags** — run `check_visual_prompts()` on all scenes before sending prompts to DALL-E. Any `critical` flags must be resolved.
4. **Era guide** — from `extract_with_era_guide()`, inject `visual_cues` into DALL-E prompts for period accuracy.

---

## Test Coverage

**File:** `tests/test_hybrid_pipeline.py` — 29 tests across 10 test classes:

| class                       | tests | covers                                    |
|-----------------------------|-------|-------------------------------------------|
| TestSceneTypeAssignment     | 4     | first/last scene rules, distribution      |
| TestNarrationAdaptation     | 4     | verbatim, condensed, caption, style field |
| TestDurationPlanning        | 4     | hold times, min duration, rhythm check    |
| TestTransitionValidation    | 3     | scoring, emotional continuity, hard breaks |
| TestFidelityScoring         | 2     | hybrid grade, breakdown dimensions        |
| TestProvenance              | 3     | metadata, talking_head source, verification |
| TestStructuralCritique      | 2     | hybrid score, first scene rule            |
| TestToneMapping             | 2     | ambient audio, original audio flag        |
| TestPipelineLogging         | 3     | profiler, event logging, summary logging  |
| TestPropagandaGuardVisual   | 2     | aestheticized suffering, clean visual     |

All 29 tests pass. Full suite: 125 pass, 8 pre-existing failures (Celery module, `_IMPORTANT_ENTITY_RE`).

---

## Known Limitations

1. **No real image generation** — animated scenes use `"placeholder"` as `image_generator` until Agent B wires DALL-E.
2. **Narration condensation is heuristic** — `_condense_narration` trims by word count ratio, not semantic importance. An LLM-based summarizer would be better.
3. **Rhythm check is simple** — flags only consecutive similar durations, not deeper pacing patterns (e.g., accelerando/ritardando).
4. **Visual propaganda guard uses keyword matching** — no semantic analysis. Sophisticated prompts can bypass it.
5. **Era visual cues are hardcoded** — the `_era_visual_cues` method covers major decades but not region-specific variations.
6. **Hybrid preview requires FFmpeg** — the preview renderer shells out to FFmpeg and will fail if it's not installed.
7. **Transition mood computation** — uses a fixed valence dictionary; nuanced emotional transitions between custom tones are not handled.
