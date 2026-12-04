# Agent A — Overnight Prompts v2: Hybrid Film Pipeline (1–15)

Repo: `<repo-root>`

**GOAL**: Transform a testimony video into a HYBRID film: ~50% original
footage (survivor speaking to camera) + ~50% AI-generated animation.
The film cuts between the real person talking and artistic illustrations
of what they describe. Photos/archival images from the video are
extracted and used where appropriate.

**Agent A's domain**: Orchestration, audio pipeline, film rendering,
project model, main CLI, build reports.

**DO NOT TOUCH** files owned by Agent B, C, or D (see v1 exclusion lists).

---

## Prompt 1 — Whisper Timestamp-Driven Audio Segmentation

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Replace proportional audio segmentation with Whisper-timestamp-
driven segmentation so each scene's audio clip starts/ends at exact
word boundaries.

CONTEXT: app/audio/segmenter.py currently splits audio proportionally
by word count. But app/audio/transcriber.py produces TranscriptSegments
with exact start_time and end_time from Whisper. The scene_structurer
assigns transcript_reference_start/end character positions. We need
to BRIDGE these: find which Whisper segments belong to each scene.

TASK:
1. Read app/audio/segmenter.py and app/audio/transcriber.py fully.
2. Add a new function to segmenter.py:

   def segment_audio_by_timestamps(
       audio_path: str,
       scenes: list[dict],
       whisper_segments: list[dict],
       output_dir: str,
   ) -> list[AudioSegment]:
       """Cut audio using Whisper word-level timestamps.

       For each scene, find the Whisper segments whose text matches
       the scene narration. Use their start_time/end_time to ffmpeg-cut
       the audio precisely. Add 0.3s padding before/after for naturalness.
       """

3. The matching algorithm:
   a. For each scene, get the narration text
   b. Find the Whisper segments that contain words from this narration
   c. Use the FIRST matching segment's start_time as scene start
   d. Use the LAST matching segment's end_time as scene end
   e. Handle overlaps: if two scenes claim the same segment, split at
      the midpoint

4. Update the orchestrator integration point:
   - When whisper_segments are available (from transcription), pass
     them to segment_audio_by_timestamps instead of segment_audio
   - Store the timestamp-based segment boundaries in the project model

5. Test with the sample video:
   python3 -c "
   from app.audio.transcriber import transcribe
   result = transcribe('tests/sample_testimony.mp4', model_size='base')
   print(f'{len(result.segments)} segments, {result.word_count} words')
   for s in result.segments[:5]:
       print(f'  [{s.start_time:.1f}s-{s.end_time:.1f}s] {s.text[:60]}')
   "

COMMIT: "feat: Whisper-timestamp-driven audio segmentation"
```

---

## Prompt 2 — Scene-Type-Aware Rendering Pipeline

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The film renderer must handle THREE scene types differently:
- TALKING_HEAD: show the survivor speaking (source video clip)
- ANIMATED: show AI-generated illustration with Ken Burns
- COMPOSITE: start with talking head, crossfade to illustration

CONTEXT: render_from_filmspec() already supports video_clip_paths for
composite rendering. But it applies the same head_ratio formula to
every scene. We need CONTENT-DRIVEN rendering where each scene
explicitly declares its type.

TASK:
1. Read app/render/film_renderer.py fully (especially render_from_filmspec
   and _render_composite_scene_clip).

2. Add scene_type routing in render_from_filmspec():
   For each scene, check scene.get("scene_type"):
   - "talking_head": use _render_video_only_clip (100% source video)
   - "animated": use _render_scene_clip (100% AI image + Ken Burns)
   - "composite": use _render_composite_scene_clip with the scene's
     head_ratio (from editor)
   - "photo": NEW — render a PHOTO scene (see step 3)
   - Default (no scene_type): use existing logic

3. Add _render_photo_scene_clip():
   - Takes a photo image path + audio path
   - Renders with SLOW Ken Burns zoom (1.02x over the full duration)
   - Applies a subtle desaturation filter for archival feel
   - No subtitle overlay (let the image speak)
   - Optional sepia tint for historical photos

4. Add transition type awareness:
   - When cutting from TALKING_HEAD to ANIMATED: use 1.5s crossfade
   - When cutting from ANIMATED to TALKING_HEAD: use 1.0s fade-through-black
   - When cutting from any type to PHOTO: use 0.5s dissolve
   - Store transition_type per scene and use it in concat

5. Update the resolution handling:
   - TALKING_HEAD scenes: keep source video resolution
   - ANIMATED scenes: render at 1024x1024 then letterbox to match
   - PHOTO scenes: keep photo resolution, letterbox to match
   - ALL scenes must output the same resolution for concat

6. Test that the renderer can handle mixed scene types:
   python3 -c "
   from app.render.film_renderer import FilmRenderer
   r = FilmRenderer()
   print('scene_type routing: OK')
   print(f'Has _render_photo_scene_clip: {hasattr(r, \"_render_photo_scene_clip\")}')
   "

COMMIT: "feat: scene-type-aware rendering for hybrid films"
```

