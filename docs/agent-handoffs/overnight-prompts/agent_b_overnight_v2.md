# Agent B — Overnight Prompts v2: Hybrid Film Pipeline (1–15)

Repo: `<repo-root>`

**GOAL**: Transform a testimony video into a HYBRID film: ~50% original
footage (survivor speaking to camera) + ~50% AI-generated animation.
Agent B owns the visual pipeline: image generation, FilmSpec structure,
AI editor, video segmentation, visual prompts.

**Agent B's domain**: app/image/, app/filmspec/, app/editor/,
app/video/segmenter.py, app/agents/visual_planner.py,
app/agents/filmspec_composer.py, app/agents/scene_structurer.py,
app/agents/character_stabilizer.py, app/llm/client.py.

---

## Prompt 1 — DALL-E 3 Image Generation (Real API)

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Replace the placeholder image generator with REAL DALL-E 3 API
calls so animated scenes get actual illustrations.

CONTEXT: app/image/generator.py has an ImageGenerator class that
currently generates placeholder/test images. We need it to call the
OpenAI DALL-E 3 API for real image generation.

TASK:
1. Read app/image/generator.py fully.

2. Add a DALLEImageGenerator backend:
   class DALLEImageGenerator:
       def __init__(self, api_key: str | None = None):
           self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
           self.client = None
           if self.api_key:
               from openai import OpenAI
               self.client = OpenAI(api_key=self.api_key)

       def generate(
           self,
           prompt: str,
           size: str = "1024x1024",
           quality: str = "standard",
           style: str = "vivid",
           n: int = 1,
       ) -> str:
           """Generate an image and return the local file path.

           Downloads the image from the URL returned by the API.
           Saves to a deterministic path based on prompt hash.
           """

3. Add prompt engineering for testimony scenes:
   def build_testimony_prompt(
       scene: dict,
       style_profile: dict | None = None,
   ) -> str:
       """Build a DALL-E prompt optimized for testimony illustration.

       Rules:
       - Style: "Charcoal and watercolor illustration in muted earth tones"
       - Content: Derived from the scene's visual_description field
       - Never include text in the image
       - Never include recognizable faces (respect survivor privacy)
       - Focus on environments, objects, atmospheres
       - Include era-appropriate details from style_profile
       """
       base_style = (
           "Charcoal and watercolor illustration. Muted earth tones. "
           "No text. No recognizable faces. "
           "Atmospheric, documentary style. "
       )
       visual = scene.get("visual_description") or scene.get("image_prompt", "")
       era = (style_profile or {}).get("era", "")
       if era:
           base_style += f"Setting: {era}. "
       return f"{base_style}{visual}"

4. Add a fallback chain:
   a. Try DALL-E 3 (if API key available)
   b. Try DALL-E 2 (cheaper, lower quality)
   c. Fall back to placeholder (colored gradient with scene number)

5. Add rate limiting and cost tracking:
   - Max 50 images per run
   - $0.04 per standard image, $0.08 per HD
   - Log cost after generation: "Images: 10 generated, $0.40 spent"

6. Add image caching:
   - Hash the prompt
   - If an image for this prompt hash already exists, skip generation
   - This makes re-runs cheap

7. Wire into ImageGenerator.generate_from_filmspec():
   - Only generate images for scenes with scene_type in
     ("animated", "composite")
   - Skip talking_head scenes (they use video clips)
   - For composite scenes, the image is the B-roll illustration

