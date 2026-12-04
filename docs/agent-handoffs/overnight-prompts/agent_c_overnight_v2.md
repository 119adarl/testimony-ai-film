# Agent C — Overnight Prompts v2: Hybrid Film Pipeline (1–15)

Repo: `<repo-root>`

**GOAL**: Transform a testimony video into a HYBRID film: ~50% original
footage (survivor speaking to camera) + ~50% AI-generated animation.
Agent C owns the analysis agents, security layer, simple renderer,
pipeline logging, testing, and scripts.

**Agent C's domain**: app/agents/narration_composer.py,
app/agents/tone_mapper.py, app/agents/meta_reviewer.py,
app/agents/duration_planner.py, app/agents/structural_critic.py,
app/agents/propaganda_guard.py, app/agents/legal_reviewer.py,
app/agents/redundancy_detector.py, app/agents/scene_transition.py,
app/agents/fidelity_scorecard.py, app/agents/thematic_extractor.py,
app/agents/temporal_extractor.py, app/agents/location_extractor.py,
app/security/, app/render/simple_renderer.py, app/render/chapters.py,
app/pipeline_logging/, tests/, scripts/.

---

## Prompt 1 — Narration Composer: Scene-Type-Aware Composition

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The narration composer must produce different narration styles
depending on scene_type. Talking-head scenes need shorter narration
(the face does the work), animated scenes need richer descriptions
(the words paint what we see), and composite scenes need transitional
narration.

TASK:
1. Read app/agents/narration_composer.py fully.

2. Add scene_type awareness to compose_and_apply():
   For each scene, check scene.get("scene_type"):

   a. "talking_head":
      - Keep narration EXACTLY as the transcript (verbatim)
      - No embellishment — the survivor's own words
      - Can be longer (the face carries the emotion)
      - Subtitle-optimized: split at natural pauses

   b. "animated":
      - Narration should be SLIGHTLY condensed (fewer words)
      - Focus on the visual elements described
      - The illustration carries half the meaning
      - Add pause markers where the viewer should absorb the image:
        "[PAUSE 1.5s]" after key visual descriptions

   c. "composite":
      - Start with direct personal narration (for the talking-head part)
      - Transition to descriptive narration (for the illustration part)
      - Add a natural bridge phrase: "And I could see..." or "Before us..."
      - The text should mirror the visual transition

   d. "photo":
      - Minimal narration — let the photo speak
      - Just a caption-like sentence: "My family, 1938."
      - If the transcript describes the photo, use that quote

3. Add word count targets per scene_type:
   - talking_head: no limit (matches transcript)
   - animated: max 80% of transcript words for that segment
   - composite: 90% of transcript words
   - photo: max 15 words

4. Add a "narration_style" field to each scene:
   scene["narration_style"] = "verbatim" | "condensed" | "transitional" | "caption"

5. Verify that all narration passes the fidelity check:
   - Every word in the narration must come from the original transcript
   - No invented words, phrases, or paraphrasing
   - The condensation only REMOVES words, never ADDS them

COMMIT: "feat: scene-type-aware narration composition"
```

---

## Prompt 2 — Tone Mapper: Hybrid-Aware Voice Parameters

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: When the film alternates between talking-head and animated
scenes, the tone mapping should account for the scene_type. The
original audio plays on talking-head scenes, so tone mapping only
matters for the rare TTS scenes and for metadata.

TASK:
1. Read app/agents/tone_mapper.py fully.

2. Add scene_type awareness:
   For talking_head scenes:
   - Mark tone_params["use_original_audio"] = True
   - No TTS parameters needed
   - But still capture the tone for ambient audio mixing:
     grief → minimal ambient, fear → low drone, hope → gentle strings

   For animated scenes:
   - If using original audio: tone_params["use_original_audio"] = True
   - If using TTS (rare): apply full tone parameters
   - Add ambient_volume: how loud the ambient track should be
     grief → 0.05, fear → 0.10, neutral → 0.08, hope → 0.12

   For composite scenes:
   - The audio plays continuously across the transition
   - tone_params should NOT change mid-scene
   - Use the dominant tone for the full scene

3. Add a "transition_mood" that describes the emotional shift
   between scenes:
   - rising: previous scene was darker, this one is lighter
   - falling: previous scene was lighter, this one is darker
   - steady: same emotional register
   - contrast: sharp emotional shift (needs a pause between)

4. Wire transition_mood into the rendering:
   - "contrast" transitions should have a 1s black hold
   - "rising" transitions can be shorter (0.3s)
   - "falling" transitions should be gentler (0.8s fade)

5. Add ambient audio selection per tone:
   - grief: low cello drone, very quiet
   - fear: tense strings, slightly louder
   - resilience: soft piano, medium
   - hope: warm strings, gentle swell
   - neutral: minimal room tone only

COMMIT: "feat: hybrid-aware tone mapping with ambient selection"
```

