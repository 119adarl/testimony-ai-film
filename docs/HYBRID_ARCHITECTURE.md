# Hybrid Film Pipeline Architecture

This document describes the pipeline stages, data flow, and decision
points for building hybrid testimony films that combine original footage
with AI-generated illustrations.

## Pipeline Overview

```
Source Video
    │
    ▼
┌─────────────┐    ┌──────────────┐    ┌──────────────────┐
│  Transcribe  │───▶│  Structure   │───▶│  Hybrid Planning │
│  (Whisper)   │    │  Scenes      │    │  (scene types)   │
└─────────────┘    └──────────────┘    └────────┬─────────┘
                                                │
                                   ┌────────────┼────────────┐
                                   ▼            ▼            ▼
                              ┌─────────┐ ┌──────────┐ ┌─────────┐
                              │ Photo   │ │ Generate │ │ Segment │
                              │ Detect  │ │ Images   │ │ Video   │
                              └────┬────┘ └────┬─────┘ └────┬────┘
                                   │           │            │
                                   ▼           ▼            ▼
                              ┌──────────────────────────────────┐
                              │       Generate Audio (TTS)       │
                              └──────────────┬───────────────────┘
                                             │
                                             ▼
                              ┌──────────────────────────────────┐
                              │    Render + Color Grade          │
                              └──────────────┬───────────────────┘
                                             │
                                             ▼
                              ┌──────────────────────────────────┐
                              │    Review + Publish              │
                              └──────────────────────────────────┘
```

## Stage Details

### 1. Transcription

- **Input**: Source video file (MP4)
- **Tool**: OpenAI Whisper (local or API)
- **Output**: Full transcript text + timed word/segment data
- **State**: `CREATED` → `TRANSCRIBING` → `TRANSCRIBED`

The Whisper segments are stored in `project.whisper_segments` and used
later for subtitle timing and timestamp grounding validation.

### 2. Scene Structuring

- **Input**: Transcript text
- **Tool**: Scene structurer (LLM or heuristic segmenter)
- **Output**: Ordered list of scenes with narration, tone, duration
- **State**: `TRANSCRIBED` → `SCENE_STRUCTURING`

Each scene gets an `index`, `id`, `narration` (verbatim from transcript),
`tone` (emotional classification), and `duration` estimate.

### 3. Hybrid Planning

- **Input**: Structured scenes + source video metadata
- **Tool**: Emotional classifier + dialogue extractor + config
- **Output**: Per-scene `scene_type` assignment
- **State**: `SCENE_STRUCTURING` → `HYBRID_PLANNING`

Decision rules for scene type assignment:

| Condition | Scene Type |
|---|---|
| High emotional intensity + first-person statements | `talking_head` |
| Low intensity + narrative/descriptive content | `animated` |
| Moderate emotion + mixed content | `composite` |
| References a specific photograph | `photo` |
| First scene or last scene | `talking_head` or `composite` |
| Interviewer question detected | `talking_head` |

Constraints enforced:
- No more than 3 consecutive same-type scenes
- At least 2 different scene types per film
- Target animation ratio respected (configurable)

### 4. Photo Detection

- **Input**: Source video frames
- **Tool**: Frame extractor + SSIM-based still detection
- **Output**: List of photo regions with timestamps
- **State**: `HYBRID_PLANNING` → `PHOTO_DETECTING`

Detects moments where the original video shows a photograph (low motion,
distinct from talking-head footage). These regions are correlated with
scenes and may override the scene type to `photo`.

### 5. Parallel Asset Generation

After planning, two independent workstreams run in parallel:

#### 5a. Image Generation (animated scenes)

- **Input**: Visual prompts from filmspec
- **Tool**: DALL-E / Stable Diffusion / placeholder
- **Output**: One image per animated/composite scene
- **Parallelism**: Each scene image is an independent Celery task

#### 5b. Video Segmentation (talking_head scenes)

- **Input**: Source video + scene timestamps
- **Tool**: FFmpeg clip extraction
- **Output**: One MP4 clip per talking_head/composite scene
- **Parallelism**: Each clip is an independent Celery task

Both groups complete before rendering begins.

### 6. Audio Generation

