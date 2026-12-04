"""Global and per-project halt flags for graceful task cancellation.

Any long-running task should periodically call ``check_halt()``
(global) or ``check_project_halt(project_id)`` (per-project) to see
whether the pipeline has been stopped.

Usage::

    from app.tasks.halt import check_halt, set_halt, halt_project, resume_project

    set_halt("Maintenance window")       # stop everything

    halt_project("abc-123", "User cancel")  # stop one project
    resume_project("abc-123")               # resume it
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

_lock = threading.Lock()


@dataclass
class _HaltState:
    halted: bool = False
    reason: str = ""
    projects: dict[str, str] = field(default_factory=dict)


_state = _HaltState()


# ── Global halt ───────────────────────────────────────────────────


def set_halt(reason: str = "Pipeline halted") -> None:
    """Set the global halt flag."""
    with _lock:
        _state.halted = True
        _state.reason = reason


def clear_halt() -> None:
    """Clear the global halt flag."""
    with _lock:
        _state.halted = False
        _state.reason = ""


def check_halt() -> bool:
    """Return True if the global halt flag is set."""
    with _lock:
        return _state.halted


def halt_reason() -> str:
    """Return the global halt reason."""
    with _lock:
        return _state.reason


# ── Per-project halt ──────────────────────────────────────────────


def halt_project(project_id: str, reason: str = "Project halted") -> None:
    """Halt a single project without affecting others."""
    with _lock:
        _state.projects[project_id] = reason


def resume_project(project_id: str) -> None:
    """Resume a previously halted project."""
    with _lock:
        _state.projects.pop(project_id, None)


def check_project_halt(project_id: str) -> bool:
    """Return True if *project_id* is halted."""
    with _lock:
        return project_id in _state.projects


def project_halt_reason(project_id: str) -> str:
    """Return the halt reason for a specific project."""
    with _lock:
        return _state.projects.get(project_id, "")


def list_halted_projects() -> list[str]:
    """Return project IDs that are currently halted."""
    with _lock:
        return list(_state.projects.keys())
