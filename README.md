# Testimony AI Film Project

A Python pipeline that turns a Holocaust survivor's testimony into a short
illustrated film in which every narrated word is checked against the
transcript, and nothing is produced without recorded consent.

## Why

First-hand testimony is getting harder to hear in person. Generative models can
help put those accounts in front of new audiences, but they also invent
details, dramatise, and smooth things over, which is exactly what must not
happen to this material.

The project treats that as an engineering constraint rather than a prompt
instruction:

- **The speaker's words are not rewritten.** Narration must appear verbatim in
  the transcript. The planner is checked for this, and a second validator
  re-checks the finished spec.
- **Consent is a hard gate.** A build stops with `ConsentError` unless
  `consent.rights_granted` is true. There is no default-on path.
- **Images show places, objects and atmosphere, not people's faces.** Image
  prompts are built with "No recognizable faces" and "No graphic violence"
  constraints, and prompt terms that have no grounding in the transcript are
  stripped.
- **A human can stop everything.** A file-based kill switch is read before
  each stage.

All transcripts in this repository are fictional. See
[`app/data/transcripts/README.md`](app/data/transcripts/README.md).

## How it works

```mermaid
flowchart TD
    T[Transcript .txt<br/>or audio/video via Whisper] --> I[INGESTED<br/>resource guard, kill switch]
    I --> P[Planner<br/>mock: deterministic split<br/>LLM: JSON output, retry once]
    P --> S[(FilmSpec JSON<br/>schema-validated)]
    S --> G{Gates on the spec}
    G -->|narration not verbatim,<br/>hallucination persists| X[FAILED]
    G -->|consent missing,<br/>legal violation| X
    G --> IMG[Images<br/>DALL-E / SDXL / HTTP / placeholder]
    IMG --> AUD[Audio<br/>original voice / OpenAI TTS / gTTS]
    AUD --> R[ffmpeg render<br/>final.mp4, subtitles, chapters]
    R --> W[Watermark + trust index]
    W --> M{Meta review}
    M -->|confidence below threshold| H[REVIEW_REQUIRED]
    M --> D[RENDERED + build_report.html]
```

One build runs in a single process
([`app/orchestrator/sequential_orchestrator.py`](app/orchestrator/sequential_orchestrator.py)).
Each stage writes its status to `project.json`, so a failed build can be
resumed with `--resume <project_id>` and completed stages are skipped after
their artifacts are re-validated.

## The AI and agent design

### FilmSpec is the contract

Every stage reads and writes one JSON document, the FilmSpec
([`app/filmspec/schema.json`](app/filmspec/schema.json), JSON Schema draft
2020-12, mirrored by Pydantic models in
[`app/filmspec/validator.py`](app/filmspec/validator.py)). Required fields
include `source_archive`, `speaker_name`, `consent`, `qa_status` and `scenes`.
Each scene carries `narration`, `visual_prompt`, `tone` (one of nine allowed
values), `duration` and `confidence`. The spec also has `ethical_flags`
(scene index, flag, severity `minor | major | critical`), a `prompt_hash`
(SHA-256 over prompt, transcript and model), and `regeneration_history`.

### Two planners behind one function

`generate_film_spec()` in
[`app/filmspec/generator.py`](app/filmspec/generator.py) has two paths:

- **Mock mode** (default, no API key): deterministic paragraph and sentence
  splitting with keyword-based tone inference. Narration is verbatim by
  construction. This is what the tests and CI use.
- **LLM mode** (`--llm`): calls OpenAI or Anthropic through
  [`app/llm/client.py`](app/llm/client.py) (retries with backoff, timeout,
  per-call cost estimate, JSONL call log). The response is schema-validated
  and each narration is checked to be a verbatim substring of the transcript.
  On failure the model is called once more with the errors; a second failure
  raises instead of being patched silently.

### Gates the orchestrator enforces

| Gate | Where | On failure |
|---|---|---|
| Kill switch (`config/kill_switch.json`, read fresh before each stage) | [`app/security/kill_switch.py`](app/security/kill_switch.py) | `KillSwitchActive`, build aborts |
| Resource budget (scenes, transcript size, projected cost and runtime) | [`app/pipeline_logging/resource_guard.py`](app/pipeline_logging/resource_guard.py) | Build refused unless `--resource-override` |
| Schema validation | [`app/filmspec/validator.py`](app/filmspec/validator.py) | Build fails |
| Emotional arc coherence below `arc_min_score` (0.6) | [`app/filmspec/emotional_arc.py`](app/filmspec/emotional_arc.py) | Planning retried once, then a warning |
| Hallucination guard on narration and on visual prompts | [`app/filmspec/hallucination_guard.py`](app/filmspec/hallucination_guard.py) | Planning retried once, then abort; ungrounded visual terms removed |
| Propaganda / editorialising guard | [`app/agents/propaganda_guard.py`](app/agents/propaganda_guard.py) | Build fails on critical flags; others recorded |
| Legal review: consent, PII patterns, special-category data, references to minors | [`app/agents/legal_reviewer.py`](app/agents/legal_reviewer.py) | `ConsentError` on violations; warnings recorded |
| Transcript integrity (verbatim score, coverage, three tolerance modes) | [`app/agents/transcript_integrity.py`](app/agents/transcript_integrity.py) | Score and violations recorded on the project |
| Trust index (fidelity, ethics flags, prompt hash, consent) with GOLD / SILVER / BRONZE / UNTRUSTED tiers | `_compute_trust_index` in the orchestrator | `ConsentError` if consent is false |
| Meta review of the finished project | [`app/agents/meta_reviewer.py`](app/agents/meta_reviewer.py) | Status set to `REVIEW_REQUIRED` |

