# Agent B — Overnight Prompts (1–15)

Repo: `<repo-root>`

Run these prompts sequentially in Cursor (Claude opus-4.6-high-thinking).
Each prompt builds on the previous one. Commit after each.

**Agent B's domain**: Image generation, FilmSpec quality, visual pipeline,
editor intelligence, video processing, LLM client, analysis agents.

**DO NOT TOUCH these files** (Agent A owns them):
- `app/orchestrator/sequential_orchestrator.py`
- `app/main.py`
- `app/audio/transcriber.py`
- `app/audio/tts.py`
- `app/audio/segmenter.py`
- `app/audio/ambient.py`
- `app/render/film_renderer.py`
- `app/report/build_report.py`
- `app/pipeline_logging/progress.py`

---

## Prompt 1 — DALL-E API Image Generation Fallback

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
The file app/image/generator.py wraps Stable Diffusion XL via HuggingFace
diffusers. On machines without GPU (like this Mac), it falls back to
generating placeholder colored rectangles with text. These look terrible.
The project already has an OpenAI API key configured in .env (LLM_API_KEY).
We can use it for DALL-E 3 image generation as a fallback.

TASK:
1. Read app/image/generator.py fully. Understand ImageGenerator, generate(),
   and generate_from_filmspec().

2. Add a DALL-E 3 API generation path:
   - Add a new method: generate_dalle(prompt, output_path, size="1024x1024")
   - Use the openai library (already installed) to call DALL-E 3
   - Download the returned image URL and save as PNG
   - Wrap in try/except — if DALL-E fails, fall back to placeholder

3. Update the generation priority chain in generate():
   a. Try local Stable Diffusion (if torch available and model loads)
   b. Try DALL-E 3 API (if LLM_API_KEY is set in environment)
   c. Fall back to placeholder (colored rectangle with text)
   Each level logs clearly what it's doing.

4. Read app/config.py to understand how LLM_API_KEY is loaded. Use the
   same key for DALL-E (it's the same OpenAI API key).

5. Add safety prompt engineering for DALL-E:
   - Prepend all prompts with: "Documentary-style illustration for a
     Holocaust testimony film. Respectful, dignified, historically
     accurate. No graphic violence. No faces of real people."
   - Append style hints based on the scene's tone (grief → muted charcoal,
     hope → warm sepia, fear → dark high-contrast, etc.)

6. Add rate limiting: max 1 DALL-E request per 3 seconds (to stay within
   API limits). Use time.sleep() between calls.

7. Test: run the image generator standalone:
   python3 -c "
   from app.image.generator import ImageGenerator
   gen = ImageGenerator()
   result = gen.generate(
       prompt='A quiet cobblestone street in 1940s Prague at dawn, muted tones',
       output_path='/tmp/test_dalle.png',
       scene_index=0,
   )
   print(f'Generated: {result}')
   "
   Verify it produces a real image (not a placeholder).

CONSTRAINTS:
- DALL-E 3 costs ~$0.04 per image. For a 12-scene film = ~$0.50.
  This is acceptable.
- The placeholder fallback must ALWAYS work (even without API key)
- Commit: "feat: DALL-E 3 API fallback for image generation"
```

---

## Prompt 2 — Visual Prompt Engineering for Testimony Imagery

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
Currently, visual prompts for image generation are just the narration
text copied verbatim. "I remember when we arrived at the camp" is not a
good image prompt. We need prompt engineering that transforms narration
into evocative, respectful, era-accurate visual descriptions.

The app/editor/engine.py already has _TONE_TO_IMAGE_STYLE mappings and
_extract_visual_subjects(). The app/agents/visual_planner.py exists.
The app/agents/style_architect.py exists.

TASK:
1. Create app/image/prompt_engineer.py with:

   def craft_visual_prompt(
       narration: str,
       tone: str = "neutral",
       era: str = "1940s",
       location: str = "",
       style_profile: dict | None = None,
       scene_index: int = 0,
       total_scenes: int = 1,
   ) -> str:
       """Transform narration text into an effective image generation prompt.

       Rules:
       1. Never include real people's faces or names
       2. Focus on SETTINGS, OBJECTS, ATMOSPHERE — not people
       3. Use era-appropriate details (1940s Europe, specific cities)
       4. Match the emotional tone with visual language
       5. Keep under 300 chars for DALL-E compatibility
       6. Avoid graphic violence — suggest through atmosphere
       """

2. Implement the function using these strategies:
   a. Extract concrete nouns (places, objects) from narration
   b. Map tone to visual atmosphere:
      - grief: "muted charcoal tones, soft shadows, empty spaces"
      - fear: "harsh shadows, narrow corridors, dim emergency lighting"
      - survival: "dawn light breaking through, resilient nature"
      - reflection: "soft golden hour, contemplative stillness"
      - etc.
   c. Add era markers: "1940s European architecture", "period clothing",
      "vintage grain texture"
   d. Add composition hints: "wide establishing shot" for openings,
      "intimate close-up of hands or objects" for emotional moments,
      "aerial perspective" for journey scenes
   e. Strip personal pronouns and names — replace with descriptive
      alternatives

3. Add a batch function:
   def craft_prompts_for_filmspec(spec: dict) -> list[str]:
       """Generate visual prompts for all scenes in a FilmSpec."""

4. Update app/image/generator.py's generate_from_filmspec() to use
   craft_visual_prompt() instead of raw narration text. Import and call
   it when visual_prompt is not already set or is just raw narration.

5. Test with the sample transcript scenes — verify prompts are
   evocative and respectful, not just copied narration.

CONSTRAINTS:
- Prompts must NEVER mention real people's names
- Prompts must NEVER request graphic violence or gore
- Max 300 characters per prompt (DALL-E limit)
- Commit: "feat: visual prompt engineering for testimony imagery"
```

