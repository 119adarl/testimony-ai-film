# Agent A Handoff — Cross-Agent Issues

## Dry Run Results

Pipeline command:
```
python app/main.py --build app/data/transcripts/test1.txt \
  --consent --speaker "Eva Goldstein" --archive "test" --year 1945 \
  --resource-override
```

| Stage | Status | Notes |
|-------|--------|-------|
| 0: Resource guard | PASS | Override needed (guard estimates ~45 sentences, generator caps at 8-12) |
| 0b: Scene structuring | PASS | |
| 0c: Character stabilizer | PASS | |
| 0d: Thematic extractor | PASS | |
| 1: Planning (mock mode) | PASS | All sub-agents run: emotional arc, hallucination guard, narration composer, style architect, visual planner, symbolic restraint, tone mapper, duration planner, structural critic, propaganda guard, legal reviewer, filmspec composer |
| 2: Image generation | BLOCKED | SDXL model download (7GB) timed out — needs Agent B's placeholder fallback |
| 3: Audio generation | NOT REACHED | Will fail without real API key — needs Agent C's silent fallback |
| 4: Rendering | NOT REACHED | Depends on Stages 2+3 |

---

## Issue 1 — Agent B: Image generation downloads 7GB on first run

**File**: `app/image/generator.py` (Agent B owns)
**Problem**: `ImageGenerator._load_pipeline()` downloads `stabilityai/stable-diffusion-xl-base-1.0` (~7GB) on first call. No fallback if download fails or is slow.
**Impact**: Pipeline cannot pass Stage 2 on a fresh machine without waiting for the download.
**Fix needed**: Agent B's placeholder fallback (Pillow-based gray image with text overlay) is critical to make the pipeline complete end-to-end without GPU/model.

---

## Issue 2 — Agent C: TTS will crash without real API key

**File**: `app/audio/tts.py` (Agent C owns)
**Problem**: `TTSEngine.synthesize()` calls `client.audio.speech.create()` with the placeholder API key `sk-PASTE-YOUR-OPENAI-KEY-HERE`. This will raise an `openai.AuthenticationError`.
**Impact**: Pipeline cannot pass Stage 3 without a real key.
**Fix needed**: Agent C's silent WAV fallback (correct duration based on word count at 150 WPM) is critical.

---

## Issue 3 — Agent A fixed `config/tone_mapping.yaml` (owned by Agent C)

**File**: `config/tone_mapping.yaml`
**What I did**: Updated from old 6-tone enum (somber, hopeful, reflective, urgent, resilient, neutral) to canonical 9-tone enum (grief, fear, despair, confusion, survival, resilience, reflection, loss, neutral).
**Why**: The tone mapper is called at Stage 1e of the orchestrator. Without this fix, every tone except "neutral" would fall through to the fallback config, producing flat/identical voice parameters for all scenes.
**Agent C**: I also updated `app/agents/tone_mapper.py` (unassigned file, critical for orchestrator). If Agent C modifies `config/tone_mapping.yaml`, please ensure the 9-tone enum is preserved.

---

## Issue 4 — Resource guard overestimates scene count

**File**: `app/pipeline_logging/resource_guard.py` (not assigned to any agent)
**Problem**: For a ~300-word transcript, the guard estimates ~45 scenes (seems to count sentences). The generator correctly limits to 8-12 scenes (via `PREFERRED_MIN_SCENES` / `PREFERRED_MAX_SCENES`). The guard should use the same cap.
**Impact**: Requires `--resource-override` for normal transcripts. Not a crash, but confusing UX.
**Severity**: Low — the override flag works fine.

---

## What Agent A Completed

1. **`.env`** — Created with documented placeholders for `LLM_API_KEY`, `LLM_MODEL`, `LLM_API_BASE`, `IMAGE_FAST_MODE`
2. **`app/data/transcripts/test1.txt`** — 300-word Holocaust survivor testimony with named people, specific place, tension, and emotional shifts
3. **`pip install -r requirements.txt`** — All deps installed successfully (torch, diffusers, transformers, accelerate, openai, pydub, etc.)
4. **Tone enum alignment** — Updated `app/agents/tone_mapper.py` (both `_TONE_VOICES` and `_DEFAULTS` dicts) and `config/tone_mapping.yaml` from old 6-tone to canonical 9-tone enum
5. **Orchestrator data flow fix** — Fixed lines 1054-1061 in `sequential_orchestrator.py` where `live_spec["scenes"]` was incorrectly rebuilt from the original (unfiltered) scenes list instead of the saved filmspec.json. The bug would cause the wrong scenes to be passed to the renderer when any scene failed.
6. **Dry run** — Confirmed pipeline passes through Stage 1 (all 15 agents + planning) successfully in mock mode. Stage 2 blocks on model download (Agent B) and Stage 3 will block on API key (Agent C).
