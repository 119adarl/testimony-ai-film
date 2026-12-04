# Agent D Handoff

Summary of all changes made by Agent D across 15 prompts, covering analysis agents, contracts, schema, configuration, state machine, API, tasks, project management, determinism, tests, and documentation.

## Changes by File

### Analysis Agents (Enhanced)

| File | Changes |
|------|---------|
| `app/agents/emotional_classifier.py` | Negation awareness (3-word lookback), 50-word sliding-window density scoring, tone enum expanded to 11 (added `hope`, `gratitude`), secondary tone detection (gap < 0.15), density-based confidence calibration |
| `app/agents/transcript_integrity.py` | O(n log n) binary-search `_longest_common_run`, tolerance modes (`strict`/`normal`/`relaxed`), auto-repair suggestions for `modified` violations, `validate_batch()`, word count statistics (`coverage_ratio`, `verbatim_ratio`) |
| `app/agents/dialogue_extractor.py` | Speech-verb triggered extraction for unquoted speech, speaker tracking (`speaker_map`), quote emotion annotation, `dialogue_ratio` metric, `export_dialogue_script()` method |
| `app/agents/symbolic_restraint.py` | Symbol budget system (2–5 based on scene count), arc-aware distribution (first 20% no symbols, middle 60% most, last 20% max 1), symbol weighting (frequency/resonance/uniqueness), cross-scene dedup, narrative justifications |

### Agent Contracts (New)

| File | Purpose |
|------|---------|
| `app/agents/contract.py` | Base `AgentContract` class (read only — not modified) |
| `app/agents/emotional_classifier_contract.py` | Contract wrapper for EmotionalClassifier |
| `app/agents/transcript_integrity_contract.py` | Contract wrapper for TranscriptIntegrityValidator |
| `app/agents/dialogue_extractor_contract.py` | Contract wrapper for DialogueExtractor |
| `app/agents/symbolic_restraint_contract.py` | Contract wrapper for SymbolicRestraintPlanner |
| `app/agents/registry.py` | Central registry: `AGENT_REGISTRY`, `run_agent()`, `list_agents()`, `validate_agent_input()` |

### Schema & Validation

| File | Changes |
|------|---------|
| `schema/filmspec_schema.json` | Tone enum expanded to 11, top-level fields relaxed (`version`/`created_at`/`consent`/`qa_status` optional), new fields (`title`, `style`, `prompt_hash`, etc.), scene fields updated (`image_uri`/`audio_uri`), `additionalProperties: true` |
| `app/utils/schema_validator.py` | New: `validate_filmspec()`, `validate_filmspec_file()`, `schema_coverage_report()` |

### Configuration

| File | Changes |
|------|---------|
| `config/default_config.yaml` | Added `llm`, `rendering`, `guards` sections; `profiles` section (development/production/testing) |
| `app/utils/config_loader.py` | New: `PipelineConfig` class with layered config loading (CLI > Env > Pydantic > YAML > defaults), profile selection, `validate()` method |

### State Machine

| File | Changes |
|------|---------|
| `workflow/state_machine.py` | Added `SimplePipelineState` (13 states matching actual orchestrator), `SIMPLE_TRANSITIONS`, `StateTransitionHook`/`LoggingHook`/`TimingHook`, `PipelineStateTracker` with persistence to `state_history.json`. Original `ProjectState`/`ALLOWED_TRANSITIONS` untouched. |

### API Layer

| File | Changes |
|------|---------|
| `api/main.py` | Full rewrite: 10 working endpoints (POST/GET/DELETE projects, build, filmspec, video, report, health) |
| `api/models.py` | Full rewrite: Pydantic request/response models for all endpoints |
| `api/__init__.py` | New: package marker |
| `scripts/start_api.sh` | New: `uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload` |

### Celery Tasks

| File | Changes |
|------|---------|
| `app/tasks/pipeline.py` | Error handling with retries (max 3, exponential backoff), per-project halt checks, `check_progress` task, `build_project_async()` chaining function |
| `app/tasks/halt.py` | Per-project halt: `halt_project()`, `resume_project()`, `check_project_halt()`, `list_halted_projects()` |
| `app/tasks/monitor.py` | New: `get_active_tasks()`, `get_task_history()` |

### Project Management

| File | Changes |
|------|---------|
| `app/utils/project_manager.py` | New: `ProjectManager` with `list_projects()`, `get_project()`, `search_projects()`, `delete_project()`, `export_project()`, `cleanup_failed()`, `cleanup_old()`, `disk_usage()`, `compare_projects()`. CLI via `python -m app.utils.project_manager` |