COMMIT: "feat: DALL-E 3 image generation with prompt engineering"
```

---

## Prompt 2 — Visual Prompt Engineering for Testimony Scenes

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Generate high-quality visual prompts that produce powerful
illustrations matching the testimony content.

TASK:
1. Read app/agents/visual_planner.py.

2. Rewrite the visual prompt builder to produce DALL-E-optimized prompts:

   PROMPT TEMPLATE:
   "{style_prefix}. {composition}. {subject}. {atmosphere}. {era_details}."

   STYLE PREFIXES by scene tone:
   - grief/despair: "Dark charcoal sketch on aged paper. Heavy shadows."
   - fear: "Stark ink wash drawing. High contrast. Ominous shadows."
   - resilience: "Warm watercolor with charcoal outlines. Morning light."
   - hope: "Soft watercolor. Golden and amber tones. Gentle light."
   - neutral: "Charcoal and graphite illustration. Documentary style."
   - reflection: "Sepia-toned pencil drawing. Contemplative composition."

   COMPOSITION rules:
   - Wide shot for places: "Wide establishing view of..."
   - Medium shot for groups: "Small figures seen from behind..."
   - Close-up for objects: "Close view of a worn leather suitcase..."
   - Never full frontal faces (privacy)
   - Always include an environmental context

   ERA DETAILS (from style_profile):
   - 1930s-1940s Europe: cobblestone streets, gas lamps, wooden carts
   - Train scenes: steam locomotive, cattle cars, wooden platforms
   - Camp scenes: barbed wire, watchtowers (distant, not graphic)
   - Home scenes: narrow streets, market stalls, prayer shawls

3. Add a negative prompt list:
   NEVER include: gore, graphic violence, explicit faces, modern
   technology, happy scenes when tone is grief, text/letters,
   photorealistic humans

4. Add visual continuity tracking:
   - Track recurring visual elements across scenes
   - If "suitcase" appears in scenes 3, 5, 8 — use the same
     description ("worn brown leather suitcase with brass clasps")
   - Store in spec["visual_continuity"]

5. Update visual_planner.plan_and_apply() to set both:
   scene["visual_description"] = "detailed description for DALL-E"
   scene["image_prompt"] = "full DALL-E prompt with style"

6. Test prompt generation:
   python3 -c "
   from app.agents.visual_planner import VisualPlanner
   vp = VisualPlanner()
   scene = {
       'narration': 'We were taken from our home in the middle of the night.',
       'tone': 'fear',
       'scene_id': 'scene_03',
   }
   plan = vp._build_visual_plan(scene)
   print(plan)
   "

COMMIT: "feat: DALL-E-optimized visual prompts for testimony scenes"
```

---

## Prompt 3 — Video Segmenter: Timestamp-Based Scene Cutting

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Replace proportional video segmentation with timestamp-based
cutting that aligns video clips precisely with scene boundaries.

CONTEXT: app/video/segmenter.py currently splits video proportionally
by word count. If Whisper timestamps are available, we should use
them for precise cuts.

TASK:
1. Read app/video/segmenter.py fully.

2. Add a timestamp-based segmentation function:
   def segment_video_by_timestamps(
       video_path: str,
       scenes: list[dict],
       whisper_segments: list[dict],
       output_dir: str,
   ) -> list[VideoSegment]:
       """Cut video clips aligned with Whisper speech timestamps.

       For each scene, find the matching Whisper segments and cut
       the video from the first segment's start_time to the last
       segment's end_time. Add 0.5s padding before/after for
       smooth transitions.
       """

3. Implementation:
   a. Map each scene's narration text to Whisper segments
   b. For each scene, find the EARLIEST start_time and LATEST end_time
      among its matched Whisper segments
   c. Add padding: start_time - 0.5s, end_time + 0.5s
   d. Handle overlaps between scenes (split at midpoint)
   e. Use ffmpeg to cut: ffmpeg -ss START -to END -i input.mp4 -c copy output.mp4

4. Add smart scene boundary detection:
   - If there's a natural pause (>0.5s gap between words) near the
     scene boundary, cut at the pause
   - This produces cleaner cuts than mid-sentence splits

5. Add a verification step:
   - After cutting, probe each clip's duration
   - Warn if any clip is < 1s or > 60s
   - Warn if clips don't cover the full video duration

6. Wire into the orchestrator:
   - When whisper_segments are available AND video_path is provided,
     use segment_video_by_timestamps
   - Fall back to proportional segment_video otherwise