---

## Prompt 3 — Hybrid Timeline Builder in the Orchestrator

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Add a hybrid timeline builder to the orchestrator that creates
a scene-by-scene plan specifying which scenes use original footage,
which use animation, and which use photos.

CONTEXT: The orchestrator (sequential_orchestrator.py) currently treats
all scenes the same. For the hybrid film, we need a "HYBRID_PLANNED"
sub-stage that analyzes the transcript and assigns scene_type to each
scene BEFORE image generation begins.

TASK:
1. Read app/orchestrator/sequential_orchestrator.py (the _execute_pipeline
   function, specifically between the filmspec composition and image
   generation stages).

2. Add a hybrid planning stage after the editor engine (Stage 1j):

   # ── Stage 1j2: Hybrid Timeline ──────────────────────
   if has_video_input:
       for i, scene in enumerate(scenes):
           # Rules for scene_type assignment:
           # 1. First scene: always COMPOSITE (introduce the speaker)
           # 2. Last scene: always TALKING_HEAD (let them have the last word)
           # 3. Scenes with direct quotes ("my mother said..."): TALKING_HEAD
           # 4. Scenes describing specific places/events: ANIMATED
           # 5. Scenes with reflection/looking back: COMPOSITE
           # 6. Default: alternate ANIMATED and COMPOSITE
           scene["scene_type"] = _determine_scene_type(scene, i, len(scenes))

3. Implement _determine_scene_type():
   def _determine_scene_type(
       scene: dict,
       index: int,
       total: int,
   ) -> str:
       """Assign scene_type based on content analysis."""
       narration = (scene.get("narration") or "").lower()
       tone = scene.get("tone", "neutral")

       # First scene: introduce the speaker
       if index == 0:
           return "composite"

       # Last scene: let them have final word
       if index == total - 1:
           return "talking_head"

       # Direct speech patterns → show the speaker
       speech_patterns = ["i said", "i told", "i asked", "i remember",
                          "i was", "i felt", "i knew", "i think"]
       if any(p in narration for p in speech_patterns):
           # Personal memory → composite (start with face, shift to illustration)
           return "composite"

       # Descriptive content → animate it
       descriptive = ["there was", "we saw", "the camp", "the train",
                       "the house", "the street", "they took", "they came"]
       if any(p in narration for p in descriptive):
           return "animated"

       # Emotional peaks → talking head (raw emotion on face)
       if tone in ("grief", "despair", "fear"):
           return "talking_head"

       # Reflective → composite
       if tone in ("reflection", "resilience"):
           return "composite"

       # Default: alternate
       return "animated" if index % 2 == 0 else "composite"

4. Log the hybrid timeline:
   type_counts = Counter(s.get("scene_type") for s in scenes)
   logger.info("[%s] Hybrid timeline: %s", pid[:8], dict(type_counts))

5. Pass the scene_type through to rendering:
   - In the render stage, check if scene_type is set
   - If yes, use it for routing in render_from_filmspec
   - If no video_path provided, all scenes default to "animated"

6. Update the project model (add field if safe, or store in filmspec):
   - Store the hybrid_timeline as a list of {scene_index, scene_type}

