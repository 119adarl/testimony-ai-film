# Parallel Agent Prompts — Testimony-to-Film Pipeline

> Open 4 Cursor agent tabs. Paste one prompt per tab. All agents work simultaneously.
> File ownership is exclusive — no two agents touch the same file.

---

## AGENT A — Orchestrator & Environment (paste into Tab 1)

```
You are Agent A. Your job: make the end-to-end pipeline runnable.

CONTEXT:
The testimony-to-film pipeline has 5 stages: INGEST → PLAN → IMAGES → AUDIO → RENDER.
All 15 analysis agents are implemented and tested. The orchestrator wires them together.
But the pipeline has never completed a full run because of environment gaps and wiring bugs.

YOUR FILES (you own these exclusively — only you edit them):
- app/orchestrator/sequential_orchestrator.py
- app/config.py
- app/main.py
- app/project/project_model.py
- .env (create from scratch)
- requirements.txt
- app/data/transcripts/test1.txt (create a ~300-word sample testimony)

DO NOT TOUCH (other agents own these):
- app/image/generator.py (Agent B)
- app/audio/tts.py (Agent C)
- app/render/film_renderer.py, app/render/simple_renderer.py (Agent D)

TASKS (in order):

1. CREATE `.env` with these keys (use placeholder values, clearly marked):
   - LLM_API_KEY=sk-PASTE-YOUR-OPENAI-KEY-HERE
   - LLM_MODEL=gpt-4o
   - LLM_API_BASE=https://api.openai.com/v1
   Add a comment block at top explaining each variable.

2. CREATE `app/data/transcripts/test1.txt` — a realistic ~300-word first-person
   Holocaust survivor testimony (or similar oral history). Must include:
   - Named people (father, mother, sibling with names)
   - A specific place
   - A moment of tension/conflict
   - Emotional shifts (calm → fear → resilience)
   This is the test input for all 4 agents' work.

3. RUN `pip install -r requirements.txt` and fix any install failures.

4. READ `app/orchestrator/sequential_orchestrator.py` end-to-end.
   Fix the data flow between stages:
   - After Stage 1 (PLANNED), the `spec` dict must contain `scenes[]` where each scene has:
     `narration_text`, `tone`, `visual_prompt`, `duration`.
   - Stage 2 reads `spec.scenes[].visual_prompt` → passes to ImageGenerator.
   - Stage 3 reads `spec.scenes[].narration_text` + `tone` → passes to TTSEngine.
   - Stage 4 reads image paths + audio paths + durations → passes to FilmRenderer.
   Verify this chain is unbroken. Fix any missing key lookups or wrong field names.

5. Fix tone enum alignment. The schema uses 9 tones:
   grief, fear, despair, confusion, survival, resilience, reflection, loss, neutral.
   Check that these files reference the SAME enum (read-only — flag issues, don't edit
   files you don't own):
   - app/filmspec/schema.json
   - app/filmspec/validator.py
   - app/filmspec/generator.py
   If YOUR files (orchestrator, config) reference old tones, fix them.

6. Attempt a dry run:
   python app/main.py --build app/data/transcripts/test1.txt --consent --speaker "Test" --archive "test" --year 1945
   Capture the first error. Fix it if it's in YOUR files. If it's in another agent's
   file, create a file `AGENT_A_HANDOFF.md` describing the error, which file, and
   what needs to change.

DONE WHEN:
- .env exists with documented placeholders
- test1.txt exists with a real transcript
- `pip install` succeeds
- The orchestrator reaches Stage 2 (IMAGES_GENERATED) without crashing on Stage 1.
- Any cross-agent issues are documented in AGENT_A_HANDOFF.md.
```

---

## AGENT B — Image Generation (paste into Tab 2)

