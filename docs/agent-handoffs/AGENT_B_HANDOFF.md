# Agent B Handoff Document

## Summary

Agent B completed 15 prompts improving the image pipeline, filmspec generation, editor engine, video processing, quality checking, and scene composition. All changes are backward-compatible.

---

## Files Changed (by module)

### Image Pipeline
| File | What Changed |
|------|-------------|
| `app/image/generator.py` | Added DALL-E 3 integration with safety prefix, tone suffixes, rate limiting. Added Pollinations, Cloudflare, Together, Picsum, LimeWire, HuggingFace fallback endpoints. Added tone grading and archival treatment post-processing. `generate()` uses `output_dir` (not `output_path`). `generate_dalle()` uses `output_path`. |
| `app/image/prompt_engineer.py` | **NEW FILE.** `craft_visual_prompt(narration, tone, era, location)` builds atmosphere-aware visual prompts. `craft_prompts_for_filmspec(spec)` batch-processes all scenes. |

### FilmSpec Pipeline
| File | What Changed |
|------|-------------|
| `app/filmspec/generator.py` | Rewrote `_derive_title()` for evocative titles. Enhanced mock mode with tone detection. Improved LLM system prompt with narrative arc structure and few-shot examples. |
| `app/filmspec/validator.py` | Added `ContentReport`, `validate_content_quality(spec, transcript)` (7 checks), `validate_full(spec, transcript)`. Improved error messages with `_humanise_error()`. Made `validate_film_spec()` resilient to schema loading failures. Updated Pydantic models for new schema fields. |
| `app/filmspec/schema.json` | Added `image_prompt`, `pause_after_seconds` to Scene; `background_music` to tone_parameters. |
| `app/filmspec/hallucination_guard.py` | Refactored to 3 separate checks: `check_narration_fidelity()` (Jaccard sliding window), `check_visual_hallucinations()` (pattern-based), `check_factual_claims()`. **Signature: `check_hallucinations(transcript, spec)`** — transcript first. |
| `app/filmspec/character_lock.py` | **NEW FILE.** `lock_visual_entities(spec, transcript)` extracts and locks recurring visual elements. Updated `compile_visual_prompts()` to inject `[VISUAL LOCK:]` blocks. `verify_visual_consistency()` for QA. |
| `app/filmspec/emotional_arc.py` | Added `NarrativeArcReport` and `analyze_narrative_arc(spec)` with 6 metrics (hook, escalation, climax, resolution, pacing, silence). Integrated into `analyze_emotional_arc()` under the `narrative_arc` key. |

### Editor Engine
| File | What Changed |
|------|-------------|
| `app/editor/edit_plan.py` | Added `SceneEdit` fields: `zoom_intensity`, `color_temperature`, `vignette_intensity`, `grain_intensity`, `subtitle_position`. Added `EditPlan.to_renderer_params()`. |
| `app/editor/analyzer.py` | Added `is_memory` and `is_reflection` fields to `SceneProfile`. Added `_MEMORY_MARKERS` and `_REFLECTION_MARKERS` regex patterns. |
| `app/editor/engine.py` | Added `_compute_zoom_intensity()`, `_compute_color_temperature()`, `_compute_vignette()`, `_compute_grain()`, `_compute_subtitle_position()` static methods. These feed editorial decisions to the renderer based on narrative analysis. |

### Video Processing
| File | What Changed |
|------|-------------|
| `app/video/resolution.py` | **NEW FILE.** `OutputFormat`, `detect_source_resolution()`, `choose_output_format()`, `build_scale_filter()`, `build_ffmpeg_output_args()`. |
| `app/video/segmenter.py` | Added timestamp-based segmentation via `match_narration_to_segments()`, `segment_video_by_timestamps()`. Uses FFmpeg stream copy. |

### Agents
| File | What Changed |
|------|-------------|
| `app/agents/scene_structurer.py` | Added topic-shift detection (location, person, tense signals). Added thematic labeling (`_assign_label`). Added `target_scenes` parameter with merge/split logic. Each scene now has `index` and `label` fields. |
| `app/agents/filmspec_composer.py` | Added `curate_scenes()` (merge redundant, enforce opening/closing, fix pacing). Added `generate_title(spec, transcript)`. Improved `verify()` with narration duplication, arc shape, content quality checks. |