COMMIT: "feat: hybrid timeline builder for mixed animation/footage films"
```

---

## Prompt 4 — Color Grading for Hybrid Consistency

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: When mixing animated scenes with real footage, the visual styles
clash. Add color grading to unify the look: desaturate live footage
slightly, warm the animation, and apply a consistent film-grade LUT.

TASK:
1. Read the render methods in app/render/film_renderer.py.

2. Add a _apply_color_grade() method to FilmRenderer:
   def _apply_color_grade(
       self,
       input_path: str,
       output_path: str,
       grade: str = "testimony",
   ) -> None:
       """Apply color grading via FFmpeg filters.

       Grades:
       - "testimony": warm shadows, slightly desaturated, soft contrast
         (eq=brightness=0.02:contrast=1.1:saturation=0.85,
          colorbalance=rs=0.03:bs=-0.02)
       - "archival": heavy desaturation, sepia tint, film grain
       - "warm": golden hour warmth, soft
       """

3. Add per-scene-type color treatment in the scene rendering:
   - TALKING_HEAD: apply light desaturation (saturation=0.9) to match
     the illustration style. Don't over-process — the face must look
     natural.
   - ANIMATED: apply slight warming (colorbalance=rs=0.02) to feel
     hand-painted, not digital.
   - PHOTO: apply archival grade (desaturation + slight sepia)
   - COMPOSITE: grade the talking-head portion only (the B-roll image
     comes pre-styled from the image generator)

4. Add a _generate_lut() function that creates a simple 3D LUT file:
   - Based on the dominant tone of the film
   - grief/despair: cooler, darker LUT
   - resilience/hope: warmer, slightly brighter LUT
   - neutral: minimal correction

5. Apply the LUT as a final pass after grain (or instead of grain):
   ffmpeg -i input.mp4 -vf "lut3d=testimony.cube" output.mp4

6. Make color grading controllable:
   - New env var: COLOR_GRADE=testimony|archival|warm|none
   - Default: "testimony"
   - "none" skips grading entirely

7. Test by verifying the filter strings are valid FFmpeg syntax.

COMMIT: "feat: color grading for visual consistency in hybrid films"
```

---

## Prompt 5 — Transition Types Between Scene Types

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Different scene transitions for different scene-type boundaries.
A hard cut from an animated watercolor to a talking head is jarring.
We need scene-type-aware transitions.

TASK:
1. Read the _concat_with_crossfade method in film_renderer.py.

2. Add transition-type-aware concatenation:
   def _concat_with_typed_transitions(
       self,
       clip_paths: list[str],
       scene_types: list[str],
       output_path: str,
   ) -> None:

3. Transition matrix (from_type → to_type → transition):
   TALKING_HEAD → ANIMATED: "fade" 1.5s (gentle entry into illustration)
   ANIMATED → TALKING_HEAD: "fadeblack" 1.0s (fade through black)
   TALKING_HEAD → TALKING_HEAD: "dissolve" 0.5s (minimal, just a breath)
   ANIMATED → ANIMATED: "fade" 0.8s (smooth flow)
   TALKING_HEAD → PHOTO: "fadeblack" 1.0s (respectful pause)
   PHOTO → TALKING_HEAD: "fade" 1.0s
   PHOTO → ANIMATED: "dissolve" 1.0s
   COMPOSITE → any: "fade" 0.8s (already has internal transition)

4. FFmpeg xfade transitions to use:
   - "fade": standard crossfade
   - "fadeblack": fade to black then fade in
   - "dissolve": pixel dissolve
   - "wipeleft": wipe from left (use sparingly)
   These all work with the xfade filter.

5. Add a brief black hold (0.5s) between emotionally heavy scenes:
   If the outgoing scene has tone grief/despair/fear AND the incoming
   scene has a different tone, insert a 0.5s black frame between them.
   This gives the viewer a moment to breathe.

6. Wire this into render_from_filmspec:
   - Collect scene_types from the spec
   - Use _concat_with_typed_transitions when scene_types are available
   - Fall back to _concat_with_crossfade when they're not

