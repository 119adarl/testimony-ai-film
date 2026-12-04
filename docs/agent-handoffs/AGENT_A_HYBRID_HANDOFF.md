# Agent A — Hybrid Film Pipeline Handoff

## Overview

Agent A implements the low-level rendering, audio, and orchestration infrastructure
for hybrid testimony films. A hybrid film intercuts between the survivor's original
video recording (talking head), AI-generated imagery (animated), composites of both,
and extracted photographs from the source material.

---

## Scene Type System

Every scene in the film is assigned one of four `scene_type` values:

| Type | Description | Image needed? | Source video used? |
|------|-------------|---------------|-------------------|
| `talking_head` | Raw survivor footage with subtitles | No | Yes |
| `animated` | Full AI-generated imagery with Ken Burns effect | Yes | No |
| `composite` | Split-screen or overlay: survivor + B-roll imagery | Yes | Yes |
| `photo` | Photograph/document detected in the source video | No (extracted frame) | Yes |

Scene types are stored on each scene dict as `scene["scene_type"]`.

---

## How the Hybrid Timeline Is Built

**File:** `app/orchestrator/sequential_orchestrator.py` — `_determine_scene_type()`

The orchestrator assigns scene types using content-based heuristics, applied in
priority order:

1. **Interviewer questions** → `talking_head` (detected via `is_interviewer` flag)
2. **First scene** → `composite` (introduce the speaker visually)
3. **Last scene** → `talking_head` (let the survivor have the final word)
4. **Personal memory patterns** ("I remember", "my mother", etc.) → `composite`
5. **Descriptive/event content** ("trains", "camp", "arrived") → `animated`
6. **Intense emotional peaks** (grief, despair, fear) → `talking_head`
7. **Reflective tones** → `composite`
8. **Default fallback** → alternates `animated` and `composite`

The hybrid timeline is stored in `project.hybrid_timeline` as a list of dicts,
each mirroring the scene with the added `scene_type` field.

**Triggering hybrid mode:**
- Automatic when `--video` or video file input is provided
- Forced via `--hybrid` flag (even without video)
- Disabled via `--animation-only` (ignores video, pure AI imagery)
- Disabled via `--video-only` (subtitles on raw footage only)

---

## Transitions Between Scene Types

**File:** `app/render/film_renderer.py` — `_transition_for_pair()`

Transitions are chosen from a matrix based on the `(from_type, to_type)` pair:

| From → To | Transition | Duration |
|-----------|-----------|----------|
| talking_head → animated | `fadeblack` | 0.8s |
| animated → talking_head | `fadeblack` | 0.8s |
| talking_head → composite | `fade` | 0.5s |
| composite → talking_head | `fade` | 0.5s |
| animated → animated | `dissolve` | 0.6s |
| animated → composite | `wipeleft` | 0.5s |
| composite → animated | `fade` | 0.6s |
| composite → composite | `fade` | 0.4s |
| photo → any | `fadeblack` | 0.6s |
| any → photo | `fadeblack` | 0.6s |

Emotionally heavy scenes (`grief`, `despair`, `loss`) get a 0.5s black hold
inserted between them for breathing room.

Audio crossfades are applied per-scene with configurable `audio_fade_in`,
`audio_fade_out`, `silence_before_s`, and `silence_after_s` values set by
`_prepare_audio_transitions()`.

---

## Resolution Matching

**File:** `app/render/film_renderer.py` — `_determine_output_resolution()`

The output resolution is chosen based on the source material:

- **16:9 source video** → 1280×720
- **4:3 source video** → 960×720
- **Image-only (no video)** → 1024×576

Square AI images (1024×1024) are cropped to widescreen using rule-of-thirds
bias (favoring upper third for face positioning). Controlled by
`WIDESCREEN_CROP` env var (default: on).

All scene clips are scaled/padded to the chosen output resolution before
concatenation, preventing resolution mismatches in the final film.

---

## What Agent B Needs to Know

Agent B handles image generation and FilmSpec composition.

1. **Generate images only for `animated` and `composite` scenes.** Scenes typed
   as `talking_head` or `photo` do not need AI-generated images — the renderer
   uses source video frames or extracted photos instead.

2. **The `scene_type` field is set by the orchestrator** after FilmSpec generation.
   Agent B does not need to assign scene types, but should preserve any existing
   `scene_type` values if re-processing a spec.

