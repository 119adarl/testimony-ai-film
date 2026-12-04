"""State machine definition for the testimony‑to‑film workflow.

This module declares an enumeration of all legal project states and a mapping
describing allowed transitions between them. The state machine is intended
to be enforced by the orchestration layer (e.g. the LangGraph workflow). When
the system attempts to move a project from one state to another, it should
consult `ALLOWED_TRANSITIONS` to ensure the move is permissible. Any attempt
to transition to a state not listed will result in an error and should
trigger escalation or human review.

Each stage in the workflow is associated with a maximum number of retries and
a timeout (in seconds) beyond which the job is considered stuck. These
parameters can be tuned for your environment. When a stage fails, the
orchestrator should either retry the task or move the project into a
`human_review` state for manual intervention.

This file is purely declarative; it does not perform the state transitions
itself. It is meant to be imported by the orchestration engine and by
documentation generators.
"""

from __future__ import annotations

from enum import Enum
from typing import Dict, Set


class ProjectState(str, Enum):
    """Enumeration of all possible states a project can be in.

    Each state name is intentionally lower‑case to simplify storage and logging.
    """

    NEW = "new"  # Project record created but no transcript uploaded.
    INGESTED = "ingested"  # Transcript uploaded and normalised.
    PLANNING = "planning"  # PlannerAgent is generating the FilmSpec draft.
    PLANNING_QA = "planning_qa"  # FidelityQAAgent is reviewing the draft.
    STYLE_ENFORCEMENT = "style_enforcement"  # StyleEnforcerAgent is applying style rules.
    ASSET_GENERATION = "asset_generation"  # Storyboard and Audio agents generate assets.
    FINAL_QA = "final_qa"  # FinalQAAgent reviews combined assets.
    ETHICAL_REVIEW = "ethical_review"  # EthicalReviewAgent performs ethical checks.
    RENDERING = "rendering"  # Renderer service produces the final video.
    HUMAN_REVIEW = "human_review"  # Awaiting human intervention (e.g. curator, designer).
    PUBLISHED = "published"  # Final film is approved and published to the archive.
    REJECTED = "rejected"  # Project cannot proceed due to insurmountable issues.
    FAILED = "failed"  # Fatal system error occurred; manual attention required.


# A mapping of allowed next states. Each key is the current state, and the
# associated set lists all states that are valid to enter from that state.
ALLOWED_TRANSITIONS: Dict[ProjectState, Set[ProjectState]] = {
    # Initial ingestion
    ProjectState.NEW: {ProjectState.INGESTED, ProjectState.REJECTED},
    # After ingestion we proceed to planning
    ProjectState.INGESTED: {ProjectState.PLANNING, ProjectState.REJECTED},
    # Planner can go to QA or fail
    ProjectState.PLANNING: {
        ProjectState.PLANNING_QA,
        ProjectState.HUMAN_REVIEW,
        ProjectState.FAILED,
    },
    # Planning QA: pass -> style enforcement; fail -> back to planning or human
    ProjectState.PLANNING_QA: {
        ProjectState.STYLE_ENFORCEMENT,
        ProjectState.PLANNING,
        ProjectState.HUMAN_REVIEW,
        ProjectState.REJECTED,
    },
    # Style enforcement: pass -> asset generation; fail -> back to planning or human
    ProjectState.STYLE_ENFORCEMENT: {
        ProjectState.ASSET_GENERATION,
        ProjectState.PLANNING,
        ProjectState.HUMAN_REVIEW,
        ProjectState.REJECTED,
    },
    # Asset generation: proceed to final QA when both images and audio are ready
    ProjectState.ASSET_GENERATION: {
        ProjectState.FINAL_QA,
        ProjectState.HUMAN_REVIEW,
        ProjectState.REJECTED,
    },
    # Final QA: pass -> ethical review; minor fail -> asset generation; major fail -> human review
    ProjectState.FINAL_QA: {
        ProjectState.ETHICAL_REVIEW,
        ProjectState.ASSET_GENERATION,
        ProjectState.HUMAN_REVIEW,
        ProjectState.REJECTED,
    },
    # Ethical review: pass -> rendering; minor corrections -> planning; major issues -> human or reject
    ProjectState.ETHICAL_REVIEW: {
        ProjectState.RENDERING,
        ProjectState.PLANNING,
        ProjectState.HUMAN_REVIEW,
        ProjectState.REJECTED,
    },
    # Rendering: success -> published; failure -> human review or failed
    ProjectState.RENDERING: {
        ProjectState.PUBLISHED,
        ProjectState.HUMAN_REVIEW,
        ProjectState.FAILED,
    },
    # Human review can lead to re‑planning, asset generation, ethical review, rendering or rejection
    ProjectState.HUMAN_REVIEW: {
        ProjectState.PLANNING,
        ProjectState.ASSET_GENERATION,
        ProjectState.ETHICAL_REVIEW,
        ProjectState.RENDERING,
        ProjectState.REJECTED,
    },
    # Terminal states have no outgoing transitions
    ProjectState.PUBLISHED: set(),
    ProjectState.REJECTED: set(),
    ProjectState.FAILED: set(),
}