---

## Prompt 3 — Duration Planner: Hybrid Scene Timing

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Hybrid films need different duration planning. Talking-head
scenes follow the original audio exactly. Animated scenes need
extra time for the viewer to absorb the illustration. Photo scenes
need contemplation time.

TASK:
1. Read app/agents/duration_planner.py fully.

2. Add scene_type-aware duration planning:

   a. "talking_head" (original audio):
      - Duration = exact audio length (from Whisper timestamps)
      - pause_after = 0.5s (brief breath)
      - NO modification — the real timing IS the right timing

   b. "animated" (illustration):
      - Duration = audio length + illustration_hold_s
      - illustration_hold_s = 2.0s for descriptive content
      - illustration_hold_s = 1.0s for action content
      - This gives the viewer time to take in the image

   c. "composite" (transition):
      - Duration = audio length + 0.5s
      - The head_ratio determines how long the face shows
      - The transition itself takes ~1s of the duration

   d. "photo":
      - Duration = audio length + 3.0s
      - Extra time for the viewer to study the photo
      - If the narration is very short, min duration = 5.0s

3. Add total duration constraints:
   - For a hybrid film from a 30-minute testimony:
     Target ~8-12 minutes of film
   - This means we're using ~30-40% of the original testimony
   - The scene_structurer should have selected the most impactful moments

4. Add a rhythm pattern checker:
   - Scene durations should vary (not all 15s, not all 30s)
   - Short scenes (10-15s) create urgency
   - Long scenes (25-35s) create contemplation
   - A good rhythm alternates: short-medium-long-short-medium-long
   - Flag if >3 consecutive scenes have similar duration (±3s)

5. Wire into the spec:
   scene["planned_duration_s"] = calculated_duration
   scene["illustration_hold_s"] = hold_time  # for animated only
   scene["contemplation_time_s"] = 0.0  # extra hold for photos

COMMIT: "feat: hybrid-aware duration planning with scene types"
```

---

## Prompt 4 — Structural Critic: Hybrid Film Structure

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The structural critic should validate that the hybrid film
has a good structure: proper alternation between scene types, a
narrative arc, and appropriate use of each format.

TASK:
1. Read app/agents/structural_critic.py fully.

2. Add hybrid-specific critique rules:

   a. SCENE TYPE DISTRIBUTION:
      - Film should be 30-70% animation and 30-70% original footage
      - If >80% is one type, flag: "IMBALANCED: too much {type}"
      - Photo scenes should be <15% of total

   b. SCENE TYPE ALTERNATION:
      - No more than 3 consecutive scenes of the same type
      - If violated: "MONOTONOUS: 4+ consecutive {type} scenes"
      - Ideal: alternate every 1-2 scenes

   c. NARRATIVE ARC WITH SCENE TYPES:
      - Opening: should include talking_head (introduce the speaker)
      - Rising action: mix of animated and composite
      - Climax: talking_head (raw emotion) or composite (visual + emotion)
      - Falling action: animated (reflection, wider view)
      - Closing: talking_head (let the speaker close)

   d. TRANSITION QUALITY:
      - After emotional talking_head → animated: needs a breathing pause
      - After animated → talking_head: should feel like "coming back"
      - Jarring transitions (fear → hope with no bridge): flag

   e. FIRST AND LAST SCENE RULES:
      - First scene MUST show the speaker (talking_head or composite)
      - Last scene MUST show the speaker (talking_head)
      - Violation = hard fail

3. Add a hybrid_structural_score (0-1):
   - 0.25: scene type distribution
   - 0.25: alternation quality
   - 0.25: narrative arc fit
   - 0.25: transition quality

4. If the score is < 0.4, suggest reordering or scene_type changes.

COMMIT: "feat: structural critic for hybrid film validation"
```