3. **Image dimensions:** Generate at 1024×1024 (DALL-E default). The renderer
   handles cropping to widescreen automatically.

4. **Prompt engineering:** The `tone` and `narration` fields drive both the image
   prompt and the scene type assignment. Accurate tone classification improves
   the hybrid timeline quality.

5. **FilmSpec `scene_type` field:** If Agent B adds a `scene_type` field to the
   FilmSpec schema, the orchestrator will respect it instead of overriding.

---

## What Agent C Needs to Know

Agent C handles analysis agents (emotional classifier, transcript integrity, etc.).

1. **Analysis agents can set `scene_type`** if they have a strong opinion about
   how a scene should be rendered. Set `scene["scene_type"]` to one of the four
   valid values and the orchestrator will use it.

2. **The `is_interviewer` and `is_question` flags** directly influence scene
   typing. If Agent C's diarization or dialogue analysis detects interviewer
   segments, set these flags on the scene dict.

3. **Tone accuracy matters more in hybrid mode.** The hybrid timeline builder
   uses tone to decide between `talking_head` (emotional peaks) and `animated`
   (descriptive content). Misclassified tones lead to suboptimal scene type
   assignments.

4. **New validation opportunity:** Agent C could add a hybrid timeline validator
   that checks for excessive consecutive same-type scenes, proper first/last
   scene types, and appropriate scene type distribution.

---

## Audio Pipeline for Hybrid

- **Talking head scenes:** Use the original audio from the source video segment.
  Ambient audio volume is reduced to 0.15× to keep the survivor's voice clear.
- **Animated scenes:** Use segmented audio (original recording or TTS). Ambient
  audio volume is boosted to 1.4× for atmosphere.
- **Composite scenes:** Use original audio. Ambient at 0.6×.
- **Photo scenes:** Use original audio. Ambient at 0.8×.

Audio transitions include fade-in/out at scene boundaries (0.3s when crossing
between talking_head and animated) and intentional silence moments (1.5s after
grief scenes, 1.0s before the closing).

---

## Key Files

| File | Purpose |
|------|---------|
| `app/orchestrator/sequential_orchestrator.py` | Pipeline orchestration, hybrid timeline builder |
| `app/render/film_renderer.py` | Scene rendering, transitions, resolution matching |
| `app/audio/segmenter.py` | Audio segmentation using Whisper timestamps |
| `app/audio/transcriber.py` | Whisper transcription, subtitle generation |
| `app/audio/diarizer.py` | Speaker diarization (interviewer detection) |
| `app/video/photo_detector.py` | Photo/still-frame detection in source video |
| `app/pipeline_logging/progress.py` | Hybrid-aware progress tracking |
| `app/report/build_report.py` | Hybrid metrics in build reports |
| `app/main.py` | CLI with hybrid flags and dry-run |

---

## CLI Quick Reference

```bash
# Auto-detect hybrid (video input → hybrid mode)
python app/main.py --build "video.mp4" --consent

# Force hybrid from transcript only
python app/main.py --build transcript.txt --consent --hybrid

# Video-only (subtitles on raw footage)
python app/main.py --build "video.mp4" --consent --video-only

# Animation-only (ignore video input)
python app/main.py --build "video.mp4" --consent --animation-only

# Dry-run (preview timeline without rendering)
python app/main.py --build "video.mp4" --consent --dry-run

# Hybrid with options
python app/main.py --build "video.mp4" --consent \
  --head-ratio 0.5 --color-grade warm --no-ambient
```

---

## Known Limitations

1. **Scene type assignment is heuristic-only.** There is no ML model — it uses
   keyword matching and tone classification. Some scenes may get suboptimal types.

2. **Photo detection is SSIM-based.** It detects still frames by comparing
   consecutive frames for similarity. Fast-moving photos or partial overlays
   may be missed.

3. **No real speaker diarization.** Interviewer detection uses text heuristics
   (question words, short segments). A proper pyannote-based diarizer would
   improve accuracy but requires GPU and additional dependencies.

4. **Composite scenes require source video.** If `--hybrid` is forced without
   `--video`, composite and talking_head scenes fall back to animated rendering
   with black frames as placeholders for the video portion.

5. **Color grading uses FFmpeg filters, not real LUTs.** The `_generate_lut()`
   function creates simple 3D LUTs programmatically. Professional-grade grading
   would require artist-created `.cube` files.

6. **No real-time preview.** The dry-run shows the timeline plan but cannot
   preview how transitions or composites will actually look.