Running a build without `--consent` on the sample transcript stops at the
legal review with:
`ConsentError: Legal compliance failed — 1 violation(s): consent.rights_granted is false`.

### Analysis agents

23 modules in [`app/agents/`](app/agents/) each do one job on the spec:
scene structuring, emotional classification, tone-to-voice mapping, duration
planning, character and location extraction, symbolic restraint (limits
visual metaphors and requires each one to be grounded in the transcript),
structural critique, redundancy detection, scene-transition scoring, a
fidelity scorecard. **These are rule-based** (regex, keyword lexicons, token
overlap), not LLM calls. That was a deliberate choice for the checking side:
the checks are deterministic, cost nothing, and can run in CI. The only LLM
text call in the pipeline is the planner in LLM mode; image and speech
generation are separate model calls.

Four of them, plus the FilmSpec generator, are wrapped in typed contracts
([`app/agents/contract.py`](app/agents/contract.py),
[`app/agents/registry.py`](app/agents/registry.py)): input and output are
validated against JSON Schemas, confidence must be in [0, 1], and a violation
raises `ContractViolation` with a machine-readable list.

### Reproducibility and provenance

- `DETERMINISTIC_MODE` (on by default) derives image seeds from
  `scene_id + transcript hash`, sets LLM temperature to 0 and fixes TTS speed
  ([`app/utils/deterministic.py`](app/utils/deterministic.py)). The same
  module has build-fingerprint and manifest helpers; they are unit-tested but
  the orchestrator does not call them yet.
- The renderer embeds a SHA-256 watermark in the MP4 metadata and a sidecar
  file, and can produce a verification report
  ([`app/security/watermark.py`](app/security/watermark.py)).
- Structured JSON logs go to `logs/system.log`; each build also writes
  `build.log` in its project directory.

### Built with a multi-agent coding workflow

Most of `app/` was written by four coding agents working in parallel on
disjoint sets of files, each from a written prompt, each ending with a handoff
document. The prompts and handoffs are kept in
[`docs/agent-handoffs/`](docs/agent-handoffs/) as a record of how the work
was split and integrated.

## What is placeholder today

Stated plainly:

- **The root scripts are the original proof of concept.** `plan.py`,
  `generate_images.py`, `generate_audio.py` and `build_film.py` produce
  coloured cards with the sentence printed on them and 440 Hz sine-wave audio,
  then mux them with ffmpeg. They are kept because they show the smallest
  version of the idea.
- **Without API keys, the main pipeline does not produce real illustrations.**
  The image chain is DALL-E 3 → DALL-E 2 → local Stable Diffusion XL → free
  HTTP endpoints → a Pillow-drawn scene card. The last HTTP fallback
  (picsum.photos) returns a stock photo that has nothing to do with the
  prompt.
- **Without an OpenAI key, narration is gTTS**, a flat synthetic voice.
- **The default planner is the mock planner.** It splits text; it does not
  understand it. Film quality in mock mode is a slideshow with narration.
- **`workflow/` is mostly a sketch.** `agents.py` and `lang_graph.py` raise
  `NotImplementedError`; `tasks.py` simulates work. `state_machine.py` is
  real and tested. The Celery tasks that do real work are in
  [`app/tasks/pipeline.py`](app/tasks/pipeline.py) and need Redis.
- **The Postgres schema is DDL only.** [`db/schema.sql`](db/schema.sql)
  defines projects, FilmSpec versions, scenes, consent records, ethical flags
  and regeneration history, but no code talks to a database. Project state
  lives on disk under `app/data/projects/`.
- **`regeneration_history` exists in the schema and the DDL but nothing
  appends to it yet.**
- **The API has no authentication** and runs builds in-process.
- **Many files in `docs/` are design documents** (S3 layout, retention policy,
  museum governance, red-team analysis, cost model). They describe intent, not
  shipped code.
- **`prompt_templates/` and `style_profile.json`** belong to the early design;
  the running pipeline uses `app/filmspec/prompts/planning.txt`.

## Run it

Requirements: Python 3.12 (what this was verified on), `ffmpeg` and `ffprobe`
on `PATH`.

