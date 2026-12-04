# Agent C — Overnight Prompts (1–15)

Repo: `<repo-root>`

Run these prompts sequentially in Cursor (Claude opus-4.6-high-thinking).
Each prompt builds on the previous one. Commit after each.

**Agent C's domain**: Analysis agents (narration, tone, style, visual planning,
meta-review, structural critic, fidelity, propagand guard, duration, transitions,
temporal/location/thematic extractors), security, render utilities, testing,
scripts, API/workflow layer, pipeline logging.

**DO NOT TOUCH these files** (Agent A owns them):
- `app/orchestrator/sequential_orchestrator.py`
- `app/main.py`
- `app/audio/transcriber.py`
- `app/audio/tts.py`
- `app/audio/segmenter.py`
- `app/audio/ambient.py`
- `app/render/film_renderer.py`
- `app/report/build_report.py`
- `app/project/project_model.py`

**DO NOT TOUCH these files** (Agent B owns them):
- `app/image/generator.py`
- `app/filmspec/generator.py`
- `app/filmspec/validator.py`
- `app/filmspec/emotional_arc.py`
- `app/filmspec/hallucination_guard.py`
- `app/filmspec/character_lock.py`
- `app/editor/engine.py`
- `app/editor/analyzer.py`
- `app/editor/edit_plan.py`
- `app/video/segmenter.py`
- `app/llm/client.py`
- `app/agents/scene_structurer.py`
- `app/agents/filmspec_composer.py`
- `app/quality_check.py`

---

## Prompt 1 — Narration Composer: Smarter Transcript-to-Scene Text

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/generator.py, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/narration_composer.py generates narration text for each scene
strictly from the transcript. It works — but its fidelity scoring and
sentence-matching are crude. It does exact string matching on entire
normalized sentences, which fails when the filmspec generator reorders
words or splits sentences differently than the source.

The sample transcript has sentences like:
"It was cold. It really was cold."
A filmspec might group this as one scene narration, but the composer
can't match the combined sentence against the transcript because the
combined form doesn't appear verbatim.

TASK:
1. Read app/agents/narration_composer.py fully.

2. Improve _enforce_strict_mode() sentence matching:
   a. Instead of requiring exact substring match of the full sentence,
      use a sliding-window word-overlap approach:
      - Tokenize the sentence into words
      - Slide a window of ±20% size across the transcript words
      - Compute Jaccard similarity (intersection / union)
      - If any window has >75% overlap, consider it a match
   b. This handles minor word reordering, omissions, and insertions

3. Improve _compute_fidelity() to be more precise:
   a. Use bigram overlap (2-word sequences) instead of single words
   b. Single common words like "the", "was", "and" inflate fidelity
      scores — bigrams are more meaningful
   c. Return both word-level and bigram-level fidelity

4. Add paragraph-aware composition:
   a. New method: compose_from_paragraphs(transcript: str, target_scenes: int)
   b. Split transcript into paragraphs (double newlines)
   c. Group paragraphs into scenes based on target count
   d. Each scene's narration is the exact paragraph text — zero modification
   e. This is the SAFEST mode: guaranteed verbatim narration

5. Improve violation detection:
   a. Track which specific transcript sentences each narration sentence
      maps to (source_sentence_index)
   b. Flag gaps: transcript sentences that aren't covered by any scene
   c. Flag overlaps: transcript sentences used in multiple scenes

6. Test with the sample transcript:
   python3 -c "
   from app.agents.narration_composer import NarrationComposer
   composer = NarrationComposer()
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   result = composer.compose_from_paragraphs(transcript, target_scenes=12)
   for n in result['narrations']:
       print(f'{n[\"scene_id\"]}: fidelity={n[\"fidelity_score\"]:.3f} words={n[\"word_count\"]} violations={len(n[\"violations\"])}')
   print(f'Clean: {result[\"clean\"]}, Total words: {result[\"total_words\"]}')
   "

CONSTRAINTS:
- Narration must ALWAYS be verbatim from transcript
- Never add, rephrase, or editorialize
- Commit: "feat: smarter narration composer with sliding-window matching"
```

---

## Prompt 2 — Tone Mapper: Richer Emotional Parametrization

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/tone_mapper.py maps tone labels to voice parameters. It works
but the mapping is static — every "grief" scene gets identical parameters
regardless of WHERE in the testimony it falls. A grief scene at the start
(setting context) should be more restrained than a grief scene at the
climax (full emotional weight).

Also, config/tone_mapping.yaml should be the authoritative source but it
may be out of sync with the hardcoded _DEFAULTS.

TASK:
1. Read app/agents/tone_mapper.py and config/tone_mapping.yaml fully.

2. Add positional awareness to tone mapping:
   a. New method:
      def map_filmspec_with_position(self, spec: dict) -> dict:
          """Position-aware tone mapping. Scenes at different positions
          in the film get modified parameters:
          - OPENING (first 20%): more restrained, slower, softer
          - BUILDING (20-60%): increasing intensity
          - CLIMAX (60-80%): full emotional weight, peak intensity
          - CLOSING (80-100%): gentler, slower, reflective
          """
   b. Apply position modifiers to speech_rate, intensity, and pauses:
      - Opening: speech_rate *= 0.95, intensity_baseline -= 0.1
      - Building: speech_rate unchanged, intensity_baseline += 0.05
      - Climax: speech_rate *= 0.9 (slower for impact), intensity_peak = 1.0
      - Closing: speech_rate *= 0.92, pause_sentence_end *= 1.3

3. Add contrast-aware mapping:
   a. If two consecutive scenes have the same tone, slightly differentiate
      their parameters (vary speech_rate by ±3%) to avoid monotony
   b. If a scene follows a very different tone (e.g., fear → reflection),
      increase the pause between them

4. Sync config/tone_mapping.yaml with _DEFAULTS:
   a. Read the YAML file
   b. Verify all 9 canonical tones are present in both
   c. If the YAML has additional parameters, merge them into the defaults
   d. If the YAML is missing tones, add them
   e. Write the updated YAML back to disk

5. Add a background_music suggestion per tone:
   - grief: "soft cello drone, pp"
   - fear: "low dissonant strings, tremolo"
   - despair: "single sustained bass note"
   - confusion: "atonal piano fragments"
   - survival: "slow rhythmic pulse, muted percussion"
   - resilience: "warm string chord, gradual crescendo"
   - reflection: "solo piano, sparse notes"
   - loss: "fading reverb, empty space"
   - neutral: "silence or very faint room tone"
   Store as background_music in the tone parameters.

6. Test: map the sample filmspec with position awareness.
   python3 -c "
   import json
   from app.agents.tone_mapper import ToneMappingAgent
   mapper = ToneMappingAgent()
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   spec = mapper.map_filmspec_with_position(spec)
   for s in spec['scenes'][:5]:
       tp = s.get('tone_parameters', {})
       print(f'Scene {s.get(\"index\",\"?\")}: [{s.get(\"tone\")}] rate={tp.get(\"speech_rate\",\"?\")} intensity={tp.get(\"intensity_scale\",{}).get(\"baseline\",\"?\")}')
   "

CONSTRAINTS:
- Keep backward compatibility — map_filmspec() still works unchanged
- New method is additive
- Commit: "feat: position-aware tone mapping with contrast detection"
```