---

## Prompt 3 — LLM Client Hardening and Multi-Provider Support

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/llm/client.py wraps OpenAI API calls for FilmSpec generation. But
it's brittle — no retry logic, no timeout handling, no streaming, and
it only supports OpenAI. The filmspec generator uses this client.

TASK:
1. Read app/llm/client.py fully.

2. Harden the LLM client:
   a. Add exponential backoff retry (3 attempts, 2s/4s/8s delays)
   b. Add proper timeout handling (30s per request)
   c. Add token counting and logging (input/output tokens per call)
   d. Add cost estimation logging (based on model pricing)
   e. Add structured error handling for common failures:
      - Rate limit (429) → retry with longer backoff
      - Context too long (400) → truncate input, retry
      - Auth failure (401) → clear error message
      - Server error (500/502/503) → retry

3. Add Anthropic Claude support as an alternative provider:
   - Add ANTHROPIC_API_KEY to app/config.py Settings
   - If LLM_PROVIDER=anthropic, use the anthropic library
   - Support claude-sonnet-4-20250514 model
   - The interface should be identical: client.generate(prompt, system)
   - Add anthropic to requirements.txt (latest version)

4. Add a model selection config:
   - In app/config.py, ensure these settings exist:
     llm_provider: str = "openai"  # or "anthropic"
     llm_model: str = "gpt-4o"
   - When provider=anthropic, default model = "claude-sonnet-4-20250514"

5. Add call logging:
   - Log every LLM call: model, input_tokens, output_tokens, latency_ms
   - Write to a calls.jsonl file in the project directory for cost tracking

6. Test: make a real LLM call (if API key available) or verify graceful
   failure without one.

CONSTRAINTS:
- Keep backward compatibility — existing code that uses LLMClient must
  work without changes
- Commit: "feat: harden LLM client with retry, timeout, and Anthropic support"
```

---

## Prompt 4 — FilmSpec Generator LLM Mode Improvements

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/filmspec/generator.py has two modes: MOCK (deterministic, no API)
and LLM (uses OpenAI). The MOCK mode produces generic scenes that don't
match the transcript well. The LLM mode exists but the prompt engineering
is basic. For the sample testimony, we need scenes that capture
the arc of the story.

TASK:
1. Read app/filmspec/generator.py fully.

2. Improve the MOCK mode to be content-aware:
   a. Instead of generating fixed generic scenes, actually analyze the
      transcript text:
      - Split into paragraphs
      - Detect emotional shifts using word lists (the analyzer in
        app/editor/analyzer.py has good lexicons — reuse them)
      - Assign tones based on content (grief, fear, survival, etc.)
      - Use actual sentences from the transcript as narration
   b. The mock mode should produce 8-14 scenes that genuinely represent
      the testimony's content, not placeholder text.

3. Improve the LLM prompt for generate_film_spec():
   a. The system prompt should specify:
      - Output format: JSON with exact schema
      - Role: "You are a documentary film editor creating a scene
        breakdown from survivor testimony"
      - Rules: use ONLY words from the transcript, no hallucination,
        each scene has narration (verbatim from transcript), tone,
        visual_prompt (evocative description, not narration), duration
      - Structure: opening hook → context → building tension →
        climax → reflection → closing
   b. Add few-shot examples in the prompt (2 short examples of good
      scene breakdowns)
   c. Validate the LLM output against the transcript — flag any
      narration text not found in the original

4. Add title generation:
   a. Generate a meaningful title from the testimony content
   b. Not "the sample speaker's Testimony" — something evocative like
      a short phrase taken from the speaker's own words
   c. Store as spec["title"]

5. Add speaker name auto-detection:
   a. Scan the transcript for "My name is..." patterns
   b. If found, use it as speaker_name in the spec
   c. If not found, keep the --speaker flag value

6. Test with the sample transcript:
   python3 -c "
   from app.filmspec.generator import generate_film_spec
   spec = generate_film_spec(
       open('app/data/transcripts/synthetic_testimony.txt').read(),
       speaker_name='Sample Speaker',
   )
   for s in spec['scenes']:
       print(f'Scene {s[\"index\"]}: [{s[\"tone\"]}] {s[\"narration\"][:80]}...')
   print(f'Title: {spec.get(\"title\", \"none\")}')
   "

CONSTRAINTS:
- MOCK mode must work without any API key
- Narration text must be verbatim from the transcript (zero hallucination)
- Commit: "feat: content-aware FilmSpec generation with improved prompts"
```