```bash
uv venv --python 3.12
uv pip install -r requirements.txt
```

`requirements.txt` includes `torch` and `diffusers`. With those installed, the
first image stage will try to download Stable Diffusion XL (several GB). To
skip that and use the placeholder path:

```bash
export HF_HUB_OFFLINE=1
```

Two things to know before running on anything other than the fictional
samples: in the keyless configuration, narration text is sent to Google's
TTS service by gTTS, and a seed derived from the prompt is sent to
picsum.photos. Do not run real testimony through that configuration.

### Plan only (no ffmpeg needed)

```bash
# FilmSpec + validation + trust summary
.venv/bin/python app/main.py --input app/data/transcripts/synthetic_testimony.txt

# Scene timeline that a build would produce
.venv/bin/python app/main.py --build app/data/transcripts/synthetic_testimony.txt --consent --dry-run
```

### Full build

```bash
.venv/bin/python app/main.py \
  --build app/data/transcripts/synthetic_testimony.txt \
  --consent --speaker "Ruth Feldmann (fictional)" \
  --target-duration-seconds 180
```

Output goes to `app/data/projects/<uuid>/`: `project.json`, `filmspec.json`,
`legal_review.json`, `images/`, `audio/`, `final.mp4`, subtitles and
`build_report.html`. `scripts/demo.sh` wraps the same build and prints a
quality dashboard.

Other entry points:

```bash
.venv/bin/python app/main.py --build ... --llm        # LLM planner; set LLM_API_KEY (and LLM_PROVIDER=anthropic + ANTHROPIC_API_KEY for Claude)
.venv/bin/python app/main.py --build video.mp4 --consent   # hybrid film from source video; needs `pip install openai-whisper`
.venv/bin/python app/main.py --resume <project_id>
.venv/bin/python app/main.py --list-projects
bash scripts/start_api.sh                              # FastAPI on :8000, see api/openapi.yaml
.venv/bin/python build_film.py                         # root proof of concept → outputs/final.mp4
```

Hybrid mode intercuts the speaker's own footage with illustrations and is
described in [`docs/HYBRID_ARCHITECTURE.md`](docs/HYBRID_ARCHITECTURE.md).

## Tests

```bash
.venv/bin/python -m pytest
```

136 tests are collected. On a clean checkout without ffmpeg and with no API
keys: **125 passed, 11 skipped** in about 12 seconds. Ten of the skipped tests
are ffmpeg-dependent integration builds (one of those also needs an LLM key,
one needs Whisper and a source video); the other needs an existing project
directory. `conftest.py` sets
`HF_HUB_OFFLINE=1` so the suite never starts a model download. One image test
makes a best-effort request to picsum.photos and falls back to the local
placeholder if it fails.

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) installs the
requirements and runs the same command on every push and pull request.

## Project layout

```text
app/
  main.py               CLI: build, dry-run, resume, batch, watch, project management
  orchestrator/         sequential pipeline with resume
  filmspec/             schema, planner (mock + LLM), validators, hallucination guard, character lock
  agents/               rule-based analysis and review agents, contracts, registry
  llm/                  OpenAI / Anthropic client with retry and cost tracking
  image/ audio/ video/  generation backends, TTS, Whisper transcription, segmentation
  render/ editor/       ffmpeg renderer, edit plan, chapters, subtitles
  security/             kill switch, watermark and verification
  report/ quality_check.py   HTML build report, quality dashboard
  tasks/                Celery tasks (need Redis)
  data/transcripts/     fictional sample transcripts
api/                    FastAPI app, request/response models, openapi.yaml
workflow/               state machine (real), LangGraph/agent sketches (not implemented)
schema/ db/             early FilmSpec schema, Postgres DDL (not wired up)
config/                 kill switch, tone-to-voice mapping, default config
tests/ app/tests/       unit tests and ffmpeg-gated integration tests
scripts/                demo, batch build, inbox watcher, API launcher
docs/                   architecture and design notes; agent-handoffs/ holds the build prompts and handoffs
plan.py generate_*.py build_film.py render_test.py   original proof of concept
```

## Next steps

1. Persist projects and FilmSpec versions to Postgres using `db/schema.sql`,
   and write `regeneration_history` entries when a scene is regenerated.
2. Add an explicit offline flag that disables every network fallback, so a
   build on real testimony cannot leave the machine by accident.
3. Replace the consent boolean passed on the command line with a consent
   record (who granted, licence, expiry) checked against the schema's
   `consent` object.
4. Add an LLM-based second reviewer for tone and ethics alongside the
   rule-based guards, with its output validated through the existing contract
   layer.
5. Split `sequential_orchestrator.py` (about 2,600 lines) into per-stage
   modules.
6. Run the ffmpeg integration tests in CI on a small fixture.

## Contact

<https://github.com/119adarl>

## Copyright

Copyright (c) 2026 Adar Leibovitch. All rights reserved. Source is published for review; no license is granted.
