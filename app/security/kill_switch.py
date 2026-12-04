"""
File-based kill switch for the testimony pipeline.

Reads a ``system_halt`` flag from a config file on disk before each
pipeline stage.  If the flag is active, the pipeline aborts immediately
with a ``KillSwitchActive`` exception.

The config file is checked fresh on every call (no caching) so that
an external process or admin can activate the switch at any time.

Config file location (checked in order):
  1. ``TESTIMONY_KILL_SWITCH`` environment variable
  2. ``config/kill_switch.json`` relative to the project root

Config format (JSON)::

    {
        "system_halt": true,
        "reason": "Emergency maintenance",
        "activated_by": "admin",
        "activated_at": "2026-02-28T09:00:00Z"
    }

Usage::

    from app.security.kill_switch import check_kill_switch

    check_kill_switch()  # raises KillSwitchActive if halt is on
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_CONFIG_PATH = _PROJECT_ROOT / "config" / "kill_switch.json"


class KillSwitchActive(Exception):
    """Raised when the kill switch is engaged."""

    def __init__(self, reason: str = "System halt activated", **metadata: Any) -> None:
        self.reason = reason
        self.metadata = metadata
        super().__init__(reason)


def _config_path() -> Path:
    env = os.getenv("TESTIMONY_KILL_SWITCH")
    if env:
        return Path(env)
    return _DEFAULT_CONFIG_PATH


def _read_config() -> dict[str, Any]:
    path = _config_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Kill switch config unreadable (%s): %s", path, exc)
        return {}


def check_kill_switch() -> None:
    """Check the kill switch and raise if active.

    Reads the config file on every call (no caching) so that
    the switch can be toggled externally between stages.

    Raises:
        KillSwitchActive: If ``system_halt`` is ``true``.
    """
    config = _read_config()
    if config.get("system_halt", False):
        reason = config.get("reason", "System halt activated")
        logger.error(
            "Kill switch ACTIVE: %s (by=%s, at=%s)",
            reason,
            config.get("activated_by", "unknown"),
            config.get("activated_at", "unknown"),
        )
        raise KillSwitchActive(
            reason,
            activated_by=config.get("activated_by"),
            activated_at=config.get("activated_at"),
        )


def is_kill_switch_active() -> bool:
    """Non-raising check — returns True if the switch is engaged."""
    config = _read_config()
    return bool(config.get("system_halt", False))


def activate_kill_switch(
    reason: str = "Manual halt",
    activated_by: str = "system",
) -> Path:
    """Write the kill switch config to engage the halt.

    Returns the path to the config file.
    """
    from datetime import datetime, timezone

    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "system_halt": True,
        "reason": reason,
        "activated_by": activated_by,
        "activated_at": datetime.now(timezone.utc).isoformat(),
    }
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    logger.warning("Kill switch ACTIVATED: %s", reason)
    return path


def deactivate_kill_switch() -> Path:
    """Clear the kill switch config.

    Returns the path to the config file.
    """
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"system_halt": False}
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    logger.info("Kill switch deactivated")
    return path
