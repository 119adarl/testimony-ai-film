"""Reproducible SHA-256 hashing of generation inputs.

The hash captures the exact combination of prompt template,
transcript, and model that produced a FilmSpec.  Two runs with
identical inputs will always yield the same hash — regardless of
timestamp, machine, or Python version.

Usage::

    from app.utils.prompt_hash import compute_prompt_hash

    h = compute_prompt_hash(
        prompt="You are a planner …",
        transcript="I remember the day …",
        model="gpt-4o",
    )
    # h == "a3f1…"  (64-char hex string)

    # Full-message hashing (system + user messages + model):
    h2 = compute_full_prompt_hash(
        messages=[
            {"role": "system", "content": "You are a planner."},
            {"role": "user",   "content": "Plan for: ..."},
        ],
        model="gpt-4o",
    )
"""

from __future__ import annotations

import hashlib
from typing import Any

_DELIMITER = b"\x00"


def compute_prompt_hash(prompt: str, transcript: str, model: str) -> str:
    """Compute a deterministic SHA-256 hex digest over generation inputs.

    Args:
        prompt:     The full prompt text sent to the LLM (template
                    after variable injection) or the identifier of
                    the mock generation strategy.
        transcript: The raw transcript text.
        model:      The model name (e.g. ``"gpt-4o"``, ``"mock"``).

    Returns:
        A 64-character lowercase hex string (SHA-256 digest).

    Raises:
        ValueError: If any argument is empty or None.
    """
    if not prompt:
        raise ValueError("prompt must not be empty")
    if not transcript:
        raise ValueError("transcript must not be empty")
    if not model:
        raise ValueError("model must not be empty")

    payload = (
        prompt.encode("utf-8")
        + _DELIMITER
        + transcript.encode("utf-8")
        + _DELIMITER
        + model.encode("utf-8")
    )

    return hashlib.sha256(payload).hexdigest()


def compute_full_prompt_hash(
    messages: list[dict[str, Any]],
    model: str,
) -> str:
    """Hash the FULL prompt (all messages) together with the model name.

    This captures system prompts, user messages, and any assistant
    prefills in order, so that the same conversation with a different
    model produces a different hash.

    Args:
        messages: List of ``{"role": ..., "content": ...}`` dicts in
                  the order they are sent to the LLM.
        model:    The model name (e.g. ``"gpt-4o"``).

    Returns:
        A 64-character lowercase hex string (SHA-256 digest).

    Raises:
        ValueError: If *messages* is empty or *model* is empty.
    """
    if not messages:
        raise ValueError("messages must not be empty")
    if not model:
        raise ValueError("model must not be empty")

    h = hashlib.sha256()

    h.update(model.encode("utf-8"))
    h.update(_DELIMITER)

    for msg in messages:
        role = msg.get("role", "")
        content = msg.get("content", "")
        h.update(role.encode("utf-8"))
        h.update(_DELIMITER)
        h.update(content.encode("utf-8"))
        h.update(_DELIMITER)

    return h.hexdigest()