---

## Prompt 3 — Visual Planner: Era-Grounded Scene Descriptions

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/visual_planner.py generates restrained visual descriptions
for each scene. It's solid but generic — "muted interior space, soft
diffused light" doesn't give the image generator enough specifics to
create compelling, era-accurate visuals.

For a testimony set in a camp in 1944-45, the visual
descriptions should evoke:
- Czech/Polish architecture of the 1940s
- Specific details the speaker describes (the train, the barracks,
  the roll call)
- Cultural life in the ghetto (music)
- Post-war emigration (school, adjustment)

TASK:
1. Read app/agents/visual_planner.py fully.

2. Add era-specific visual vocabulary:
   a. Create a _ERA_VISUAL_DETAILS dict mapping eras to specific
      architectural, clothing, and atmospheric details:
      - "1940s Europe": "cobblestone streets, gas lamps, brick facades,
        wooden shutters, iron railings, bare trees"
      - "concentration camp": "wooden barracks, watchtower silhouette,
        barbed wire, grey sky, muddy ground, roll call square"
      - "post-war Britain": "brick row houses, school gates,
        red buses, grey skies, suburban gardens"
      etc.
   b. When a scene's transcript mentions specific places or eras,
      inject the relevant visual vocabulary into the concept

3. Add object-specific visual descriptions:
   a. Enhance _SYMBOL_MAP with richer descriptions:
      - Instead of "distant train silhouette"
      - Use "cattle wagons on railway tracks, steam rising, dark sky,
        1940s European rail infrastructure"
   b. Add 20+ new symbol entries relevant to testimony content:
      - "gas chamber": "empty tiled room, low ceiling, single showerhead"
      - "selection": "two diverging paths, figures in line, harsh overhead light"
      - "bunk": "wooden bunk beds stacked three high, thin blankets"
      - "number": "forearm, faded marking, weathered skin"
      etc.

4. Add composition awareness:
   a. For opening scenes: "wide establishing shot, camera at eye level"
   b. For emotional peaks: "tight framing, shallow depth of field"
   c. For transitions: "long shot, pulling away, diminishing figure"
   d. For closing: "extreme wide shot, figure small in landscape"
   Add these as composition_hint in the visual plan.

5. Add a NEGATIVE PROMPT for each scene (what the image should NOT contain):
   - Always include: "no photorealistic faces, no graphic violence,
     no gore, no modern elements, no text overlay"
   - Tone-specific additions:
     grief: "no bright colors, no smiling"
     fear: "no calm scenery, no warm light"
   Store as negative_prompt in each visual plan entry.

6. Test with the sample testimony:
   python3 -c "
   from app.agents.visual_planner import VisualPlanner
   planner = VisualPlanner()
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   scenes = [
       {'id': 'scene_01', 'narration': 'We were put on a train at night. Nobody told us where it was going.', 'tone': 'fear'},
       {'id': 'scene_02', 'narration': 'I remember my mother standing on the platform. I did not see her again.', 'tone': 'grief'},
       {'id': 'scene_03', 'narration': 'I kept my name. They could not take that.', 'tone': 'resilience'},
   ]
   result = planner.plan(scenes=scenes, transcript=transcript)
   for p in result['visual_plans']:
       print(f'{p[\"scene_id\"]}: {p[\"visual_concept\"][:120]}...')
       print(f'  Symbols: {p[\"symbolic_elements\"]}')
       print()
   "