COMMIT: "feat: timestamp-based video segmentation"
```

---

## Prompt 4 — FilmSpec: Add scene_type Field

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Add a scene_type field to each scene in the FilmSpec that
controls how the scene is rendered in hybrid mode.

TASK:
1. Read app/filmspec/generator.py (generate_film_spec).

2. Add scene_type to every generated scene:
   scene["scene_type"] = "animated"  # default for non-video builds

3. Define valid scene types:
   VALID_SCENE_TYPES = {
       "talking_head",   # 100% original footage
       "animated",       # 100% AI illustration
       "composite",      # talking head → illustration crossfade
       "photo",          # extracted photo/archival image
   }

4. Update the scene schema in the generator:
   - When consent_granted and video will be available, default to
     "composite" (the orchestrator will refine it)
   - When no video, all scenes are "animated"

5. Add scene_type validation to app/filmspec/validator.py:
   - scene_type must be one of the valid types
   - If video_clip_paths are present but scene_type is "animated",
     warn (wasteful — video clips were generated but won't be used)

6. Add head_ratio to the scene spec:
   - For composite scenes: what portion is talking head
   - Default: 0.40 (40% face, 60% illustration)
   - Range: 0.0 to 1.0

7. Add transition_type to the scene spec:
   - What transition to use between this scene and the NEXT
   - Default: "fade"
   - Options: "fade", "fadeblack", "dissolve", "cut"

8. Update app/agents/filmspec_composer.py to preserve scene_type
   and head_ratio when composing the final spec.

COMMIT: "feat: scene_type, head_ratio, transition_type in FilmSpec"
```

---

## Prompt 5 — Editor Engine: Content-Driven Scene Type Decisions

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The AI editor should make intelligent decisions about which
scenes use original footage vs. animation based on content analysis.

CONTEXT: app/editor/engine.py creates an EditPlan with per-scene
edits. It already analyzes emotional intensity, visual potential,
and narrative weight. We need it to also set scene_type.

TASK:
1. Read app/editor/engine.py and app/editor/analyzer.py fully.

2. Add scene_type recommendation to SceneEdit:
   In app/editor/edit_plan.py, add:
   scene_type: str = "animated"  # recommended scene type
   head_ratio: float = 0.40      # for composite scenes
   transition_to_next: str = "fade"  # transition type

3. Update the EditorEngine to set scene_type based on analysis:
   Rules:
   a. EMOTIONAL PEAKS (intensity > 0.7 + grief/fear):
      → "talking_head" — show the raw emotion on the face
   b. DESCRIPTIVE CONTENT (visual_potential > 0.6):
      → "animated" — illustrate what they're describing
   c. PERSONAL MEMORY (mentions I/we/my + past tense):
      → "composite" — start with face, transition to illustration
   d. REFLECTION/SILENCE (low word density, reflective tone):
      → "talking_head" — let the silence speak
   e. FIRST SCENE: always "composite" (introduce the speaker)
   f. LAST SCENE: always "talking_head" (let them have the last word)

4. Add head_ratio variation:
   - Emotional peaks: head_ratio = 0.80 (mostly face)
   - Descriptive: head_ratio = 0.30 (mostly illustration)
   - Default: head_ratio = 0.45

5. Add transition recommendations:
   - talking_head → animated: "fade" 1.5s
   - animated → talking_head: "fadeblack" 1.0s
   - same type → same type: "dissolve" 0.5s
   - before emotional peak: "fadeblack" 1.2s (pause for impact)

6. Wire into the orchestrator:
   - After editor creates the plan, apply scene_types to scenes
   - Override the basic scene_type assignment from the orchestrator
     with the editor's more nuanced decisions