---

## Prompt 5 — Meta Reviewer: Hybrid Film Quality Assessment

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The meta reviewer should assess the final hybrid film quality,
including how well the animation and footage work together.

TASK:
1. Read app/agents/meta_reviewer.py fully.

2. Add hybrid-specific quality checks:

   a. VISUAL COHERENCE:
      - Do the animated scenes match the visual style guide?
      - Are the transitions between types smooth?
      - Score: 0-1 based on style consistency

   b. AUDIO CONTINUITY:
      - Does the original audio flow naturally across scene types?
      - Are there jarring volume changes at transitions?
      - Score: 0-1 based on audio smoothness

   c. NARRATIVE FLOW:
      - Does the story make sense when cutting between types?
      - Are the scene_type assignments appropriate for the content?
      - Score: 0-1 based on content-type alignment

   d. EMOTIONAL IMPACT:
      - Are emotional peaks shown as talking_head (face visible)?
      - Are descriptive passages illustrated (animated)?
      - Score: 0-1 based on emotional format fit

   e. DURATION APPROPRIATENESS:
      - Is the hybrid film an appropriate length for the source material?
      - Not too short (missing key moments) or too long (dragging)?
      - Score: 0-1 based on duration vs. content density

3. Add a publish_readiness_hybrid score:
   publish_readiness = (
       visual_coherence * 0.20 +
       audio_continuity * 0.20 +
       narrative_flow * 0.25 +
       emotional_impact * 0.20 +
       duration_appropriateness * 0.15
   )

4. Update the recommendation thresholds:
   - PUBLISH_READY: score >= 0.75
   - REVIEW_REQUIRED: score >= 0.50
   - REJECT: score < 0.50

COMMIT: "feat: meta reviewer for hybrid film quality"
```

---

## Prompt 6 — Fidelity Scorecard: Original Footage Usage

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The fidelity scorecard should track how faithfully the hybrid
film uses original footage and how accurate the animated scenes are.

TASK:
1. Read app/agents/fidelity_scorecard.py fully.

2. Add hybrid fidelity metrics:

   a. FOOTAGE_FIDELITY:
      - What % of the original testimony is used in the film?
      - How accurately are the talking-head clips cut?
      - Are important moments preserved?
      - Score: used_duration / total_important_duration

   b. ANIMATION_FIDELITY:
      - Do the illustrations match the transcript descriptions?
      - Are there visual hallucinations (invented details)?
      - Score: from the hallucination guard results

   c. NARRATION_FIDELITY (existing):
      - Is the narration verbatim from the transcript?
      - Score: word-level match percentage

   d. TEMPORAL_FIDELITY:
      - Does the film preserve chronological order?
      - Are timestamps accurate?
      - Score: from temporal extractor results

   e. REPRESENTATION_COVERAGE:
      - What % of the transcript's key themes are represented?
      - Are any important topics omitted?
      - Score: themes_represented / total_themes

3. Add a hybrid fidelity grade:
   fidelity_grade = weighted_average(
       footage_fidelity * 0.30,
       animation_fidelity * 0.20,
       narration_fidelity * 0.25,
       temporal_fidelity * 0.10,
       representation_coverage * 0.15,
   )

4. Grade tiers:
   - A (>= 0.85): museum-quality, publishable
   - B (>= 0.70): good, minor issues
   - C (>= 0.55): acceptable, review recommended
   - D (< 0.55): significant issues, rework needed

COMMIT: "feat: hybrid fidelity scorecard with coverage metrics"
```

---

## Prompt 7 — Scene Transition Validator: Animation↔Footage

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Validate that transitions between animation and original
footage scenes are smooth, not jarring.

TASK:
1. Read app/agents/scene_transition.py fully.

