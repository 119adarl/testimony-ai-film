"""Celery task monitoring utilities.

Provides introspection into active tasks and per-project task history
without requiring direct Celery broker access from calling code.

Usage::

    from app.tasks.monitor import get_active_tasks, get_task_history

    active = get_active_tasks()
    history = get_task_history("abc-123")
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

_PROJECTS_ROOT = Path(__file__).resolve().parent.parent / "data" / "projects"


def get_active_tasks() -> list[dict[str, Any]]:
    """Return all active Celery tasks with progress info.

    Each entry contains: task_id, name, state, project_id (if available),
    and any progress metadata reported by the task.

    Returns an empty list if the broker is unreachable.
    """
    try:
        inspect = celery_app.control.inspect()
        active = inspect.active() or {}
    except Exception as exc:
        logger.debug("Cannot reach Celery broker: %s", exc)
        return []

    results: list[dict[str, Any]] = []
    for worker, tasks in active.items():
        for task in tasks:
            info = task.get("info") or {}
            results.append({
                "task_id": task.get("id"),
                "name": task.get("name"),
                "worker": worker,
                "state": task.get("state", "ACTIVE"),
                "project_id": (task.get("kwargs") or {}).get("project_id"),
                "stage": info.get("stage"),
                "current": info.get("current"),
                "total": info.get("total"),
            })
    return results


def get_task_history(project_id: str) -> list[dict[str, Any]]:
    """Return task execution history for a project.

    Reads the project's on-disk ``project.json`` and, if present,
    the ``state_history.json`` from the state tracker to reconstruct
    a timeline of what happened.

    Returns an empty list when no data is available.
    """
    project_dir = _PROJECTS_ROOT / project_id
    history: list[dict[str, Any]] = []

    state_file = project_dir / "state_history.json"
    if state_file.exists():
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            for t in data.get("transitions", []):
                history.append({
                    "from": t.get("from"),
                    "to": t.get("to"),
                    "timestamp": t.get("timestamp"),
                    "duration_ms": t.get("duration_ms"),
                    "error": t.get("error"),
                    "source": "state_tracker",
                })
        except (json.JSONDecodeError, OSError) as exc:
            logger.debug("Could not read state_history.json: %s", exc)

    project_file = project_dir / "project.json"
    if project_file.exists():
        try:
            data = json.loads(project_file.read_text(encoding="utf-8"))
            history.append({
                "current_status": data.get("status"),
                "created_at": data.get("created_at"),
                "updated_at": data.get("updated_at"),
                "failed_at_stage": data.get("failed_at_stage"),
                "warnings": data.get("warnings", []),
                "source": "project_json",
            })
        except (json.JSONDecodeError, OSError) as exc:
            logger.debug("Could not read project.json: %s", exc)

    return history
