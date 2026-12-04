# Rendering Pipeline

End-to-end pipeline from raw transcript to published film.

## Pipeline Stages

```
Transcript → Ingestion → Segmentation → FilmSpec Generation →
Analysis Agents → Image Generation → Audio Generation →
Video Rendering → Review → Published
```

### Stage Details

| # | Stage | Module | Output | Typical Time |
|---|-------|--------|--------|-------------|
| 1 | **Ingestion** | `sequential_orchestrator` | Project dir + transcript on disk | < 1s |
| 2 | **Scene Segmentation** | `scene_segmenter` | Scene boundaries + structure | 1–3s |
| 3 | **FilmSpec Generation** | `filmspec/generator` | `filmspec.json` with scenes, tones, prompts | 5–30s (LLM) / < 2s (mock) |
| 4 | **Analysis** | Multiple agents (see below) | Enriched filmspec + metadata | 2–10s |
| 5 | **Image Generation** | `image/generator` | `images/scene_XX.png` per scene | 30–120s (GPU) / < 5s (mock) |
| 6 | **Audio Generation** | `audio/tts` | `audio/scene_XX.wav` per scene | 10–60s (TTS API) / < 3s (mock) |
| 7 | **Video Rendering** | `render/film_renderer` | `final.mp4` | 10–60s |
| 8 | **Review** | Trust index + meta review | `meta_review.json`, `build_report.json` | < 2s |

## Analysis Agents

These agents run between FilmSpec generation and asset generation:

| Agent | File | Purpose |
|-------|------|---------|
| Emotional Classifier | `agents/emotional_classifier.py` | Assigns tones (11-enum) to each scene |
| Transcript Integrity | `agents/transcript_integrity.py` | Verifies narration is verbatim from transcript |
| Dialogue Extractor | `agents/dialogue_extractor.py` | Extracts quoted speech + speaker tracking |
| Symbolic Restraint | `agents/symbolic_restraint.py` | Enforces symbol budgets in visual plans |
| Thematic Analyzer | `agents/thematic_analyzer.py` | Identifies themes across scenes |
| Temporal Anchor | `agents/temporal_anchor.py` | Extracts date/time references |
| Location Extractor | `agents/location_extractor.py` | Extracts geographic references |
| Redundancy Checker | `agents/redundancy_checker.py` | Detects cross-scene duplication |
| Transition Checker | `agents/transition_checker.py` | Validates narrative flow between scenes |
| Structural Critique | `agents/structural_critique.py` | Evaluates overall film structure |
| Propaganda Checker | `agents/propaganda_checker.py` | Flags manipulative framing |
| Legal Review | `agents/legal_review.py` | Checks legal compliance |
| Hallucination Guard | `agents/hallucination_guard.py` | Detects fabricated content |
| Fidelity Scorecard | `agents/fidelity_scorecard.py` | Composite quality score |
| MetaAgent | `agents/meta_agent.py` | Final review across all agent outputs |

## Renderers

### Full Renderer (`render/film_renderer.py`)

Produces `final.mp4` with:
- Ken Burns zoom/pan on static images
- Cross-fade transitions between scenes
- Audio narration per scene with fade-in/out
- Subtitle overlay (SRT)
- Title card
- Film grain overlay (archival aesthetic)

### Preview Renderer

A lightweight version used during development that:
- Skips Ken Burns and crossfades
- Uses simple cuts between scenes
- Produces a lower-resolution preview
- Runs 5–10x faster than full render

## FFmpeg Pipeline

The full render follows this sequence:

1. Animate each image with `zoompan` (Ken Burns)
2. Fade audio per scene with `afade`
3. Concatenate video clips with `xfade` crossfades
4. Overlay subtitles with `subtitles` filter
5. Add film grain with `noise` + `blend`
6. Encode as H.264 MP4

## Resume Support

The orchestrator supports resuming from any completed stage. If a build fails at image generation, calling `resume_project(project_id)` skips ingestion and planning, and picks up at image generation. Completed artifacts are validated before skipping.