CONSTRAINTS:
- All visual concepts must remain illustrative, NEVER photorealistic
- No graphic violence or gore in any visual description
- Commit: "feat: era-grounded visual planning with rich scene descriptions"
```

---

## Prompt 4 — Duration Planner: Natural Pacing for Testimony Films

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/duration_planner.py calculates per-scene durations based on
word count and tone. But testimony films need BREATHING ROOM — pauses
between heavy scenes, silence after emotional peaks, longer holds on
powerful moments. The current planner treats all scenes mechanically.

TASK:
1. Read app/agents/duration_planner.py fully.

2. Add breathing-room logic:
   a. After any scene with emotional_intensity > 0.7 (use the tone to
      estimate), add 2-4 seconds of "breathing" pause
   b. After the climax scene (highest intensity), add 3-5 seconds
   c. Between scenes with DIFFERENT tones (e.g., fear → reflection),
      add 1.5 seconds of transition pause
   d. Between scenes with SAME tone, add only 0.5 seconds (continuity)

3. Add WPM variation by tone:
   a. Currently uses a flat WPM rate. Vary it:
      - grief: 130 WPM (slower, weighted)
      - fear: 160 WPM (faster, urgent)
      - despair: 120 WPM (very slow, heavy)
      - reflection: 135 WPM (measured, thoughtful)
      - resilience: 145 WPM (steady, determined)
      - neutral: 150 WPM (normal pace)
   b. These rates affect scene duration calculation

4. Add silence moments:
   a. Every testimony film should have at least 2 "silence moments"
      — scenes where the audio holds for an extra 3-5 seconds after
      the narration ends, showing only the image
   b. Choose silence moments at:
      - After the most emotionally intense scene
      - After the scene about loss (if detected)
   c. Store as intentional_silence_s in the duration plan

5. Add a target_duration_seconds parameter:
   a. If the user specifies --target-duration-seconds 300, the planner
      should distribute pauses to reach that target
   b. If the narration alone is shorter than the target, add pause
      time proportionally (more breathing room everywhere)
   c. If the narration is LONGER than the target, log a warning but
      don't truncate narration — just minimize pauses

6. Improve the verify() method to check:
   - No scene is shorter than 3 seconds
   - No scene is longer than 60 seconds
   - Total pause time doesn't exceed 30% of total duration
   - At least 1 intentional silence moment exists

7. Test with a filmspec:
   python3 -c "
   import json
   from app.agents.duration_planner import DurationPlanner
   planner = DurationPlanner()
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   planner.plan_and_apply(spec=spec)
   dp = spec.get('duration_plan', {})
   print(f'Total: {dp.get(\"total_duration_seconds\",0):.1f}s')
   print(f'Narration: {dp.get(\"total_narration_seconds\",0):.1f}s')
   print(f'Pauses: {dp.get(\"total_pause_seconds\",0):.1f}s')
   for s in spec['scenes'][:5]:
       print(f'  Scene {s.get(\"index\",\"?\")}: {s.get(\"duration\",0):.1f}s + {s.get(\"pause_after_seconds\",0):.1f}s pause')
   "

CONSTRAINTS:
- Don't break backward compatibility
- Commit: "feat: natural pacing with breathing room and silence moments"
```

---

## Prompt 5 — Structural Critic: Film Structure Quality Gate

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/structural_critic.py evaluates the structural quality of a
filmspec. It checks basic things like scene count and tone variety.
But a good structural critic should think like a documentary editor:
does this film WORK as a piece of storytelling?

TASK:
1. Read app/agents/structural_critic.py fully.

2. Add documentary structure checks:
   a. OPENING TEST: Does the first scene establish who, where, when?
      - Check for proper nouns, place names, time references
      - Score 0-1 based on how well the opening orients the viewer
   b. ARC TEST: Is there a discernible narrative arc?
      - Intensity should rise from opening to climax
      - There should be a measurable climax (peak intensity scene)
      - The climax shouldn't be in the first 25% or last 10%
   c. CLOSURE TEST: Does the final scene provide closure?
      - Check for reflection/resolution tone
      - Check for present-tense language (looking back)
      - Check for wisdom/learning language
   d. PACING TEST: Do scene durations create rhythm?
      - Scenes shouldn't all be the same length (±10%)
      - There should be variation: short punchy scenes + longer contemplative ones
   e. COVERAGE TEST: Does the film cover the transcript fairly?
      - No more than 30% of transcript should be unrepresented
      - No single scene should contain more than 25% of total words

3. Add actionable recommendations:
   a. For each failed check, include a specific suggestion:
      - "Move scene 3 to position 1 for a stronger opening"
      - "Add a reflective scene after the climax (scene 7)"
      - "Scene 4 and 5 cover similar ground — consider merging"
   b. Return recommendations as a list[dict] with:
      {action: "move|merge|split|add_pause|change_tone",
       scene_indices: [int], detail: str}

4. Add a structural_quality_score that's more nuanced:
   a. Weight the checks: opening=0.15, arc=0.30, closure=0.15,
      pacing=0.20, coverage=0.20
   b. Each sub-score is 0.0-1.0
   c. Composite score with clear letter grade (A/B/C/D/F)

5. Test with existing filmspec files:
   python3 -c "
   import json
   from app.agents.structural_critic import StructuralCritic
   critic = StructuralCritic()
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   result = critic.critique(spec=spec, transcript=transcript)
   print(f'Score: {result[\"structural_quality_score\"]:.3f}')
   for f in result['findings']:
       print(f'  - {f}')
   "

