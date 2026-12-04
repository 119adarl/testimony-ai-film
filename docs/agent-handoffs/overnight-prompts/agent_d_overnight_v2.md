# Agent D — Overnight Prompts v2: Hybrid Film Pipeline (1–15)

Repo: `<repo-root>`

**GOAL**: Transform a testimony video into a HYBRID film: ~50% original
footage (survivor speaking to camera) + ~50% AI-generated animation.
Agent D owns the API layer, workflow/state machine, Celery tasks,
agent contracts, FilmSpec schema, configuration, emotional classifier,
transcript integrity, dialogue extractor, symbolic restraint, utilities,
project management, deterministic builds, and documentation.

**Agent D's domain**: api/, workflow/, app/tasks/, app/agents/contract.py,
app/agents/filmspec_agent.py, app/agents/emotional_classifier.py,
app/agents/transcript_integrity.py, app/agents/dialogue_extractor.py,
app/agents/symbolic_restraint.py, schema/filmspec_schema.json,
config/default_config.yaml, app/config.py, app/utils/,
app/project/project_model.py.

---

## Prompt 1 — Emotional Classifier: Scene-Type Recommendations

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The emotional classifier should recommend scene_type based on
the emotional content of each scene. Intense personal emotions →
talking_head. Descriptive/narrative content → animated.

CONTEXT: app/agents/emotional_classifier.py classifies scenes by
emotional tone. For hybrid films, this classification directly
informs whether we show the speaker's face or an illustration.

TASK:
1. Read app/agents/emotional_classifier.py fully.

2. Add a scene_type_recommendation field to the classification output:
   classification = {
       "tone": "grief",
       "confidence": 0.85,
       "intensity": 0.9,
       "secondary_tone": "fear",
       "scene_type_recommendation": "talking_head",
       "scene_type_reason": "High emotional intensity — face conveys grief better than illustration",
   }

3. Recommendation rules:
   a. TALKING_HEAD when:
      - intensity > 0.7 (strong emotion on face)
      - tone in (grief, despair, anger, joy)
      - text contains first-person emotional statements
      - "I felt", "I cried", "I was afraid", "I was happy"

   b. ANIMATED when:
      - intensity < 0.4 (narrative/descriptive, not intensely emotional)
      - text describes places, events, objects
      - "there was a", "we saw", "the camp", "the train"
      - tone in (neutral, reflection)

   c. COMPOSITE when:
      - intensity 0.4-0.7 (moderate emotion with visual content)
      - text mixes personal emotion with description
      - "I remember walking through the gate and seeing..."
      - tone in (resilience, nostalgia)

   d. PHOTO when:
      - text references a specific photograph
      - "this is a picture of", "here you can see"
      - text describes family/people in a photo context

4. Add a context window:
   - Don't just classify the current scene in isolation
   - Consider the PREVIOUS scene's type recommendation
   - If previous was talking_head, prefer animated for variety
   - If previous was animated, prefer composite or talking_head

5. Add negation awareness:
   - "I was NOT afraid" → lower intensity than "I was afraid"
   - "We did NOT see anyone" → less visual than "We saw people"
   - Negation reduces the emotional intensity by 0.2