### Determinism

| File | Changes |
|------|---------|
| `app/utils/deterministic.py` | Added `DeterministicContext` (thread-safe context manager), `compute_build_fingerprint()`, `verify_reproduction()`. Original functions unchanged. |
| `app/utils/prompt_hash.py` | Added `compute_full_prompt_hash()` for hashing all messages + model name. Original `compute_prompt_hash()` unchanged. |

### Tests

| File | Changes |
|------|---------|
| `tests/test_agent_d.py` | 51 tests across 11 classes: EmotionalClassifier, TranscriptIntegrity, DialogueExtractor, SymbolicRestraint, AgentContracts, SchemaValidation, ConfigLoader, StateMachine, ProjectManager, Deterministic, CeleryTasks |

### Documentation

| File | Status |
|------|--------|
| `docs/agent_contracts.md` | Updated: all contracts, schemas, registry, how-to |
| `docs/state_machine.md` | Updated: both state machines, hooks, persistence |
| `docs/rendering_pipeline.md` | Updated: full pipeline stages, agent list, renderers |
| `docs/storage_structure.md` | Updated: actual project dir layout, data management CLI |
| `docs/api_reference.md` | New: all endpoints with examples |
| `docs/configuration.md` | New: config sources, env vars, profiles |
| `docs/lifecycle.md` | Updated: quality gates, resume, batch, Celery |

---

## New Components Available for Integration

### 1. Contract-Validated Agent Execution

```python
from app.agents.registry import run_agent, list_agents

list_agents()  # ['dialogue_extractor', 'emotional_classifier', ...]
result = run_agent("emotional_classifier", {"scenes": [...]})
# result.output, result.confidence, result.model_version
```

### 2. State Machine Tracker

```python
from workflow.state_machine import PipelineStateTracker, SimplePipelineState, LoggingHook

tracker = PipelineStateTracker("project-id", hooks=[LoggingHook()], project_dir="path/")
tracker.transition_to(SimplePipelineState.INGESTED)
tracker.transition_to(SimplePipelineState.PLANNING)
# Invalid transitions raise InvalidTransition
# History persisted to state_history.json
```

### 3. Deterministic Context

```python
from app.utils.deterministic import DeterministicContext

with DeterministicContext(transcript) as ctx:
    seed = ctx.scene_seed("scene_01")       # always the same for this transcript
    temp = ctx.llm_temperature()             # always 0.0
    speed = ctx.tts_speed()                  # always 1.0
    voice = ctx.random_choice(voices, "key") # deterministic selection
```

### 4. Project Manager

```python
from app.utils.project_manager import ProjectManager

pm = ProjectManager()
pm.list_projects(status="RENDERED")
pm.export_project("uuid", "output.zip")
pm.cleanup_failed(dry_run=False)
pm.disk_usage()  # {"total_mb": 2632.9, "projects": [...]}
```

### 5. API Endpoints

```bash
./scripts/start_api.sh  # Start FastAPI on port 8000
# POST /api/projects — create project
# POST /api/projects/{id}/build — queue build
# GET  /api/projects/{id}/filmspec — get filmspec
# GET  /api/projects/{id}/video — download video
# GET  /api/health — system health
```

### 6. Async Build Chain

```python
from app.tasks.pipeline import build_project_async

result = build_project_async(
    project_id="uuid",
    transcript_path="path/to/transcript.txt",
    speaker_name="Name",
    use_llm=False,
)
# Celery AsyncResult — poll for progress
```

---

## Integration Notes for Agent A (Orchestrator)

### Wiring PipelineStateTracker

The orchestrator can wrap each stage with state transitions:

```python
from workflow.state_machine import PipelineStateTracker, SimplePipelineState, LoggingHook

tracker = PipelineStateTracker(
    project_id=str(project.project_id),
    hooks=[LoggingHook()],
    project_dir=str(project_dir),
)

tracker.transition_to(SimplePipelineState.INGESTED)
# ... run planning ...
tracker.transition_to(SimplePipelineState.PLANNING)
tracker.transition_to(SimplePipelineState.PLANNED)
# ... etc ...
```

On failure, call `tracker.fail("error message")` — this transitions to FAILED and records the error. On restart, the tracker loads from `state_history.json` and resumes at the saved state.

### Using DeterministicContext

Wrap the entire build in a `DeterministicContext` when reproducibility is needed:

