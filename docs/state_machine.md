# State Machine

The project uses two state machines defined in `workflow/state_machine.py`. The original `ProjectState` models the full theoretical workflow with QA loops. The `SimplePipelineState` matches the actual sequential orchestrator stages.

## SimplePipelineState (Actual Pipeline)

This is the state machine that the sequential orchestrator uses. It has 13 states matching the real build flow.

### State Flow

```
CREATED → INGESTED → PLANNING → PLANNED →
GENERATING_IMAGES → IMAGES_GENERATED →
GENERATING_AUDIO → AUDIO_GENERATED →
RENDERING → RENDERED → PUBLISHED
                    ↘ REVIEW_REQUIRED → PUBLISHED
                                      → PLANNING (rework)
Any state → FAILED
FAILED → CREATED (restart)
```

### States

| State | Description |
|-------|-------------|
| `created` | Project directory exists, no processing started |
| `ingested` | Transcript uploaded and normalised |
| `planning` | FilmSpec generation in progress |
| `planned` | FilmSpec complete |
| `generating_images` | Image generation in progress |
| `images_generated` | All scene images ready |
| `generating_audio` | TTS audio generation in progress |
| `audio_generated` | All scene audio ready |
| `rendering` | FFmpeg video assembly in progress |
| `rendered` | Final video complete |
| `review_required` | Awaiting human review |
| `published` | Film approved and published (terminal) |
| `failed` | Fatal error occurred (can restart to `created`) |

### Transition Rules

| From | Allowed To |
|------|-----------|
| `created` | `ingested`, `failed` |
| `ingested` | `planning`, `failed` |
| `planning` | `planned`, `failed` |
| `planned` | `generating_images`, `failed` |
| `generating_images` | `images_generated`, `failed` |
| `images_generated` | `generating_audio`, `failed` |
| `generating_audio` | `audio_generated`, `failed` |
| `audio_generated` | `rendering`, `failed` |
| `rendering` | `rendered`, `failed` |
| `rendered` | `review_required`, `published`, `failed` |
| `review_required` | `published`, `planning`, `failed` |
| `published` | *(terminal)* |
| `failed` | `created` |

## Transition Hooks

Three hook types fire on state changes:

| Hook | Fires When | Purpose |
|------|-----------|---------|
| `StateTransitionHook` | Base class | Override `on_enter`, `on_exit`, `on_fail` |
| `LoggingHook` | Every transition | Logs enter/exit/fail to the system logger |
| `TimingHook` | Enter/exit | Records wall-clock duration per state |

```python
from workflow.state_machine import PipelineStateTracker, LoggingHook, TimingHook

tracker = PipelineStateTracker(
    "project-id",
    hooks=[LoggingHook(), TimingHook()],
)
tracker.transition_to(SimplePipelineState.INGESTED)
```

## PipelineStateTracker

The tracker enforces transitions and maintains history:

```python
tracker.current_state()           # SimplePipelineState.INGESTED
tracker.can_transition_to(state)  # True/False
tracker.transition_to(state)      # raises InvalidTransition if illegal
tracker.fail("error message")     # transition to FAILED with error
tracker.history()                 # [{from, to, timestamp, duration_ms}, ...]
tracker.time_in_current_state()   # seconds as float
```

## State Persistence

When a `project_dir` is provided, the tracker saves to `{project_dir}/state_history.json` after every transition:

```json
{
  "project_id": "abc-123",
  "current_state": "planning",
  "entered_at": 1709337600.0,
  "transitions": [
    {"from": "created", "to": "ingested", "timestamp": 1709337590.0, "duration_ms": 12.3},
    {"from": "ingested", "to": "planning", "timestamp": 1709337600.0, "duration_ms": 5.1}
  ]
}
```

On restart, the tracker loads this file and resumes from the saved state, enabling pipeline recovery.

## Original ProjectState (Backward Compatible)

The original 13-state `ProjectState` enum and `ALLOWED_TRANSITIONS` remain in the same module for backward compatibility. They model the full theoretical workflow with QA loops, style enforcement, and ethical review stages. See the Mermaid diagram in the source file for the complete graph.

| State | Description |
|-------|-------------|
| `new` | Project created, no transcript |
| `ingested` | Transcript uploaded |
| `planning` | FilmSpec generation |
| `planning_qa` | Fidelity QA review |
| `style_enforcement` | Style rules applied |
| `asset_generation` | Images + audio generation |
| `final_qa` | Final quality check |
| `ethical_review` | Ethical compliance check |
| `rendering` | Video assembly |
| `human_review` | Manual intervention needed |
| `published` | Terminal: approved |
| `rejected` | Terminal: cannot proceed |
| `failed` | Terminal: system error |