COMMIT: "feat: editor makes content-driven scene_type decisions"
```

---

## Prompt 6 — Image Style Consistency Across Scenes

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: All animated scenes should look like they came from the same
artist. Enforce visual consistency through style parameters.

TASK:
1. Read app/agents/style_architect.py.

2. Create a StyleGuide dataclass that encodes the visual rules:
   @dataclass
   class StyleGuide:
       medium: str = "charcoal and watercolor"
       palette: list[str] = field(default_factory=lambda: [
           "#2C1810", "#4A3728", "#8B7355", "#C4A35A", "#F5E6D3"
       ])
       line_weight: str = "medium"  # thin, medium, heavy
       texture: str = "rough paper"
       lighting: str = "natural, diffused"
       figure_treatment: str = "silhouettes and backs, never faces"
       composition_style: str = "wide establishing shots"

3. Generate the StyleGuide from the transcript:
   - Holocaust/WWII testimonies: charcoal + sepia watercolor
   - Immigration stories: pencil + warm watercolor
   - Political persecution: heavy ink + stark contrast
   - Default: charcoal + muted watercolor

4. Inject the StyleGuide into EVERY visual prompt:
   - Prepend style description to each DALL-E prompt
   - Add palette hex codes as reference
   - Add negative prompts to prevent style drift

5. Add visual consistency scoring:
   - After generating all images, compare them for style consistency
   - Use a simple check: are all images in similar color temperature?
   - Flag outliers for potential regeneration

6. Store the StyleGuide in the filmspec:
   spec["style_guide"] = asdict(style_guide)

COMMIT: "feat: style consistency guide for animated scenes"
```

---

## Prompt 7 — Photo Extraction from Source Video

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: When the testimony video shows photographs or documents,
extract them as high-quality still images for use as "photo" scenes.

TASK:
1. Create app/video/frame_extractor.py:

2. Add keyframe extraction:
   def extract_keyframes(
       video_path: str,
       output_dir: str,
       interval_s: float = 5.0,
   ) -> list[str]:
       """Extract one frame every interval_s seconds.
       Returns list of frame image paths."""
       ffmpeg -i video -vf "fps=1/{interval_s}" output_dir/frame_%04d.png

3. Add face detection (basic):
   def has_face(image_path: str) -> bool:
       """Check if image contains a face using Pillow.
       Uses simple heuristics: skin-tone pixels in upper third.
       For better results, use OpenCV (optional dependency)."""

4. Add photo-vs-talking-head classification:
   def classify_frame(image_path: str) -> str:
       """Classify a frame as 'talking_head', 'photo', 'document',
       or 'other'.

       Heuristics:
       - talking_head: face in center, typical interview framing
       - photo: rectangular borders, sepia/grayscale, different
         lighting than talking head
       - document: high contrast, text-heavy (many edges)
       - other: anything else
       """

5. Build a timeline of visual content:
   def build_visual_timeline(
       video_path: str,
       output_dir: str,
   ) -> list[dict]:
       """Build a frame-by-frame visual content timeline.
       Returns: [{"time_s": 10.5, "type": "photo", "frame_path": "..."}]
       """

6. Wire into the pipeline:
   - After transcription, run build_visual_timeline
   - Correlate with scene boundaries
   - If a scene overlaps with a "photo" region, mark it as
     scene_type="photo" and use the extracted frame as its image
   - Store detected photos in the project

COMMIT: "feat: photo extraction and classification from source video"
```

---

## Prompt 8 — FilmSpec Generator: Hybrid Film Mode

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: When generating a FilmSpec for a hybrid film, the generator
should produce scene specs that account for both animation and
original footage.

TASK:
1. Read app/filmspec/generator.py (generate_film_spec function).

2. Add hybrid-specific scene fields:
   For each scene, add:
   - scene_type: "animated" | "composite" | "talking_head" | "photo"
   - head_ratio: float (for composite scenes)
   - transition_type: str (to next scene)
   - original_footage_start_s: float (if video available)
   - original_footage_end_s: float (if video available)

3. Add a hybrid metadata section to the spec:
   spec["hybrid_metadata"] = {
       "mode": "hybrid",
       "source_video": video_path,
       "source_video_duration_s": duration,
       "animation_scenes": count,
       "talking_head_scenes": count,
       "composite_scenes": count,
       "photo_scenes": count,
       "target_animation_ratio": 0.50,
   }

4. When generating scenes, vary the visual_description based on
   scene_type:
   - animated: full visual prompt for DALL-E
   - composite: visual prompt for the B-roll portion only
   - talking_head: minimal visual description (just for reference)
   - photo: description of what the photo shows

5. Add duration allocation for hybrid:
   - talking_head scenes: duration matches the audio exactly
   - animated scenes: duration = audio + 1.5s (pause for the image)
   - composite scenes: duration = audio + 0.5s (transition time)
   - photo scenes: duration = audio + 2.0s (time to absorb the photo)

6. Ensure the total duration accounting works:
   total = sum(scene["duration"]) - (n-1) * crossfade_duration
   Log: "Hybrid spec: {total:.0f}s ({n} scenes)"

COMMIT: "feat: FilmSpec generator hybrid mode"
```