```python
from app.utils.deterministic import DeterministicContext

if deterministic_mode:
    with DeterministicContext(transcript) as ctx:
        seed = ctx.scene_seed(scene_id)
        temperature = ctx.llm_temperature()  # 0.0
        # pass seed/temperature to generators
```

### Calling Agents via Registry

Instead of importing agents directly, use the registry for validation:

```python
from app.agents.registry import run_agent

result = run_agent("emotional_classifier", {"scenes": scenes})
# Input/output validated against JSON Schema
# result.confidence, result.model_version available
```

---

## Integration Notes for Agent B (FilmSpec/Planning)

### Updated FilmSpec Schema

The schema at `schema/filmspec_schema.json` now:
- Supports 11 tones: `grief`, `fear`, `despair`, `confusion`, `survival`, `resilience`, `reflection`, `loss`, `neutral`, `hope`, `gratitude`
- Makes `version`, `created_at`, `consent`, `qa_status` optional
- Allows `additionalProperties` at both top-level and scene level
- Adds new optional fields: `title`, `style`, `prompt_hash`, `scene_summary`, `tone_parameters`

### Schema Validation

```python
from app.utils.schema_validator import validate_filmspec

valid, errors = validate_filmspec(filmspec_dict)
if not valid:
    for e in errors:
        print(e)
```

---

## Integration Notes for Agent C (Quality/Ethics)

### Adding Agents to the Contract Registry

Any agent can be added by creating a contract wrapper:

```python
# app/agents/my_agent_contract.py
from app.agents.contract import AgentContract, ContractResult

class MyAgentContract(AgentContract):
    @property
    def name(self) -> str: return "MyAgent"
    @property
    def input_schema(self) -> dict: return { ... }
    @property
    def output_schema(self) -> dict: return { ... }
    def execute(self, validated_input): ...
```

Then register in `app/agents/registry.py`:

```python
AGENT_REGISTRY["my_agent"] = MyAgentContract
```

### State Transitions and Quality Gates

The `SimplePipelineState` maps to quality gates:

| Gate | State Transition |
|------|-----------------|
| After planning | `PLANNING → PLANNED` |
| After image gen | `GENERATING_IMAGES → IMAGES_GENERATED` |
| After audio gen | `GENERATING_AUDIO → AUDIO_GENERATED` |
| After rendering | `RENDERING → RENDERED` |
| After review | `RENDERED → PUBLISHED` or `→ REVIEW_REQUIRED` |

Quality agents can check at any transition and force `→ FAILED` if critical issues are found.

---

## Known Limitations

1. **Celery build chain is stubbed** — `build_project_async()` wires the chain but individual tasks call real pipeline modules that may not be available without GPU/API keys. Synchronous `run_project()` remains the primary build path.
2. **API build endpoint is queued-only** — Returns a job ID but doesn't execute. Full async requires a running Celery worker + Redis.
3. **Schema validator uses Draft 2020-12** — Requires `jsonschema` with draft 2020-12 support. Already in requirements.
4. **Per-project halt is in-memory** — `halt_project()` state is lost on process restart. For production, persist to Redis or disk.
5. **Config validation is advisory** — `PipelineConfig.validate()` returns warnings, doesn't block execution.
6. **Prompt hash coverage** — `compute_full_prompt_hash()` is available but not yet wired into every LLM call site. Agent A should integrate it during planning.

---

## Test Results

```
tests/test_agent_d.py — 51 passed in 0.37s

Component check — 12/12 components OK
  ✓ EmotionalClassifier (11-tone, negation-aware)
  ✓ TranscriptIntegrityValidator (3 tolerance modes)
  ✓ DialogueExtractor (speaker tracking, emotion annotation)
  ✓ SymbolicRestraintPlanner (arc-aware budgeting)
  ✓ AgentRegistry (5 agents registered)
  ✓ SchemaValidator (filmspec validation)
  ✓ PipelineConfig (layered config with profiles)
  ✓ StateTracker (13-state machine with persistence)
  ✓ ProjectManager (78 projects, 2.6 GB)
  ✓ DeterministicContext (thread-safe reproducibility)
  ✓ API (14 routes)
  ✓ Tasks (Celery chain with progress/retries)

Sample transcript analysis:
  Emotional classification: 12 scenes classified (survival, despair, confusion, reflection, hope, ...)
  Transcript integrity: 1.000 (12/12 scenes verbatim)
  Dialogue extraction: 2 quotes in 2 scenes
```