2. Add hybrid transition validation:

   a. VISUAL TRANSITION:
      - Check: does the transition type match the scene_type change?
      - talking_head → animated MUST use "fade" (1.0+ seconds)
      - animated → talking_head MUST use "fadeblack" (0.8+ seconds)
      - Violation: "JARRING_TRANSITION: {from_type} → {to_type} uses {transition}"

   b. CONTENT CONTINUITY:
      - The narration should flow across transitions
      - If the talking_head ends mid-sentence and the animated scene
        continues it, that's GOOD (seamless)
      - If there's a topic change at the transition, the transition
        should be longer (1.5s+)

   c. EMOTIONAL CONTINUITY:
      - Sharp emotional shifts at type transitions feel wrong
      - grief (talking_head) → hope (animated) needs a bridge
      - Flag: "EMOTIONAL_WHIPLASH: {tone_a} → {tone_b} without bridge"

   d. PACING CONTINUITY:
      - If scenes before the transition were short (< 15s), the
        transition should be shorter too (0.5s)
      - If scenes were long (> 25s), transitions can be longer (1.5s)

3. Score each transition 0-1:
   transition_score = visual * 0.30 + content * 0.30 + emotional * 0.25 + pacing * 0.15

4. Flag transitions with score < 0.4 as "hard_breaks"

5. Suggest fixes for each hard_break:
   - "Consider adding a 1s black hold before this transition"
   - "Consider changing scene_type to 'composite' for smoother blend"
   - "Consider swapping scene order to improve emotional flow"

COMMIT: "feat: hybrid transition validator"
```

---

## Prompt 8 — Simple Renderer: Quick Hybrid Preview

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Build a fast preview renderer that creates a low-quality
preview of the hybrid film in <30 seconds (vs. minutes for full render).

TASK:
1. Read app/render/simple_renderer.py.

2. Rewrite SimpleRenderer for hybrid preview:
   class HybridPreviewRenderer:
       def render_preview(
           self,
           spec: dict,
           output_path: str,
           image_dir: str | None = None,
           video_path: str | None = None,
       ) -> str:
           """Generate a quick preview of the hybrid film.

           - Animated scenes: show image for 3 seconds (no Ken Burns)
           - Talking_head scenes: show a 3-second clip from source video
           - Composite: show 1.5s video + 1.5s image
           - Photo: show photo for 3 seconds
           - No audio (speed!)
           - No subtitles (speed!)
           - Low resolution (480p)
           - Concat with hard cuts (no crossfade)
           """

3. Implementation using FFmpeg concat demuxer:
   a. For each scene, create a 3-second clip:
      - animated: ffmpeg -loop 1 -i image.png -t 3 -vf scale=640:360 clip.mp4
      - talking_head: ffmpeg -ss start -t 3 -i video.mp4 -vf scale=640:360 clip.mp4
      - Add a small text overlay with scene_type label
   b. Write concat list file
   c. ffmpeg -f concat -i list.txt -c copy preview.mp4

4. Add a scene_type color bar at the top of each scene:
   - Blue bar: talking_head
   - Orange bar: animated
   - Green bar: composite
   - Yellow bar: photo
   This makes it easy to see the rhythm at a glance.

5. Add a timeline image (PNG) showing the scene layout:
   - Horizontal bar chart
   - Each scene is a colored block proportional to duration
   - Scene numbers inside each block
   - Export as timeline.png

6. Wire into the CLI:
   python app/main.py --build video.mp4 --consent --preview

COMMIT: "feat: quick hybrid preview renderer"
```

---

## Prompt 9 — Security: Watermark for Hybrid Films

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The watermark system must track hybrid-specific provenance:
which footage is original and which is generated.

TASK:
1. Read app/security/watermark.py fully.

2. Add hybrid provenance metadata to the watermark:
   watermark_data = {
       "project_id": pid,
       "source_video_hash": sha256(video_bytes)[:16],
       "original_footage_ratio": 0.52,
       "generated_content_ratio": 0.48,
       "scene_types": {"talking_head": 5, "animated": 4, "composite": 3},
       "image_generator": "DALL-E 3" or "placeholder",
       "narration_source": "original_audio",
       "timestamp": iso_now(),
   }

