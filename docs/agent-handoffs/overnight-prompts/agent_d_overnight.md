# Agent D — Overnight Prompts (1–15)

Repo: `<repo-root>`

Run these prompts sequentially in Cursor (Claude opus-4.6-high-thinking).
Each prompt builds on the previous one. Commit after each.

**Agent D's domain**: API layer, workflow/state machine, Celery tasks, agent
contracts, FilmSpec schema, configuration management, remaining analysis agents
(emotional classifier, transcript integrity, dialogue extractor, symbolic
restraint), utilities, deterministic builds, project data management,
documentation.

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
- `app/image/prompt_engineer.py`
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

**DO NOT TOUCH these files** (Agent C owns them):
- `app/agents/narration_composer.py`
- `app/agents/tone_mapper.py`
- `app/agents/style_architect.py`
- `app/agents/visual_planner.py`
- `app/agents/propaganda_guard.py`
- `app/agents/meta_reviewer.py`
- `app/agents/legal_reviewer.py`
- `app/agents/structural_critic.py`
- `app/agents/fidelity_scorecard.py`
- `app/agents/duration_planner.py`
- `app/agents/scene_transition.py`
- `app/security/watermark.py`
- `app/security/kill_switch.py`
- `app/render/simple_renderer.py`
- `app/pipeline_logging/system_logger.py`
- `app/pipeline_logging/resource_guard.py`

---

## Prompt 1 — Emotional Classifier: Nuanced Multi-Signal Tone Detection

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C (see the exclusion
list at the top of prompts/agent_d_overnight.md). You MAY read them
for context but must not modify them.

CONTEXT:
app/agents/emotional_classifier.py assigns a single dominant tone
to each scene using keyword counting. The problems:
1. It counts raw keyword hits, so a scene mentioning "mother, father,
   brother, sister, family" five times scores high on "loss" even if
   the scene is about a happy family memory.
2. It ignores NEGATION: "I was not afraid" scores as "fear" because
   "afraid" is in the fear lexicon.
3. Confidence calibration is poor — a scene with 2 keyword hits
   among 200 words gets confidence 0.42, which is too high for such
   a weak signal.
4. The 9-tone enum doesn't include "hope" or "gratitude" which
   survivors commonly express.

TASK:
1. Read app/agents/emotional_classifier.py fully.

2. Add negation awareness:
   a. Before counting a keyword hit, check the 3 words BEFORE it
   b. If any of ["not", "no", "never", "didn't", "wasn't", "couldn't",
      "wouldn't", "don't", "can't", "won't", "isn't", "aren't",
      "neither", "nor", "without"] precedes the keyword, SKIP the hit
   c. This prevents "I was not afraid" from scoring as fear

3. Add context windowing:
   a. Instead of counting bare keyword hits, score based on keyword
      DENSITY within a sliding window of 50 words
   b. A cluster of 4 fear-keywords in a 50-word window is much stronger
      signal than 4 fear-keywords spread across 500 words
   c. Use the maximum density window as the primary score, not total count

4. Expand the tone enum to 11 tones:
   - Add "hope": keywords like "better", "someday", "believe",
     "future", "dream", "wish", "maybe", "can", "possible"
   - Add "gratitude": keywords like "thankful", "grateful", "blessed",
     "lucky", "fortunate", "appreciate", "owe", "saved me"
   - Keep backward compatibility — existing 9 tones still work

5. Add secondary tone detection:
   a. Return both dominant_tone and secondary_tone (if confidence gap
      between #1 and #2 is < 0.15, the second tone matters)
   b. Add a "mixed_tone" flag for scenes where two tones compete
   c. This handles scenes like: "I was terrified but I refused to give
      up" (fear + resilience)

6. Fix confidence calibration:
   a. A scene with 0 keyword hits → confidence 0.0 (not 0.5!)
   b. Scale by keyword density: hits_per_100_words
      - 0 hits/100w → 0.0
      - 1-2 hits/100w → 0.3-0.5
      - 3-5 hits/100w → 0.5-0.75
      - 6+ hits/100w → 0.75-1.0
   c. Bonus if keywords cluster (within 50-word window): +0.1

7. Test with sample scenes:
   python3 -c "
   from app.agents.emotional_classifier import EmotionalClassifier
   classifier = EmotionalClassifier()
   scenes = [
       {'id': 's1', 'narration': 'I was not afraid. I just did not know what was happening.'},
       {'id': 's2', 'narration': 'It was cold. It really was cold. We had nothing.'},
       {'id': 's3', 'narration': 'I was lucky. I was very lucky. Somebody saved me.'},
       {'id': 's4', 'narration': 'I remember my mother. My father. My brother. We were a happy family.'},
   ]
   result = classifier.classify(scenes=scenes)
   for c in result['classifications']:
       print(f'{c[\"scene_id\"]}: {c[\"dominant_tone\"]} ({c[\"tone_confidence_score\"]:.2f})')
   "

CONSTRAINTS:
- Keep backward compatibility with classify() and classify_and_apply()
- TONE_ENUM must include all original 9 tones
- Commit: "feat: nuanced emotional classifier with negation and context awareness"
```

---

## Prompt 2 — Transcript Integrity Validator: Faster and Smarter

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
app/agents/transcript_integrity.py verifies that narration sentences
exist verbatim in the transcript. It uses a brute-force O(n²)
_longest_common_run that iterates all possible substrings — this is
SLOW for long transcripts (the sample transcript is ~3000 words).
Also, its all-or-nothing approach means a single comma difference
causes a "modified" flag, which is too strict for practical use.

TASK:
1. Read app/agents/transcript_integrity.py fully.

2. Optimize _longest_common_run():
   a. Replace the O(n²) nested loop with a binary search approach:
      - Binary search on the run length (start from len(words)//2)
      - For each candidate length, check if ANY contiguous subsequence
        of that length exists in the transcript
      - This reduces from O(n²) to O(n log n)
   b. Or use a hash-based approach: precompute rolling hashes of
      transcript word windows, then match sentence word-hashes

3. Add a tolerance mode:
   a. New parameter: tolerance="strict"|"normal"|"relaxed"
   b. "strict" (default, existing behavior): exact substring match only
   c. "normal": allow punctuation differences (commas, periods, dashes)
      and whitespace variations. Normalize both sides before comparing.
   d. "relaxed": allow up to 2 word differences per sentence (filler
      words like "um", "uh", "you know" may have been cleaned)

4. Add auto-repair suggestions:
   a. For each "modified" violation, suggest the CLOSEST matching
      transcript sentence
   b. Show the specific diff: which words were changed/added/removed
   c. Return as repair_suggestion in each violation entry:
      {"original": "...", "suggested": "...", "changes": [...]}

5. Add a batch validation mode:
   def validate_batch(self, specs: list[dict], transcript: str) -> dict:
       """Validate multiple filmspec versions against the same transcript.
       Returns a comparative report showing which version has best integrity."""

6. Add statistics to the result:
   - total_words_in_narration: int
   - total_words_in_transcript: int
   - coverage_ratio: float (what % of transcript is represented)
   - verbatim_ratio: float (what % of narration is character-exact)

7. Test with the sample transcript:
   python3 -c "
   import time
   from app.agents.transcript_integrity import TranscriptIntegrityValidator
   validator = TranscriptIntegrityValidator()
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   scenes = [
       {'id': 's1', 'narration': transcript[:200]},
       {'id': 's2', 'narration': 'This sentence was invented by an LLM.'},
       {'id': 's3', 'narration': transcript[500:700]},
   ]
   t0 = time.time()
   result = validator.validate(scenes=scenes, transcript=transcript)
   print(f'Time: {time.time()-t0:.3f}s')
   print(f'Score: {result[\"integrity_score\"]:.3f}')
   print(f'Passed: {result[\"scenes_passed\"]}/{result[\"scenes_checked\"]}')
   for v in result['violations']:
       print(f'  VIOLATION: {v[\"scene_id\"]}: {v[\"match_status\"]} — {v[\"diff_detail\"][:80]}')
   "

CONSTRAINTS:
- Keep backward compatibility with validate() signature
- Default tolerance should remain "strict" for archival safety
- Commit: "feat: faster transcript integrity validator with tolerance modes"
```

---

## Prompt 3 — Dialogue Extractor: Rich Speaker Tracking

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
app/agents/dialogue_extractor.py extracts quoted speech from transcripts.
It works well for clean quotes but testimonies often have UNQUOTED direct
speech: "And my mother said run, just run, don't look back." The quote
detection relies on punctuation marks that may not exist in transcripts
created from audio.

Also, for film production, we need to know WHO speaks in each scene to
guide voice selection and visual framing.

TASK:
1. Read app/agents/dialogue_extractor.py fully.

2. Add speech-verb triggered extraction (without quotes):
   a. Detect patterns like: "[subject] said/told/asked [content until
      sentence end]" even without quote marks
   b. Pattern: "my [relation] said [words until next period]"
   c. Pattern: "they told us [words until next period]"
   d. Pattern: "I said to [name/relation], [words until next period]"
   e. Be careful to avoid false positives — require a speech verb