CONSTRAINTS:
- Keep backward compatibility with existing critique() signature
- Commit: "feat: documentary-grade structural critique with recommendations"
```

---

## Prompt 6 — Meta Reviewer: Production-Ready Quality Gate

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/meta_reviewer.py is the final quality gate. It scores six
dimensions (trust, arc, fidelity, hallucination, completeness, ethics)
and recommends PUBLISH/REVIEW_REQUIRED/REJECT. But it doesn't check
the actual OUTPUT quality — just metadata. A film could have all-black
frames and still pass.

TASK:
1. Read app/agents/meta_reviewer.py fully.

2. Add output-level quality dimensions:
   a. VIDEO_QUALITY: Check if final.mp4 exists, has expected duration
      (within 15% of target), has both audio and video streams
   b. NARRATION_COVERAGE: What percentage of the original transcript
      is represented in the film's narration? (should be >70%)
   c. TONE_DIVERSITY: Are there at least 3 different tones across
      scenes? (monotone films = bad)
   d. SUBTITLE_QUALITY: If SRT exists, check that subtitle count
      roughly matches scene count, and that timestamps are reasonable
   e. Add these to the dimension weights:
      video_quality=0.10, narration_coverage=0.10
      (reduce trust and completeness weights by 0.05 each)

3. Improve the summary to be more actionable:
   a. For REVIEW_REQUIRED, list exactly what needs human attention
   b. For REJECT, explain what fundamental issue prevents publication
   c. For PUBLISH, include a quality certificate statement:
      "This testimony film meets archival quality standards.
       Narration fidelity: {score}. No hallucinations detected.
       Consent verified. Watermark embedded."

4. Add a re-review capability:
   def re_review(self, project_id: str) -> dict:
       """Re-run the meta review on an existing project.
       Loads the project from disk, re-scores, and updates meta_review.json."""

5. Add a batch review function:
   def review_batch(self, project_ids: list[str]) -> list[dict]:
       """Review multiple projects and return a summary table."""

6. Add trend tracking:
   a. When reviewing, check if there are previous meta_review.json files
   b. If yes, compare scores and note improvements/regressions
   c. Include in summary: "Trust improved from 0.72 → 0.83 since last review"

7. Test:
   python3 -c "
   import json, os
   from app.agents.meta_reviewer import MetaReviewer
   reviewer = MetaReviewer()
   projects = [p for p in os.listdir('app/data/projects/') if not p.startswith('.')]
   for pid in projects[:3]:
       proj_path = f'app/data/projects/{pid}/project.json'
       spec_path = f'app/data/projects/{pid}/filmspec.json'
       if os.path.exists(proj_path) and os.path.exists(spec_path):
           print(f'{pid[:8]}: exists')
   "

CONSTRAINTS:
- Keep backward compatibility with review() signature
- Commit: "feat: production-ready meta reviewer with output quality checks"
```

---

## Prompt 7 — Fidelity Scorecard: Comprehensive Source Audit

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/fidelity_scorecard.py audits how faithfully the film
represents the source testimony. It checks narration fidelity, tone
accuracy, visual grounding, and structural coverage. But its checks
are shallow — word-level matching without understanding context.

TASK:
1. Read app/agents/fidelity_scorecard.py fully.

2. Add semantic fidelity checking:
   a. SENTENCE TRACING: For each narration sentence, find its closest
      match in the transcript using sliding-window word overlap.
      Report: "sentence X in scene Y matches transcript at position Z
      with confidence C%"
   b. GAP DETECTION: Find transcript passages that aren't represented
      in ANY scene narration. These are "unheard" parts of the testimony.
      Report each gap with its content and word count.
   c. DISTORTION DETECTION: Find narration sentences where the word
      order significantly differs from the transcript source. This
      catches subtle rephrasing that changes meaning.

3. Add tone-content alignment checking:
   a. Verify that each scene's assigned tone matches its narration content
   b. A scene labeled "fear" should contain fear-related words
   c. A scene labeled "resilience" should contain resilience-related words
   d. Report mismatches: "Scene 5 is labeled 'neutral' but contains
      fear/tension language (words: terrified, hiding, danger)"

4. Add a visual-narration alignment check:
   a. Compare each scene's visual_prompt with its narration
   b. Flag visual prompts that reference things NOT in the narration
   c. Flag narrations about specific objects/places that the visual
      prompt doesn't reference

5. Add a comprehensive fidelity report:
   @dataclass
   class FidelityReport:
       overall_score: float
       tier: str  # ARCHIVAL / PUBLICATION / DRAFT / UNRELIABLE
       narration_fidelity: float
       tone_accuracy: float
       visual_grounding: float
       coverage: float
       gaps: list[dict]
       distortions: list[dict]
       mismatches: list[dict]
       summary: str

6. Test with existing data:
   python3 -c "
   import json
   from app.agents.fidelity_scorecard import FidelityScorecard
   auditor = FidelityScorecard()
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   result = auditor.audit(scenes=spec['scenes'], transcript=transcript)
   print(f'Score: {result[\"fidelity_score\"]:.3f}, Tier: {result[\"tier\"]}')
   "

CONSTRAINTS:
- Keep backward compatibility
- Commit: "feat: comprehensive fidelity scorecard with semantic analysis"
```

---

## Prompt 8 — Scene Transition Validator: Flow Quality

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/scene_transition.py validates transitions between scenes.
Smooth transitions are critical for testimony films — jarring cuts
between unrelated scenes break the viewer's emotional engagement.

TASK:
1. Read app/agents/scene_transition.py fully.

2. Add semantic continuity checking:
   a. Check that consecutive scenes share at least some thematic thread:
      - Shared nouns/noun phrases (same people, places, objects)
      - Temporal progression (earlier → later, not random jumps)
      - Emotional progression (gradual shifts, not wild swings)
   b. Compute a continuity_score (0-1) per transition
   c. Score < 0.3 = "hard break" — flag for review

3. Add transition type recommendation:
   a. Based on the tonal shift between scenes, recommend a transition:
      - Same tone → "dissolve" (seamless flow)
      - Similar tone → "fade" (gentle shift)
      - Different tone → "cut_to_black" (respectful pause)
      - Dramatic shift → "long_black" (3-second black frame)
   b. Store as recommended_transition in each transition entry

4. Add temporal continuity:
   a. Detect time markers in narration (dates, ages, "years later")
   b. Verify scenes progress chronologically (with allowed flashbacks)
   c. Flag anachronisms: if scene 5 mentions 1945 and scene 6 mentions
      1942 without a "I remember..." framing device

5. Add a named-entity bridge check:
   a. Track which people/places are mentioned in each scene
   b. A transition is smoother when both scenes reference the same
      entity (e.g., "mother" mentioned in both)
   c. Report "bridging entities" for each transition

6. Improve the hard_break detection:
   a. A hard break isn't just tonal — it's also topical
   b. If scene A talks about "camp life" and scene B talks about
      "emigrating" with no bridge, that's a hard break
   c. Suggest: "Insert a transition scene between scenes X and Y"

7. Test:
   python3 -c "
   import json
   from app.agents.scene_transition import SceneTransitionValidator
   validator = SceneTransitionValidator()
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   result = validator.validate(scenes=spec['scenes'])
   print(f'Avg continuity: {result[\"average_continuity\"]:.3f}')
   print(f'Hard breaks: {len(result[\"hard_breaks\"])}')
   for t in result.get('transitions', [])[:5]:
       print(f'  {t.get(\"from_scene\",\"?\")}→{t.get(\"to_scene\",\"?\")}: {t.get(\"continuity_score\",0):.2f}')
   "

CONSTRAINTS:
- Keep backward compatibility
- Commit: "feat: semantic continuity checking for scene transitions"
```