3. Add content provenance per scene:
   For each scene in the spec, add:
   scene["provenance"] = {
       "video_source": "original" | "none",
       "image_source": "dall-e-3" | "placeholder" | "photo_extracted" | "none",
       "audio_source": "original_recording" | "tts",
       "narration_source": "transcript_verbatim" | "transcript_condensed",
   }

4. Add a verification function:
   def verify_hybrid_provenance(
       video_path: str,
       spec: dict,
   ) -> dict:
       """Verify that the hybrid film's provenance claims are accurate.
       Check that the video contains the claimed ratio of original footage.
       """

5. Embed provenance in the final video's metadata:
   - Use FFmpeg metadata tags
   - TESTIMONY_PROVENANCE: JSON string with the provenance data
   - This makes the film self-documenting

COMMIT: "feat: hybrid provenance watermark"
```

---

## Prompt 10 — Pipeline Logging: Hybrid Build Observability

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Add detailed logging and timing instrumentation for the hybrid
pipeline so we can see where time is spent and diagnose issues.

TASK:
1. Read app/pipeline_logging/system_logger.py.

2. Add hybrid-specific log events:
   syslog.log_hybrid_event(
       event="scene_type_assigned",
       scene_index=3,
       scene_type="composite",
       reason="emotional content with visual potential",
       project_id=pid,
   )

3. Add per-stage timing:
   stage_times = {
       "transcription": 12.3,
       "scene_structuring": 0.8,
       "hybrid_planning": 0.2,
       "photo_detection": 5.1,
       "image_generation": 45.2,
       "audio_segmentation": 3.4,
       "rendering": 78.5,
       "color_grading": 22.1,
       "post_processing": 4.2,
   }

4. Log at the end of the pipeline:
   "Hybrid build: 171.8s total
    Bottleneck: rendering (78.5s, 45.7%)
    Images generated: 7/12 scenes (5 skipped — talking_head)
    Original audio: 100% (no TTS)
    Scene types: 4 talking_head, 5 animated, 3 composite"

5. Add a pipeline profiler:
   with PipelineProfiler(project_id=pid) as profiler:
       with profiler.stage("transcription"):
           result = transcribe(...)
       with profiler.stage("image_generation"):
           images = generate(...)
   profiler.print_summary()

COMMIT: "feat: hybrid pipeline observability and profiling"
```

---

## Prompt 11 — Chapter Markers for Hybrid Films

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Generate chapter markers that reflect the hybrid structure.
Chapter titles should indicate the content, and chapter breaks should
align with scene_type transitions.

TASK:
1. Read app/render/chapters.py.

2. Improve chapter generation for hybrid films:
   a. Chapter titles should be content-derived, not "Scene 1", "Scene 2":
      - Use the first few words of the narration
      - Or use thematic labels from the thematic_extractor
      - Examples: "Childhood in Vienna", "The Train", "Liberation"

   b. Group consecutive same-type scenes into single chapters:
      - 3 consecutive animated scenes about "the camp" → one chapter
      - A single talking_head scene between animated → its own chapter
        (marks the return to the speaker)

   c. Add chapter descriptions:
      - Used in podcast/video player UIs
      - "The survivor describes arriving at the camp" (for animated)
      - "The survivor speaks about their mother" (for talking_head)

3. Add a "hybrid chapter plan" that shows:
   Chapter 1: "Introduction" [0:00-0:45] (talking_head)
   Chapter 2: "Childhood" [0:45-2:15] (animated + composite)
   Chapter 3: "The Deportation" [2:15-3:30] (animated)
   Chapter 4: "A Mother's Words" [3:30-4:00] (talking_head)
   ...

4. Embed chapters in the MP4 using FFMETADATA1 format.

