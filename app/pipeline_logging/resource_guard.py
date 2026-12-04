"""
Resource guard — prevents system overload before the build starts.

Estimates scene count, projected cost, and projected runtime from the
raw transcript, then compares against configurable thresholds.  If any
limit is exceeded the build is aborted unless an explicit override flag
is passed.

Usage::

    from app.pipeline_logging.resource_guard import check_resources

    estimate = check_resources(transcript, use_llm=True)
    # raises ResourceOverloadError if above thresholds without override
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)


class ResourceOverloadError(Exception):
    """Raised when a build would exceed resource limits.

    Carries the full estimate dict so callers can inspect what
    exactly is over budget.
    """

    def __init__(self, message: str, estimate: dict[str, Any]) -> None:
        self.estimate = estimate
        super().__init__(message)


# ── Cost model constants ───────────────────────────────────────────
# Approximate per-unit costs used for projection.  These are rough
# estimates — the guard is a circuit breaker, not a billing system.

_CHARS_PER_TOKEN = 4
_LLM_COST_PER_1K_INPUT_TOKENS = 0.005
_LLM_COST_PER_1K_OUTPUT_TOKENS = 0.015
_TTS_COST_PER_1K_CHARS = 0.015
_IMAGE_COST_PER_SCENE_LOCAL = 0.0
_IMAGE_COST_PER_SCENE_API = 0.04

_LLM_RUNTIME_S = 12.0
_IMAGE_RUNTIME_PER_SCENE_S = 20.0
_TTS_RUNTIME_PER_SCENE_S = 4.0
_RENDER_RUNTIME_PER_SCENE_S = 8.0
_OVERHEAD_S = 10.0

_WORDS_PER_SECOND = 2.5


def _count_sentences(text: str) -> int:
    """Rough sentence count via terminal-punctuation splitting."""
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return sum(1 for p in parts if p.strip() and re.search(r"[.!?]$", p.strip()))


def estimate_resources(
    transcript: str,
    *,
    use_llm: bool = False,
) -> dict[str, Any]:
    """Produce a pre-build resource estimate from the raw transcript.

    Returns a dict with:
      - ``transcript_chars``
      - ``transcript_words``
      - ``estimated_scenes``
      - ``estimated_cost_usd``
      - ``estimated_runtime_s``
      - ``limits``  (the thresholds from config)
      - ``violations``  (list of strings describing what's over)
      - ``within_limits``  (bool)
    """
    from app.filmspec.generator import _split_paragraphs, _split_sentences

    char_count = len(transcript)
    word_count = len(transcript.split())

    paragraphs = _split_paragraphs(transcript, min_scenes=8, max_scenes=12)
    if not paragraphs:
        paragraphs = _split_sentences(transcript)
    estimated_scenes = min(len(paragraphs), settings.max_scenes_per_film)

    input_tokens = char_count / _CHARS_PER_TOKEN
    output_tokens_estimate = estimated_scenes * 200

    if use_llm:
        llm_cost = (
            (input_tokens / 1000) * _LLM_COST_PER_1K_INPUT_TOKENS
            + (output_tokens_estimate / 1000) * _LLM_COST_PER_1K_OUTPUT_TOKENS
        )
    else:
        llm_cost = 0.0

    tts_chars = sum(
        max(20, word_count // max(1, estimated_scenes) * 6)
        for _ in range(estimated_scenes)
    )
    tts_cost = (tts_chars / 1000) * _TTS_COST_PER_1K_CHARS

    image_cost = estimated_scenes * _IMAGE_COST_PER_SCENE_LOCAL

    total_cost = round(llm_cost + tts_cost + image_cost, 4)

    runtime = _OVERHEAD_S
    if use_llm:
        runtime += _LLM_RUNTIME_S
    runtime += estimated_scenes * _IMAGE_RUNTIME_PER_SCENE_S
    runtime += estimated_scenes * _TTS_RUNTIME_PER_SCENE_S
    runtime += estimated_scenes * _RENDER_RUNTIME_PER_SCENE_S
    runtime = round(runtime, 1)

    violations: list[str] = []

    if estimated_scenes > settings.max_scenes_per_film:
        violations.append(
            f"scene_count: transcript yields ~{estimated_scenes} scenes, "
            f"max is {settings.max_scenes_per_film}"
        )

    if char_count > settings.max_transcript_chars:
        violations.append(
            f"transcript_length: {char_count:,} chars, "
            f"max is {settings.max_transcript_chars:,}"
        )

    if total_cost > settings.max_projected_cost_usd:
        violations.append(
            f"projected_cost: ${total_cost:.2f}, "
            f"max is ${settings.max_projected_cost_usd:.2f}"
        )

    if runtime > settings.max_projected_runtime_s:
        violations.append(
            f"projected_runtime: {runtime:.0f}s, "
            f"max is {settings.max_projected_runtime_s:.0f}s"
        )

    return {
        "transcript_chars": char_count,
        "transcript_words": word_count,
        "estimated_scenes": estimated_scenes,
        "estimated_cost_usd": total_cost,
        "estimated_runtime_s": runtime,
        "limits": {
            "max_scenes_per_film": settings.max_scenes_per_film,
            "max_transcript_chars": settings.max_transcript_chars,
            "max_projected_cost_usd": settings.max_projected_cost_usd,
            "max_projected_runtime_s": settings.max_projected_runtime_s,
        },
        "violations": violations,
        "within_limits": len(violations) == 0,
    }


def check_resources(
    transcript: str,
    *,
    use_llm: bool = False,
    resource_override: bool = False,
) -> dict[str, Any]:
    """Estimate resources and abort if over budget (unless overridden).

    Always logs the estimate.  Raises ``ResourceOverloadError`` when
    limits are exceeded and ``resource_override`` is False.
    """
    estimate = estimate_resources(transcript, use_llm=use_llm)

    logger.info(
        "Resource estimate: scenes=%d  cost=$%.4f  runtime=%.0fs  "
        "violations=%d  override=%s",
        estimate["estimated_scenes"],
        estimate["estimated_cost_usd"],
        estimate["estimated_runtime_s"],
        len(estimate["violations"]),
        resource_override,
    )

    if not estimate["within_limits"]:
        summary = "; ".join(estimate["violations"])

        if resource_override:
            logger.warning(
                "Resource limits exceeded but override is active: %s", summary,
            )
            return estimate

        raise ResourceOverloadError(
            f"Build would exceed resource limits — aborting. "
            f"Violations: {summary}. "
            f"Pass --resource-override to force.",
            estimate=estimate,
        )

    return estimate