---

## Prompt 9 — Security: Watermark Hardening and Tamper Detection

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/security/watermark.py embeds a SHA-256 hash into the MP4 metadata.
This is a start, but metadata can be trivially stripped. We need
deeper watermarking for testimony integrity.

TASK:
1. Read app/security/watermark.py fully.

2. Add content-hash watermarking:
   a. Compute a hash of the CONTENT itself (not just project_id):
      - Hash of the first video frame at 25% through
      - Hash of the audio waveform (first 1000 samples)
      - Hash of the filmspec JSON
   b. This creates a content-addressable watermark that detects
      any modification to the video content
   c. Store as content_hash alongside the existing hash

3. Add a verification report:
   def full_verification(video_path: str, project_dir: str) -> VerificationReport:
       """Deep verification of a testimony film.

       Checks:
       a. Metadata watermark is present and matches sidecar
       b. Content hash matches (if original project data available)
       c. Video duration matches expected
       d. Frame count is reasonable (not truncated)
       e. Audio track is present
       f. Filmspec exists and matches the video's scene structure
       """

   @dataclass
   class VerificationReport:
       authentic: bool
       confidence: float  # 0-1
       checks: list[dict]
       issues: list[str]
       certificate: str  # human-readable certificate text

4. Add a certificate generator:
   def generate_certificate(
       video_path: str,
       project_dir: str,
       speaker_name: str = "",
   ) -> str:
       """Generate a human-readable authenticity certificate.

       Output:
       ────────────────────────────────────────────
       TESTIMONY FILM AUTHENTICITY CERTIFICATE

       Speaker:        Sample Speaker
       Archive:        unknown
       Generated:      2026-03-01T22:03:00Z
       Duration:       9m 25s
       Scenes:         12
       Watermark:      a1b2c3d4e5f6...
       Content Hash:   7890abcd...
       Fidelity:       0.95 (Archival)

       This film was generated from recorded testimony.
       All narration is drawn directly from the speaker's
       own words. No content was fabricated or embellished.
       ────────────────────────────────────────────
       """

5. Add a tamper detection function:
   def detect_tampering(video_path: str) -> dict:
       """Check for signs of post-generation modification."""

6. Test with an existing project.

CONSTRAINTS:
- Keep backward compatibility with embed_watermark() and verify_watermark()
- Commit: "feat: content-hash watermarking with authenticity certificates"
```

---

## Prompt 10 — Simple Renderer: Fast Preview Mode

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/render/simple_renderer.py exists but may be incomplete or dead code.
A fast preview renderer is valuable for iteration — it should produce
a watchable (not pretty) video in seconds, not minutes.

The full FilmRenderer with Ken Burns, crossfades, film grain, and
subtitle overlay takes ~2 minutes for a 12-scene film. A preview
should take <15 seconds.

TASK:
1. Read app/render/simple_renderer.py fully.

2. Implement (or rewrite) a fast SimpleRenderer:

   class SimpleRenderer:
       """Fast preview renderer — produces a watchable video in seconds.

       No Ken Burns, no crossfades, no film grain. Just:
       - Static images with text overlay
       - Audio track
       - Hard cuts between scenes
       - Basic subtitle at bottom
       """

       def render_preview(
           self,
           spec: dict,
           image_paths: list[str],
           audio_paths: list[str],
           output_dir: str,
           audio_durations: list[float] | None = None,
       ) -> str:
           """Render a fast preview video. Returns output path."""

3. Implementation strategy (FAST):
   a. For each scene, create a clip using:
      ffmpeg -loop 1 -i image.png -i audio.wav -c:v libx264 -preset ultrafast
      -tune stillimage -c:a aac -shortest -pix_fmt yuv420p scene_N.mp4
   b. Concatenate all clips using the concat demuxer (no re-encode):
      ffmpeg -f concat -safe 0 -i list.txt -c copy preview.mp4
   c. No crossfades, no Ken Burns, no grain — raw speed

4. Add subtitle burning via Pillow (pre-burn onto image):
   a. Before rendering each scene, burn the narration text onto a
      copy of the image using Pillow
   b. This is faster than using ffmpeg drawtext (no filter needed)
   c. Simple white text on semi-transparent black band at bottom

5. Add a title card (2 seconds, black bg, white text):
   a. Use Pillow to create a title card image
   b. Generate 2 seconds of silence
   c. Prepend to the concat list

6. Target: preview of 12 scenes should render in <15 seconds.

7. Test:
   python3 -c "
   import json, time
   from app.render.simple_renderer import SimpleRenderer
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   renderer = SimpleRenderer()
   t0 = time.time()
   # Just test that import and init works
   print(f'SimpleRenderer initialized in {time.time()-t0:.2f}s')
   print(f'Has render_preview: {hasattr(renderer, \"render_preview\")}')
   "

CONSTRAINTS:
- Must be FAST — <15 seconds for 12 scenes
- Output must be valid MP4 (playable in any player)
- Commit: "feat: fast preview renderer for rapid iteration"
```