---

## Prompt 5 — Video Segmenter: Timestamp-Based Scene Splitting

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/video/segmenter.py splits video into scene clips using word-count
PROPORTIONAL timing. This means if scene 1 has 50 words and scene 2 has
100 words out of 500 total in a 5-minute video, scene 1 gets 60s and
scene 2 gets 120s. This is WRONG — it doesn't align with where the
speaker actually says those words.

Whisper provides exact timestamps for every word/segment. The transcript
segments (from app/audio/transcriber.py TranscriptSegment) have start/end
times. We should use these.

TASK:
1. Read app/video/segmenter.py fully.

2. Add a timestamp-based segmentation function:

   def segment_video_by_timestamps(
       video_path: str | Path,
       scene_narrations: list[str],
       transcript_segments: list[dict],  # [{start, end, text}, ...]
       output_dir: str | Path,
       padding_s: float = 0.5,
   ) -> list[VideoSegment]:
       """Split video using actual Whisper timestamps.

       For each scene, find where its narration text appears in the
       transcript segments (fuzzy match), then cut the video at those
       exact timestamps (with padding for smooth transitions).
       """

3. Implementation:
   a. For each scene's narration text, find the matching transcript
      segments using string similarity (simple word overlap ratio)
   b. The scene's video clip starts at the earliest matching segment's
      start_s (minus padding) and ends at the latest matching segment's
      end_s (plus padding)
   c. Handle edge cases:
      - If no match found: fall back to proportional timing for that scene
      - If scenes overlap: split at the midpoint
      - First scene starts at 0.0, last scene ends at video duration
   d. Use ffmpeg to extract each clip (same as existing code)

4. Add a helper function:
   def match_narration_to_segments(
       narration: str,
       segments: list[dict],
       threshold: float = 0.3,
   ) -> tuple[float, float]:
       """Find the start/end time of narration text in transcript segments.
       Returns (start_s, end_s). Uses word overlap matching."""

5. Update compute_scene_boundaries() to accept an optional
   transcript_segments parameter. When provided, use timestamp-based
   matching instead of proportional.

6. Test with the sample data:
   python3 -c "
   from app.video.segmenter import segment_video_by_timestamps
   import json
   # Load a filmspec and transcript segments
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   scenes = spec.get('scenes', [])
   print(f'Scenes: {len(scenes)}')
   for s in scenes[:3]:
       print(f'  [{s.get(\"tone\",\"?\")}] {s.get(\"narration\",\"\")[:60]}...')
   "

CONSTRAINTS:
- Keep the existing proportional segmentation as the default fallback
- The new function is additive — doesn't break existing behavior
- Commit: "feat: timestamp-based video segmentation using Whisper data"
```

---

## Prompt 6 — Video Aspect Ratio and Resolution Handling

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
The pipeline renders at 1024x1024 (square). But:
- The source testimony video is 640x360 (16:9)
- Most video players expect 16:9 (1920x1080 or 1280x720)
- Square video is only good for Instagram
- Upscaling 640x360 to 1024x1024 looks terrible

We need proper aspect ratio and resolution handling.

TASK:
1. Create app/video/resolution.py with:

   @dataclass
   class OutputFormat:
       width: int
       height: int
       name: str
       aspect_ratio: str

   FORMATS = {
       "1080p": OutputFormat(1920, 1080, "Full HD", "16:9"),
       "720p": OutputFormat(1280, 720, "HD", "16:9"),
       "square": OutputFormat(1024, 1024, "Square", "1:1"),
       "vertical": OutputFormat(1080, 1920, "Vertical", "9:16"),
       "4k": OutputFormat(3840, 2160, "4K", "16:9"),
   }

   def detect_source_resolution(video_path: str) -> tuple[int, int]:
       """Probe source video resolution using ffprobe."""

   def choose_output_format(
       source_width: int,
       source_height: int,
       target_format: str = "auto",
   ) -> OutputFormat:
       """Choose the best output format.
       'auto' = match source aspect ratio at highest reasonable resolution.
       Never upscale beyond 2x the source dimensions."""

   def build_scale_filter(
       source_w: int, source_h: int,
       target_w: int, target_h: int,
       method: str = "lanczos",
   ) -> str:
       """Build an ffmpeg scale+pad filter string.
       Handles letterboxing/pillarboxing with dark background."""

2. Add smart resolution handling:
   a. If source is 640x360, output at 1280x720 (2x upscale, reasonable)
   b. If source is 1920x1080, output at 1920x1080 (no upscale needed)
   c. Never upscale more than 2x — it looks terrible
   d. Use lanczos scaling for best quality
   e. Add letterboxing with dark bars (not black — dark brown #1a1410
      to match the testimony aesthetic)

3. Update app/video/segmenter.py to use the resolution module:
   - When extracting video clips, preserve original resolution
   - Don't re-encode to a fixed resolution during segmentation
   - Let the renderer handle final resolution

4. Add an OUTPUT_FORMAT environment variable:
   - Default: "auto"
   - Options: "1080p", "720p", "square", "vertical", "4k", "auto"

5. Test:
   python3 -c "
   from app.video.resolution import detect_source_resolution, choose_output_format
   w, h = detect_source_resolution('tests/sample_testimony.mp4')
   fmt = choose_output_format(w, h)
   print(f'Source: {w}x{h} → Output: {fmt.width}x{fmt.height} ({fmt.name})')
   "

CONSTRAINTS:
- Never upscale more than 2x
- Default output should match source aspect ratio
- Commit: "feat: smart resolution and aspect ratio handling"
```