3. Add speaker tracking across scenes:
   a. Build a speaker registry: track all mentioned speakers across
      the full transcript (mother, father, guard, doctor, friend, etc.)
   b. For each scene, identify who the ACTIVE SPEAKERS are
   c. Return a speaker_map:
      {"mother": {"scene_ids": ["s2", "s5"], "quote_count": 3},
       "narrator": {"scene_ids": ["s1"..."s12"], "quote_count": 0}}

4. Add emotional annotation for quotes:
   a. For each extracted quote, detect the emotion of the QUOTED speech
      (not the narrator's emotion, but what the speaker was feeling)
   b. Use simple keyword detection:
      - "run!" → urgency/fear
      - "don't worry" → reassurance
      - "I love you" → love/tenderness
   c. Store as quote_emotion in each quote entry

5. Add a dialogue density metric:
   a. dialogue_ratio: what percentage of narration is direct speech?
   b. High dialogue = more voices in the film (good for variety)
   c. Low dialogue = more narrator-only (requires visual variety)
   d. This metric helps the renderer decide whether to use
      voice changes or visual emphasis

6. Add a dialogue_script export:
   def export_dialogue_script(result: dict) -> str:
       """Export a formatted script showing all dialogue with speakers.

       Output format:
       SCENE 1
         NARRATOR: We arrived at the camp...
         MOTHER (fearful): Run! Don't look back!
         NARRATOR: And so we ran...

       SCENE 2
         ...
       """

7. Test:
   python3 -c "
   from app.agents.dialogue_extractor import DialogueExtractor
   extractor = DialogueExtractor()
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   scenes = [
       {'id': 's1', 'narration': transcript[:500]},
       {'id': 's2', 'narration': transcript[500:1000]},
   ]
   result = extractor.extract(scenes=scenes, transcript=transcript)
   print(f'Total quotes: {result[\"total_quotes\"]}')
   print(f'Scenes with dialogue: {result[\"scenes_with_dialogue\"]}')
   for sq in result['scene_quotes']:
       for q in sq['direct_quotes']:
           print(f'  [{sq[\"scene_id\"]}] {q.get(\"attribution\",\"?\")} said: \"{q[\"text\"][:60]}...\"')
   "

CONSTRAINTS:
- Never fabricate quotes — only extract what's actually in the text
- Keep backward compatibility with extract() signature
- Commit: "feat: rich dialogue extraction with speaker tracking"
```

---

## Prompt 4 — Symbolic Restraint: Arc-Aware Symbol Budget

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
app/agents/symbolic_restraint.py enforces minimal symbolism — max 1
symbol per scene, transcript-grounded only. This is good discipline
but it treats all scenes equally. In documentary filmmaking, symbols
should be used STRATEGICALLY:
- Opening: no symbols (let the testimony speak)
- Building: rare symbols (one every 3-4 scenes)
- Climax: the ONE powerful symbol (the most grounded, most earned)
- Closing: possibly one reflective symbol

TASK:
1. Read app/agents/symbolic_restraint.py fully.

2. Add a symbol budget system:
   a. Given N scenes, allocate a total symbol budget:
      - N ≤ 6: max 2 symbols total
      - 7-10: max 3 symbols total
      - 11-15: max 4 symbols total
      - 15+: max 5 symbols total
   b. Distribute symbols based on position:
      - First 20% of scenes: 0 symbols (let viewer settle in)
      - Middle 60%: most symbols allocated here
      - Final 20%: max 1 symbol (if reflective)

3. Add symbol WEIGHT scoring:
   a. Not all symbols are equal — score each candidate:
      - transcript_frequency: how often does this object appear? (1x = weak, 3x+ = strong)
      - emotional_resonance: is the object associated with a key moment?
      - uniqueness: is this the ONLY scene mentioning this object?
   b. Weighted score = 0.4*frequency + 0.3*resonance + 0.3*uniqueness
   c. Use the score to decide WHICH symbols survive the budget cut

4. Add symbol recurrence tracking:
   a. If the same object (e.g., "train") appears in multiple scenes,
      it should only get a symbol in the MOST impactful scene
   b. Track cross-scene symbol candidates and deduplicate
   c. Return a symbol_distribution map showing where symbols land

5. Add narrative justification:
   a. For each approved symbol, generate a 1-sentence justification:
      "The train appears because the speaker describes the cattle
       car transport — the train IS the testimony."
   b. For rejected symbols, explain why:
      "Rejected: 'window' — only mentioned in passing, not a
       central element of this scene's testimony."

6. Test:
   python3 -c "
   from app.agents.symbolic_restraint import SymbolicRestraintPlanner
   planner = SymbolicRestraintPlanner()
   visual_plan = {
       'visual_plans': [
           {'scene_id': f'scene_{i:02d}', 'symbolic_elements': ['a worn suitcase', 'a bare tree', 'a single candle']}
           for i in range(12)
       ]
   }
   scenes = [
       {'id': f'scene_{i:02d}', 'narration': 'We carried our suitcase on the train. The trees were bare.'}
       for i in range(12)
   ]
   transcript = 'We carried our suitcase on the train. The trees were bare. A candle burned in the window.'
   result = planner.review(visual_plan=visual_plan, scenes=scenes, transcript=transcript)
   print(f'Symbols approved: {result[\"scenes_with_symbol\"]}/{result[\"total_scenes\"]}')
   print(f'Total rejected: {result[\"total_rejected\"]}')
   for d in result['decisions']:
       if d['approved_symbol']:
           print(f'  {d[\"scene_id\"]}: ✓ {d[\"approved_symbol\"]}')
   "

CONSTRAINTS:
- Keep backward compatibility with review() and review_and_apply()
- Commit: "feat: arc-aware symbol budget with weighted scoring"
```

---

## Prompt 5 — Agent Contract System: Wire All Agents

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
app/agents/contract.py defines AgentContract, a base class with
input/output schema validation and confidence bounds. But only
FilmSpecAgent (app/agents/filmspec_agent.py) implements it. The other
15+ agents have no contract enforcement.

The contract system is the key to RELIABILITY — if every agent has
a contract, we can validate inputs/outputs at each pipeline stage
and catch errors early.

TASK:
1. Read app/agents/contract.py and app/agents/filmspec_agent.py fully.

2. Create contract wrappers for the agents YOU own:

   a. app/agents/emotional_classifier_contract.py:
      - Input schema: {scenes: array of {id, narration}}
      - Output schema: {classifications: array of {scene_id, dominant_tone, confidence}}
      - Confidence: average tone_confidence_score

   b. app/agents/transcript_integrity_contract.py:
      - Input schema: {scenes: array of {id, narration}, transcript: string}
      - Output schema: {integrity_score, scenes_checked, violations: array}
      - Confidence: integrity_score

   c. app/agents/dialogue_extractor_contract.py:
      - Input schema: {scenes: array of {id, narration}, transcript: string}
      - Output schema: {scene_quotes: array, total_quotes: int}
      - Confidence: 1.0 (extraction is deterministic)

   d. app/agents/symbolic_restraint_contract.py:
      - Input schema: {visual_plan: object, scenes: array, transcript: string}
      - Output schema: {decisions: array, total_scenes: int}
      - Confidence: 1.0 (review is deterministic)

3. Each contract wrapper:
   - Extends AgentContract
   - Defines proper input_schema and output_schema as JSON Schema
   - Implements execute() calling the real agent
   - Returns ContractResult with proper confidence and model_version

4. Create a contract registry:
   app/agents/registry.py:
   AGENT_REGISTRY = {
       "emotional_classifier": EmotionalClassifierContract,
       "transcript_integrity": TranscriptIntegrityContract,
       "dialogue_extractor": DialogueExtractorContract,
       "symbolic_restraint": SymbolicRestraintContract,
       "filmspec_generator": FilmSpecAgent,
   }

   def run_agent(name: str, input_data: dict) -> ContractResult:
       """Run a named agent with full contract validation."""

   def list_agents() -> list[str]:
       """Return names of all registered agents."""

   def validate_agent_input(name: str, input_data: dict) -> list[str]:
       """Validate input without running the agent. Returns errors."""

5. Test all contracts:
   python3 -c "
   from app.agents.registry import list_agents, run_agent
   print(f'Registered agents: {list_agents()}')

   result = run_agent('emotional_classifier', {
       'scenes': [{'id': 's1', 'narration': 'I was afraid of the dark.'}]
   })
   print(f'Emotional: confidence={result.confidence:.2f}, tone={result.output[\"classifications\"][0][\"dominant_tone\"]}')

   result = run_agent('transcript_integrity', {
       'scenes': [{'id': 's1', 'narration': 'I was afraid.'}],
       'transcript': 'I was afraid of the dark.'
   })
   print(f'Integrity: confidence={result.confidence:.3f}')
   "

CONSTRAINTS:
- Don't modify contract.py or filmspec_agent.py (keep backward compat)
- Commit: "feat: contract wrappers and registry for analysis agents"
```

---

## Prompt 6 — FilmSpec Schema: Sync with Reality

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
schema/filmspec_schema.json defines a strict JSON Schema for filmspecs.
But the ACTUAL filmspec files generated by the pipeline contain fields
that aren't in the schema, and the schema requires fields the generator
doesn't produce. This mismatch means schema validation always fails.

Key mismatches:
- Schema requires: version, created_at, source_archive, consent,
  qa_status — the mock generator doesn't produce these
- Schema tone enum: ["somber", "hopeful", "reflective", "urgent",
  "resilient", "neutral"] — but agents use: ["grief", "fear",
  "despair", "confusion", "survival", "resilience", "reflection",
  "loss", "neutral"]
- Schema scene requires: image_uri, audio_uri — but pipeline uses
  image, audio (short keys)
- Pipeline adds: visual_plan, tone_parameters, narration_scripts,
  emotional_arc, etc. — not in schema

TASK:
1. Read schema/filmspec_schema.json fully.
2. Read a few actual filmspec.json files from app/data/projects/.

3. Update schema/filmspec_schema.json to match reality:
   a. Fix the tone enum to match what the agents actually produce:
      ["grief", "fear", "despair", "confusion", "survival",
       "resilience", "reflection", "loss", "neutral", "hope",
       "gratitude"]
   b. Make version, created_at, consent, qa_status OPTIONAL
      (allow both structured and simple filmspecs)
   c. Add the fields the pipeline actually produces:
      - title (string)
      - style (string)
      - speaker_name (string, optional)
      - style_profile_id (string, optional)
      - year_recorded (integer, optional)
      - prompt_hash (string, optional)
   d. Update scene schema:
      - image → image_uri (allow both via oneOf or make both optional)
      - audio → audio_uri (same)
      - Make confidence optional (not all generators produce it)
      - Add optional fields: scene_summary, transcript_reference_start,
        transcript_reference_end, tone_parameters, dominant_tone,
        tone_confidence_score
   e. Allow additionalProperties in scenes (agents add custom fields)

4. Create a schema validation utility:
   app/utils/schema_validator.py:

   def validate_filmspec(spec: dict) -> tuple[bool, list[str]]:
       """Validate a filmspec against the canonical schema.
       Returns (is_valid, list_of_errors)."""

   def validate_filmspec_file(path: str) -> tuple[bool, list[str]]:
       """Validate a filmspec JSON file."""

   def schema_coverage_report(spec: dict) -> dict:
       """Report which schema fields are present vs missing."""

5. Test validation against existing filmspec files:
   python3 -c "
   import os, json
   from app.utils.schema_validator import validate_filmspec, schema_coverage_report

   projects = [p for p in os.listdir('app/data/projects/') if not p.startswith('.')]
   for pid in projects[:5]:
       spec_path = f'app/data/projects/{pid}/filmspec.json'
       if os.path.exists(spec_path):
           spec = json.load(open(spec_path))
           valid, errors = validate_filmspec(spec)
           print(f'{pid[:8]}: valid={valid}, errors={len(errors)}')
           if errors:
               for e in errors[:3]:
                   print(f'  - {e}')
   "

CONSTRAINTS:
- The updated schema should validate BOTH old-style and new-style filmspecs
- Commit: "feat: sync filmspec schema with actual pipeline output"
```

---

## Prompt 7 — Configuration Management: Unified and Validated

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C. You may READ
app/config.py but be VERY careful editing it — only ADD new fields,
do not change existing ones.

CONTEXT:
Configuration is scattered:
- app/config.py (Pydantic Settings, env-based)
- config/default_config.yaml (paths, style profiles)
- config/tone_mapping.yaml (Agent C's tone parameters)
- config/kill_switch.json (Agent C's kill switch)
- .env (secrets)

These sources aren't connected. The YAML config has paths that
don't match the Pydantic Settings paths. There's no validation
that the config is internally consistent.

TASK:
1. Read app/config.py and config/default_config.yaml fully.

2. Create app/utils/config_loader.py:
   class PipelineConfig:
       """Unified configuration that merges all sources.

       Priority (highest to lowest):
       1. CLI arguments (passed directly)
       2. Environment variables (.env)
       3. Pydantic Settings (app/config.py)
       4. YAML config (config/default_config.yaml)
       5. Hardcoded defaults
       """

       @classmethod
       def load(cls, yaml_path: str | None = None,
                overrides: dict | None = None) -> "PipelineConfig": ...

       @property
       def style_profile(self) -> dict: ...
       @property
       def tone_mapping(self) -> dict: ...
       @property
       def paths(self) -> dict: ...
       @property
       def llm_settings(self) -> dict: ...

3. Add configuration profiles:
   a. "development": verbose logging, small image sizes, fast TTS
   b. "production": full quality, proper logging, all guards enabled
   c. "testing": deterministic, mock LLM, no GPU required
   d. Profiles are selected via TESTIMONY_PROFILE env var

4. Add config validation:
   def validate_config(config: PipelineConfig) -> list[str]:
       """Check config for issues. Returns list of warnings/errors:
       - Missing API keys for enabled providers
       - Invalid paths
       - Inconsistent settings (e.g., LLM enabled but no key)
       - Resource limits too restrictive
       """

5. Update config/default_config.yaml:
   a. Add profiles section with dev/prod/test settings
   b. Add LLM config section (matching app/config.py fields)
   c. Add rendering config (resolution, fps, codec, grain)
   d. Add guard config (arc_min_score, meta_min_confidence)

6. Test:
   python3 -c "
   from app.utils.config_loader import PipelineConfig
   config = PipelineConfig.load()
   print(f'Style: {config.style_profile.get(\"name\", \"?\")}')
   print(f'LLM: {config.llm_settings.get(\"provider\", \"?\")} / {config.llm_settings.get(\"model\", \"?\")}')
   warnings = config.validate()
   for w in warnings:
       print(f'  WARNING: {w}')
   "

CONSTRAINTS:
- Don't break existing imports of `from app.config import settings`
- New config system is additive — PipelineConfig wraps Settings
- Commit: "feat: unified config loader with profiles and validation"
```

---

## Prompt 8 — State Machine: Wire to Pipeline Reality

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
workflow/state_machine.py defines a comprehensive state machine with
13 states and transition rules. But the actual pipeline in
sequential_orchestrator.py uses a simpler 5-stage model (INGESTED,
PLANNED, IMAGES_GENERATED, AUDIO_GENERATED, RENDERED). The state
machine and the orchestrator are completely disconnected.

TASK:
1. Read workflow/state_machine.py fully.
2. Read (but don't modify) app/orchestrator/sequential_orchestrator.py
   to understand the actual stages.

3. Add a simplified state machine that matches the actual pipeline:
   class SimplePipelineState(str, Enum):
       CREATED = "created"
       INGESTED = "ingested"
       PLANNING = "planning"
       PLANNED = "planned"
       GENERATING_IMAGES = "generating_images"
       IMAGES_GENERATED = "images_generated"
       GENERATING_AUDIO = "generating_audio"
       AUDIO_GENERATED = "audio_generated"
       RENDERING = "rendering"
       RENDERED = "rendered"
       REVIEW_REQUIRED = "review_required"
       PUBLISHED = "published"
       FAILED = "failed"

4. Add transition hooks:
   class StateTransitionHook:
       """Hook that fires when a state transition occurs."""

       def on_enter(self, state: SimplePipelineState, project_id: str) -> None: ...
       def on_exit(self, state: SimplePipelineState, project_id: str) -> None: ...
       def on_fail(self, state: SimplePipelineState, project_id: str, error: str) -> None: ...

   class LoggingHook(StateTransitionHook):
       """Logs all state transitions to the system logger."""

   class TimingHook(StateTransitionHook):
       """Records time spent in each state."""

5. Add a state tracker:
   class PipelineStateTracker:
       """Tracks the current state of a project and enforces transitions.

       This can be used BY the orchestrator (Agent A) to validate its
       own transitions. Agent D provides the tracker; Agent A wires it.
       """

       def __init__(self, project_id: str, hooks: list[StateTransitionHook] | None = None): ...
       def current_state(self) -> SimplePipelineState: ...
       def transition_to(self, new_state: SimplePipelineState) -> None: ...
       def can_transition_to(self, state: SimplePipelineState) -> bool: ...
       def history(self) -> list[dict]: ...
       def time_in_current_state(self) -> float: ...

6. Add a state persistence layer:
   a. Save state transitions to {project_dir}/state_history.json
   b. Load on restart to enable resume from any state
   c. Include timestamps, durations, and error messages

7. Keep the original ProjectState enum UNCHANGED (backward compat).

8. Test:
   python3 -c "
   from workflow.state_machine import SimplePipelineState, PipelineStateTracker, LoggingHook
   tracker = PipelineStateTracker('test-project', hooks=[LoggingHook()])
   print(f'Initial: {tracker.current_state()}')
   tracker.transition_to(SimplePipelineState.INGESTED)
   tracker.transition_to(SimplePipelineState.PLANNING)
   tracker.transition_to(SimplePipelineState.PLANNED)
   print(f'Current: {tracker.current_state()}')
   print(f'History: {len(tracker.history())} transitions')
   for h in tracker.history():
       print(f'  {h[\"from\"]} → {h[\"to\"]} ({h[\"duration_ms\"]:.0f}ms)')
   "

CONSTRAINTS:
- Don't delete or modify the existing ProjectState enum or ALLOWED_TRANSITIONS
- Add new classes alongside existing ones
- Commit: "feat: simplified state machine matching actual pipeline stages"
```

---

## Prompt 9 — API Layer: Working FastAPI Endpoints

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
api/main.py is a skeleton FastAPI app with TODO endpoints. The imports
are broken (importing from non-existent ..plan, ..generate_images etc).
It needs to be rewritten to work with the actual pipeline modules.

TASK:
1. Read api/main.py, api/models.py, and api/filmspec_models.py fully.

2. Rewrite api/main.py with WORKING endpoints:

   a. POST /api/projects
      - Accept: transcript text or file upload, speaker_name, year_recorded
      - Create a project directory under app/data/projects/
      - Save transcript to disk
      - Return project_id (UUID)

   b. GET /api/projects
      - List all projects with basic metadata
      - Return: [{project_id, status, speaker_name, created_at}]

   c. GET /api/projects/{project_id}
      - Return full project metadata including status, filmspec summary,
        trust score, scene count, created_at

   d. POST /api/projects/{project_id}/build
      - Trigger a build (blocking for now, async later)
      - Accept optional: target_duration_seconds, consent, use_llm
      - Return: {status, video_path, trust_score}
      - For now, return a job_id and status="queued" with a note
        that async execution requires Celery

   e. GET /api/projects/{project_id}/filmspec
      - Return the filmspec JSON for a project

   f. GET /api/projects/{project_id}/video
      - Return the video file (if built)
      - Use FileResponse

   g. GET /api/projects/{project_id}/report
      - Return the build report (meta review, trust score, etc.)

   h. DELETE /api/projects/{project_id}
      - Delete a project and all its artifacts

   i. GET /api/health
      - Return system health: ffmpeg available, disk space, Python
        version, GPU available

3. Fix imports — use actual modules:
   - from app.project.project_model import Project (READ ONLY)
   - from app.agents.registry import list_agents (your module)
   - Path-based project loading from app/data/projects/

4. Update api/models.py with proper Pydantic models for all
   request/response types.

5. Add a startup script:
   Create scripts/start_api.sh:
   #!/usr/bin/env bash
   uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload

6. Test (don't actually start the server, just verify imports):
   python3 -c "
   from api.main import app
   print(f'App title: {app.title}')
   routes = [r.path for r in app.routes if hasattr(r, 'path')]
   print(f'Routes: {routes}')
   "

CONSTRAINTS:
- Don't import or modify Agent A/B/C files — just reference paths
- Keep the API stateless (project data lives on disk)
- Commit: "feat: working FastAPI endpoints for project management"
```

---

## Prompt 10 — Celery Tasks: Wire to Real Pipeline

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
app/tasks/pipeline.py has Celery task skeletons that call the right
modules but aren't wired together. app/tasks/celery_app.py and
app/tasks/halt.py provide the Celery app and halt mechanism.

The tasks need to:
1. Chain correctly (generate_filmspec → generate_images → generate_audio → render)
2. Handle errors and update project status
3. Support the halt mechanism

TASK:
1. Read app/tasks/pipeline.py, app/tasks/celery_app.py, and
   app/tasks/halt.py fully.

2. Add task chaining:
   app/tasks/pipeline.py — new function:
   def build_project_async(
       project_id: str,
       transcript_path: str,
       speaker_name: str = "Unknown",
       target_duration_seconds: int = 180,
       use_llm: bool = False,
   ) -> AsyncResult:
       """Chain all pipeline tasks for a full build.

       Returns a Celery AsyncResult that can be polled for progress.
       """
       chain = (
           generate_filmspec.s(transcript_path, speaker_name, ...)
           | generate_images.s(...)
           | generate_audio.s(...)
           | render_film.s(...)
       )
       return chain.apply_async()

3. Add a progress tracking task:
   @celery_app.task(name="testimony.check_progress")
   def check_progress(project_id: str) -> dict:
       """Return current progress of a project build.
       {stage: "images", current: 3, total: 12, elapsed_s: 45}
       """

4. Add error handling to each task:
   a. Catch exceptions and update project status to FAILED
   b. Log the error with full traceback
   c. Support max_retries with exponential backoff
   d. On final failure, save error details to project metadata

5. Update app/tasks/halt.py:
   a. Add a project-specific halt (stop one project, not all)
   b. def halt_project(project_id: str, reason: str): ...
   c. def resume_project(project_id: str): ...
   d. def list_halted_projects() -> list[str]: ...

6. Add a Celery monitoring endpoint:
   app/tasks/monitor.py:
   def get_active_tasks() -> list[dict]:
       """Return all active Celery tasks with progress info."""

   def get_task_history(project_id: str) -> list[dict]:
       """Return task execution history for a project."""

7. Test (without actually starting Celery):
   python3 -c "
   from app.tasks.pipeline import generate_filmspec, generate_images, generate_audio, render_film
   print('Task generate_filmspec:', generate_filmspec.name)
   print('Task generate_images:', generate_images.name)
   print('Task generate_audio:', generate_audio.name)
   print('Task render_film:', render_film.name)

   from app.tasks.halt import check_halt, halt_reason
   print(f'Halted: {check_halt()}, Reason: {halt_reason()}')
   "

CONSTRAINTS:
- Tasks should work even without a running Celery broker (test mode)
- Commit: "feat: wired Celery task chain with progress and error handling"
```

---

## Prompt 11 — Project Data Management: List, Export, Cleanup

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
Projects live in app/data/projects/{uuid}/. There are 80+ project
directories from test runs. There's no way to list, search, compare,
export, or clean up projects programmatically.

TASK:
1. Create app/utils/project_manager.py:

   class ProjectManager:
       """Manages testimony project data on disk."""

       def __init__(self, base_dir: str = "app/data/projects"): ...

       def list_projects(self, status: str | None = None) -> list[dict]:
           """List all projects with basic metadata.
           Returns: [{project_id, status, speaker_name, created_at,
                      scene_count, has_video, trust_score}]"""

       def get_project(self, project_id: str) -> dict:
           """Full project details including filmspec, metadata, paths."""

       def search_projects(self, query: str) -> list[dict]:
           """Search projects by speaker name, transcript content, or status."""

       def delete_project(self, project_id: str, confirm: bool = False) -> bool:
           """Delete a project and all its artifacts.
           Requires confirm=True to prevent accidental deletion."""

       def export_project(self, project_id: str, output_path: str,
                          include_video: bool = True) -> str:
           """Export a project as a zip archive.
           Includes: filmspec, transcript, metadata, video, images, audio."""

       def cleanup_failed(self, dry_run: bool = True) -> list[str]:
           """Remove all FAILED projects.
           dry_run=True just lists what would be removed."""

       def cleanup_old(self, days: int = 30, dry_run: bool = True) -> list[str]:
           """Remove projects older than N days."""

       def disk_usage(self) -> dict:
           """Report disk usage by project.
           {total_mb, projects: [{id, size_mb, has_video}]}"""

       def compare_projects(self, id_a: str, id_b: str) -> dict:
           """Compare two projects side by side.
           {trust_score: [0.72, 0.85], scene_count: [10, 12], ...}"""

2. Create a CLI tool:
   app/utils/project_cli.py:
   (or add to the bottom of project_manager.py)

   if __name__ == "__main__":
       Usage:
         python -m app.utils.project_manager list
         python -m app.utils.project_manager list --status rendered
         python -m app.utils.project_manager info <project-id>
         python -m app.utils.project_manager search "sample"
         python -m app.utils.project_manager cleanup --dry-run
         python -m app.utils.project_manager disk-usage
         python -m app.utils.project_manager export <project-id> output.zip
         python -m app.utils.project_manager compare <id-a> <id-b>

3. Test:
   python3 -c "
   from app.utils.project_manager import ProjectManager
   pm = ProjectManager()
   projects = pm.list_projects()
   print(f'Total projects: {len(projects)}')
   for p in projects[:5]:
       print(f'  {p[\"project_id\"][:8]}: status={p.get(\"status\",\"?\")} scenes={p.get(\"scene_count\",0)}')
   usage = pm.disk_usage()
   print(f'Total disk: {usage[\"total_mb\"]:.1f} MB')
   "

CONSTRAINTS:
- Never delete without explicit confirm=True
- Export zip must be portable (relative paths inside)
- Commit: "feat: project data manager with list, export, and cleanup"
```

---

## Prompt 12 — Deterministic Builds: End-to-End Reproducibility

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
app/utils/deterministic.py has two functions: compute_transcript_hash()
and deterministic_seed(). These are building blocks but don't enforce
determinism across the full pipeline. When DETERMINISTIC_MODE is True,
we need EVERY source of randomness locked.

TASK:
1. Read app/utils/deterministic.py and app/utils/prompt_hash.py fully.

2. Expand deterministic.py into a comprehensive determinism system:

   class DeterministicContext:
       """Context manager that locks all randomness for reproducible builds.

       Usage:
           with DeterministicContext(transcript) as ctx:
               seed = ctx.scene_seed("scene_01")
               temp = ctx.llm_temperature()
               # all operations inside are deterministic
       """

       def __init__(self, transcript: str): ...
       def __enter__(self): ...
       def __exit__(self, *args): ...

       @property
       def transcript_hash(self) -> str: ...

       def scene_seed(self, scene_id: str) -> int:
           """Deterministic seed for image generation."""

       def llm_temperature(self) -> float:
           """Always 0.0 in deterministic mode."""

       def tts_speed(self) -> float:
           """Always 1.0 in deterministic mode."""

       def random_choice(self, options: list, key: str) -> Any:
           """Deterministic selection from a list, based on key hash."""

3. Add a build fingerprint:
   def compute_build_fingerprint(
       transcript: str,
       filmspec: dict,
       config: dict,
   ) -> str:
       """Compute a single hash that uniquely identifies a build.

       If two builds have the same fingerprint, they MUST produce
       identical output (assuming deterministic mode is on).

       Hashes: transcript + filmspec scenes + config values that
       affect output (model, style, duration target, etc.)
       """

4. Add a reproduction verifier:
   def verify_reproduction(build_a_dir: str, build_b_dir: str) -> dict:
       """Compare two builds to verify they're identical.

       Checks:
       - Same filmspec (scene count, narrations, tones)
       - Same image dimensions and seeds
       - Same audio durations
       - Same video duration
       - Same trust scores

       Returns: {identical: bool, differences: [...]}
       """

5. Add prompt_hash improvements:
   - Hash the FULL prompt (system + user messages), not just user text
   - Include model name in the hash (same prompt, different model = different hash)
   - Store prompt hashes in filmspec for traceability

6. Test:
   python3 -c "
   from app.utils.deterministic import DeterministicContext, compute_build_fingerprint
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()
   with DeterministicContext(transcript) as ctx:
       seed1 = ctx.scene_seed('scene_01')
       seed2 = ctx.scene_seed('scene_01')
       assert seed1 == seed2, 'Seeds must be identical!'
       print(f'Scene 01 seed: {seed1}')
       print(f'LLM temperature: {ctx.llm_temperature()}')
       print(f'Transcript hash: {ctx.transcript_hash[:16]}...')

   fp = compute_build_fingerprint(transcript, {'scenes': [{'narration': 'test'}]}, {})
   print(f'Build fingerprint: {fp[:16]}...')
   print('All deterministic checks passed!')
   "

CONSTRAINTS:
- Keep backward compat with existing functions
- DeterministicContext must be thread-safe
- Commit: "feat: comprehensive deterministic build system"
```

---

## Prompt 13 — Test Suite: API, Workflow, Contracts, Tasks

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

TASK:
1. Create tests/test_agent_d.py with comprehensive tests:

   a. test_emotional_classifier:
      - Classify known-tone text and verify correct tone
      - Verify negation awareness: "not afraid" != fear
      - Verify confidence calibration: empty text → 0.0
      - Verify 11-tone enum includes hope and gratitude
      - Verify secondary tone detection

   b. test_transcript_integrity:
      - Verbatim text → integrity_score = 1.0
      - Invented text → low score
      - Mixed (some verbatim, some invented) → partial score
      - Verify tolerance modes if implemented

   c. test_dialogue_extractor:
      - Extract from text with quotes → find them
      - Text with no quotes → empty list
      - Verify transcript validation (fabricated quotes rejected)

   d. test_symbolic_restraint:
      - Over-symbolized scenes → trimmed to budget
      - Abstract symbols → rejected
      - Ungrounded symbols → rejected
      - Grounded symbols → approved

   e. test_agent_contracts:
      - Run emotional classifier through contract → no violations
      - Run with bad input → ContractViolation raised
      - Verify registry lists all agents
      - Verify run_agent works for each registered agent

   f. test_schema_validation:
      - Validate a minimal valid filmspec → passes
      - Validate with missing required field → fails
      - Validate tone enum → only valid tones pass

   g. test_config_loader:
      - Load config → has expected fields
      - Validate config → returns warnings for missing API keys

   h. test_state_machine:
      - Valid transitions succeed
      - Invalid transitions raise error
      - State history is recorded
      - Timing is tracked

   i. test_project_manager:
      - List projects → returns list
      - Disk usage → returns dict with total_mb
      - Search → finds projects by name

   j. test_deterministic:
      - Same transcript → same hash
      - Same scene_id + hash → same seed
      - DeterministicContext → temperature = 0.0

   k. test_celery_tasks:
      - Task names are correct
      - Halt mechanism works
      - Tasks can be imported without broker

2. Use fixtures for test data:
   @pytest.fixture
   def sample_transcript():
       path = Path("app/data/transcripts/synthetic_testimony.txt")
       if path.exists():
           return path.read_text()
       return "This is a test transcript about survival and hope."

3. Run all tests:
   python3 -m pytest tests/test_agent_d.py -v --tb=short

4. Fix any failures.

CONSTRAINTS:
- Tests must pass without API keys, GPU, or Celery broker
- Each test <5 seconds
- Commit: "test: comprehensive test suite for Agent D components"
```

---

## Prompt 14 — Documentation: Sync Docs with Current State

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
The docs/ directory has 33 markdown files covering everything from
architecture to cost models. Many were written early in development
and are now out of date. We need to update the most critical docs
to reflect the current state of the codebase.

TASK:
1. Update docs/agent_contracts.md:
   a. List all agents that now have contracts
   b. Show the input/output schema for each
   c. Explain how to add a new contract
   d. Include the registry pattern

2. Update docs/state_machine.md:
   a. Document both the original ProjectState and new SimplePipelineState
   b. Show the actual state flow diagram (text-based):
      CREATED → INGESTED → PLANNING → PLANNED →
      GENERATING_IMAGES → IMAGES_GENERATED →
      GENERATING_AUDIO → AUDIO_GENERATED →
      RENDERING → RENDERED → PUBLISHED
   c. Document transition hooks
   d. Document state persistence

3. Update docs/rendering_pipeline.md:
   a. Document the full pipeline: transcription → segmentation →
      filmspec → analysis → images → audio → render
   b. List all agents and their role in the pipeline
   c. Document the preview renderer vs full renderer
   d. Include timing expectations per stage

4. Update docs/storage_structure.md:
   a. Document the actual project directory layout:
      app/data/projects/{uuid}/
        ├── project.json
        ├── filmspec.json
        ├── images/
        ├── audio/
        ├── final.mp4
        ├── subtitles.srt
        ├── meta_review.json
        ├── build_report.json
        └── state_history.json
   b. Document data cleanup and export

5. Create docs/api_reference.md:
   a. Document all API endpoints from api/main.py
   b. Include request/response examples
   c. Include error codes and meanings

6. Create docs/configuration.md:
   a. Document all configuration sources
   b. Document all environment variables
   c. Document profiles (dev/prod/test)
   d. Include a quick-start .env template

7. Update docs/lifecycle.md:
   a. Document the full project lifecycle from transcript to published film
   b. Include quality gates at each stage
   c. Document the resume mechanism
   d. Document batch processing

CONSTRAINTS:
- Keep docs concise and actionable
- Use Markdown tables for structured data
- Commit: "docs: sync documentation with current pipeline state"
```

---

## Prompt 15 — Agent D Integration Test and Handoff

```
You are Agent D working autonomously on the Testimony project at:
<repo-root>

DO NOT ask for permission or confirmation. Complete everything and commit.

DO NOT TOUCH any files owned by Agent A, B, or C.

CONTEXT:
You've made 14 changes across analysis agents, contracts, schema,
config, state machine, API, tasks, project management, determinism,
tests, and docs. Now verify everything works together.

TASK:
1. Run ALL tests:
   python3 -m pytest tests/test_agent_d.py -v --tb=short
   Fix any failures.

2. Run a comprehensive component check:
   python3 -c "
   print('=== Agent D Component Check ===')
   print()

   # 1. Emotional Classifier
   from app.agents.emotional_classifier import EmotionalClassifier, TONE_ENUM
   c = EmotionalClassifier()
   result = c.classify(scenes=[{'id': 's1', 'narration': 'I was terrified but survived.'}])
   tone = result['classifications'][0]
   print(f'✓ EmotionalClassifier: {tone[\"dominant_tone\"]} ({tone[\"tone_confidence_score\"]:.2f})')

   # 2. Transcript Integrity
   from app.agents.transcript_integrity import TranscriptIntegrityValidator
   v = TranscriptIntegrityValidator()
   print('✓ TranscriptIntegrityValidator')

   # 3. Dialogue Extractor
   from app.agents.dialogue_extractor import DialogueExtractor
   print('✓ DialogueExtractor')

   # 4. Symbolic Restraint
   from app.agents.symbolic_restraint import SymbolicRestraintPlanner
   print('✓ SymbolicRestraintPlanner')

   # 5. Agent Contracts
   from app.agents.contract import AgentContract, ContractResult
   from app.agents.registry import list_agents
   agents = list_agents()
   print(f'✓ AgentRegistry: {len(agents)} agents registered')

   # 6. Schema Validator
   from app.utils.schema_validator import validate_filmspec
   valid, errors = validate_filmspec({'title': 'Test', 'scenes': [{'index': 0, 'narration': 'Hello', 'visual_prompt': 'test', 'tone': 'neutral', 'duration': 5}]})
   print(f'✓ SchemaValidator: valid={valid}, errors={len(errors)}')

   # 7. Config Loader
   from app.utils.config_loader import PipelineConfig
   cfg = PipelineConfig.load()
   print(f'✓ PipelineConfig loaded')

   # 8. State Machine
   from workflow.state_machine import SimplePipelineState, PipelineStateTracker
   tracker = PipelineStateTracker('test')
   print(f'✓ StateTracker: state={tracker.current_state()}')

   # 9. Project Manager
   from app.utils.project_manager import ProjectManager
   pm = ProjectManager()
   projects = pm.list_projects()
   print(f'✓ ProjectManager: {len(projects)} projects')

   # 10. Deterministic
   from app.utils.deterministic import DeterministicContext
   print('✓ DeterministicContext')

   # 11. API
   from api.main import app as api_app
   routes = [r.path for r in api_app.routes if hasattr(r, 'path')]
   print(f'✓ API: {len(routes)} routes')

   # 12. Tasks
   from app.tasks.pipeline import generate_filmspec
   print(f'✓ Tasks: {generate_filmspec.name}')

   print()
   print('All Agent D components OK')
   "

3. Fix ANY import errors or missing functions.

4. Run the full sample analysis:
   python3 -c "
   transcript = open('app/data/transcripts/synthetic_testimony.txt').read()

   # Emotional classification
   from app.agents.emotional_classifier import EmotionalClassifier
   classifier = EmotionalClassifier()
   scenes = []
   paragraphs = [p.strip() for p in transcript.split('\n\n') if p.strip()]
   for i, p in enumerate(paragraphs[:12]):
       scenes.append({'id': f'scene_{i:02d}', 'narration': p})
   result = classifier.classify(scenes=scenes)
   print('Emotional classification:')
   for c in result['classifications']:
       print(f'  {c[\"scene_id\"]}: {c[\"dominant_tone\"]} ({c[\"tone_confidence_score\"]:.2f})')

   # Transcript integrity
   from app.agents.transcript_integrity import TranscriptIntegrityValidator
   validator = TranscriptIntegrityValidator()
   int_result = validator.validate(scenes=scenes, transcript=transcript)
   print(f'Integrity: score={int_result[\"integrity_score\"]:.3f}, passed={int_result[\"scenes_passed\"]}/{int_result[\"scenes_checked\"]}')

   # Dialogue extraction
   from app.agents.dialogue_extractor import DialogueExtractor
   extractor = DialogueExtractor()
   dia_result = extractor.extract(scenes=scenes, transcript=transcript)
   print(f'Dialogue: {dia_result[\"total_quotes\"]} quotes in {dia_result[\"scenes_with_dialogue\"]} scenes')

   print()
   print('Full Agent D analysis pipeline OK')
   "

5. Create AGENT_D_HANDOFF.md with:
   - Summary of all changes (file by file)
   - New components the orchestrator can call:
     * Emotional classifier with negation awareness
     * Contract-validated agent execution via registry
     * State machine tracker for pipeline orchestration
     * Project manager for data management
     * Deterministic context for reproducible builds
     * API endpoints for remote access
   - Integration notes for Agent A:
     * How to wire PipelineStateTracker into the orchestrator
     * How to use DeterministicContext in the build flow
     * How to call agents through the contract registry
   - Integration notes for Agent B:
     * Updated filmspec schema to validate against
     * How to use schema_validator.validate_filmspec()
   - Integration notes for Agent C:
     * How their agents can be added to the contract registry
     * How state transitions map to their quality gates
   - Known limitations
   - Test results

6. Commit everything:
   git add -A
   git commit -m "feat: Agent D integration test and handoff documentation"

CONSTRAINTS:
- Fix bugs in YOUR files only
- Every test and check must pass
- Handoff doc must be comprehensive
```

---

## Sequencing Notes

- **Prompts 1–4** improve the remaining analysis agents that Agent C didn't cover:
  emotional classification, transcript integrity, dialogue extraction, and
  symbolic restraint. These directly affect film quality and fidelity.
- **Prompt 5** wires the contract system to all Agent D agents, creating a
  registry that enables contract-validated execution across the pipeline.
- **Prompt 6** syncs the filmspec schema with reality so validation works.
- **Prompt 7** unifies configuration management into a single source of truth.
- **Prompt 8** bridges the gap between the declared state machine and the actual
  pipeline stages, with hooks for logging and timing.
- **Prompt 9** makes the API layer functional for remote/web access.
- **Prompt 10** wires Celery tasks for async execution.
- **Prompt 11** adds project data management (list, search, export, cleanup).
- **Prompt 12** ensures reproducible builds with a comprehensive determinism system.
- **Prompt 13** creates a test suite covering all Agent D components.
- **Prompt 14** syncs documentation with the current codebase state.
- **Prompt 15** ties everything together with integration testing and handoff.

Each prompt is self-contained. If one fails, the agent should fix the issue
and commit before moving to the next. All prompts avoid Agent A's, Agent B's,
and Agent C's files.