---

## Prompt 9 — Visual Planner: Photo vs. Animation Decisions

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The visual planner should decide which scenes benefit from
animation vs. which are better served by photos or original footage.

TASK:
1. Read app/agents/visual_planner.py.

2. Add a visual_mode recommendation to each visual plan:
   plan["visual_mode"] = "animated"  # or "photo" or "talking_head"

3. Decision rules for visual_mode:
   a. ANIMATE these:
      - Descriptions of places the survivor visited
      - Descriptions of events (trains, marches, hiding)
      - Metaphorical/symbolic content
      - Scenes with high visual_potential score

   b. Show ORIGINAL FOOTAGE for these:
      - Direct emotional statements ("I felt...", "I was terrified")
      - Dialogue with interviewer
      - Moments of silence or pausing
      - When the survivor cries or shows strong emotion

   c. Show PHOTOS for these:
      - When the video shows actual photographs
      - When the survivor references specific photos
      - Pre-war family life descriptions (pair with era photos)

4. Add a visual_weight score (0-1) that indicates how much the
   scene NEEDS visual illustration:
   - Pure narration of a visual event: 0.9
   - Emotional statement: 0.2
   - Factual recounting: 0.5
   - Silence/pause: 0.1

5. The visual_mode should influence scene_type:
   - High visual_weight + has video → "composite"
   - Low visual_weight + has video → "talking_head"
   - High visual_weight + no video → "animated"

COMMIT: "feat: visual planner decides photo vs animation per scene"
```

---

## Prompt 10 — Editor: Pacing for Hybrid Films

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Hybrid films need different pacing than pure animation films.
The rhythm of cutting between real footage and illustration creates
its own tempo.

TASK:
1. Read app/editor/engine.py (create_edit_plan method).

2. Add hybrid pacing rules:
   a. NEVER show more than 3 consecutive scenes of the same type
      (the variety IS the film's rhythm)
   b. After 2 animated scenes, insert a talking_head scene
      (ground the viewer in reality)
   c. After a heavy emotional talking_head scene, follow with an
      animated scene (give visual breathing room)
   d. Photo scenes are "rest stops" — insert them after intense sequences

3. Add pause calibration for hybrid:
   - After talking_head → animated transition: 0.5s extra silence
   - After animated → talking_head transition: 0.3s extra silence
   - After photo scenes: 1.0s silence
   - Before the closing scene: 1.5s silence

4. Add a "rhythm score" to the edit plan:
   - Measures the alternation pattern quality
   - A film that goes TH-A-TH-A-C-TH-A scores higher than
     TH-TH-TH-A-A-A (clustered types)
   - Score: number of type-changes / (total_scenes - 1)

5. If the editor detects poor rhythm, it should reorder scenes:
   - Move a talking_head scene to break up a run of animated scenes
   - Only reorder non-chronological scenes (don't break the story)

COMMIT: "feat: hybrid film pacing in editor engine"
```

---

## Prompt 11 — Character Lock for Consistent Animation

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: When the same person, place, or object appears across multiple
animated scenes, they should look consistent.

TASK:
1. Read app/filmspec/character_lock.py.

2. Build a visual reference dictionary:
   - Extract recurring entities from the transcript:
     people, places, objects
   - Assign each a fixed visual description:
     "mother": "silhouette of a woman in a long dark coat, grey hair
      in a bun, seen from behind"
     "the house": "small stone house with blue shutters, narrow cobblestone
      street, three steps to a wooden door"
     "the train": "steam locomotive with dark cattle cars, wooden slats,
      platform with a single gas lamp"

3. When building visual prompts, inject the locked descriptions:
   If scene mentions "mother" → insert the locked description
   instead of letting DALL-E interpret freely