COMMIT: "feat: content-driven chapter markers for hybrid films"
```

---

## Prompt 12 — Propaganda Guard: Visual Content Checking

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: The propaganda guard should also check visual prompts for
ideological bias, not just narration text.

TASK:
1. Read app/agents/propaganda_guard.py fully.

2. Add visual prompt checking:
   def check_visual_prompts(
       scenes: list[dict],
   ) -> list[dict]:
       """Check visual descriptions for loaded imagery.

       Flag:
       - Heroic/dramatic framing of suffering (Hollywood-ization)
       - Dehumanizing imagery (reducing people to numbers/masses)
       - Politically loaded symbols (specific flags, emblems in
         non-historical context)
       - Aestheticization of violence (making horror "beautiful")
       - Voyeuristic composition (close-ups of suffering)
       """

3. Define visual bias categories:
   a. AESTHETICIZED_SUFFERING:
      - "beautiful sunset over the camp"
      - "dramatic light rays through barbed wire"
      - These make atrocity look like art

   b. DEHUMANIZATION:
      - "masses of faceless people"
      - "crowd of identical figures"
      - Reduces individuals to a mass

   c. HEROIC_FRAMING:
      - "triumphant figure standing tall"
      - "fist raised against the sky"
      - Imposes narrative onto the survivor's experience

   d. GRATUITOUS_DETAIL:
      - "detailed view of suffering"
      - "graphic depiction of..."
      - The testimony is powerful enough without exploitation

4. For each flagged visual prompt:
   - Provide a cleaned alternative
   - Explain WHY the original was flagged
   - Severity: critical (block) or warning (log)

5. Wire into the pipeline after visual planning.

COMMIT: "feat: propaganda guard checks visual prompts"
```

---

## Prompt 13 — Location and Temporal Extractors for Hybrid Context

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Location and temporal data should inform scene_type decisions
and visual prompt generation.

TASK:
1. Read app/agents/location_extractor.py and
   app/agents/temporal_extractor.py.

2. Enhance location extractor for scene_type hints:
   location_result["scene_hints"] = [
       {"scene_index": 0, "location": "Vienna", "visualizable": True,
        "hint": "animated — can illustrate the city"},
       {"scene_index": 3, "location": "Auschwitz", "visualizable": True,
        "hint": "animated — restrained illustration"},
       {"scene_index": 7, "location": "interview room", "visualizable": False,
        "hint": "talking_head — no visual value in illustrating a room"},
   ]

3. Enhance temporal extractor for era-appropriate visuals:
   temporal_result["era_guide"] = {
       "1938": {"visual_cues": "pre-war Vienna, cobblestones, trams, cafes"},
       "1942": {"visual_cues": "wartime, soldiers, trains, darkness"},
       "1945": {"visual_cues": "liberation, rubble, hope, open gates"},
       "1995": {"visual_cues": "modern interview setting, elderly speaker"},
   }

4. Wire era_guide into the visual prompt builder:
   - When a scene mentions a date, look up the era_guide
   - Inject era-appropriate visual cues into the DALL-E prompt
   - This makes illustrations historically accurate

5. Wire location data into scene_type decisions:
   - Known locations with visual potential → "animated"
   - Abstract locations ("in my heart", "in my mind") → "talking_head"
   - Interview location → "talking_head"

COMMIT: "feat: location/temporal data feeds hybrid scene decisions"
```

---

## Prompt 14 — Test Suite for Hybrid Film Components

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Build comprehensive tests for all hybrid film functionality.

TASK:
1. Create tests/test_hybrid_pipeline.py:

2. Test scene_type assignment:
   def test_scene_type_first_scene_is_composite():
       scenes = generate_scenes(transcript)
       assert scenes[0].get("scene_type") in ("composite", "talking_head")

   def test_scene_type_last_scene_is_talking_head():
       scenes = generate_scenes(transcript)
       assert scenes[-1].get("scene_type") == "talking_head"

   def test_scene_type_distribution():
       scenes = generate_scenes(transcript)
       types = [s.get("scene_type") for s in scenes]
       assert types.count("animated") >= 1
       assert types.count("talking_head") >= 1

3. Test narration adaptation:
   def test_narration_verbatim_for_talking_head():
       """Talking head narration must be exactly from transcript."""
   def test_narration_condensed_for_animated():
       """Animated narration should be subset of transcript words."""

4. Test duration planning:
   def test_animated_scene_has_hold_time():
       """Animated scenes should have extra duration for illustration."""
   def test_talking_head_matches_audio():
       """Talking head duration should match audio length."""

5. Test transition validation:
   def test_no_jarring_transitions():
       """Validate all transitions have appropriate duration."""
   def test_emotional_continuity():
       """No emotional whiplash without bridging pause."""

6. Test fidelity scoring:
   def test_hybrid_fidelity_grade():
       """Hybrid fidelity should produce a valid grade."""

7. Test provenance:
   def test_provenance_metadata():
       """Each scene should have provenance information."""

8. Test the preview renderer:
   def test_preview_renders_quickly():
       """Preview should take < 30 seconds for 10 scenes."""

9. Run all tests:
   python3 -m pytest tests/test_hybrid_pipeline.py -v --tb=short

COMMIT: "feat: comprehensive test suite for hybrid film pipeline"
```