---

## Prompt 7 — Editor Engine: Feed Editorial Decisions to the Renderer

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
The AI editor engine (app/editor/engine.py) produces rich editorial
decisions — head ratios, B-roll styles, transitions, pacing, emphasis,
silence amounts. But the renderer only reads a few of these fields.
The edit_plan is saved as JSON but most of its intelligence is ignored.

The orchestrator already applies some edit plan fields to scenes (head_ratio,
image_direction, silence_after_s). But many fields are lost.

TASK:
1. Read app/editor/engine.py, app/editor/edit_plan.py, and
   app/editor/analyzer.py fully.

2. Enhance the EditPlan to include renderer-ready instructions:
   Add to SceneEdit (in app/editor/edit_plan.py):
   - zoom_intensity: float (0.0=static, 1.0=dramatic Ken Burns)
   - color_temperature: str ("warm", "cool", "neutral", "cold")
   - vignette_intensity: float (0.0=none, 1.0=heavy)
   - grain_intensity: float (0.0=clean, 1.0=heavy film grain)
   - subtitle_position: str ("bottom", "top", "none")

3. Update EditorEngine._make_scene_edit() to compute these new fields:
   a. zoom_intensity: higher for tension/fear scenes, lower for
      reflection/closing
   b. color_temperature: warm for hope/resilience, cool for grief/loss,
      cold for fear/despair
   c. vignette_intensity: heavier for emotional/intimate scenes
   d. grain_intensity: heavier for historical/memory scenes, lighter
      for present-day reflection
   e. subtitle_position: "top" for opening/closing (where speaker face
      is shown), "bottom" for B-roll scenes

4. Add a method to EditPlan:
   def to_renderer_params(self) -> list[dict]:
       """Convert edit plan to renderer-compatible scene parameters.
       Returns one dict per scene with all rendering instructions."""

5. Update the to_dict() methods to include the new fields.