COMMIT: "feat: scene-type-aware transitions for hybrid films"
```

---

## Prompt 6 — Orchestrator: Wire Everything for Hybrid Mode

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Update _execute_pipeline to properly orchestrate the hybrid film
flow: transcription → segmentation → scene typing → image generation
(only for animated scenes) → audio segmentation (timestamp-based) →
rendering (with scene types and transitions).

TASK:
1. Read _execute_pipeline in sequential_orchestrator.py.

2. Wire the hybrid flow:
   a. After scene_type assignment, count how many scenes need images:
      animated_scenes = [s for s in scenes if s["scene_type"] in ("animated", "composite")]
      logger.info("Hybrid: %d animated + %d talking_head + %d composite",
                  count_animated, count_talking_head, count_composite)

   b. In Stage 2 (Image Generation), ONLY generate images for scenes
      that need them (animated and composite). For talking_head scenes,
      use a black placeholder (or skip entirely).
      image_paths = []
      for i, scene in enumerate(scenes):
          if scene.get("scene_type") in ("animated", "composite"):
              # Generate real image
              image_paths.append(generated_path)
          else:
              # Use black frame or first frame from video clip
              image_paths.append(placeholder_path)

   c. In Stage 3 (Audio), use timestamp-based segmentation when
      whisper segments are available:
      if project.subtitle_blocks:
          segments = segment_audio_by_timestamps(...)
      else:
          segments = segment_audio(...)  # fallback

   d. In Stage 4 (Render), pass scene_types to the renderer:
      - Collect scene_types from scenes
      - Pass to render_from_filmspec alongside video_clip_paths

3. Add a --hybrid flag to the CLI (in main.py):
   parser.add_argument("--hybrid", action="store_true",
       help="Force hybrid mode even without --video.")

4. Log the hybrid build plan:
   print(f"HYBRID BUILD PLAN:")
   for i, s in enumerate(scenes):
       stype = s.get("scene_type", "animated")
       narr_preview = (s.get("narration") or "")[:50]
       print(f"  Scene {i}: [{stype:12s}] {narr_preview}...")

5. Update _print_build_summary to show hybrid metrics:
   - Animated scenes: N
   - Talking head scenes: N
   - Composite scenes: N
   - Original footage used: X%

COMMIT: "feat: orchestrator wired for full hybrid film pipeline"
```

---

## Prompt 7 — Speaker Diarization for Interview Detection

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Detect interviewer vs. survivor speech in the testimony video.
The interviewer's questions should ALWAYS be talking_head (show both
people interacting), while the survivor's narrative answers can be
animated.

TASK:
1. Read app/audio/diarizer.py (if it exists) and app/audio/transcriber.py.

2. Improve diarization to detect interviewer questions:
   a. Questions are typically:
      - Short (< 20 words)
      - End with "?" or rising intonation
      - Contain question words: what, when, where, how, why, can, do, did
      - Preceded by a pause (the survivor stopped talking)
   b. The SURVIVOR's segments are typically:
      - Longer (20+ words)
      - Narrative/descriptive
      - May contain emotional language

3. Add an is_question flag to each subtitle block:
   For each block in subtitle_blocks:
       block["is_interviewer"] = detect_interviewer(block["text"])

4. Wire this into scene_type assignment:
   - If a scene starts with an interviewer question, make it TALKING_HEAD
   - The subsequent answer scene can be ANIMATED or COMPOSITE