4. Add a consistency checker:
   - After all images are generated, check that recurring entities
     appear in the same style
   - Flag inconsistencies: "mother described differently in scenes 3 vs 7"

5. Store the character lock in the filmspec:
   spec["character_lock"] = {
       "mother": {"description": "...", "scenes": [2, 5, 8]},
       "the_house": {"description": "...", "scenes": [1, 4]},
   }

COMMIT: "feat: character lock for consistent animation across scenes"
```

---

## Prompt 12 — Image Quality Validation

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Validate generated images before they go into the film.
Reject images that are too dark, too bright, contain text, or
don't match the expected content.

TASK:
1. Add app/image/validator.py:

   def validate_image(
       image_path: str,
       expected_content: str = "",
   ) -> ImageValidation:
       """Check image quality and content.

       Checks:
       - Resolution: at least 512x512
       - Not all-black or all-white
       - Color diversity: > 50 unique colors
       - Brightness: not too dark (avg brightness > 30) or
         too bright (avg brightness < 225)
       - Aspect ratio: within expected bounds
       - File size: > 10KB (not corrupt)
       """

   @dataclass
   class ImageValidation:
       passed: bool
       resolution: tuple[int, int]
       brightness: float
       color_diversity: int
       issues: list[str]

2. Integrate into the image generation pipeline:
   - After each image is generated, validate it
   - If it fails, regenerate with a modified prompt
   - Max 2 retries per scene

3. Add a text detection heuristic:
   - DALL-E sometimes adds text to images
   - Detect high-contrast small regions (possible text)
   - If detected, add "absolutely no text" to the retry prompt

4. Log validation results:
   "Image scene_03: PASS (1024x1024, brightness=128, 847 colors)"
   "Image scene_05: FAIL (too dark, brightness=22) — retrying"

COMMIT: "feat: image quality validation with auto-retry"
```

---

## Prompt 13 — Hallucination Guard for Visual Prompts

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The visual prompts must not depict anything that the survivor
didn't describe. No invented details, no Hollywood dramatization.

TASK:
1. Read app/filmspec/hallucination_guard.py.

2. Add visual prompt checking:
   def check_visual_hallucinations(
       transcript: str,
       scenes: list[dict],
   ) -> dict:
       """Check that visual descriptions are grounded in the transcript.

       For each scene's image_prompt / visual_description:
       - Extract nouns and adjectives
       - Check each against the transcript
       - Flag any that don't appear in the transcript
       - Exception: style terms (charcoal, watercolor, etc.)
       - Exception: composition terms (wide shot, silhouette, etc.)
       """

3. Build a whitelist of allowed non-transcript terms:
   STYLE_TERMS = {"charcoal", "watercolor", "pencil", "ink", "sepia",
                   "illustration", "sketch", "drawing"}
   COMPOSITION_TERMS = {"wide shot", "close-up", "silhouette",
                         "from behind", "distant view", "overhead"}
   ATMOSPHERIC_TERMS = {"misty", "dark", "shadows", "light",
                         "dawn", "dusk", "fog", "rain"}

4. Flag these hallucination types:
   - INVENTED_OBJECT: visual prompt describes an object not in transcript
   - WRONG_LOCATION: scene set in wrong place
   - ADDED_PEOPLE: people not mentioned by survivor
   - ANACHRONISM: modern objects in historical scenes
   - DRAMATIZATION: explosions, fire, etc. not mentioned

5. Severity levels:
   - HIGH: invented people or events (could misrepresent testimony)
   - MEDIUM: invented objects or details (embellishment)
   - LOW: atmospheric additions (acceptable artistic license)

6. Wire into the pipeline after visual planning:
   hal = check_visual_hallucinations(transcript_text, scenes)
   if hal["high_severity_count"] > 0:
       # Remove the offending terms from the prompt
       # Regenerate the visual description