### Quality & Config
| File | What Changed |
|------|-------------|
| `app/quality_check.py` | Added 12 automated checks: VIDEO_EXISTS, VIDEO_DURATION, VIDEO_RESOLUTION, AUDIO_PRESENT, AUDIO_NOT_SILENT, FRAME_DIVERSITY, FRAME_NOT_BLACK, SUBTITLE_PRESENT, FILMSPEC_VALID, SCENE_COUNT, IMAGE_FILES, AUDIO_FILES. `quality_check_project(project_id)` for CLI. `QualityReport.print_report()` with box-drawing output. |
| `app/config.py` | Added `anthropic_api_key`, `output_format`. |
| `app/llm/client.py` | Multi-provider support (OpenAI/Anthropic). JSONL call logging. `LLMContextLengthError`. Exponential backoff for 429s. `LLMResponse` has `cost_usd` and `latency_ms`. |
| `requirements.txt` | Added `anthropic>=0.39.0`. |

---

## What the Orchestrator Should Know

### New Functions Available

1. **`FilmSpecComposer.curate_scenes(scenes)`** — called automatically by `compose()` and `compose_from_spec()`. No orchestrator changes needed.

2. **`FilmSpecComposer.generate_title(spec, transcript)`** — can be called to set `spec["title"]` before rendering.

3. **`EditPlan.to_renderer_params()`** — returns a list of dicts with all rendering instructions per scene. The renderer can use this instead of accessing `SceneEdit` objects directly.

4. **`quality_check_project(project_id)`** — can be called after rendering to grade the output. Returns `QualityReport` with `.grade`, `.overall_score`, `.blocking_issues`.

5. **`validate_full(spec, transcript)`** — combined schema + content validation. Returns `FullValidationResult`.

6. **`analyze_narrative_arc(spec)`** — returns `NarrativeArcReport` with actionable suggestions.

7. **`lock_visual_entities(spec, transcript)`** — should be called before image generation to ensure visual consistency.

### Parameter Differences to Note

- `ImageGenerator.generate()` takes `output_dir` (directory), not `output_path` (file)
- `ImageGenerator.generate_dalle()` takes `output_path` (full file path)
- `check_hallucinations(transcript, spec)` — transcript is the **first** argument
- `analyze_scenes()` returns `NarrativeAnalysis` (not a list), access `.profiles` for the list

---

## Integration Points with Agent A

| Agent A File | Integration |
|-------------|-------------|
| `app/orchestrator/sequential_orchestrator.py` | Should call `curate_scenes()` if not using `FilmSpecComposer.compose()` directly. Should call `quality_check_project()` after build. |
| `app/render/film_renderer.py` | Can use `EditPlan.to_renderer_params()` for `zoom_intensity`, `color_temperature`, `vignette_intensity`, `grain_intensity`, `subtitle_position`. |
| `app/audio/*` | No changes needed. Audio pipeline is independent. |

---

## Known Limitations

1. **DALL-E requires valid API key** — without `LLM_API_KEY` or `OPENAI_API_KEY`, DALL-E falls back to HTTP endpoints or Pillow placeholders. This is by design.

2. **Diffusers not installed** — SDXL local generation is skipped; the fallback chain (HTTP APIs → placeholder) handles this gracefully.

3. **Hallucination guard false positives** — common words in short narrations can cause false overlap matches. The 60% threshold is tuned for real testimony narrations (which are longer and more distinctive).

4. **Closing enforcement window** — `_enforce_closing` searches the second half of scenes for a reflective ending. Very short specs (3 scenes) skip enforcement entirely.

5. **Content quality validation assumes 5–10 min films** — the scene count check (8–14 ideal) is calibrated for this range.

6. **`match_narration_to_segments` edge case** — generic/short narration text may match unrelated transcript segments due to common-word overlap. Real narrations are sufficiently distinct.

---

## Test Results

```
43 passed, 0 failed (tests/test_agent_b_components.py)
```

### Component Tests Run Successfully:
- FilmSpec generation (mock mode): 12 scenes, title derived
- Visual prompt engineering: tone-specific prompts generated
- Image generation: placeholder/HTTP fallback working (1.9 MB image)
- Editor engine: documentary strategy, all new fields computed
- Quality checker: Grade B (0.85) on real project
- FilmSpec composer: scene curation, title generation, verification
- All 16 modules import without errors

### Manual Integration Tests:
- `generate_film_spec()` with sample transcript → 12 scenes, title derived from a phrase in the transcript
- `EditorEngine.create_edit_plan()` → strategy=documentary, arc=front-loaded, all rendering params computed
- `quality_check_project()` → Grade B with specific issue details
- `FilmSpecComposer.compose_from_spec()` → round-trip clean, 1 arc observation (non-blocking)