# Maximum number of retries allowed at each stage before escalation. These values
# can be tuned based on empirical system performance and SLA requirements.
MAX_RETRIES: Dict[ProjectState, int] = {
    ProjectState.PLANNING: 2,
    ProjectState.PLANNING_QA: 2,
    ProjectState.STYLE_ENFORCEMENT: 2,
    ProjectState.ASSET_GENERATION: 3,
    ProjectState.FINAL_QA: 1,
    ProjectState.ETHICAL_REVIEW: 1,
    ProjectState.RENDERING: 1,
}


# Timeout (in seconds) for each stage. If the orchestrator detects that a
# project has remained in a state longer than the specified timeout, the state
# is considered stuck and the project should be escalated to human review.
TIMEOUTS: Dict[ProjectState, int] = {
    ProjectState.PLANNING: 3600,          # 1 hour
    ProjectState.PLANNING_QA: 1800,       # 30 minutes
    ProjectState.STYLE_ENFORCEMENT: 1800, # 30 minutes
    ProjectState.ASSET_GENERATION: 7200,  # 2 hours (images and audio)
    ProjectState.FINAL_QA: 1800,          # 30 minutes
    ProjectState.ETHICAL_REVIEW: 1800,    # 30 minutes
    ProjectState.RENDERING: 3600,         # 1 hour
}


def is_transition_allowed(current_state: ProjectState, next_state: ProjectState) -> bool:
    """Return True if a transition from current_state to next_state is allowed.

    Raises KeyError if current_state is unknown. This helper can be used by
    orchestrators to validate state changes at runtime.
    """
    allowed = ALLOWED_TRANSITIONS.get(current_state)
    if allowed is None:
        raise KeyError(f"Unknown state: {current_state}")
    return next_state in allowed


def is_terminal(state: ProjectState) -> bool:
    """Return True if the given state is terminal (no outgoing transitions)."""
    return not ALLOWED_TRANSITIONS.get(state)


# ═══════════════════════════════════════════════════════════════════
# Simplified pipeline state machine — matches the actual sequential
# orchestrator stages.  The original ProjectState / ALLOWED_TRANSITIONS
# above remain untouched for backward compatibility.
# ═══════════════════════════════════════════════════════════════════

import json as _json
import logging as _logging
import time as _time
from abc import ABC, abstractmethod
from pathlib import Path as _Path
from typing import Any, List, Optional

_sm_logger = _logging.getLogger(__name__)


class SimplePipelineState(str, Enum):
    """States matching the actual sequential pipeline stages."""

    CREATED = "created"
    INGESTED = "ingested"
    TRANSCRIBING = "transcribing"
    TRANSCRIBED = "transcribed"
    SCENE_STRUCTURING = "scene_structuring"
    PLANNING = "planning"
    HYBRID_PLANNING = "hybrid_planning"
    PHOTO_DETECTING = "photo_detecting"
    PLANNED = "planned"
    GENERATING_IMAGES = "generating_images"
    IMAGES_GENERATED = "images_generated"
    SEGMENTING_VIDEO = "segmenting_video"
    GENERATING_AUDIO = "generating_audio"
    AUDIO_GENERATED = "audio_generated"
    RENDERING = "rendering"
    COLOR_GRADING = "color_grading"
    RENDERED = "rendered"
    REVIEWING = "reviewing"
    REVIEW_REQUIRED = "review_required"
    PUBLISHED = "published"
    FAILED = "failed"