---

## Prompt 11 — Pipeline Logging: Structured Observability

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/pipeline_logging/system_logger.py provides basic JSON-lines logging.
app/pipeline_logging/resource_guard.py checks resource limits before builds.
Both work but could be more useful for debugging build failures and
understanding pipeline performance.

TASK:
1. Read app/pipeline_logging/system_logger.py and resource_guard.py fully.

2. Add timing instrumentation to SystemLogger:
   a. New method: log_stage_timing(stage, duration_ms, project_id, details)
   b. This tracks how long each pipeline stage takes
   c. At the end of a build, can produce a timing breakdown:
      PLANNED: 120ms, IMAGES: 45000ms, AUDIO: 8000ms, RENDER: 62000ms

3. Add a performance profiler:
   class PipelineProfiler:
       """Collects timing data across a full pipeline run."""

       def start_stage(self, name: str) -> None: ...
       def end_stage(self, name: str) -> None: ...
       def record_substep(self, stage: str, substep: str, duration_ms: float) -> None: ...
       def get_report(self) -> dict:
           """Return a breakdown of time spent in each stage and substep."""
       def print_report(self) -> None:
           """Print a clean timing report to stdout."""

4. Add resource guard improvements:
   a. Check available disk space before starting a build
   b. Estimate output size: ~2MB per scene image + ~500KB per scene audio
      + ~3MB for final video + overhead
   c. Warn if available disk space is <500MB
   d. Check if ffmpeg is available and its version supports required filters
   e. Check if Python dependencies are importable (torch, PIL, whisper)
      and log which are available vs missing

5. Add a build manifest:
   a. At the START of every build, write a build_manifest.json to the
      project directory with:
      - Start timestamp
      - Input file paths and sizes
      - System info (Python version, OS, available memory, disk space)
      - Dependency versions (ffmpeg, torch, PIL, whisper)
      - Pipeline configuration (LLM model, target duration, flags)
   b. At the END, update with:
      - End timestamp
      - Total duration
      - Stage timings
      - Success/failure status
      - Output file sizes

6. Test: verify the logger and profiler work:
   python3 -c "
   from app.pipeline_logging.system_logger import SystemLogger
   logger = SystemLogger()
   logger.log_generation(mode='test', scene_count=5, project_id='test-123', duration_ms=1500)
   print('Logger OK')

   from app.pipeline_logging.resource_guard import check_resources
   estimate = check_resources('This is a test transcript for resource estimation.', use_llm=False)
   print(f'Resource estimate: {estimate[\"estimated_scenes\"]} scenes, cost=${estimate[\"estimated_cost_usd\"]:.4f}')
   "

CONSTRAINTS:
- Don't break existing logging — additive changes only
- Commit: "feat: structured pipeline observability with timing and profiling"
```

---

## Prompt 12 — Propaganda Guard & Legal Reviewer Hardening

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
app/agents/propaganda_guard.py detects ideological insertion. Good lexicons
but missing context — "heroic" in the original transcript is fine, but
"heroic" added by the LLM is propaganda.

app/agents/legal_reviewer.py checks consent and compliance. May need
additional checks for testimony-specific legal concerns.

TASK:
1. Read app/agents/propaganda_guard.py and app/agents/legal_reviewer.py fully.

2. Improve PropagandaGuard:
   a. Add CONTEXT-AWARE checking: only flag words that are NOT in the
      original transcript. Currently it checks tx_words but transcript
      matching is crude — improve with normalized word matching.
   b. Add VISUAL PROMPT checking: scan visual prompts for loaded imagery
      that could manipulate emotional response beyond what the testimony
      warrants (e.g., red blood imagery when transcript doesn't mention
      blood, dramatic lighting descriptions)
   c. Add TONE-NARRATION mismatch detection: if a scene is labeled
      "neutral" but contains propaganda-coded language, flag it
   d. Add severity escalation: if multiple flags in the same scene,
      escalate severity (3+ in one scene = critical)

3. Improve LegalReviewer:
   a. Add GDPR-style data protection checks:
      - Does the filmspec contain personally identifiable information
        of third parties (not the speaker)?
      - Are full names of living persons mentioned?
      - Are addresses or contact details present?
      Flag with severity levels.
   b. Add copyright check for visual prompts:
      - Flag visual prompts that reference specific copyrighted artworks,
        buildings, or trademarks
   c. Add age-sensitivity check:
      - If the speaker was a minor at the time of events, flag for
        extra-careful review of any imagery involving children
   d. Add a clear compliance summary:
      - One paragraph stating the film's legal status
      - Suitable for inclusion in distribution metadata

4. Add a combined safety check:
   def run_safety_suite(transcript: str, spec: dict) -> SafetyReport:
       """Run propaganda guard + legal review + additional safety checks.
       Returns a combined report with a single pass/fail."""

   @dataclass
   class SafetyReport:
       safe_to_publish: bool
       propaganda_score: float
       legal_score: float
       combined_score: float
       blocking_issues: list[str]
       warnings: list[str]

5. Test:
   python3 -c "
   import json
   from app.agents.propaganda_guard import PropagandaGuard
   from app.agents.legal_reviewer import LegalReviewer
   guard = PropagandaGuard()
   spec = json.load(open('app/data/projects/$(ls app/data/projects/ | head -1)/filmspec.json'))
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   result = guard.check(transcript=transcript, spec=spec)
   print(f'Propaganda: clean={result[\"clean\"]}, integrity={result[\"integrity_score\"]:.3f}')
   reviewer = LegalReviewer()
   legal = reviewer.review(spec=spec, transcript=transcript)
   print(f'Legal: compliant={legal[\"compliant\"]}, score={legal[\"compliance_score\"]:.3f}')
   "

CONSTRAINTS:
- Keep backward compatibility
- Commit: "feat: hardened propaganda guard and legal reviewer"
```