- **Input**: Scene narrations + tone parameters
- **Tool**: Original audio (if available) or TTS
- **Output**: One audio file per scene
- **State**: → `GENERATING_AUDIO` → `AUDIO_GENERATED`

When original audio exists, scenes are aligned to the source recording
using Whisper timestamps. TTS is only used for scenes where original
audio is missing or unusable.

### 7. Rendering + Color Grading

- **Input**: Images, video clips, audio, filmspec
- **Tool**: FFmpeg-based renderer
- **Output**: `final.mp4`
- **State**: → `RENDERING` → `COLOR_GRADING` → `RENDERED`

The renderer:
1. Assembles scenes in order using the filmspec timeline
2. Applies transitions between scenes (fade, dissolve, cut, fadeblack)
3. Composites talking_head footage with animated overlays for composite scenes
4. Applies the configured color grade to unify the visual tone
5. Burns subtitles (optional)

### 8. Review + Publish

- **State**: → `REVIEWING` → `PUBLISHED` or `REVIEW_REQUIRED`

Automated checks: trust index, ethical flags, fidelity scorecard.
Projects below the confidence threshold are flagged for human review.

## Data Flow

```
project.json
  ├── source_video_path        → input to transcription + segmentation
  ├── whisper_segments          → transcription output
  ├── scene_types               → hybrid planning output
  ├── hybrid_plan               → full timeline plan
  ├── animation_ratio           → achieved ratio
  ├── original_footage_ratio    → achieved ratio
  ├── video_clip_paths          → video segmentation output
  ├── image_paths               → image generation output
  └── hybrid_profile            → configuration profile used

filmspec.json
  ├── scenes[].scene_type       → per-scene type
  ├── scenes[].visual_mode      → illustrated / footage / photo / mixed
  ├── scenes[].provenance       → origin of each media component
  ├── scenes[].head_ratio       → composite scene split ratio
  ├── scenes[].transition_type  → fade / dissolve / cut / fadeblack
  └── hybrid_metadata           → mode, ratios, photo count

build_manifest.json
  ├── fingerprint               → deterministic build hash
  ├── input_video_hash          → video content hash
  ├── transcript_hash           → transcript content hash
  ├── config_hash               → configuration hash
  └── deterministic             → whether build is reproducible
```

## Configuration

### Profiles

| Profile | Animation | Head Ratio | Best For |
|---|---|---|---|
| `documentary` | 30% | 60% | Preserving the speaker's presence |
| `artistic` | 70% | 25% | Visual storytelling emphasis |
| `balanced` | 50% | 40% | Equal weight to both modes |

### Key Settings

| Setting | Default | Range | Description |
|---|---|---|---|
| `hybrid_mode` | `true` | bool | Enable hybrid when video available |
| `hybrid_target_animation_ratio` | `0.50` | 0.0-1.0 | Target animated fraction |
| `hybrid_min_animation_ratio` | `0.25` | 0.0-1.0 | Floor for animation |
| `hybrid_max_animation_ratio` | `0.75` | 0.0-1.0 | Ceiling for animation |
| `hybrid_default_head_ratio` | `0.40` | 0.0-1.0 | Composite scene split |
| `hybrid_transition_duration_s` | `1.0` | seconds | Transition length |
| `hybrid_illustration_hold_s` | `2.0` | seconds | Extra hold on illustrations |
| `hybrid_max_consecutive_same_type` | `3` | integer | Variety constraint |
| `hybrid_color_grade` | `testimony` | string | Color grading preset |

## Contracts and Validation

The hybrid pipeline enforces three contracts at filmspec composition time:

1. **HybridPipelineContract**: scenes have valid types, first/last show
   the speaker, at least 2 types used.
2. **SceneTypeContract**: all types valid, no more than 3 consecutive
   same type, hybrid variety.
3. **VisualPromptContract**: prompt length 20-500 chars, no face
   descriptions, no anachronisms, key narration nouns present.

Violations are logged as warnings but never crash the pipeline.

## Determinism

When `DETERMINISTIC_MODE=1`:
- Image seeds derived from `scene_id + video_hash + transcript_hash`
- LLM temperature locked to 0.0
- TTS speed locked to 1.0
- All randomness flows through `DeterministicContext`

The build manifest stores a fingerprint so identical inputs always skip
unnecessary rebuilds.
