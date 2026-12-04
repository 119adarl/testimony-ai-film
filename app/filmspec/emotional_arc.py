"""
Emotional coherence and narrative arc analyzer for FilmSpec tone sequences.

A good testimony film follows a narrative arc — the tones should
progress naturally, not stay flat, and not whip between extremes.
This module scores how well a FilmSpec's tone sequence achieves that.

Two levels of analysis:
  1. **Emotional arc** — tone variety, smoothness, shape, closing.
  2. **Narrative arc** — hook strength, escalation, climax placement,
     resolution, pacing rhythm, silence readiness.  Includes actionable
     suggestions for improving weak arcs.

Usage::

    from app.filmspec.emotional_arc import (
        analyze_emotional_arc,
        analyze_narrative_arc,
    )

    result = analyze_emotional_arc(spec)
    print(result["arc_score"])
    print(result["narrative_arc"])

    report = analyze_narrative_arc(spec)
    for s in report.suggestions:
        print(s)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# ── Tone ordering & weights ────────────────────────────────────────

_TONE_VALENCE: dict[str, float] = {
    "despair":     -0.9,
    "grief":       -0.7,
    "fear":        -0.5,
    "loss":        -0.4,
    "confusion":   -0.2,
    "neutral":      0.0,
    "survival":     0.3,
    "reflection":   0.5,
    "resilience":   0.8,
}

_TRANSITION_COST: dict[tuple[str, str], float] = {
    ("despair", "resilience"):  0.8,
    ("resilience", "despair"):  0.9,
    ("grief", "resilience"):    0.7,
    ("resilience", "grief"):    0.8,
    ("fear", "reflection"):     0.4,
    ("reflection", "fear"):     0.6,
    ("grief", "survival"):      0.4,
    ("despair", "survival"):    0.5,
    ("loss", "resilience"):     0.4,
    ("fear", "resilience"):     0.5,
    ("confusion", "reflection"):0.3,
}

_RESOLUTION_TONES = frozenset({"reflection", "resilience", "survival"})

_OPENING_TONES = frozenset({"neutral", "reflection", "loss", "grief"})


# ── Public API ─────────────────────────────────────────────────────


def analyze_emotional_arc(spec: dict[str, Any]) -> dict[str, Any]:
    """Score the emotional coherence of a FilmSpec's tone sequence.

    Returns a dict with:
      - ``arc_score``        (float 0.0–1.0): composite coherence score
      - ``tone_shift_flags`` (list[str]):      named warnings
      - ``variety_score``    (float 0.0–1.0)
      - ``smoothness_score`` (float 0.0–1.0)
      - ``arc_shape_score``  (float 0.0–1.0)
      - ``closing_score``    (float 0.0–1.0)
      - ``tone_sequence``    (list[str]): the raw tones analysed
    """
    scenes = spec.get("scenes", [])
    tones = [s.get("tone", "neutral") for s in scenes]
    n = len(tones)

    if n == 0:
        return _empty_result([])

    if n == 1:
        return {
            "arc_score": 0.7,
            "tone_shift_flags": [],
            "variety_score": 0.5,
            "smoothness_score": 1.0,
            "arc_shape_score": 0.7,
            "closing_score": 1.0 if tones[0] in _RESOLUTION_TONES else 0.5,
            "tone_sequence": tones,
        }

    flags: list[str] = []

    variety = _score_variety(tones, flags)
    smoothness = _score_smoothness(tones, flags)
    arc_shape = _score_arc_shape(tones, flags)
    closing = _score_closing(tones, flags)

    arc_score = round(
        variety * 0.20
        + smoothness * 0.30
        + arc_shape * 0.30
        + closing * 0.20,
        3,
    )

    narrative = analyze_narrative_arc(spec)

    logger.info(
        "Emotional arc: score=%.3f  variety=%.2f  smooth=%.2f  "
        "shape=%.2f  closing=%.2f  flags=%d  narrative=%.3f",
        arc_score, variety, smoothness, arc_shape, closing, len(flags),
        narrative.overall_score,
    )

    return {
        "arc_score": arc_score,
        "tone_shift_flags": flags,
        "variety_score": round(variety, 3),
        "smoothness_score": round(smoothness, 3),
        "arc_shape_score": round(arc_shape, 3),
        "closing_score": round(closing, 3),
        "tone_sequence": tones,
        "narrative_arc": narrative.to_dict(),
    }


# ── Scoring components ─────────────────────────────────────────────


def _score_variety(tones: list[str], flags: list[str]) -> float:
    """Reward tone diversity, penalise monotone sequences."""
    unique = len(set(tones))
    n = len(tones)

    if unique == 1:
        flags.append("MONOTONE: all scenes share the same tone")
        return 0.1

    ratio = unique / min(n, 6)
    return min(1.0, ratio)


def _score_smoothness(tones: list[str], flags: list[str]) -> float:
    """Penalise jarring adjacent-tone jumps using a cost matrix."""
    if len(tones) < 2:
        return 1.0

    costs: list[float] = []
    for i in range(len(tones) - 1):
        pair = (tones[i], tones[i + 1])

        if pair[0] == pair[1]:
            costs.append(0.0)
            continue

        explicit = _TRANSITION_COST.get(pair)
        if explicit is not None:
            costs.append(explicit)
        else:
            v_a = _TONE_VALENCE.get(pair[0], 0.0)
            v_b = _TONE_VALENCE.get(pair[1], 0.0)
            costs.append(min(1.0, abs(v_a - v_b) * 0.6))

        if costs[-1] >= 0.6:
            flags.append(
                f"ABRUPT_REVERSAL: scene {i} ({tones[i]}) "
                f"→ scene {i + 1} ({tones[i + 1]})"
            )

    avg_cost = sum(costs) / len(costs)
    return round(max(0.0, 1.0 - avg_cost), 3)


def _score_arc_shape(tones: list[str], flags: list[str]) -> float:
    """Reward a narrative arc: introduction → peak → resolution.

    Converts tones to valence values and checks whether the sequence
    has a recognisable shape rather than being flat or random.
    """
    n = len(tones)
    valences = [_TONE_VALENCE.get(t, 0.0) for t in tones]

    q1 = max(1, n // 4)
    q3 = max(q1 + 1, n - n // 4)

    early = valences[:q1]
    middle = valences[q1:q3]
    late = valences[q3:]

    score = 0.5

    early_avg = sum(early) / len(early) if early else 0.0
    mid_avg = sum(middle) / len(middle) if middle else 0.0
    late_avg = sum(late) / len(late) if late else 0.0

    if tones[0] in _OPENING_TONES:
        score += 0.1

    has_emotional_depth = any(v <= -0.3 for v in middle)
    if has_emotional_depth:
        score += 0.15

    if late_avg > mid_avg:
        score += 0.15

    mid_var = _variance(middle)
    if mid_var > 0.05:
        score += 0.1
    elif mid_var < 0.001 and len(middle) > 2:
        flags.append("FLAT_MIDDLE: no tonal variation in the middle section")

    if early_avg < -0.3 and len(early) > 0:
        flags.append("FRONT_LOADED: heavy emotional tones in opening scenes")
        score -= 0.1

    return round(max(0.0, min(1.0, score)), 3)


def _score_closing(tones: list[str], flags: list[str]) -> float:
    """Reward ending on a resolution tone (hopeful/reflective/resilient)."""
    last = tones[-1]
    penultimate = tones[-2] if len(tones) >= 2 else None

    if last in _RESOLUTION_TONES:
        return 1.0

    if penultimate and penultimate in _RESOLUTION_TONES:
        return 0.7

    flags.append(
        f"NO_RESOLUTION: tour ends on '{last}' — "
        f"expected hopeful, reflective, or resilient"
    )
    return 0.2


# ── Helpers ────────────────────────────────────────────────────────


def _variance(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return sum((v - mean) ** 2 for v in values) / len(values)


def _empty_result(tones: list[str]) -> dict[str, Any]:
    return {
        "arc_score": 0.0,
        "tone_shift_flags": ["NO_SCENES: spec contains no scenes"],
        "variety_score": 0.0,
        "smoothness_score": 0.0,
        "arc_shape_score": 0.0,
        "closing_score": 0.0,
        "tone_sequence": tones,
        "narrative_arc": None,
    }


# ── Narrative Arc Analysis ────────────────────────────────────────


_HOOK_WORDS = re.compile(
    r"\b(I remember|the first time|that day|everything changed|"
    r"never forget|still hear|still see|haunts|the last time|"
    r"hell|death|killed|murdered|couldn't believe)\b",
    re.IGNORECASE,
)

_PAUSE_TONES = frozenset({"reflection", "loss", "grief"})

_INTENSITY_MAP: dict[str, float] = {
    "despair": 1.0,
    "fear": 0.85,
    "grief": 0.75,
    "loss": 0.6,
    "confusion": 0.5,
    "survival": 0.65,
    "neutral": 0.2,
    "reflection": 0.4,
    "resilience": 0.55,
}


@dataclass
class NarrativeArcReport:
    """Narrative arc quality assessment with actionable suggestions."""

    hook_strength: float = 0.0
    escalation_quality: float = 0.0
    climax_placement: float = 0.0
    resolution_quality: float = 0.0
    pacing_rhythm: float = 0.0
    silence_readiness: float = 0.0
    overall_score: float = 0.0
    suggestions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hook_strength": round(self.hook_strength, 3),
            "escalation_quality": round(self.escalation_quality, 3),
            "climax_placement": round(self.climax_placement, 3),
            "resolution_quality": round(self.resolution_quality, 3),
            "pacing_rhythm": round(self.pacing_rhythm, 3),
            "silence_readiness": round(self.silence_readiness, 3),
            "overall_score": round(self.overall_score, 3),
            "suggestions": self.suggestions,
        }


def analyze_narrative_arc(spec: dict[str, Any]) -> NarrativeArcReport:
    """Deeper analysis of the storytelling quality of a FilmSpec.

    Evaluates six dimensions of narrative arc quality and generates
    actionable suggestions for improving weak areas.
    """
    scenes = spec.get("scenes", [])
    n = len(scenes)
    if n == 0:
        return NarrativeArcReport(suggestions=["No scenes to analyse"])

    tones = [s.get("tone", "neutral") for s in scenes]
    narrations = [s.get("narration", "") for s in scenes]
    durations = [s.get("duration", 10.0) for s in scenes]
    intensities = [_INTENSITY_MAP.get(t, 0.3) for t in tones]

    suggestions: list[str] = []

    hook = _score_hook_strength(scenes, tones, narrations, intensities, suggestions)
    escalation = _score_escalation_quality(intensities, tones, suggestions)
    climax = _score_climax_placement(intensities, tones, n, suggestions)
    resolution = _score_resolution_quality(tones, intensities, narrations, suggestions)
    pacing = _score_pacing_rhythm(durations, intensities, tones, suggestions)
    silence = _score_silence_readiness(tones, intensities, durations, suggestions)

    overall = round(
        hook * 0.20
        + escalation * 0.20
        + climax * 0.15
        + resolution * 0.20
        + pacing * 0.15
        + silence * 0.10,
        3,
    )

    report = NarrativeArcReport(
        hook_strength=round(hook, 3),
        escalation_quality=round(escalation, 3),
        climax_placement=round(climax, 3),
        resolution_quality=round(resolution, 3),
        pacing_rhythm=round(pacing, 3),
        silence_readiness=round(silence, 3),
        overall_score=overall,
        suggestions=suggestions,
    )

    logger.info(
        "Narrative arc: overall=%.3f hook=%.2f escalation=%.2f "
        "climax=%.2f resolution=%.2f pacing=%.2f silence=%.2f, "
        "%d suggestions",
        overall, hook, escalation, climax, resolution, pacing, silence,
        len(suggestions),
    )

    return report


def _score_hook_strength(
    scenes: list[dict],
    tones: list[str],
    narrations: list[str],
    intensities: list[float],
    suggestions: list[str],
) -> float:
    """How compelling is the opening?"""
    if not narrations:
        return 0.0

    score = 0.3
    opening = narrations[0]

    hook_hits = len(_HOOK_WORDS.findall(opening))
    if hook_hits >= 2:
        score += 0.35
    elif hook_hits == 1:
        score += 0.20

    if intensities[0] >= 0.6:
        score += 0.15
    elif intensities[0] <= 0.3:
        score -= 0.1

    if len(opening.split()) >= 20:
        score += 0.1

    if tones[0] not in ("neutral",):
        score += 0.1

    score = max(0.0, min(1.0, score))

    if score < 0.5:
        best_hook_idx = 0
        best_hook_score = 0
        for i, narr in enumerate(narrations[:len(narrations) // 2]):
            hits = len(_HOOK_WORDS.findall(narr))
            if hits > best_hook_score:
                best_hook_score = hits
                best_hook_idx = i
        if best_hook_idx > 0 and best_hook_score > hook_hits:
            suggestions.append(
                f"Consider starting with scene {best_hook_idx} which has a "
                f"stronger opening hook ({best_hook_score} compelling elements "
                f"vs {hook_hits} in current opening)"
            )
        else:
            suggestions.append(
                "The opening lacks a strong hook — consider adding a striking "
                "statement or vivid image to the first scene"
            )

    return score


def _score_escalation_quality(
    intensities: list[float],
    tones: list[str],
    suggestions: list[str],
) -> float:
    """Does tension build properly? Smooth escalation, not random jumps."""
    n = len(intensities)
    if n < 3:
        return 0.7

    peak_idx = intensities.index(max(intensities))
    pre_peak = intensities[:max(peak_idx, 1)]

    ascending_pairs = sum(
        1 for a, b in zip(pre_peak, pre_peak[1:]) if b >= a - 0.1
    )
    total_pre = max(len(pre_peak) - 1, 1)
    ascend_ratio = ascending_pairs / total_pre

    score = 0.3 + ascend_ratio * 0.4

    jumps = sum(
        1 for a, b in zip(intensities, intensities[1:])
        if abs(b - a) > 0.5
    )
    jump_rate = jumps / max(n - 1, 1)
    score -= jump_rate * 0.3

    if max(intensities) - min(intensities) > 0.3:
        score += 0.15

    score = max(0.0, min(1.0, score))

    if score < 0.5:
        jump_scenes = [
            i for i in range(len(intensities) - 1)
            if abs(intensities[i + 1] - intensities[i]) > 0.5
        ]
        if jump_scenes:
            suggestions.append(
                f"Tension jumps abruptly between scenes "
                f"{', '.join(str(s) for s in jump_scenes[:3])} — "
                f"add transitional tones to smooth the escalation"
            )

    return score


def _score_climax_placement(
    intensities: list[float],
    tones: list[str],
    n: int,
    suggestions: list[str],
) -> float:
    """Is the climax well-positioned? Ideal is 60-80% through."""
    if n < 3:
        return 0.7

    peak_idx = intensities.index(max(intensities))
    peak_position = peak_idx / max(n - 1, 1)

    if 0.55 <= peak_position <= 0.80:
        score = 1.0
    elif 0.45 <= peak_position <= 0.90:
        score = 0.7
    elif peak_position < 0.25:
        score = 0.2
        suggestions.append(
            f"The most intense moment (scene {peak_idx}, tone='{tones[peak_idx]}') "
            f"comes too early at {peak_position:.0%} — consider restructuring "
            f"so the climax falls between 60-80% of the film"
        )
    elif peak_position > 0.90:
        score = 0.4
        suggestions.append(
            f"The climax (scene {peak_idx}) is at {peak_position:.0%} — "
            f"this leaves no room for resolution and reflection"
        )
    else:
        score = 0.5

    return score


def _score_resolution_quality(
    tones: list[str],
    intensities: list[float],
    narrations: list[str],
    suggestions: list[str],
) -> float:
    """Does the ending provide closure?"""
    n = len(tones)
    if n < 2:
        return 0.5

    score = 0.3
    final_quarter = tones[max(0, n - n // 4):]

    resolution_count = sum(1 for t in final_quarter if t in _RESOLUTION_TONES)
    if resolution_count > 0:
        score += 0.3 * (resolution_count / len(final_quarter))

    if tones[-1] in _RESOLUTION_TONES:
        score += 0.2

    peak_idx = intensities.index(max(intensities))
    post_peak = intensities[peak_idx:]
    if len(post_peak) >= 2 and post_peak[-1] < post_peak[0]:
        score += 0.15

    last_narr = narrations[-1].lower() if narrations else ""
    resolution_markers = re.compile(
        r"\b(remember|legacy|never forget|grateful|hope|believe|learn|"
        r"survived|survivor|human|looking back)\b",
        re.IGNORECASE,
    )
    if resolution_markers.search(last_narr):
        score += 0.1

    score = max(0.0, min(1.0, score))

    if score < 0.5:
        suggestions.append(
            f"The ending (tone='{tones[-1]}') lacks emotional resolution — "
            f"consider closing with a reflective or resilient scene"
        )

    return score


def _score_pacing_rhythm(
    durations: list[float],
    intensities: list[float],
    tones: list[str],
    suggestions: list[str],
) -> float:
    """Does pacing vary appropriately? Mix of fast/slow scenes."""
    n = len(durations)
    if n < 3:
        return 0.7

    dur_var = _variance(durations)
    dur_mean = sum(durations) / n

    score = 0.4

    cv = (dur_var ** 0.5) / max(dur_mean, 1)
    if 0.2 <= cv <= 1.0:
        score += 0.25
    elif cv > 1.0:
        score += 0.15
    elif cv < 0.1:
        score -= 0.1

    int_var = _variance(intensities)
    if int_var > 0.03:
        score += 0.2
    elif int_var < 0.005:
        score -= 0.1

    tone_changes = sum(1 for a, b in zip(tones, tones[1:]) if a != b)
    change_rate = tone_changes / max(n - 1, 1)
    if 0.3 <= change_rate <= 0.8:
        score += 0.15
    elif change_rate < 0.15:
        score -= 0.1

    score = max(0.0, min(1.0, score))

    if score < 0.5:
        if cv < 0.1:
            suggestions.append(
                "Scene durations are nearly identical — vary pacing by "
                "making reflective scenes longer and intense scenes shorter"
            )
        if int_var < 0.005:
            suggestions.append(
                "Emotional intensity is flat across scenes — the film "
                "needs peaks and valleys to hold the viewer's attention"
            )

    return score


def _score_silence_readiness(
    tones: list[str],
    intensities: list[float],
    durations: list[float],
    suggestions: list[str],
) -> float:
    """Are there natural pause points for reflection?"""
    n = len(tones)
    if n < 3:
        return 0.7

    score = 0.3

    pause_candidates: list[int] = []
    for i in range(1, n):
        if tones[i] in _PAUSE_TONES and intensities[i] < intensities[i - 1]:
            pause_candidates.append(i)
            score += 0.15

    tone_transitions = [
        i for i in range(1, n)
        if tones[i] != tones[i - 1] and
        abs(_TONE_VALENCE.get(tones[i], 0) - _TONE_VALENCE.get(tones[i - 1], 0)) > 0.3
    ]
    if tone_transitions:
        score += 0.1 * min(len(tone_transitions), 3) / 3

    high_intensity = [i for i, v in enumerate(intensities) if v >= 0.7]
    for idx in high_intensity:
        if idx + 1 < n and intensities[idx + 1] < intensities[idx] - 0.15:
            score += 0.1

    score = max(0.0, min(1.0, score))

    if score < 0.5:
        intense_scenes = [i for i, v in enumerate(intensities) if v >= 0.7]
        if intense_scenes:
            suggestions.append(
                f"Add longer pauses after scene(s) "
                f"{', '.join(str(s) for s in intense_scenes[:3])} "
                f"to let emotional moments breathe"
            )
        else:
            suggestions.append(
                "No natural pause points detected — consider adding "
                "reflective transitions between emotional states"
            )

    return score