6. Test:
   python3 -c "
   from app.agents.emotional_classifier import EmotionalClassifier
   ec = EmotionalClassifier()
   result = ec.classify('I remember the fear in my mother'\''s eyes when they came for us.')
   print(f'Tone: {result[\"tone\"]}, Intensity: {result[\"intensity\"]}')
   print(f'Scene type: {result.get(\"scene_type_recommendation\", \"N/A\")}')
   "

COMMIT: "feat: emotional classifier recommends scene_type for hybrid"
```

---

## Prompt 2 — Transcript Integrity: Timestamp Grounding

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The transcript integrity validator must verify that scene
narrations are grounded in the original transcript AND that their
timestamp positions are accurate.

TASK:
1. Read app/agents/transcript_integrity.py fully.

2. Add timestamp-aware validation:
   def validate_with_timestamps(
       scenes: list[dict],
       transcript: str,
       whisper_segments: list[dict] | None = None,
   ) -> dict:
       """Validate narration fidelity with timestamp checking.

       For each scene:
       1. Verify narration text exists in the transcript (existing)
       2. If whisper_segments available, verify that the scene's
          time range matches the expected position
       3. Check for text that was SKIPPED between scenes
       """

3. Add gap detection:
   - Find transcript text between scenes that's not in ANY scene
   - Calculate: gap_text_ratio = skipped_words / total_words
   - If > 20% of transcript is skipped, warn:
     "20% of testimony omitted — important content may be missing"

4. Add coverage visualization:
   def visualize_coverage(
       transcript: str,
       scenes: list[dict],
   ) -> str:
       """Return a text visualization of what's covered:
       ████████░░░████████████░░████████████████░░░░████████
       [scene1]     [scene2]     [scene3]            [scene4]
       █ = covered, ░ = skipped
       """

5. Add importance-weighted coverage:
   - Not all skipped text is equally important
   - Skip "uh", "um", filler words → fine
   - Skip names, dates, places → bad (important content missed)
   - Flag: "Important omission: survivor's sister's name 'Sarah' not
     in any scene"

6. Wire into the pipeline:
   - Run after scene_structuring
   - Store coverage percentage in the project
   - Log gaps and omissions

COMMIT: "feat: timestamp-grounded transcript integrity validation"
```

---

## Prompt 3 — Dialogue Extractor: Interview Question Detection

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Detect interviewer questions in the testimony and mark them.
Interview segments should always be shown as talking_head (show both
speaker and interviewer interacting).

TASK:
1. Read app/agents/dialogue_extractor.py fully.

2. Add interview detection:
   def extract_dialogue(
       transcript: str,
       whisper_segments: list[dict] | None = None,
   ) -> DialogueResult:
       """Identify dialogue patterns in the transcript.

       Detects:
       - Interviewer questions (short, often starts with Q:)
       - Survivor responses (long, narrative)
       - Back-and-forth exchanges
       """

3. Question detection heuristics:
   a. Explicit markers: "Q:", "Interviewer:", "Question:"
   b. Short sentences ending with "?"
   c. Sentences starting with question words (what, when, where, etc.)
   d. Voice change detection (different speaker via diarization)
   e. Sentences that are notably shorter than surrounding text
      (interviewer questions tend to be 5-15 words, survivor answers 20-100+)

4. Output format:
   DialogueResult = {
       "segments": [
           {"type": "question", "text": "Can you tell me about your childhood?",
            "start_s": 10.5, "end_s": 13.2},
           {"type": "answer", "text": "I was born in Vienna...",
            "start_s": 13.5, "end_s": 45.8},
       ],
       "question_count": 12,
       "dialogue_ratio": 0.15,
   }

5. Wire into scene_type decisions:
   - Scenes containing questions → "talking_head"
   - Store question locations for subtitle styling
   - Mark question blocks with different subtitle color

6. Add speaker tracking:
   speakers = {
       "survivor": {"word_count": 4500, "estimated_name": "Sample"},
       "interviewer": {"word_count": 120, "role": "interviewer"},
   }

COMMIT: "feat: dialogue extraction for interview detection"
```

---

## Prompt 4 — Symbolic Restraint for Hybrid Films

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Symbolic elements in animated scenes must be restrained and
grounded in the transcript. No heavy-handed symbolism that wasn't
in the survivor's own words.

TASK:
1. Read app/agents/symbolic_restraint.py fully.

2. Add hybrid-specific restraint rules:

   a. ANIMATED scenes CAN include:
      - Objects mentioned in the transcript (suitcase, train, bread)
      - Environmental elements (rain, snow, darkness)
      - Subtle atmospheric symbolism (empty chair = absence)
      - Only symbols that the SURVIVOR used or described

   b. ANIMATED scenes MUST NOT include:
      - Heavy religious symbolism (unless the survivor mentioned it)
      - National flags or political symbols (unless in transcript)
      - Stars, barbed wire, or similar unless mentioned
      - Abstract metaphors the survivor didn't use

   c. TALKING_HEAD scenes: no symbolism needed (real footage)

   d. PHOTO scenes: no added symbolism (use photo as-is)

   e. COMPOSITE scenes: symbolism only in the animated B-roll portion

3. Add a symbol budget per film:
   - Max 5 symbolic elements across the entire film
   - Each must be justified by a transcript quote
   - Budget tracking: symbols_used / symbols_max

4. For each proposed symbol, require justification:
   symbol_proposal = {
       "symbol": "empty chair at a table",
       "scene_index": 4,
       "transcript_grounding": "My mother's chair was always empty after that",
       "approved": True,
   }

5. Flag ungrounded symbols:
   - "Dove in flight" → not in transcript → REJECTED
   - "Barbed wire" → mentioned in testimony → APPROVED (restrained)

COMMIT: "feat: symbolic restraint for hybrid film visual prompts"
```

---

## Prompt 5 — Agent Contracts for Hybrid Pipeline

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Add contract wrappers for hybrid-specific agent interactions
to ensure reliable input/output across the pipeline.

TASK:
1. Read app/agents/contract.py and app/agents/filmspec_agent.py.

2. Add a HybridPipelineContract:
   class HybridPipelineContract(AgentContract):
       """Contract for the hybrid film pipeline.

       Validates:
       - Input: transcript + video path → must exist
       - Output: filmspec with scene_types → must be valid
       - Invariant: every scene has a valid scene_type
       - Invariant: first scene shows the speaker
       - Invariant: last scene shows the speaker
       """

3. Add scene_type contracts:
   class SceneTypeContract(AgentContract):
       """Validate scene_type assignments.

       Input: list of scenes with tone, narration, position
       Output: list of scenes with scene_type assigned
       Post-conditions:
       - Every scene has scene_type in VALID_TYPES
       - At least 2 different scene types (it's a HYBRID)
       - No more than 3 consecutive same-type scenes
       """

4. Add visual prompt contracts:
   class VisualPromptContract(AgentContract):
       """Validate that visual prompts are grounded.

       Input: scene narration + transcript
       Output: visual prompt string
       Post-conditions:
       - Prompt length 20-500 characters
       - No faces described
       - No modern anachronisms
       - Key nouns from narration present in prompt
       """

5. Add a ContractRegistry that tracks all contracts:
   registry = ContractRegistry()
   registry.register(HybridPipelineContract())
   registry.register(SceneTypeContract())
   registry.register(VisualPromptContract())

6. Wire contracts into the pipeline:
   - Each agent call is wrapped: contract.validate_input → agent.run → contract.validate_output
   - Failures are logged but don't crash the pipeline

COMMIT: "feat: agent contracts for hybrid pipeline validation"
```

---

## Prompt 6 — FilmSpec Schema: Hybrid Fields

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Update the JSON Schema for FilmSpec to include all hybrid
film fields.

TASK:
1. Read schema/filmspec_schema.json.

2. Add hybrid fields to the scene schema:
   {
     "scene_type": {
       "type": "string",
       "enum": ["talking_head", "animated", "composite", "photo"],
       "default": "animated"
     },
     "head_ratio": {
       "type": "number",
       "minimum": 0.0,
       "maximum": 1.0,
       "default": 0.40,
       "description": "Fraction of scene showing talking head (composite only)"
     },
     "transition_type": {
       "type": "string",
       "enum": ["fade", "fadeblack", "dissolve", "cut"],
       "default": "fade"
     },
     "visual_mode": {
       "type": "string",
       "enum": ["illustrated", "footage", "photo", "mixed"],
       "default": "illustrated"
     },
     "provenance": {
       "type": "object",
       "properties": {
         "video_source": {"type": "string"},
         "image_source": {"type": "string"},
         "audio_source": {"type": "string"},
         "narration_source": {"type": "string"}
       }
     }
   }

3. Add hybrid_metadata to the top-level spec:
   {
     "hybrid_metadata": {
       "type": "object",
       "properties": {
         "mode": {"type": "string", "enum": ["animation_only", "hybrid", "footage_only"]},
         "source_video_duration_s": {"type": "number"},
         "animation_ratio": {"type": "number"},
         "talking_head_ratio": {"type": "number"},
         "photo_count": {"type": "integer"}
       }
     }
   }

4. Update the required fields:
   - scene_type is OPTIONAL (backwards compatible)
   - If hybrid_metadata.mode == "hybrid", then scene_type is REQUIRED

5. Validate the schema is valid JSON Schema:
   python3 -c "
   import json
   from jsonschema import Draft7Validator
   schema = json.load(open('schema/filmspec_schema.json'))
   Draft7Validator.check_schema(schema)
   print('Schema is valid')
   "

6. Test validation with a hybrid filmspec:
   python3 -c "
   from app.filmspec.validator import validate_film_spec
   spec = {
       'version': '1.0',
       'title': 'Test',
       'scenes': [
           {'scene_id': 's1', 'narration': 'test', 'tone': 'neutral',
            'scene_type': 'talking_head', 'confidence': 0.8},
           {'scene_id': 's2', 'narration': 'test', 'tone': 'grief',
            'scene_type': 'animated', 'confidence': 0.8},
       ],
       'consent': {'rights_granted': True},
   }
   result = validate_film_spec(spec)
   print(f'Valid: {result.valid}')
   "

COMMIT: "feat: FilmSpec schema with hybrid scene fields"
```

---

## Prompt 7 — Configuration for Hybrid Mode

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Add configuration options for the hybrid pipeline so users
can tune the behavior.

TASK:
1. Read app/config.py and config/default_config.yaml.

2. Add hybrid configuration to Settings:
   # Hybrid film settings
   hybrid_mode: bool = True  # Enable hybrid when video is available
   hybrid_target_animation_ratio: float = 0.50  # 50% animation target
   hybrid_min_animation_ratio: float = 0.25  # At least 25% animation
   hybrid_max_animation_ratio: float = 0.75  # At most 75% animation
   hybrid_default_head_ratio: float = 0.40  # Default for composite scenes
   hybrid_photo_detection: bool = True  # Detect photos in source video
   hybrid_color_grade: str = "testimony"  # Color grading style
   hybrid_transition_duration_s: float = 1.0  # Default transition duration
   hybrid_illustration_hold_s: float = 2.0  # Extra hold on illustrations
   hybrid_max_consecutive_same_type: int = 3  # Max same-type scenes in a row

3. Add to default_config.yaml:
   hybrid:
     mode: true
     target_animation_ratio: 0.50
     min_animation_ratio: 0.25
     max_animation_ratio: 0.75
     default_head_ratio: 0.40
     photo_detection: true
     color_grade: "testimony"
     transition_duration_s: 1.0
     illustration_hold_s: 2.0
     max_consecutive_same_type: 3

4. Add env var overrides:
   HYBRID_MODE=1
   HYBRID_ANIMATION_RATIO=0.50
   HYBRID_HEAD_RATIO=0.40
   HYBRID_COLOR_GRADE=testimony

5. Add configuration profiles:
   profiles:
     documentary:
       hybrid_target_animation_ratio: 0.30  # more original footage
       hybrid_default_head_ratio: 0.60
     artistic:
       hybrid_target_animation_ratio: 0.70  # more animation
       hybrid_default_head_ratio: 0.25
     balanced:
       hybrid_target_animation_ratio: 0.50
       hybrid_default_head_ratio: 0.40

6. Add a config validation function:
   def validate_hybrid_config(settings) -> list[str]:
       issues = []
       if settings.hybrid_min_animation_ratio > settings.hybrid_max_animation_ratio:
           issues.append("min_animation_ratio > max_animation_ratio")
       if not 0.0 <= settings.hybrid_default_head_ratio <= 1.0:
           issues.append("head_ratio must be 0.0-1.0")
       return issues

COMMIT: "feat: hybrid mode configuration with profiles"
```

---

## Prompt 8 — State Machine: Hybrid-Specific States

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The state machine should reflect the hybrid pipeline's
additional stages.

TASK:
1. Read workflow/state_machine.py.

2. Add hybrid-specific states:
   class ProjectState(Enum):
       CREATED = "created"
       TRANSCRIBING = "transcribing"
       TRANSCRIBED = "transcribed"
       SCENE_STRUCTURING = "scene_structuring"
       HYBRID_PLANNING = "hybrid_planning"  # NEW: deciding scene types
       PHOTO_DETECTING = "photo_detecting"  # NEW: finding photos in video
       PLANNED = "planned"
       GENERATING_IMAGES = "generating_images"
       IMAGES_GENERATED = "images_generated"
       SEGMENTING_VIDEO = "segmenting_video"  # NEW: cutting video clips
       GENERATING_AUDIO = "generating_audio"
       AUDIO_GENERATED = "audio_generated"
       RENDERING = "rendering"
       COLOR_GRADING = "color_grading"  # NEW
       RENDERED = "rendered"
       REVIEWING = "reviewing"
       REVIEW_REQUIRED = "review_required"
       PUBLISHED = "published"
       FAILED = "failed"

3. Define valid transitions:
   TRANSITIONS = {
       "created": ["transcribing"],
       "transcribing": ["transcribed", "failed"],
       "transcribed": ["scene_structuring"],
       "scene_structuring": ["hybrid_planning"],
       "hybrid_planning": ["photo_detecting", "planned"],
       "photo_detecting": ["planned", "failed"],
       "planned": ["generating_images"],
       "generating_images": ["images_generated", "failed"],
       "images_generated": ["segmenting_video", "generating_audio"],
       "segmenting_video": ["generating_audio", "failed"],
       "generating_audio": ["audio_generated", "failed"],
       "audio_generated": ["rendering"],
       "rendering": ["color_grading", "rendered", "failed"],
       "color_grading": ["rendered", "failed"],
       "rendered": ["reviewing"],
       "reviewing": ["review_required", "published"],
       "review_required": ["published", "failed"],
   }

4. Add transition hooks:
   - on_enter_hybrid_planning: log "Assigning scene types..."
   - on_enter_photo_detecting: log "Scanning video for photos..."
   - on_enter_color_grading: log "Applying color grade..."
   - on_enter_rendered: emit completion event

5. Wire into the project model:
   project.advance(ProjectState.HYBRID_PLANNING)

COMMIT: "feat: state machine with hybrid pipeline states"
```

---

## Prompt 9 — API: Hybrid Build Endpoint

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Add a REST API endpoint for triggering hybrid film builds
and checking their status.

TASK:
1. Read api/main.py.

2. Add hybrid build endpoints:

   POST /api/builds/hybrid
   Body: {
       "video_path": "path/to/testimony.mp4",
       "speaker_name": "Sample Speaker",
       "year_recorded": 1995,
       "language": "en",
       "consent_granted": true,
       "hybrid_profile": "balanced",
       "options": {
           "animation_ratio": 0.50,
           "head_ratio": 0.40,
           "color_grade": "testimony",
           "photo_detection": true
       }
   }
   Response: {
       "project_id": "uuid",
       "status": "created",
       "message": "Hybrid build started"
   }

3. Add status endpoint:
   GET /api/builds/{project_id}/status
   Response: {
       "project_id": "uuid",
       "status": "generating_images",
       "progress": {
           "current_stage": "Image Generation",
           "scenes_completed": 3,
           "scenes_total": 10,
           "eta_seconds": 120
       },
       "hybrid_plan": {
           "talking_head": 4,
           "animated": 5,
           "composite": 3,
           "photo": 0
       }
   }

4. Add a preview endpoint:
   GET /api/builds/{project_id}/preview
   Response: redirect to preview video file or streaming URL

5. Add a timeline endpoint:
   GET /api/builds/{project_id}/timeline
   Response: {
       "scenes": [
           {"index": 0, "type": "composite", "start_s": 0.0,
            "end_s": 15.3, "narration_preview": "I was born..."},
           ...
       ]
   }

6. Add Pydantic models for request/response validation.

7. Test:
   python3 -c "
   from api.main import app
   from fastapi.testclient import TestClient
   client = TestClient(app)
   resp = client.get('/api/health')
   print(f'Health: {resp.status_code}')
   "

COMMIT: "feat: REST API for hybrid film builds"
```

---

## Prompt 10 — Celery Tasks for Parallel Hybrid Processing

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Hybrid builds have independent stages that can run in parallel.
Add Celery tasks that parallelize image generation and video segmentation.

TASK:
1. Read app/tasks/pipeline.py.

2. Add hybrid-specific tasks:

   @celery_app.task(bind=True)
   def task_transcribe(self, video_path: str, language: str) -> dict:
       """Transcribe video → return whisper segments."""

   @celery_app.task(bind=True)
   def task_hybrid_plan(self, project_id: str) -> dict:
       """Assign scene types based on content analysis."""

   @celery_app.task(bind=True)
   def task_generate_scene_image(self, project_id: str, scene_index: int) -> dict:
       """Generate one scene image. Can run in parallel."""

   @celery_app.task(bind=True)
   def task_segment_video_scene(self, project_id: str, scene_index: int) -> dict:
       """Cut one video clip for a scene. Can run in parallel."""

3. Add task chaining for the hybrid pipeline:
   chain = (
       task_transcribe.s(video_path, language)
       | task_hybrid_plan.s(project_id)
       | group(
           task_generate_scene_image.s(project_id, i)
           for i in animated_scenes
       )
       | task_render.s(project_id)
   )

4. Add parallel image generation:
   - For animated scenes, generate all images in parallel
   - For talking_head scenes, extract video clips in parallel
   - These two groups can ALSO run in parallel with each other

5. Add progress tracking via Celery:
   - Update project status on each task completion
   - Emit progress events that the API can serve

6. Add error handling:
   - If one image generation fails, continue with others
   - Track failed scenes and handle in the renderer

COMMIT: "feat: Celery tasks for parallel hybrid processing"
```

---

## Prompt 11 — Project Model: Hybrid Metadata

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The project model must store all hybrid-specific metadata
so builds can be inspected and resumed.

TASK:
1. Read app/project/project_model.py fully.

2. Add hybrid fields to the Project model:
   # Hybrid film fields
   hybrid_mode: bool = False
   source_video_path: str | None = None      # already exists, ensure populated
   source_video_duration: float | None = None # already exists
   scene_types: list[str] | None = None       # per-scene type assignments
   hybrid_plan: dict | None = None            # the full hybrid timeline plan
   photo_regions: list[dict] | None = None    # detected photo regions
   animation_ratio: float | None = None       # achieved animation ratio
   original_footage_ratio: float | None = None
   video_clip_paths: list[str] | None = None  # already exists
   color_grade_applied: str | None = None
   hybrid_profile: str = "balanced"
   whisper_segments: list[dict] | None = None # raw Whisper output

3. Add hybrid summary methods:
   def hybrid_summary(self) -> dict:
       """Return a summary of the hybrid build."""
       if not self.scene_types:
           return {"mode": "animation_only"}
       from collections import Counter
       type_counts = Counter(self.scene_types)
       total = len(self.scene_types)
       return {
           "mode": "hybrid",
           "scene_count": total,
           "talking_head": type_counts.get("talking_head", 0),
           "animated": type_counts.get("animated", 0),
           "composite": type_counts.get("composite", 0),
           "photo": type_counts.get("photo", 0),
           "animation_ratio": self.animation_ratio,
           "original_footage_ratio": self.original_footage_ratio,
       }

4. Update save_to_disk / load_from_disk:
   - Ensure all new fields are serialized/deserialized
   - Handle backwards compatibility (old projects without hybrid fields)

5. Add validation:
   def validate_hybrid(self) -> list[str]:
       issues = []
       if self.hybrid_mode and not self.source_video_path:
           issues.append("Hybrid mode requires a source video")
       if self.scene_types:
           from collections import Counter
           types = Counter(self.scene_types)
           if len(types) == 1:
               issues.append("Hybrid film has only one scene type")
       return issues

COMMIT: "feat: project model with hybrid metadata fields"
```

---

## Prompt 12 — Deterministic Hybrid Builds

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Hybrid builds should be reproducible. Given the same input
video and configuration, the output should be identical (or nearly so).

TASK:
1. Read app/utils/deterministic.py.

2. Add hybrid-specific determinism:
   def compute_hybrid_build_fingerprint(
       video_path: str,
       transcript: str,
       config: dict,
   ) -> str:
       """Compute a deterministic fingerprint for a hybrid build.

       Inputs hashed:
       - Video file hash (first 1MB + last 1MB for speed)
       - Transcript hash
       - Hybrid config hash (animation_ratio, head_ratio, etc.)
       - Agent versions hash

       This fingerprint is used to:
       - Skip rebuilds if inputs haven't changed
       - Verify builds match expectations
       - Cache intermediate results
       """

3. Add deterministic scene_type assignment:
   - Scene types are derived from content analysis, which is deterministic
   - The emotional classifier uses lexical heuristics (deterministic)
   - The editor engine's emphasis scores are deterministic
   - Therefore scene_type assignments should be the same every time

4. Add a determinism check:
   def verify_determinism(
       project_a: Project,
       project_b: Project,
   ) -> dict:
       """Compare two builds of the same input.

       Checks:
       - Same number of scenes
       - Same scene_type assignments
       - Same narration text
       - Similar durations (within 2%)
       """

5. Seed all random components:
   - Image generation: use deterministic seed from content hash
   - Audio segmentation: purely deterministic (timestamp-based)
   - Rendering: FFmpeg is deterministic with same inputs

6. Add a build manifest:
   manifest = {
       "fingerprint": "abc123...",
       "input_video_hash": "...",
       "transcript_hash": "...",
       "config_hash": "...",
       "scene_count": 10,
       "scene_types": ["composite", "animated", ...],
       "build_time_s": 123.4,
       "deterministic": True,
   }
   Save to project_dir/build_manifest.json

COMMIT: "feat: deterministic hybrid builds with fingerprinting"
```

---

## Prompt 13 — Project Manager: Hybrid Project Utilities

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Utilities for managing hybrid projects: listing, comparing,
exporting, cleaning.

TASK:
1. Read app/utils/project_manager.py.

2. Add hybrid-aware project listing:
   def list_projects(
       filter_mode: str | None = None,  # "hybrid", "animation", "all"
   ) -> list[dict]:
       """List projects with hybrid metadata.

       Returns:
       [
           {
               "id": "abc123",
               "status": "RENDERED",
               "mode": "hybrid",
               "speaker": "Sample Speaker",
               "scene_types": {"talking_head": 4, "animated": 5},
               "duration_s": 320.5,
               "animation_ratio": 0.52,
               "disk_mb": 45.2,
           }
       ]
       """

3. Add project comparison:
   def compare_projects(
       project_a_id: str,
       project_b_id: str,
   ) -> dict:
       """Compare two projects (e.g., two builds of the same testimony).

       Compares:
       - Scene count and types
       - Duration
       - Fidelity scores
       - Animation ratio
       - Narration coverage
       """

4. Add project export:
   def export_project(
       project_id: str,
       output_dir: str,
       include_assets: bool = True,
   ) -> str:
       """Export a project as a zip archive.

       Includes:
       - filmspec.json
       - final.mp4
       - subtitles.srt, subtitles.vtt
       - build_report.html
       - provenance.json
       - timeline.png (if preview rendered)
       """

5. Add batch cleanup:
   def cleanup_projects(
       keep_rendered: bool = True,
       older_than_days: int = 30,
   ) -> dict:
       """Clean up old/failed projects.

       Returns: {"deleted": N, "freed_mb": X.X}
       """

COMMIT: "feat: hybrid project management utilities"
```

---

## Prompt 14 — Documentation: Hybrid Pipeline Guide

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Write documentation explaining how to use the hybrid film
pipeline from start to finish.

TASK:
1. Update the README.md with a Hybrid Film section:

   ## Hybrid Film Mode

   Testimony can create hybrid films that intercut between the
   survivor speaking on camera and AI-generated illustrations.

   ### Quick Start

   ```bash
   python app/main.py --build "path/to/testimony.mp4" --consent
   ```

   This will:
   1. Transcribe the video using Whisper
   2. Structure the transcript into scenes
   3. Assign scene types (talking_head, animated, composite)
   4. Generate illustrations for animated scenes
   5. Cut video clips for talking_head scenes
   6. Render the hybrid film with transitions

   ### Output
   - `final.mp4` — the hybrid film
   - `subtitles.srt` — timed subtitles
   - `filmspec.json` — the full specification
   - `build_report.html` — quality report

   ### Scene Types
   - **talking_head**: Original footage of the survivor speaking
   - **animated**: AI-generated illustration (charcoal/watercolor)
   - **composite**: Starts with the survivor, crossfades to illustration
   - **photo**: Still image extracted from the video

2. Add a HYBRID_ARCHITECTURE.md:
   Document the pipeline stages, data flow, and decision points.

3. Add configuration examples:
   - Documentary style (70% footage, 30% animation)
   - Artistic style (30% footage, 70% animation)
   - Balanced (50/50)

4. Add troubleshooting:
   - "All scenes are talking_head" → Check hybrid_mode config
   - "Images are placeholders" → Set OPENAI_API_KEY
   - "Transitions are jarring" → Increase transition_duration_s

COMMIT: "docs: hybrid film pipeline documentation"
```

---

## Prompt 15 — End-to-End Agent D Integration Test

```
You are Agent D working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Verify all Agent D components work together for the hybrid
pipeline.

TASK:
1. Run all tests:
   python3 -m pytest tests/ -v --tb=short
   Fix any failures from Agent D's components.

2. Test the component chain:
   python3 -c "
   print('=== Agent D Hybrid Components ===')

   from app.agents.emotional_classifier import EmotionalClassifier
   ec = EmotionalClassifier()
   result = ec.classify('I remember the fear when they came for us.')
   print(f'EmotionalClassifier: tone={result[\"tone\"]}, '
         f'recommendation={result.get(\"scene_type_recommendation\", \"N/A\")}')

   from app.agents.transcript_integrity import TranscriptIntegrityValidator
   tiv = TranscriptIntegrityValidator()
   print('TranscriptIntegrity: OK')

   from app.agents.dialogue_extractor import DialogueExtractor
   de = DialogueExtractor()
   print('DialogueExtractor: OK')

   from app.agents.symbolic_restraint import SymbolicRestraintPlanner
   sr = SymbolicRestraintPlanner()
   print('SymbolicRestraint: OK')

   from app.config import settings
   print(f'Config: hybrid_mode={getattr(settings, \"hybrid_mode\", \"N/A\")}')

   print('All Agent D hybrid components OK')
   "

3. Test the project model:
   python3 -c "
   from app.project.project_model import Project
   p = Project(transcript_path='test.txt')
   p.scene_types = ['composite', 'animated', 'talking_head', 'animated', 'talking_head']
   summary = p.hybrid_summary() if hasattr(p, 'hybrid_summary') else {'mode': 'N/A'}
   print(f'Hybrid summary: {summary}')
   print('Project model hybrid fields: OK')
   "

4. Test the schema:
   python3 -c "
   import json
   from pathlib import Path
   schema_path = Path('schema/filmspec_schema.json')
   if schema_path.exists():
       schema = json.loads(schema_path.read_text())
       scene_props = schema.get('properties', {}).get('scenes', {}).get('items', {}).get('properties', {})
       has_scene_type = 'scene_type' in scene_props
       print(f'Schema has scene_type: {has_scene_type}')
   else:
       print('Schema file not found — will be created')
   "

5. Test the API:
   python3 -c "
   try:
       from api.main import app
       from fastapi.testclient import TestClient
       client = TestClient(app)
       resp = client.get('/api/health')
       print(f'API health: {resp.status_code}')
   except Exception as e:
       print(f'API not ready yet: {e}')
   "

6. Create AGENT_D_HYBRID_HANDOFF.md documenting:
   - Emotional classifier scene_type recommendations
   - Transcript integrity with timestamp grounding
   - Dialogue extraction for interview detection
   - Symbolic restraint rules for hybrid films
   - Agent contracts for hybrid pipeline
   - Schema changes for hybrid fields
   - Configuration system for hybrid mode
   - State machine hybrid states
   - API endpoints for hybrid builds
   - Project model hybrid metadata
   - Deterministic build fingerprinting
   - What other agents need from Agent D

COMMIT: "feat: Agent D hybrid pipeline integration and handoff"
```