6. Improve the narrative analyzer (app/editor/analyzer.py):
   a. Add detection for "memory scenes" (past tense, "I remember",
      "when I was") vs "reflection scenes" (present tense, "now I
      understand", "looking back")
   b. Add a is_memory: bool field to SceneProfile
   c. Memory scenes should get warmer color temperature and heavier grain

7. Test: run the editor on the sample filmspec and print the
   enhanced edit plan.

CONSTRAINTS:
- Don't break backward compatibility — new fields have sensible defaults
- The renderer reads these fields; we're just providing them
- Commit: "feat: enhanced editor engine with renderer-ready instructions"
```

---

## Prompt 8 — FilmSpec Schema Validation Hardening

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/filmspec/validator.py validates generated FilmSpecs against a JSON
schema. But there are issues:
- The schema may be out of date with the actual data the pipeline produces
- New fields added by various agents aren't validated
- Error messages are cryptic
- No validation of CONTENT quality (only structure)

TASK:
1. Read app/filmspec/validator.py and the schema file it references.

2. Add content-quality validation (beyond schema structure):

   def validate_content_quality(spec: dict, transcript: str) -> ContentReport:
       """Validate the CONTENT quality of a FilmSpec.

       Checks:
       a. Narration fidelity: every scene's narration text appears in
          the original transcript (fuzzy match, >80% word overlap)
       b. Tone coverage: scenes shouldn't all have the same tone
          (need at least 3 distinct tones for 8+ scenes)
       c. Duration reasonableness: no scene <3s or >45s
       d. Narration completeness: the combined narration should cover
          at least 70% of the transcript's word content
       e. Scene count: 8-14 scenes for a 5-10 minute testimony
       f. No duplicate narration: scenes shouldn't repeat the same text
       g. Chronological integrity: narration order should roughly match
          transcript order
       """

   @dataclass
   class ContentReport:
       score: float  # 0.0–1.0
       issues: list[str]
       passed: bool
       details: dict

3. Add a combined validation function:
   def validate_full(spec: dict, transcript: str) -> FullValidationResult:
       """Run both schema and content validation."""

4. Improve error messages in the schema validator:
   - Instead of "required property 'narration' is missing"
   - Say "Scene 3 is missing narration text — this field is required"
   - Include the scene index and field path in every error

5. Update the existing validate_film_spec() to be more resilient:
   - Don't crash on missing top-level fields
   - Return partial results with warnings instead of failing hard

6. Test with existing filmspec files:
   python3 -c "
   import json
   from app.filmspec.validator import validate_film_spec
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   result = validate_film_spec(spec)
   print(f'Valid: {result.valid}')
   print(f'Errors: {len(result.errors) if hasattr(result, \"errors\") else \"?\"}'  )
   "

CONSTRAINTS:
- Keep backward compatibility with existing code that calls validate_film_spec
- Content validation is additive (new function, not replacing existing)
- Commit: "feat: content-quality validation for FilmSpec"
```

---

## Prompt 9 — Hallucination Guard Improvements

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/filmspec/hallucination_guard.py checks generated narration against the
original transcript to detect fabricated content. But it has weaknesses:
- It uses simple string matching which misses paraphrasing
- It doesn't check visual prompts for hallucinated details
- It doesn't verify that names, dates, and places are real

TASK:
1. Read app/filmspec/hallucination_guard.py fully.

2. Improve narration fidelity checking:
   a. Instead of exact string matching, use word-level overlap ratio:
      - Tokenize both narration and transcript into words
      - Compute Jaccard similarity between narration words and a
        sliding window of transcript words
      - Flag narration with <60% overlap as potential hallucination
   b. Handle common transformations that aren't hallucinations:
      - Pronoun changes ("I" → "she")
      - Tense changes ("ran" → "running")
      - Minor word order changes

3. Add visual prompt hallucination checking:
   def check_visual_hallucinations(
       spec: dict,
       transcript: str,
   ) -> list[dict]:
       """Check visual prompts for details not grounded in the transcript.

       Flags:
       - Specific objects not mentioned (e.g., "red bicycle" when no
         bicycle is in the transcript)
       - Specific people not mentioned (e.g., "guard with scar")
       - Specific locations not mentioned
       - Emotional states not supported by the text
       """

4. Add a fact-checking layer:
   def check_factual_claims(
       spec: dict,
       transcript: str,
   ) -> list[dict]:
       """Flag dates, numbers, and names in narration not found in transcript.

       Checks:
       - Years (1942, 1945, etc.) — must appear in transcript
       - Proper nouns — must appear in transcript
       - Specific numbers — must appear in transcript
       """

5. Combine into an enhanced check_hallucinations() function that runs
   all three checks and returns a comprehensive report.

6. Test with existing filmspec files — check if any have hallucinations.

CONSTRAINTS:
- Zero tolerance for hallucinated narration content
- Visual prompt creativity is OK, but should be grounded
- Commit: "feat: enhanced hallucination detection with visual and factual checks"
```

---

## Prompt 10 — Character Lock: Consistent Visual Descriptions Across Scenes

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/filmspec/character_lock.py has compile_visual_prompts() which adds
visual prompts to scenes. But there's no mechanism to ensure visual
CONSISTENCY across scenes — if scene 1 shows "a cobblestone street at
dawn" and scene 3 references the same location, the image generator
might produce completely different-looking streets.

Also, characters mentioned across scenes (like "my mother") should have
consistent visual descriptions even though we never show real faces.

TASK:
1. Read app/filmspec/character_lock.py fully.

2. Create a visual consistency system:

   @dataclass
   class VisualEntity:
       name: str              # "the street", "mother's hands", "the camp"
       entity_type: str       # "location", "person_detail", "object"
       description: str       # Locked visual description
       first_scene: int       # Scene where first mentioned
       scenes: list[int]      # All scenes referencing this entity

   def lock_visual_entities(
       spec: dict,
       transcript: str,
   ) -> list[VisualEntity]:
       """Extract recurring visual elements and lock their descriptions.

       When the same location/object/person-detail appears in multiple
       scenes, use the SAME visual description keywords to ensure the
       image generator produces consistent imagery.
       """

3. Implement entity extraction:
   a. Scan narration across all scenes for recurring nouns/noun phrases
   b. Group mentions of the same entity (fuzzy matching)
   c. Generate one canonical visual description per entity
   d. Apply that description to every scene's visual prompt where the
      entity appears

4. Update compile_visual_prompts() to:
   a. Call lock_visual_entities() first
   b. When building each scene's visual prompt, include the locked
      descriptions for any entities mentioned in that scene
   c. Add a "style consistency block" at the end of each prompt:
      "Consistent with: [entity descriptions]"

5. Add a verify_visual_consistency() function:
   def verify_visual_consistency(
       spec: dict,
       entities: list[VisualEntity],
   ) -> list[str]:
       """Check that all scene prompts reference their entities consistently."""

6. Test: extract visual entities from the sample filmspec.

CONSTRAINTS:
- Never include real face descriptions — only hands, silhouettes, etc.
- Entity descriptions should be abstract enough for AI generation
- Commit: "feat: visual entity locking for cross-scene consistency"
```

---

## Prompt 11 — Emotional Arc Analyzer Improvements

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/filmspec/emotional_arc.py analyzes the emotional flow of a FilmSpec.
But its arc_score computation is simplistic — it checks tone variety,
smoothness, and shape but doesn't capture the NARRATIVE arc qualities
that make a testimony film compelling. It also doesn't provide actionable
feedback for improving weak arcs.

TASK:
1. Read app/filmspec/emotional_arc.py fully.

2. Add narrative arc quality metrics:

   def analyze_narrative_arc(spec: dict) -> NarrativeArcReport:
       """Deeper analysis of the storytelling quality.

       New metrics:
       a. hook_strength: How compelling is the opening? (0.0-1.0)
          - Does it start with a striking image or statement?
          - Does it create immediate questions/curiosity?
       b. escalation_quality: Does tension build properly? (0.0-1.0)
          - Smooth escalation, not random jumps
          - Each scene adds to the stakes
       c. climax_placement: Is the climax well-positioned? (0.0-1.0)
          - Should be at 60-80% through the film
          - Not too early, not too late
       d. resolution_quality: Does the ending provide closure? (0.0-1.0)
          - Reflective tone in final scenes
          - Emotional release after tension
       e. pacing_rhythm: Does pacing vary appropriately? (0.0-1.0)
          - Mix of fast/slow scenes
          - Not monotonous
       f. silence_readiness: Are there natural pause points? (0.0-1.0)
          - Scenes that invite reflection
          - Transitions between emotional states
       """

   @dataclass
   class NarrativeArcReport:
       hook_strength: float
       escalation_quality: float
       climax_placement: float
       resolution_quality: float
       pacing_rhythm: float
       silence_readiness: float
       overall_score: float
       suggestions: list[str]  # Actionable improvement suggestions

3. Add suggestion generation:
   - If hook is weak: "Consider starting with scene X which has a
     stronger opening"
   - If pacing is flat: "Add longer pauses after scenes X and Y to
     let emotional moments breathe"
   - If climax is too early: "The most intense moment (scene X) comes
     too early — consider restructuring"

4. Integrate with the existing analyze_emotional_arc():
   - Call analyze_narrative_arc() as an additional analysis
   - Include its results in the arc metadata

5. Test with multiple filmspec files from existing projects.

CONSTRAINTS:
- Don't break existing arc analysis — this is additive
- Suggestions should be specific and actionable
- Commit: "feat: narrative arc quality analysis with actionable suggestions"
```

---

## Prompt 12 — Scene Structurer: Intelligent Transcript Segmentation

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/agents/scene_structurer.py segments a transcript into scenes. This
is THE MOST CRITICAL agent because everything downstream depends on good
scene boundaries. Currently it uses paragraph breaks and word counts to
segment — but this misses the real narrative structure.

The sample testimony has clear thematic blocks (generic outline):
1. Introduction
2. Deportation and arrival
3. Separation on arrival
4. Loss of a parent
5. Dehumanization
6. Camp hierarchy
7. Daily survival
8. Cultural life in the ghetto
9. Understanding denial
10. Emigration after the war
11. Psychology of denial
12. Defenses and belief
13. Meaning of remembrance
14. Identity and resilience
15. Reflection on human nature

TASK:
1. Read app/agents/scene_structurer.py fully.

2. Add topic-shift detection:
   a. Detect when the SUBJECT changes (not just paragraph breaks):
      - New location mentioned
      - New time period referenced
      - New person introduced
      - Shift from narrative to reflection
      - Shift from past to present tense
   b. Use these signals to find natural scene boundaries
   c. Don't split mid-paragraph unless there's a strong topic shift

3. Add scene labeling:
   a. Each scene should get a thematic label:
      - "introduction", "arrival", "trauma", "loss", "survival",
        "reflection", "resilience", "wisdom", "closing"
   b. The label helps downstream agents (visual planner, tone mapper)
      make better decisions

4. Add scene merging logic:
   a. If two consecutive scenes are very short (<30 words each) and
      have the same theme, merge them
   b. If a scene is very long (>200 words), look for internal topic
      shifts to split it

5. Add a target_scenes parameter:
   def segment(self, transcript: str, target_scenes: int = 12) -> dict:
       """Target a specific number of scenes. Merge or split to reach
       the target while respecting natural boundaries."""

6. Test with the sample transcript:
   python3 -c "
   from app.agents.scene_structurer import SceneStructurer
   s = SceneStructurer()
   result = s.segment(open('app/data/transcripts/synthetic_testimony.txt').read(), target_scenes=12)
   for scene in result['scenes']:
       print(f'Scene {scene[\"index\"]}: [{scene.get(\"label\",\"?\")}] {scene[\"text\"][:60]}...')
   "

CONSTRAINTS:
- Scene boundaries must fall between sentences, never mid-sentence
- Output 8-14 scenes for a typical 5-10 minute testimony
- Commit: "feat: intelligent scene structuring with topic-shift detection"
```

---

## Prompt 13 — Quality Check: Post-Build Output Validation

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/quality_check.py exists but may be incomplete. After a build
completes, we need automated quality checks that catch problems before
a human reviews the film. Problems include:
- Black frames (image generation failed silently)
- Silent audio (TTS failed)
- Garbled subtitles
- Duration mismatches
- Missing scenes

TASK:
1. Read app/quality_check.py (if it exists and has content).

2. Create or update app/quality_check.py with a comprehensive checker:

   @dataclass
   class QualityReport:
       overall_score: float  # 0.0–1.0
       grade: str  # A, B, C, D, F
       checks: list[QualityCheck]
       blocking_issues: list[str]
       warnings: list[str]
       passed: bool

   @dataclass
   class QualityCheck:
       name: str
       passed: bool
       score: float
       detail: str

   def run_quality_checks(
       project_dir: str,
       spec: dict | None = None,
   ) -> QualityReport:
       """Run all quality checks on a completed build."""

3. Implement these checks:
   a. VIDEO_EXISTS: final.mp4 exists and is >10KB
   b. VIDEO_DURATION: duration matches expected (within 10%)
   c. VIDEO_RESOLUTION: resolution matches configured output
   d. AUDIO_PRESENT: video has an audio track
   e. AUDIO_NOT_SILENT: audio has energy (not all zeros)
   f. FRAME_DIVERSITY: extract 5 frames at even intervals, check they're
      not all identical (would mean Ken Burns / crossfade failed)
   g. FRAME_NOT_BLACK: extracted frames are not all-black
   h. SUBTITLE_PRESENT: if SRT file exists, verify it has content
   i. FILMSPEC_VALID: filmspec.json passes schema validation
   j. SCENE_COUNT: 8-14 scenes exist
   k. IMAGE_FILES: all scene image files exist and are >1KB
   l. AUDIO_FILES: all scene audio files exist and are >1KB

4. Add a CLI-compatible function:
   def quality_check_project(project_id: str) -> QualityReport:
       """Run quality checks on a project by ID."""

5. Print a clean report:
   ╔════════════════════════════════════════════╗
   ║         QUALITY REPORT — Grade: B         ║
   ╠════════════════════════════════════════════╣
   ║ ✓ Video exists (27.4 MB)                  ║
   ║ ✓ Duration: 565s (target: 560s)           ║
   ║ ✗ Frame diversity: only 2 unique frames   ║
   ║ ✓ Audio present                           ║
   ║ ⚠ 1 scene image is placeholder            ║
   ╚════════════════════════════════════════════╝

6. Test on existing projects:
   python3 -c "
   from app.quality_check import quality_check_project
   import os
   projects = os.listdir('app/data/projects/')
   for p in projects[:3]:
       if not p.startswith('.'):
           report = quality_check_project(p)
           print(f'{p[:8]}: {report.grade} ({report.overall_score:.2f})')
   "

CONSTRAINTS:
- Checks must not modify any files
- Frame extraction uses ffmpeg (temporary files, cleaned up)
- Commit: "feat: comprehensive post-build quality checks"
```

---

## Prompt 14 — Filmspec Composer: Better Scene Assembly

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
app/agents/filmspec_composer.py takes all the analysis results (from the
15+ agents) and assembles the final FilmSpec. It's the last step before
image/audio generation. Currently it does basic assembly — we need it
to make intelligent decisions about scene ordering, emphasis, and what
to include/exclude.

TASK:
1. Read app/agents/filmspec_composer.py fully.

2. Add intelligent scene curation:
   a. If the testimony has >14 scenes, the composer should MERGE
      similar/redundant scenes rather than just truncating
   b. Use the redundancy detector results to identify merge candidates
   c. When merging, combine narration text and pick the stronger tone

3. Add opening/closing quality enforcement:
   a. The first scene MUST have a hook quality ≥ 0.5 (use the editor
      analyzer's hook detection)
   b. If the natural first scene is weak, swap it with a stronger
      scene from the first third
   c. The last scene MUST have a reflective/resolution tone
   d. If the natural last scene isn't reflective, swap or append a
      reflection scene

4. Add pacing enforcement:
   a. No three consecutive scenes should have the same tone
   b. Insert "breathing room" between high-intensity scenes by
      adjusting pause_after_seconds
   c. The middle third should have higher average intensity than
      the first or last third

5. Add a title generation method:
   def generate_title(self, spec: dict, transcript: str) -> str:
       """Extract a compelling title from the testimony.
       Look for powerful phrases: direct quotes that capture the
       essence of the story."""

   Strategy:
   - Find sentences with strong emotional words
   - Prefer first-person declarations ("I kept my name")
   - Keep under 8 words
   - Store as spec["title"]

6. Improve the verify() method:
   - Check that all scenes have narration, tone, and visual_prompt
   - Check that the emotional arc has proper shape
   - Check that no scene narration is duplicated

7. Test with existing filmspec + analysis data from a project.

CONSTRAINTS:
- Don't change the compose_from_spec() signature
- All changes must be backward-compatible
- Commit: "feat: intelligent scene curation in FilmSpec composer"
```

---

## Prompt 15 — End-to-End sample Test Run and Fix-All

```
You are Agent B working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/report/build_report.py

CONTEXT:
You've made 14 changes to the image pipeline, filmspec generation,
editor engine, video processing, and quality checking. Now we need
to verify everything works together and fix any integration issues.

TASK:
1. Run a complete dry-run of the improved pipeline. Since you can't
   touch the orchestrator, test each component individually:

   a. Test FilmSpec generation:
      python3 -c "
      from app.filmspec.generator import generate_film_spec
      transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
      spec = generate_film_spec(transcript, speaker_name='Sample Speaker')
      print(f'Title: {spec.get(\"title\", \"none\")}')
      print(f'Scenes: {len(spec[\"scenes\"])}')
      for s in spec['scenes']:
          print(f'  [{s.get(\"tone\")}] {s.get(\"narration\", \"\")[:70]}...')
      "

   b. Test visual prompt engineering:
      python3 -c "
      from app.image.prompt_engineer import craft_visual_prompt
      prompts = [
          craft_visual_prompt('We were put on a train at night. Nobody told us where it was going.', 'fear', '1940s'),
          craft_visual_prompt('I remember my mother standing on the platform.', 'grief', '1940s'),
          craft_visual_prompt('I kept my name. They could not take that.', 'resilience', '1940s'),
      ]
      for p in prompts:
          print(f'[{len(p)} chars] {p}')
      "

   c. Test image generation (DALL-E or placeholder):
      python3 -c "
      from app.image.generator import ImageGenerator
      gen = ImageGenerator()
      result = gen.generate(
          prompt='Cobblestone street in 1940s Prague, soft dawn light, muted charcoal tones',
          output_path='/tmp/test_b_img.png',
          scene_index=0,
      )
      print(f'Result: {result}')
      import os
      if os.path.exists('/tmp/test_b_img.png'):
          print(f'Size: {os.path.getsize(\"/tmp/test_b_img.png\")} bytes')
      "

   d. Test editor engine:
      python3 -c "
      import json
      from app.editor.engine import EditorEngine
      spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
      engine = EditorEngine()
      plan = engine.create_edit_plan(spec.get('scenes', []), has_video=True, speaker_name='Sample Speaker')
      print(f'Strategy: {plan.strategy}')
      print(f'Arc: {plan.arc_shape}')
      for e in plan.scene_edits[:3]:
          print(f'  Scene {e.scene_index}: head={e.head_ratio:.0%} broll={e.broll_style} pacing={e.pacing}')
      "

   e. Test quality checker:
      python3 -c "
      from app.quality_check import quality_check_project
      import os
      projects = [p for p in os.listdir('app/data/projects/') if not p.startswith('.')]
      if projects:
          report = quality_check_project(projects[0])
          print(f'Grade: {report.grade} ({report.overall_score:.2f})')
          for c in report.checks[:5]:
              print(f'  {\"✓\" if c.passed else \"✗\"} {c.name}: {c.detail[:60]}')
      "

2. Fix ANY errors that come up in the above tests. This is the fix-all
   pass — track down every import error, missing function, type error,
   or logic bug.

3. Create a test script: tests/test_agent_b_components.py
   - Import and call every module you modified
   - Verify no import errors
   - Run basic smoke tests for each function
   - This should pass with: python3 -m pytest tests/test_agent_b_components.py -v

4. Create a summary file: AGENT_B_HANDOFF.md
   Update/create this file with:
   - What you changed (file by file)
   - What the orchestrator needs to know (any new functions it should call)
   - Integration points with Agent A's files
   - Known limitations
   - Test results

5. Commit everything:
   git add -A
   git commit -m "feat: Agent B integration test and fix-all pass"

CONSTRAINTS:
- Fix bugs in YOUR files only — if the bug is in an Agent A file,
  document it in AGENT_B_HANDOFF.md
- Every test command must pass without errors
- The handoff doc must be comprehensive enough for another agent to
  integrate your changes
```

---

## Sequencing Notes

- **Prompts 1–2** fix the biggest visual blocker: replace placeholder images with
  DALL-E API generation + proper prompt engineering.
- **Prompts 3–4** improve the brain: LLM client hardening + smarter FilmSpec
  generation so scenes match the actual testimony.
- **Prompts 5–6** fix video handling: timestamp-based segmentation + proper
  resolution/aspect ratio support.
- **Prompts 7–8** add intelligence: feed editor decisions to the renderer +
  validate output quality.
- **Prompts 9–10** ensure fidelity: better hallucination detection + visual
  consistency across scenes.
- **Prompts 11–12** improve structure: narrative arc analysis + intelligent
  scene segmentation.
- **Prompts 13–14** add quality gates: post-build validation + smart scene
  curation in the composer.
- **Prompt 15** ties everything together with integration testing and a
  handoff document.

Each prompt is self-contained. If one fails, the agent should fix the issue
and commit before moving to the next. All prompts avoid Agent A's files.