---

## Prompt 13 — Comprehensive Test Suite for Analysis Agents

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

TASK:
1. Create tests/test_analysis_agents.py with comprehensive tests for
   every analysis agent in app/agents/:

   a. test_narration_composer:
      - Compose narration from real transcript paragraphs
      - Verify fidelity score > 0.9
      - Verify no violations for verbatim text
      - Verify violations detected for injected text

   b. test_tone_mapper:
      - Map all 9 canonical tones and verify parameters are reasonable
      - Verify position-aware mapping produces different results for
        same tone at different positions
      - Verify unknown tone falls back to neutral

   c. test_visual_planner:
      - Plan visuals for a 3-scene test and verify all plans are generated
      - Verify no forbidden content in visual concepts
      - Verify symbolic elements are transcript-grounded

   d. test_duration_planner:
      - Plan durations for a 5-scene test
      - Verify total duration is reasonable (>30s, <600s)
      - Verify no scene is shorter than 3s

   e. test_structural_critic:
      - Critique a well-structured filmspec → score > 0.5
      - Critique a single-scene filmspec → score < 0.3
      - Verify findings are generated for issues

   f. test_propaganda_guard:
      - Check clean narration → clean=True
      - Inject loaded language → clean=False
      - Verify transcript-present words are NOT flagged

   g. test_legal_reviewer:
      - Review with consent=True → compliant=True
      - Review with consent=False → compliant=False

   h. test_meta_reviewer (basic):
      - Verify it can be instantiated
      - Verify it handles missing metadata gracefully

   i. test_fidelity_scorecard:
      - Audit verbatim narration → high score
      - Audit invented narration → low score

   j. test_scene_transition:
      - Validate smooth transitions → high continuity
      - Validate random scenes → hard breaks detected

   k. test_redundancy_detector:
      - Detect duplicate narration across scenes
      - Clean scenes pass without flags

   l. test_character_stabilizer:
      - Extract characters from testimony text
      - Verify known names are found

   m. test_thematic_extractor:
      - Extract themes from testimony text
      - Verify dominant theme is reasonable

   n. test_temporal_extractor:
      - Extract temporal markers (years, periods)
      - Verify chronological order check works

   o. test_location_extractor:
      - Extract locations from testimony text
      - Verify known places are found

2. Use the sample transcript as the test fixture:
   TRANSCRIPT = open('app/data/transcripts/synthetic_testimony.txt').read()