```
You are Agent B. Your job: make image generation work reliably and fast.

CONTEXT:
The file `app/image/generator.py` wraps Stable Diffusion XL via HuggingFace diffusers.
It supports MPS (Apple Silicon), CUDA, and CPU. The orchestrator calls
`img_gen.generate_from_filmspec(spec, output_dir, base_seed, transcript_hash)`.
The problem: SDXL is 7GB, slow on CPU, and the pipeline has never completed Stage 2.

YOUR FILES (you own these exclusively):
- app/image/generator.py
- app/image/__init__.py

DO NOT TOUCH (other agents own these):
- app/orchestrator/sequential_orchestrator.py (Agent A)
- app/audio/tts.py (Agent C)
- app/render/film_renderer.py (Agent D)

TASKS (in order):

1. READ `app/image/generator.py` fully. Understand the `ImageGenerator` class,
   `generate()`, and `generate_from_filmspec()` methods.

2. ADD a lightweight model option for fast iteration:
   - Add a class parameter `fast_mode: bool = False`
   - When `fast_mode=True`, use model "stabilityai/sdxl-turbo" with 4 inference steps
     (instead of SDXL's 30 steps). This is 10x faster.
   - Add an env var `IMAGE_FAST_MODE=true` that enables this.
   - Keep the default (fast_mode=False) using SDXL for production quality.

3. ADD a placeholder fallback:
   - If torch is not installed OR model download fails OR generation crashes,
     generate a solid dark-gray 1024x1024 PNG with the scene's narration text
     overlaid in white (use Pillow, which is already in requirements.txt).
   - This means the pipeline NEVER hard-fails on images — it produces a watchable
     (ugly but functional) video even without GPU/model.
   - Log a WARNING when falling back.

4. HARDEN `generate_from_filmspec()`:
   - The method receives `spec` (a dict with `scenes[]`).
   - Each scene should have a `visual_prompt` key. If missing, construct one from
     `narration_text` + `tone` + `style_profile` (whatever is available).
   - Handle missing keys gracefully — never KeyError.
   - Return `(results: list[ImageResult | None], failures: list[dict])` as documented.

5. ADD progress logging:
   - Log "Generating image for scene {i+1}/{total}: {prompt[:80]}..." before each scene.
   - Log generation time per scene.

6. SMOKE TEST (create a small test):
   - Create `app/tests/test_image_gen.py`
   - Test 1: Placeholder fallback works (mock torch import failure).
   - Test 2: `generate_from_filmspec` handles missing `visual_prompt` gracefully.
   - Run with: `python -m pytest app/tests/test_image_gen.py -v`

DONE WHEN:
- `generate_from_filmspec()` never raises KeyError or ImportError.
- Placeholder fallback produces a real PNG file when GPU/model unavailable.
- Fast mode option exists and is documented in the class docstring.
- Tests pass.
```

---

## AGENT C — Audio / TTS (paste into Tab 3)

```
You are Agent C. Your job: make TTS audio generation work end-to-end.

CONTEXT:
The file `app/audio/tts.py` wraps OpenAI's TTS API (tts-1-hd model).
The orchestrator calls `tts.synthesize_from_filmspec(spec, output_dir)`.
It maps emotional tones to voice/speed parameters.
The pipeline has never completed Stage 3 because dependencies weren't installed
and the tone enum may be stale.

YOUR FILES (you own these exclusively):
- app/audio/tts.py
- app/audio/__init__.py
- config/tone_mapping.yaml

DO NOT TOUCH (other agents own these):
- app/orchestrator/sequential_orchestrator.py (Agent A)
- app/image/generator.py (Agent B)
- app/render/film_renderer.py (Agent D)

TASKS (in order):

1. READ `app/audio/tts.py` fully. Understand the `TTSEngine` class,
   `synthesize()`, and `synthesize_from_filmspec()` methods.

2. READ `config/tone_mapping.yaml`. This maps tones → voice parameters.

3. FIX the tone enum alignment. The canonical 9 tones are:
   grief, fear, despair, confusion, survival, resilience, reflection, loss, neutral.
   Update BOTH `app/audio/tts.py` (the `_TONE_VOICES` dict and `_DEFAULTS`) AND
   `config/tone_mapping.yaml` to use these 9 tones. Every tone must map to:
   - voice: one of OpenAI's voices (alloy, echo, fable, onyx, nova, shimmer)
   - speed: float between 0.7 and 1.3
   Choose voices that emotionally fit each tone (e.g., grief→onyx at 0.85,
   resilience→nova at 1.0, fear→echo at 1.05).

4. ADD a fallback for missing API key:
   - If no OpenAI API key is configured, DO NOT crash.
   - Instead, generate a silent WAV file (correct duration based on word count at
     150 WPM) so the pipeline can complete and produce a silent video.
   - Log a clear WARNING: "No OpenAI API key — generating silent placeholder audio."
   - The orchestrator should see valid TTSResult objects either way.

5. HARDEN `synthesize_from_filmspec()`:
   - Each scene needs `narration_text` (the text to speak) and `tone`.
   - If `narration_text` is missing, skip the scene with a warning.
   - If `tone` is missing or unrecognized, default to "neutral".
   - Never KeyError, never crash.
   - Return `(results, failures)` tuple as documented.

6. ADD audio duration tracking:
   - After generating each WAV, probe its actual duration using the existing
     `_wav_duration()` helper.
   - Include it in the TTSResult.
   - Log: "Scene {i+1}/{total}: {duration:.1f}s audio generated ({voice} @ {speed}x)"

7. SMOKE TEST:
   - Create `app/tests/test_tts.py`
   - Test 1: Silent fallback produces a valid WAV when no API key.
   - Test 2: Unrecognized tone defaults to neutral without crash.
   - Test 3: Missing narration_text is skipped gracefully.
   - Run with: `python -m pytest app/tests/test_tts.py -v`

DONE WHEN:
- All 9 tones are mapped in both tts.py and tone_mapping.yaml.
- Silent fallback works (produces real WAV files with correct durations).
- `synthesize_from_filmspec()` never crashes on missing/bad data.
- Tests pass.
```