SIMPLE_TRANSITIONS: Dict[SimplePipelineState, Set[SimplePipelineState]] = {
    SimplePipelineState.CREATED: {
        SimplePipelineState.TRANSCRIBING,
        SimplePipelineState.INGESTED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.TRANSCRIBING: {
        SimplePipelineState.TRANSCRIBED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.TRANSCRIBED: {
        SimplePipelineState.SCENE_STRUCTURING,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.INGESTED: {
        SimplePipelineState.PLANNING,
        SimplePipelineState.SCENE_STRUCTURING,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.SCENE_STRUCTURING: {
        SimplePipelineState.HYBRID_PLANNING,
        SimplePipelineState.PLANNING,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.PLANNING: {
        SimplePipelineState.PLANNED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.HYBRID_PLANNING: {
        SimplePipelineState.PHOTO_DETECTING,
        SimplePipelineState.PLANNED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.PHOTO_DETECTING: {
        SimplePipelineState.PLANNED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.PLANNED: {
        SimplePipelineState.GENERATING_IMAGES,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.GENERATING_IMAGES: {
        SimplePipelineState.IMAGES_GENERATED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.IMAGES_GENERATED: {
        SimplePipelineState.SEGMENTING_VIDEO,
        SimplePipelineState.GENERATING_AUDIO,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.SEGMENTING_VIDEO: {
        SimplePipelineState.GENERATING_AUDIO,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.GENERATING_AUDIO: {
        SimplePipelineState.AUDIO_GENERATED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.AUDIO_GENERATED: {
        SimplePipelineState.RENDERING,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.RENDERING: {
        SimplePipelineState.COLOR_GRADING,
        SimplePipelineState.RENDERED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.COLOR_GRADING: {
        SimplePipelineState.RENDERED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.RENDERED: {
        SimplePipelineState.REVIEWING,
        SimplePipelineState.REVIEW_REQUIRED,
        SimplePipelineState.PUBLISHED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.REVIEWING: {
        SimplePipelineState.REVIEW_REQUIRED,
        SimplePipelineState.PUBLISHED,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.REVIEW_REQUIRED: {
        SimplePipelineState.PUBLISHED,
        SimplePipelineState.PLANNING,
        SimplePipelineState.FAILED,
    },
    SimplePipelineState.PUBLISHED: set(),
    SimplePipelineState.FAILED: {
        SimplePipelineState.CREATED,
    },
}


# ── Transition hooks ──────────────────────────────────────────────

class StateTransitionHook(ABC):
    """Hook that fires when a state transition occurs."""

    def on_enter(self, state: SimplePipelineState, project_id: str) -> None:
        """Called when entering a new state."""

    def on_exit(self, state: SimplePipelineState, project_id: str) -> None:
        """Called when leaving the current state."""

    def on_fail(
        self,
        state: SimplePipelineState,
        project_id: str,
        error: str,
    ) -> None:
        """Called when a transition fails."""


class LoggingHook(StateTransitionHook):
    """Logs all state transitions to the system logger."""

    def on_enter(self, state: SimplePipelineState, project_id: str) -> None:
        _sm_logger.info("[%s] → entered %s", project_id, state.value)

    def on_exit(self, state: SimplePipelineState, project_id: str) -> None:
        _sm_logger.info("[%s] ← exiting %s", project_id, state.value)

    def on_fail(
        self,
        state: SimplePipelineState,
        project_id: str,
        error: str,
    ) -> None:
        _sm_logger.error(
            "[%s] ✗ failed in %s: %s", project_id, state.value, error,
        )


class TimingHook(StateTransitionHook):
    """Records time spent in each state."""

    def __init__(self) -> None:
        self._enter_times: Dict[str, float] = {}
        self.durations: Dict[str, Dict[str, float]] = {}

    def on_enter(self, state: SimplePipelineState, project_id: str) -> None:
        self._enter_times[project_id] = _time.time()

    def on_exit(self, state: SimplePipelineState, project_id: str) -> None:
        entered = self._enter_times.pop(project_id, None)
        if entered is not None:
            duration = _time.time() - entered
            self.durations.setdefault(project_id, {})[state.value] = duration


class HybridHook(StateTransitionHook):
    """Fires contextual log messages for hybrid-specific pipeline states."""

    _MESSAGES = {
        SimplePipelineState.HYBRID_PLANNING: "Assigning scene types...",
        SimplePipelineState.PHOTO_DETECTING: "Scanning video for photos...",
        SimplePipelineState.COLOR_GRADING: "Applying color grade...",
        SimplePipelineState.SEGMENTING_VIDEO: "Cutting video into clips...",
        SimplePipelineState.SCENE_STRUCTURING: "Structuring scenes from transcript...",
        SimplePipelineState.TRANSCRIBING: "Transcribing audio...",
    }

    def __init__(self) -> None:
        self.completion_events: List[Dict[str, Any]] = []

    def on_enter(self, state: SimplePipelineState, project_id: str) -> None:
        msg = self._MESSAGES.get(state)
        if msg:
            _sm_logger.info("[%s] %s", project_id, msg)
        if state == SimplePipelineState.RENDERED:
            event = {
                "type": "pipeline_complete",
                "project_id": project_id,
                "timestamp": _time.time(),
            }
            self.completion_events.append(event)
            _sm_logger.info("[%s] Pipeline complete — film rendered", project_id)


# ── Transition error ──────────────────────────────────────────────

class InvalidTransition(Exception):
    """Raised when an illegal state transition is attempted."""

    def __init__(
        self,
        current: SimplePipelineState,
        target: SimplePipelineState,
    ) -> None:
        self.current = current
        self.target = target
        allowed = SIMPLE_TRANSITIONS.get(current, set())
        super().__init__(
            f"Cannot transition from {current.value} to {target.value}. "
            f"Allowed: {sorted(s.value for s in allowed)}"
        )


# ── Pipeline state tracker ────────────────────────────────────────

class PipelineStateTracker:
    """Tracks the current state of a project and enforces transitions.

    Provides:
    - Transition validation against ``SIMPLE_TRANSITIONS``
    - Hook invocation on enter / exit / fail
    - Full transition history with timestamps and durations
    - Persistence to ``{project_dir}/state_history.json``
    """

    def __init__(
        self,
        project_id: str,
        hooks: Optional[List[StateTransitionHook]] = None,
        project_dir: Optional[str] = None,
    ) -> None:
        self._project_id = project_id
        self._hooks = hooks or []
        self._state = SimplePipelineState.CREATED
        self._entered_at = _time.time()
        self._history: List[Dict[str, Any]] = []
        self._project_dir = _Path(project_dir) if project_dir else None

        if self._project_dir:
            self._try_load()

        for hook in self._hooks:
            hook.on_enter(self._state, self._project_id)

    def current_state(self) -> SimplePipelineState:
        """Return the current pipeline state."""
        return self._state

    def can_transition_to(self, state: SimplePipelineState) -> bool:
        """Check whether transitioning to *state* is allowed."""
        allowed = SIMPLE_TRANSITIONS.get(self._state, set())
        return state in allowed

    def transition_to(self, new_state: SimplePipelineState) -> None:
        """Transition to *new_state*, enforcing the transition rules.

        Raises ``InvalidTransition`` if the move is not allowed.
        """
        if not self.can_transition_to(new_state):
            error_msg = (
                f"Invalid: {self._state.value} → {new_state.value}"
            )
            for hook in self._hooks:
                hook.on_fail(self._state, self._project_id, error_msg)
            raise InvalidTransition(self._state, new_state)

        now = _time.time()
        duration_ms = (now - self._entered_at) * 1000

        for hook in self._hooks:
            hook.on_exit(self._state, self._project_id)

        self._history.append({
            "from": self._state.value,
            "to": new_state.value,
            "timestamp": now,
            "duration_ms": duration_ms,
        })

        old_state = self._state
        self._state = new_state
        self._entered_at = now

        for hook in self._hooks:
            hook.on_enter(new_state, self._project_id)

        if self._project_dir:
            self._persist()

    def fail(self, error: str) -> None:
        """Transition to FAILED, recording the error message."""
        for hook in self._hooks:
            hook.on_fail(self._state, self._project_id, error)

        now = _time.time()
        duration_ms = (now - self._entered_at) * 1000

        self._history.append({
            "from": self._state.value,
            "to": SimplePipelineState.FAILED.value,
            "timestamp": now,
            "duration_ms": duration_ms,
            "error": error,
        })

        self._state = SimplePipelineState.FAILED
        self._entered_at = now

        for hook in self._hooks:
            hook.on_enter(SimplePipelineState.FAILED, self._project_id)

        if self._project_dir:
            self._persist()

    def history(self) -> List[Dict[str, Any]]:
        """Return the full transition history."""
        return list(self._history)

    def time_in_current_state(self) -> float:
        """Return seconds spent in the current state."""
        return _time.time() - self._entered_at

    # ── Persistence ───────────────────────────────────────────────

    def _persist(self) -> None:
        """Save state and history to project_dir/state_history.json."""
        if not self._project_dir:
            return
        self._project_dir.mkdir(parents=True, exist_ok=True)
        path = self._project_dir / "state_history.json"
        data = {
            "project_id": self._project_id,
            "current_state": self._state.value,
            "entered_at": self._entered_at,
            "transitions": self._history,
        }
        path.write_text(_json.dumps(data, indent=2), encoding="utf-8")

    def _try_load(self) -> None:
        """Load previous state from disk if state_history.json exists."""
        if not self._project_dir:
            return
        path = self._project_dir / "state_history.json"
        if not path.exists():
            return
        try:
            data = _json.loads(path.read_text(encoding="utf-8"))
            saved_state = data.get("current_state", "")
            if saved_state:
                self._state = SimplePipelineState(saved_state)
                self._entered_at = data.get("entered_at", _time.time())
                self._history = data.get("transitions", [])
                _sm_logger.info(
                    "[%s] Resumed from state %s (%d prior transitions)",
                    self._project_id, self._state.value, len(self._history),
                )
        except (ValueError, KeyError, _json.JSONDecodeError) as exc:
            _sm_logger.warning(
                "[%s] Could not load state_history.json: %s",
                self._project_id, exc,
            )