3. Each test should:
   - Be independent (no shared state)
   - Handle import errors gracefully (skip if agent can't import)
   - Have a descriptive docstring
   - Assert specific expectations

4. Run all tests:
   python3 -m pytest tests/test_analysis_agents.py -v --tb=short

5. Fix any import errors or test failures.

CONSTRAINTS:
- Tests must pass without API keys or GPU
- Each test should run in <5 seconds
- Commit: "test: comprehensive test suite for all analysis agents"
```

---

## Prompt 14 — Scripts: Build Helpers and Developer Tools

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
The scripts/ directory has several shell scripts but they may be outdated
or incomplete. We need reliable developer tools.

TASK:
1. Update scripts/build_from_script.sh:
   a. Accept optional --video flag to pass a video file
   b. Accept optional --audio flag to pass an audio file
   c. Add error handling: check if input file exists before calling python
   d. Print the project UUID at the end for easy reference
   e. Support both .txt and .mp4 input files

2. Create scripts/preview.sh:
   a. A quick preview build that skips film grain and uses fast settings:
      FILM_GRAIN=0 python3 app/main.py --build "$1" --consent \
        --resource-override --no-film-grain --target-duration-seconds "${2:-180}"
   b. Opens the video after build (macOS: open, Linux: xdg-open)

3. Create scripts/analyze_transcript.sh:
   a. Run just the analysis agents on a transcript (no images/audio/render):
      python3 -c "
      from app.agents.scene_structurer import SceneStructurer
      from app.agents.thematic_extractor import ThematicExtractor
      from app.agents.temporal_extractor import TemporalExtractor
      ...
      "
   b. Print a summary of themes, temporal markers, locations, characters
   c. This helps users understand what the pipeline will extract
      before committing to a full build

4. Create scripts/verify_project.sh:
   a. Takes a project UUID
   b. Verifies: video exists, watermark valid, metadata complete
   c. Prints the authenticity certificate
   d. Usage: bash scripts/verify_project.sh <project-uuid>

5. Create scripts/compare_projects.sh:
   a. Takes two project UUIDs
   b. Compares: trust scores, scene counts, durations, fidelity
   c. Shows which is "better" on each metric
   d. Useful for comparing different builds of the same testimony

6. Update scripts/run_batch_builds.sh:
   a. Add progress counting: "Building 3/10: synthetic_testimony.txt"
   b. Add timing: "Completed in 2m 34s"
   c. Add summary at end: "8 succeeded, 2 failed"

7. Make all scripts executable and test each one:
   chmod +x scripts/*.sh
   bash scripts/build_from_script.sh --help  # should show usage

CONSTRAINTS:
- All scripts must work on macOS (zsh/bash)
- Scripts should fail gracefully with helpful error messages
- Commit: "feat: developer build scripts and project tools"
```

---

## Prompt 15 — Agent C Integration Test and Handoff

```
You are Agent C working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH: app/orchestrator/sequential_orchestrator.py, app/main.py,
app/audio/*, app/render/film_renderer.py, app/image/generator.py,
app/filmspec/*, app/editor/*, app/video/segmenter.py,
app/llm/client.py, app/agents/scene_structurer.py,
app/agents/filmspec_composer.py, app/quality_check.py,
app/project/project_model.py, app/report/build_report.py

CONTEXT:
You've made 14 changes to analysis agents, security, testing, rendering
utilities, logging, and developer tools. Now verify everything works
together and document for integration.

TASK:
1. Run ALL tests you created:
   python3 -m pytest tests/test_analysis_agents.py -v --tb=short
   Fix any failures.

2. Run a comprehensive component check:
   python3 -c "
   print('=== Agent C Component Check ===')
   print()

   # 1. Narration Composer
   from app.agents.narration_composer import NarrationComposer
   c = NarrationComposer()
   print('✓ NarrationComposer')

   # 2. Tone Mapper
   from app.agents.tone_mapper import ToneMappingAgent
   m = ToneMappingAgent()
   params = m.map_tone('grief')
   print(f'✓ ToneMapper (grief → rate={params.speech_rate}, voice={params.voice})')

   # 3. Visual Planner
   from app.agents.visual_planner import VisualPlanner
   print('✓ VisualPlanner')

   # 4. Duration Planner
   from app.agents.duration_planner import DurationPlanner
   print('✓ DurationPlanner')

   # 5. Structural Critic
   from app.agents.structural_critic import StructuralCritic
   print('✓ StructuralCritic')

   # 6. Meta Reviewer
   from app.agents.meta_reviewer import MetaReviewer
   print('✓ MetaReviewer')

   # 7. Fidelity Scorecard
   from app.agents.fidelity_scorecard import FidelityScorecard
   print('✓ FidelityScorecard')

   # 8. Scene Transition
   from app.agents.scene_transition import SceneTransitionValidator
   print('✓ SceneTransitionValidator')

   # 9. Propaganda Guard
   from app.agents.propaganda_guard import PropagandaGuard
   print('✓ PropagandaGuard')

   # 10. Legal Reviewer
   from app.agents.legal_reviewer import LegalReviewer
   print('✓ LegalReviewer')

   # 11. Security
   from app.security.watermark import embed_watermark, verify_watermark
   print('✓ Watermark system')

   # 12. Simple Renderer
   from app.render.simple_renderer import SimpleRenderer
   print('✓ SimpleRenderer')

   # 13. Pipeline Logging
   from app.pipeline_logging.system_logger import SystemLogger
   from app.pipeline_logging.resource_guard import check_resources
   print('✓ Pipeline logging')

   print()
   print('All Agent C components OK')
   "

3. Fix ANY import errors or missing functions.

4. Run the full analysis pipeline on the sample transcript:
   python3 -c "
   import json
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()

   from app.agents.narration_composer import NarrationComposer
   composer = NarrationComposer()
   result = composer.compose_from_paragraphs(transcript, target_scenes=12)
   print(f'Narration: {result[\"total_scenes\"]} scenes, {result[\"total_words\"]} words, clean={result[\"clean\"]}')

   from app.agents.tone_mapper import ToneMappingAgent
   mapper = ToneMappingAgent()
   params = mapper.map_tone('grief')
   print(f'Tone mapping: grief → rate={params.speech_rate}')

   from app.agents.propaganda_guard import PropagandaGuard
   guard = PropagandaGuard()
   # Need a spec to check — create minimal
   scenes = [{'narration': n['narration_text'], 'index': i, 'tone': 'neutral'}
             for i, n in enumerate(result['narrations'])]
   check = guard.check(transcript=transcript, spec={'scenes': scenes})
   print(f'Propaganda: clean={check[\"clean\"]}, integrity={check[\"integrity_score\"]:.3f}')

   print()
   print('Full analysis pipeline OK')
   "

5. Create/update AGENT_C_HANDOFF.md with:
   - Summary of all changes (file by file)
   - New methods the orchestrator should call:
     * narration_composer.compose_from_paragraphs()
     * tone_mapper.map_filmspec_with_position()
     * (any other new entry points)
   - Integration notes for Agent A and Agent B
   - Known limitations
   - Test results

6. Commit everything:
   git add -A
   git commit -m "feat: Agent C integration test and handoff documentation"

CONSTRAINTS:
- Fix bugs in YOUR files only
- Every test and check must pass
- The handoff doc must be comprehensive
```

---

## Sequencing Notes

- **Prompts 1–4** improve the core analysis agents that directly impact film
  quality: narration composition, tone mapping, visual planning, and duration
  pacing. These are the agents that determine WHAT the film looks/sounds like.
- **Prompts 5–8** add depth to quality gates: structural critique, meta review,
  fidelity audit, and transition validation. These agents determine WHETHER
  the film meets quality standards.
- **Prompt 9** hardens security with content-hash watermarking and authenticity
  certificates — critical for archival testimony films.
- **Prompt 10** creates a fast preview renderer for rapid iteration.
- **Prompt 11** adds observability so we can diagnose pipeline issues.
- **Prompt 12** strengthens safety: propaganda detection and legal compliance.
- **Prompt 13** creates a comprehensive test suite for all agents.
- **Prompt 14** builds developer tools for daily workflow.
- **Prompt 15** ties everything together with integration testing and handoff.

Each prompt is self-contained. If one fails, the agent should fix the issue
and commit before moving to the next. All prompts avoid Agent A's and Agent B's files.