---

## AGENT D — Film Rendering (paste into Tab 4)

```
You are Agent D. Your job: make the final video rendering bulletproof.

CONTEXT:
The file `app/render/film_renderer.py` uses FFmpeg to compose scene images + audio
into a final MP4 with crossfades, Ken Burns effect, audio fades, and film grain.
The orchestrator calls `renderer.render_film(scenes, output_dir)`.
There is also `app/render/simple_renderer.py` — read it to understand if it's
an alternative or legacy code.

YOUR FILES (you own these exclusively):
- app/render/film_renderer.py
- app/render/simple_renderer.py
- app/render/__init__.py

DO NOT TOUCH (other agents own these):
- app/orchestrator/sequential_orchestrator.py (Agent A)
- app/image/generator.py (Agent B)
- app/audio/tts.py (Agent C)

TASKS (in order):

1. READ `app/render/film_renderer.py` fully. Understand:
   - `FilmRenderer.render_film(scenes, output_dir)` — what format does `scenes` expect?
   - How does it build FFmpeg filter graphs?
   - What's the crossfade / Ken Burns / grain logic?

2. READ `app/render/simple_renderer.py`. Decide: is it useful as a fast fallback
   (no effects, just concat), or is it dead code? If useful, keep it. If dead, leave
   it alone (don't delete — just note it in your changes).

3. HARDEN the scene input contract:
   - The orchestrator passes scenes as: `[{"image": path, "audio": path, "subtitle": text, "duration": float}, ...]`
   - Add defensive checks:
     * If `image` path doesn't exist → use a black 1024x1024 frame (generate with FFmpeg's `color` source).
     * If `audio` path doesn't exist → use silent audio for that scene's duration (generate with FFmpeg's `anullsrc`).
     * If `duration` is missing → probe the audio file for duration; if no audio either, default to 5.0s.
     * If `subtitle` is missing → no subtitle overlay for that scene.
   - The renderer must NEVER crash due to missing files.

4. ADD subtitle rendering:
   - If subtitle text is present, burn it into the bottom of the frame.
   - Use FFmpeg's `drawtext` filter with:
     * Font: white, size 36, with black outline/shadow for readability.
     * Position: centered horizontally, 90% down vertically.
     * Word-wrap if text is long (max ~60 chars per line).
   - If no subtitle, skip the filter (don't error).

5. ADD a title card:
   - Before scene 0, render a 4-second black frame with:
     * Speaker name (centered, large white text)
     * Year + archive (smaller, below)
   - The renderer should accept optional `title_metadata: dict` with keys
     `speaker_name`, `year_recorded`, `source_archive`.
   - If no metadata provided, skip the title card.

6. ADD an end card:
   - After the last scene, render a 3-second black frame with:
     * "This film was generated from recorded testimony."
     * "All narration is drawn directly from the speaker's own words."

7. ENSURE the output:
   - Format: MP4 (H.264 + AAC)
   - Resolution: 1024x1024 (square, matching image gen)
   - Frame rate: 24fps
   - Audio: 44100 Hz stereo
   - File: `{output_dir}/final.mp4`

8. SMOKE TEST:
   - Create `app/tests/test_renderer.py`
   - Test 1: Render a 1-scene film with a real image + silent audio (generate both
     as test fixtures using Pillow + wave module). Verify final.mp4 exists and is >0 bytes.
   - Test 2: Missing image path → renderer doesn't crash, produces video.
   - Test 3: Missing audio path → renderer doesn't crash, produces video.
   - Run with: `python -m pytest app/tests/test_renderer.py -v`
   (These tests require FFmpeg, which is installed at /opt/homebrew/bin/ffmpeg)

DONE WHEN:
- `render_film()` never crashes on missing images/audio/subtitles.
- Subtitles render cleanly on the video.
- Title card and end card are present.
- Output is a valid MP4 at 1024x1024, 24fps.
- Tests pass.
```

---

## Coordination Rules (all agents)

1. **File ownership is absolute.** If a file isn't in YOUR list, don't edit it.
2. **If you find a bug in another agent's file**, create `AGENT_{YOUR_LETTER}_HANDOFF.md` describing the issue, the file, the line, and the fix needed.
3. **Read freely.** You can READ any file for context — just don't WRITE to files you don't own.
4. **When done**, run your smoke tests and report results. Don't start on other agents' tasks.
5. **Shared read-only references** (anyone can read, nobody edits):
   - `app/filmspec/schema.json` — the canonical schema
   - `app/filmspec/validator.py` — validation logic
   - `app/agents/*` — all 15 analysis agents
   - `AGENTS.md` — project rules