COMMIT: "feat: visual hallucination guard for prompts"
```

---

## Prompt 14 — Scene Structurer: Hybrid-Aware Scene Breaks

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Scene breaks should be optimized for hybrid film. Break scenes
at natural visual transition points (where it makes sense to switch
from talking head to animation).

TASK:
1. Read app/agents/scene_structurer.py.

2. Add hybrid-aware scene break rules:
   a. Break BEFORE a descriptive passage starts:
      "I remember... [BREAK] There was a train at the station..."
      The "I remember" stays as talking_head, the description becomes animated.
   b. Break BEFORE a return to personal emotion:
      "...the train left the station. [BREAK] I never saw my mother again."
      The train scene is animated, the personal loss is talking_head.
   c. Break BEFORE interviewer questions:
      "...we survived. [BREAK] Q: What happened after the war?"

3. Add transition-friendly scene boundaries:
   - Each scene break should have a "transition hint":
     "emotion_to_description": suggests talking_head → animated
     "description_to_emotion": suggests animated → talking_head
     "continuation": suggests same type

4. Make scenes the right length for hybrid:
   - Minimum 10 seconds per scene (shorter clips feel choppy)
   - Maximum 45 seconds per scene (longer clips lose rhythm)
   - Target: 15-25 seconds for animated, 20-35 for talking_head

5. Add scene preamble detection:
   - Phrases like "I remember", "My mother told me", "One day"
     are preambles — they should be at the START of a scene
   - Don't put them at the END (makes transition awkward)

COMMIT: "feat: hybrid-aware scene structuring with transition hints"
```

---

## Prompt 15 — End-to-End Visual Pipeline Test

```
You are Agent B working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Verify all Agent B components work together for hybrid film
image generation and visual planning.

TASK:
1. Run Agent B tests:
   python3 -m pytest tests/ -v --tb=short -k "image or filmspec or editor or visual"
   Fix any failures.

2. Test the visual pipeline end-to-end:
   python3 -c "
   print('=== Agent B Hybrid Visual Pipeline ===')

   from app.filmspec.generator import generate_film_spec
   spec = generate_film_spec(
       'I remember my childhood in Vienna. We lived in a small apartment. '
       'One day the soldiers came. They took us to the train station. '
       'The train was dark and crowded. We arrived at the camp. '
       'After the war, I came to America.',
       speaker_name='Test Speaker',
       year_recorded=1995,
       consent_granted=True,
   )
   print(f'Generated {len(spec[\"scenes\"])} scenes')

   # Check each scene has required fields
   for i, s in enumerate(spec['scenes']):
       print(f'  Scene {i}: tone={s.get(\"tone\")}, '
             f'scene_type={s.get(\"scene_type\", \"N/A\")}, '
             f'has_visual={bool(s.get(\"visual_description\") or s.get(\"image_prompt\"))}')

   # Check style consistency
   from app.agents.style_architect import StyleArchitect
   sa = StyleArchitect()
   profile = sa.extract(
       transcript='I remember my childhood in Vienna...',
       spec=spec,
   )
   print(f'Style: era={profile.get(\"era\")}, palette={len(profile.get(\"color_palette\", []))} colors')

   print('All Agent B hybrid components OK')
   "

3. Verify image prompt quality:
   python3 -c "
   from app.agents.visual_planner import VisualPlanner
   vp = VisualPlanner()
   scene = {
       'narration': 'We were taken to the train station at dawn.',
       'tone': 'fear',
       'scene_id': 'scene_03',
   }
   plan = vp._build_visual_plan(scene)
   prompt = plan.get('visual_description', '')
   print(f'Prompt length: {len(prompt)} chars')
   print(f'Prompt: {prompt[:200]}...')
   assert len(prompt) > 20, 'Prompt too short!'
   assert 'train' in prompt.lower(), 'Missing key element!'
   print('Visual prompt quality: OK')
   "

4. Create AGENT_B_HYBRID_HANDOFF.md documenting:
   - Scene type system and how the editor decides types
   - Visual prompt template and style guide
   - Image generation pipeline (DALL-E → validate → cache)
   - Character lock system
   - Photo extraction pipeline
   - What Agent A needs: scene_type and head_ratio in each scene
   - What Agent C needs: visual prompts for quality checking

COMMIT: "feat: Agent B hybrid visual pipeline test and handoff"
```