---

## Prompt 15 — End-to-End Hybrid Integration Test

```
You are Agent C working autonomously on the Testimony project.
DO NOT ask for permission. Complete everything and commit.

GOAL: Run a full integration test verifying all Agent C components
work together in the hybrid pipeline.

TASK:
1. Run all tests:
   python3 -m pytest tests/ -v --tb=short
   Fix any failures from Agent C's components.

2. Run the hybrid component check:
   python3 -c "
   print('=== Agent C Hybrid Components ===')

   from app.agents.narration_composer import NarrationComposer
   nc = NarrationComposer()
   print(f'NarrationComposer: OK')

   from app.agents.tone_mapper import ToneMappingAgent
   tm = ToneMappingAgent()
   print(f'ToneMappingAgent: OK')

   from app.agents.duration_planner import DurationPlanner
   dp = DurationPlanner()
   print(f'DurationPlanner: OK')

   from app.agents.structural_critic import StructuralCritic
   sc = StructuralCritic()
   print(f'StructuralCritic: OK')

   from app.agents.meta_reviewer import MetaReviewer
   mr = MetaReviewer()
   print(f'MetaReviewer: OK')

   from app.agents.fidelity_scorecard import FidelityScorecard
   fs = FidelityScorecard()
   print(f'FidelityScorecard: OK')

   from app.agents.scene_transition import SceneTransitionValidator
   stv = SceneTransitionValidator()
   print(f'SceneTransitionValidator: OK')

   from app.agents.propaganda_guard import PropagandaGuard
   pg = PropagandaGuard()
   print(f'PropagandaGuard: OK')

   print('All Agent C hybrid components OK')
   "

3. Run a full analysis pipeline on test content:
   python3 -c "
   transcript = '''I was born in Vienna in 1930. We lived in a small
   apartment on Taborstrasse. I remember the smell of my mother's
   cooking. One morning the soldiers came. They took us to the train
   station. The train was dark and cold. We did not know where we
   were going. We arrived at Theresienstadt. After the war, I came
   to America. I married and had children.'''

   from app.filmspec.generator import generate_film_spec
   spec = generate_film_spec(transcript, speaker_name='Test',
       year_recorded=1995, consent_granted=True)

   for i, s in enumerate(spec.get('scenes', [])):
       s['scene_type'] = 'animated' if i % 2 == 0 else 'talking_head'

   from app.agents.structural_critic import StructuralCritic
   critic = StructuralCritic()
   result = critic.critique(spec=spec, transcript=transcript)
   print(f'Structural score: {result[\"structural_quality_score\"]:.3f}')

   from app.agents.fidelity_scorecard import FidelityScorecard
   fs = FidelityScorecard()
   fidelity = fs.audit(scenes=spec['scenes'], transcript=transcript)
   print(f'Fidelity: {fidelity[\"fidelity_score\"]:.3f} ({fidelity[\"tier\"]})')

   print('Integration test: PASS')
   "

4. Create AGENT_C_HYBRID_HANDOFF.md documenting:
   - How narration adapts per scene_type
   - How tone mapping drives ambient selection
   - Duration planning rules per scene_type
   - Structural critique criteria for hybrid films
   - Transition validation rules
   - Fidelity scoring breakdown
   - What Agent A needs: duration plans per scene_type
   - What Agent B needs: narration style hints
   - Known limitations

COMMIT: "feat: Agent C hybrid pipeline integration and handoff"
```