5. In the subtitle rendering, style interviewer text differently:
   - Survivor text: white on semi-transparent black
   - Interviewer text: light blue (#B4DCFF) on semi-transparent black
   - Already partially implemented (see _INTERVIEWER_COLOR in film_renderer.py)

6. Test with the sample video:
   python3 -c "
   from app.audio.transcriber import transcribe
   result = transcribe('tests/sample_testimony.mp4', model_size='base')
   questions = [s for s in result.segments if '?' in s.text]
   print(f'Segments with questions: {len(questions)}/{len(result.segments)}')
   for q in questions[:5]:
       print(f'  [{q.start_time:.1f}s] {q.text}')
   "

COMMIT: "feat: interviewer detection for hybrid scene routing"
```

---

## Prompt 8 — Photo/Keyframe Detection in Source Video

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Testimonies sometimes show photographs, documents, or archival
footage. Detect these moments in the source video and extract them
as high-quality still images to use in the film.

TASK:
1. Create app/video/photo_detector.py:

   def detect_still_frames(
       video_path: str,
       threshold: float = 0.98,
       min_duration_s: float = 1.0,
   ) -> list[PhotoRegion]:
       """Detect regions where the video shows a still image.

       A still frame region is where consecutive frames are nearly
       identical (SSIM > threshold) for at least min_duration_s.
       This indicates a photograph or document is being shown.

       Returns list of PhotoRegion with start_time, end_time, and
       a representative frame path.
       """

   @dataclass
   class PhotoRegion:
       start_time: float
       end_time: float
       duration_s: float
       frame_path: str
       confidence: float

2. Implementation approach (using FFmpeg):
   a. Extract frames at 1fps: ffmpeg -i video.mp4 -vf fps=1 frame_%04d.png
   b. Compare consecutive frames using SSIM (via Pillow or numpy):
      - Convert to grayscale
      - Compute normalized cross-correlation or pixel difference
      - If difference < threshold for N consecutive frames → still region
   c. For each detected region, extract one high-quality frame at the
      midpoint

3. Add a detect_camera_cuts() function:
   def detect_camera_cuts(
       video_path: str,
       threshold: float = 0.3,
   ) -> list[float]:
       """Detect timestamps where camera cuts occur.

       Uses FFmpeg scene detection: ffmpeg -i video -vf
       "select='gt(scene,threshold)'" -vsync vfr ...

       Returns list of timestamps in seconds.
       """

4. Wire into the orchestrator:
   - After video segmentation, run photo detection
   - If a photo region overlaps with a scene, mark that scene as "photo"
   - Extract the photo and use it as the scene's image
   - Log: "Detected N photo regions in source video"

5. Test with the sample video:
   python3 -c "
   from app.video.photo_detector import detect_camera_cuts
   cuts = detect_camera_cuts('tests/sample_testimony.mp4')
   print(f'Camera cuts detected: {len(cuts)}')
   for c in cuts[:10]:
       print(f'  {c:.1f}s')
   "

COMMIT: "feat: photo and camera-cut detection in source video"
```

---

## Prompt 9 — Film Renderer: Letterboxing and Resolution Matching

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: In hybrid films, source video (640x360), AI images (1024x1024),
and photos (various) must all render to a consistent output resolution.

TASK:
1. Read the resolution handling in film_renderer.py.

2. Add intelligent resolution selection:
   def _determine_output_resolution(
       self,
       source_video_path: str | None,
       image_paths: list[str],
   ) -> tuple[int, int]:
       """Choose output resolution based on source material.

       For hybrid films:
       - If source video is 16:9 (e.g., 640x360) → output 1280x720
       - If source video is 4:3 → output 960x720
       - If no source video → 1024x576 (widescreen from square images)

       The resolution must be divisible by 2 for H.264 encoding.
       """

3. Add proper letterboxing for each content type:
   a. AI images (1024x1024 square) → letterboxed into 16:9 with dark
      bars on sides, or center-cropped with Ken Burns
   b. Source video → scaled to fit, padded if aspect ratio differs
   c. Photos → scaled to fit within the frame, padded with dark
      background, slight vignette

4. Update ALL render methods to use the determined resolution:
   - _render_scene_clip
   - _render_composite_scene_clip
   - _render_video_only_clip
   - _render_photo_scene_clip (from Prompt 2)

5. Add a 16:9 mode that crops AI images intelligently:
   - Instead of letterboxing square images, crop them to 16:9
   - Use the "rule of thirds" to determine crop position:
     if the image has a figure, center the crop on the upper third
   - This avoids the "black bars" look

6. Test resolution calculations:
   python3 -c "
   from app.render.film_renderer import FilmRenderer
   r = FilmRenderer()
   w, h = r._determine_output_resolution(
       'tests/sample_testimony.mp4', []
   )
   print(f'Output resolution: {w}x{h}')
   assert w % 2 == 0 and h % 2 == 0, 'Must be even!'
   "

COMMIT: "feat: intelligent resolution matching for hybrid films"
```

---

## Prompt 10 — SRT/VTT Export with Whisper Timing

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Generate precise subtitles timed to Whisper's word-level
timestamps, not proportional estimates.

TASK:
1. Read the subtitle export code in app/audio/transcriber.py
   (generate_subtitle_blocks, export_srt, export_vtt).

2. Improve subtitle block generation:
   a. Use Whisper's word-level timestamps when available
   b. Group words into subtitle blocks of max 10 words or 2 lines
   c. Each block should correspond to a natural phrase break:
      - Split at punctuation (periods, commas, dashes)
      - Split at pause gaps (> 0.5s between consecutive words)
      - Never split mid-word

3. Add speaker-labeled subtitles:
   - If diarization detected interviewer segments, prefix them:
     "Q: What happened next?"
     "A: We were taken to the train station."
   - Use different colors in VTT (::cue selectors)

4. Add a subtitle validation function:
   def validate_subtitles(
       blocks: list[SubtitleBlock],
       total_duration: float,
   ) -> list[str]:
       """Check subtitle quality:
       - No overlapping blocks
       - No gaps > 5 seconds (probably missing content)
       - No blocks longer than 10 seconds
       - No blocks shorter than 0.3 seconds
       - Total subtitle coverage > 80% of audio
       """

5. Wire into the orchestrator:
   - After subtitle export, run validation
   - Log any issues
   - Store validation results in the project

COMMIT: "feat: Whisper-precise subtitle timing"
```

---

## Prompt 11 — Audio Crossfade and Silence Between Scenes

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Add proper audio transitions between scenes in the hybrid film.
When cutting from a talking-head scene to an animated scene, the
audio shouldn't just hard-cut — it should fade smoothly.

TASK:
1. Read the audio fade handling in _render_scene_clip.

2. Add scene-boundary audio treatment:
   a. When the NEXT scene is animated (no video), add a 0.3s audio
      fade-out at the end of the current talking-head scene
   b. When the CURRENT scene is animated and the PREVIOUS was
      talking-head, add a 0.3s audio fade-in
   c. When the original audio is used, add a subtle room-tone fill
      during any silence gaps between scenes

3. Add intentional silence moments:
   a. After scenes with grief/despair tone, add 1-2 seconds of silence
   b. Before the final scene (closing), add 1 second of silence
   c. These silences are PART of the film — they let the viewer absorb

4. Add ambient audio under animated scenes only:
   a. When rendering an animated scene, mix the ambient audio louder
      (the illustration benefits from atmosphere)
   b. When rendering a talking-head scene, reduce or mute ambient
      (the real voice should be clean)

5. Wire into the render pipeline via the scene dict:
   scene["audio_fade_in"] = 0.3
   scene["audio_fade_out"] = 0.3
   scene["silence_before_s"] = 0.0
   scene["silence_after_s"] = 1.5

COMMIT: "feat: audio crossfades and silences for hybrid films"
```

---

## Prompt 12 — Build Report with Hybrid Film Metrics

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The build report should show hybrid-specific metrics: how much
of the film uses original footage vs. animation, scene type breakdown,
transition types used, and photo regions detected.

TASK:
1. Read app/report/build_report.py.

2. Add hybrid metrics to the build report:
   a. Scene type breakdown:
      - Talking head: N scenes (X% of duration)
      - Animated: N scenes (X% of duration)
      - Composite: N scenes (X% of duration)
      - Photo: N scenes (X% of duration)
   b. Original footage metrics:
      - Source video duration: Xs
      - Used in film: Xs (Y%)
      - Unused footage: Xs (Z%)
   c. Animation metrics:
      - Images generated: N
      - Image generation time: Xs
      - Average image quality: (if available)
   d. Transition breakdown:
      - fade: N, fadeblack: N, dissolve: N
   e. Photo regions:
      - Detected: N photos
      - Used in film: N

3. Add a hybrid summary to the HTML report:
   - Visual timeline showing scene types as colored blocks:
     🟦 = talking head, 🟧 = animated, 🟩 = composite, 🟨 = photo
   - Duration bar chart per scene

4. Print the hybrid summary in the CLI output:
   ── Hybrid Film ─────────────────────────────────
   Scene types ........ 4 talking, 5 animated, 3 composite
   Original footage ... 42% of film duration
   Animation .......... 38% of film duration
   Composite .......... 20% of film duration

COMMIT: "feat: hybrid film metrics in build report"
```

---

## Prompt 13 — Progress Tracking for Hybrid Builds

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Hybrid builds have more stages. Update progress tracking to
show where we are in the hybrid pipeline.

TASK:
1. Read app/pipeline_logging/progress.py.

2. Update ProgressTracker stages for hybrid mode:
   - Transcription (if input is video/audio)
   - Scene Structuring
   - Hybrid Timeline Planning
   - Photo Detection
   - Image Generation (only for animated/composite scenes)
   - Audio Segmentation
   - Rendering
   - Color Grading
   - Post-Processing (watermark, subtitles, chapters)

3. Add per-scene progress within stages:
   - "Image Generation: scene 3/8 (animated)"
   - "Rendering: scene 5/12 (talking_head)"

4. Add ETA estimation:
   - Track time per scene for each stage
   - Estimate remaining time: avg_time * remaining_scenes

5. Print progress in a clean format:
   [▓▓▓▓▓▓▓░░░░░░░░] 47% | Images: 4/8 | ETA: 2m 15s

COMMIT: "feat: hybrid-aware progress tracking with ETA"
```

---

## Prompt 14 — CLI: Hybrid Mode Flags and Defaults

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Make the CLI intuitive for hybrid builds. A user should be able
to run: python app/main.py --build "tests/sample_testimony.mp4"
--consent and get a hybrid film automatically.

TASK:
1. Read app/main.py.

2. Update the CLI to detect hybrid mode automatically:
   a. If input is a video file AND no --video-only flag:
      → automatically enable hybrid mode
   b. Add --video-only flag: render only the source video with
      subtitles (no animation, no compositing)
   c. Add --animation-only flag: generate only animated scenes
      (ignore source video, use TTS)
   d. Default (no flags): hybrid mode

3. Add hybrid-specific CLI options:
   --head-ratio 0.4    # default head/broll ratio for composite scenes
   --photo-detect      # enable photo detection in source video
   --color-grade warm  # color grading style
   --no-ambient        # disable ambient audio
   --widescreen        # force 16:9 output (crop square images)

4. Update the build summary output for hybrid mode:
   print("Mode: HYBRID (animation + original footage)")
   print(f"Scene breakdown: {n_animated} animated, {n_talking} talking head, ...")

5. Add a --dry-run flag that shows the hybrid timeline plan
   without generating any images or rendering:
   python app/main.py --build "tests/sample_testimony.mp4" \
     --consent --dry-run
   → prints the hybrid timeline and exits

COMMIT: "feat: CLI hybrid mode with auto-detection and dry-run"
```

---

## Prompt 15 — End-to-End Hybrid Film Test

```
You are Agent A working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Run a full end-to-end test of the hybrid film pipeline using
the sample video and verify the output.

TASK:
1. Run all Agent A tests:
   python3 -m pytest tests/ -v --tb=short -k "not slow"
   Fix any failures.

2. Run a component check:
   python3 -c "
   print('=== Agent A Hybrid Components ===')
   from app.render.film_renderer import FilmRenderer
   r = FilmRenderer()
   print(f'FilmRenderer: scene_type support = {hasattr(r, \"_render_photo_scene_clip\")}')

   from app.audio.segmenter import segment_audio
   print('Audio segmenter: OK')

   from app.audio.transcriber import transcribe
   print('Transcriber: OK')

   print('All Agent A hybrid components OK')
   "

3. Run a dry-run hybrid build (if --dry-run implemented):
   python3 app/main.py --build "tests/sample_testimony.mp4" \
     --consent --resource-override --dry-run

4. Verify the hybrid timeline makes sense:
   - First scene should be COMPOSITE or TALKING_HEAD
   - Last scene should be TALKING_HEAD
   - Mix of scene types throughout
   - No two identical scene types in a row for >3 consecutive scenes

5. Create AGENT_A_HYBRID_HANDOFF.md documenting:
   - New scene_type system: talking_head/animated/composite/photo
   - How the hybrid timeline is built
   - How transitions work between scene types
   - How resolution matching works
   - What Agent B needs to know (generate images only for animated scenes)
   - What Agent C needs to know (analysis agents should set scene_type)
   - Known limitations

6. Commit everything.

COMMIT: "feat: Agent A hybrid film pipeline integration and handoff"
```
