"""
Scene Duration Planner — estimates natural narration timing.

Computes per-scene durations from narration word count, punctuation-
driven micro-pauses, and tone-aware speech rate.  Also assigns an
inter-scene pause that follows pacing rules, with breathing room
after emotional peaks and intentional silence moments.

Rules:
  - Tone-specific WPM rates (grief=130, fear=160, despair=120, etc.)
    override the flat baseline when no ``tone_parameters`` is present.
  - Punctuation micro-pauses: periods, ellipses, em-dashes, commas add
    natural breathing room — but never dramatic long pauses.
  - Breathing room: extra pauses after high-intensity scenes (2–5s)
    and between tonal shifts (0.5–1.5s).
  - Silence moments: at least 2 per film — intentional 3–5s holds
    after the most emotionally intense scene and loss scenes.
  - Target duration: optional parameter to stretch/compress pauses.

Usage::

    from app.agents.duration_planner import DurationPlanner

    planner = DurationPlanner()
    result = planner.plan(scenes=spec["scenes"])
    for entry in result["durations"]:
        print(entry["scene_id"], entry["estimated_duration_seconds"])

    # With target duration
    result = planner.plan(scenes=spec["scenes"], target_duration_seconds=300)
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────

_BASELINE_WPM = 150.0
_MIN_WPM = 110.0
_MAX_WPM = 170.0

_MIN_SCENE_DURATION = 3.0
_MAX_SCENE_DURATION = 60.0

_MIN_PAUSE_AFTER = 0.5
_MAX_PAUSE_AFTER = 5.0

_MAX_MICRO_PAUSE = 1.5
_MICRO_PAUSE_BUDGET_RATIO = 0.20

# ── Tone-specific WPM rates ──────────────────────────────────────

_TONE_WPM: dict[str, float] = {
    "grief":      130.0,
    "fear":       160.0,
    "despair":    120.0,
    "confusion":  140.0,
    "survival":   145.0,
    "resilience": 145.0,
    "reflection": 135.0,
    "loss":       130.0,
    "neutral":    150.0,
}

# ── Tone intensity estimates (for breathing-room logic) ──────────

_TONE_INTENSITY: dict[str, float] = {
    "despair":    0.90,
    "grief":      0.80,
    "fear":       0.75,
    "loss":       0.70,
    "confusion":  0.45,
    "survival":   0.55,
    "resilience": 0.60,
    "reflection": 0.40,
    "neutral":    0.30,
}

_BREATHING_THRESHOLD = 0.7
_BREATHING_PAUSE_MIN = 2.0
_BREATHING_PAUSE_MAX = 4.0
_CLIMAX_BREATHING_MIN = 3.0
_CLIMAX_BREATHING_MAX = 5.0
_SAME_TONE_PAUSE = 0.5
_DIFF_TONE_PAUSE = 1.5

_SILENCE_HOLD_MIN = 3.0
_SILENCE_HOLD_MAX = 5.0
_MIN_SILENCE_MOMENTS = 2

# ── Hybrid scene-type timing constants ───────────────────────────

_ILLUSTRATION_HOLD_DESCRIPTIVE = 2.0
_ILLUSTRATION_HOLD_ACTION = 1.0
_COMPOSITE_EXTRA = 0.5
_PHOTO_EXTRA = 3.0
_PHOTO_MIN_DURATION = 5.0
_TALKING_HEAD_PAUSE_AFTER = 0.5

_HYBRID_TARGET_RATIO = (0.30, 0.40)
_RHYTHM_SIMILAR_THRESHOLD = 3.0
_RHYTHM_MAX_CONSECUTIVE_SIMILAR = 3

# ── Punctuation pause values (seconds) ────────────────────────────

_PUNCT_PAUSES: dict[str, float] = {
    ".":   0.4,
    "!":   0.4,
    "?":   0.5,
    "...": 0.8,
    "…":   0.8,
    "—":   0.5,
    "--":  0.5,
    ";":   0.3,
    ":":   0.3,
    ",":   0.15,
}

# ── Tone transition costs for inter-scene pause scaling ───────────
# Higher cost = longer pause between scenes to let the shift land.

_TONE_VALENCE: dict[str, float] = {
    "despair":    -0.9,
    "grief":      -0.7,
    "fear":       -0.5,
    "loss":       -0.4,
    "confusion":  -0.2,
    "neutral":     0.0,
    "survival":    0.3,
    "reflection":  0.5,
    "resilience":  0.8,
    "somber":     -0.6,
    "hopeful":     0.6,
    "reflective":  0.5,
    "urgent":     -0.3,
    "resilient":   0.7,
}


def _tone_distance(tone_a: str, tone_b: str) -> float:
    """Absolute valence distance between two tones (0.0–1.7)."""
    va = _TONE_VALENCE.get(tone_a, 0.0)
    vb = _TONE_VALENCE.get(tone_b, 0.0)
    return abs(va - vb)


class DurationPlanner:
    """Estimates natural scene durations from narration text and tone."""

    def __init__(
        self,
        *,
        baseline_wpm: float = _BASELINE_WPM,
    ) -> None:
        self._baseline_wpm = max(_MIN_WPM, min(_MAX_WPM, baseline_wpm))

    def plan(
        self,
        *,
        scenes: list[dict[str, Any]],
        target_duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Plan durations for all scenes.

        Args:
            scenes: Scene dicts from a FilmSpec.
            target_duration_seconds: Optional target total length.
                If narration is shorter, extra pause time is distributed
                proportionally. If longer, pauses are minimized.

        Returns::

            {
                "durations": [
                    {
                        "scene_id": "scene_01",
                        "estimated_duration_seconds": 12.4,
                        "pause_after_seconds": 2.0,
                        "breathing_pause_seconds": 3.0,
                        "intentional_silence_seconds": 0.0,
                        "word_count": 28,
                        "effective_wpm": 130.0,
                        "micro_pause_seconds": 1.6
                    },
                    ...
                ],
                "total_narration_seconds": 98.2,
                "total_pause_seconds": 14.0,
                "total_duration_seconds": 112.2,
                "scene_count": 8,
                "silence_moment_count": 2,
                "target_duration_seconds": null
            }
        """
        n = len(scenes)
        durations: list[dict[str, Any]] = []
        total_narration = 0.0

        scene_intensities: list[float] = []

        for i, scene in enumerate(scenes):
            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i:02d}"))
            narration = scene.get("narration", "")
            tone = scene.get("tone", "neutral")

            effective_wpm = self._resolve_wpm(scene, tone)
            intensity = self._get_intensity(scene, tone)
            scene_intensities.append(intensity)

            word_count = len(narration.split()) if narration else 0
            speech_seconds = (word_count / effective_wpm) * 60.0 if word_count else 0.0

            micro_pause = self._compute_micro_pauses(narration, speech_seconds)
            raw_duration = speech_seconds + micro_pause
            estimated = round(
                max(_MIN_SCENE_DURATION, min(_MAX_SCENE_DURATION, raw_duration)),
                2,
            )

            total_narration += estimated

            durations.append({
                "scene_id": scene_id,
                "estimated_duration_seconds": estimated,
                "pause_after_seconds": 0.0,
                "breathing_pause_seconds": 0.0,
                "intentional_silence_seconds": 0.0,
                "word_count": word_count,
                "effective_wpm": round(effective_wpm, 1),
                "micro_pause_seconds": round(micro_pause, 2),
            })

        self._apply_breathing_room(scenes, durations, scene_intensities)
        self._apply_silence_moments(scenes, durations, scene_intensities)

        if target_duration_seconds is not None:
            self._apply_target_duration(
                durations, total_narration, target_duration_seconds,
            )

        total_pause = sum(
            d["pause_after_seconds"]
            + d["breathing_pause_seconds"]
            + d["intentional_silence_seconds"]
            for d in durations
        )
        total = round(total_narration + total_pause, 2)
        silence_count = sum(
            1 for d in durations if d["intentional_silence_seconds"] > 0
        )

        logger.info(
            "DurationPlanner: %d scenes, narration=%.1fs, pauses=%.1fs, "
            "total=%.1fs, silences=%d",
            len(durations), total_narration, total_pause, total, silence_count,
        )

        return {
            "durations": durations,
            "total_narration_seconds": round(total_narration, 2),
            "total_pause_seconds": round(total_pause, 2),
            "total_duration_seconds": total,
            "scene_count": len(durations),
            "silence_moment_count": silence_count,
            "target_duration_seconds": target_duration_seconds,
        }

    def plan_and_apply(
        self,
        *,
        spec: dict[str, Any],
        target_duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Plan durations and write them back into the spec's scenes.

        Updates each scene's ``duration`` field with the estimated value
        and stores the full plan under ``spec["duration_plan"]``.

        Returns the mutated spec.
        """
        scenes = spec.get("scenes", [])
        result = self.plan(
            scenes=scenes,
            target_duration_seconds=target_duration_seconds,
        )

        by_id = {d["scene_id"]: d for d in result["durations"]}

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            planned = by_id.get(scene_id)
            if planned:
                scene["duration"] = planned["estimated_duration_seconds"]
                scene["pause_after_seconds"] = planned["pause_after_seconds"]
                scene["breathing_pause_seconds"] = planned["breathing_pause_seconds"]
                scene["intentional_silence_seconds"] = planned["intentional_silence_seconds"]

        spec["duration_plan"] = result
        return spec

    def plan_hybrid(
        self,
        *,
        scenes: list[dict[str, Any]],
        target_duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Hybrid-aware duration planning that accounts for scene_type.

        - talking_head: exact audio length + 0.5s pause
        - animated: audio + illustration_hold_s (1-2s)
        - composite: audio + 0.5s transition buffer
        - photo: audio + 3.0s contemplation (min 5.0s total)
        """
        base_result = self.plan(
            scenes=scenes,
            target_duration_seconds=target_duration_seconds,
        )

        for i, scene in enumerate(scenes):
            if i >= len(base_result["durations"]):
                break

            entry = base_result["durations"][i]
            scene_type = scene.get("scene_type", "talking_head")
            base_dur = entry["estimated_duration_seconds"]

            if scene_type == "talking_head":
                audio_dur = scene.get("audio_duration_s", base_dur)
                entry["estimated_duration_seconds"] = round(audio_dur, 2)
                entry["planned_duration_s"] = round(audio_dur, 2)
                entry["pause_after_seconds"] = _TALKING_HEAD_PAUSE_AFTER
                entry["illustration_hold_s"] = 0.0
                entry["contemplation_time_s"] = 0.0

            elif scene_type == "animated":
                narration = scene.get("narration", "")
                is_action = any(
                    w in narration.lower()
                    for w in ("ran", "fled", "escaped", "rushed", "grabbed")
                )
                hold = _ILLUSTRATION_HOLD_ACTION if is_action else _ILLUSTRATION_HOLD_DESCRIPTIVE
                planned = round(base_dur + hold, 2)
                entry["estimated_duration_seconds"] = planned
                entry["planned_duration_s"] = planned
                entry["illustration_hold_s"] = hold
                entry["contemplation_time_s"] = 0.0

            elif scene_type == "composite":
                planned = round(base_dur + _COMPOSITE_EXTRA, 2)
                entry["estimated_duration_seconds"] = planned
                entry["planned_duration_s"] = planned
                entry["illustration_hold_s"] = 0.0
                entry["contemplation_time_s"] = 0.0

            elif scene_type == "photo":
                planned = round(max(_PHOTO_MIN_DURATION, base_dur + _PHOTO_EXTRA), 2)
                entry["estimated_duration_seconds"] = planned
                entry["planned_duration_s"] = planned
                entry["illustration_hold_s"] = 0.0
                entry["contemplation_time_s"] = _PHOTO_EXTRA

            else:
                entry["planned_duration_s"] = base_dur
                entry["illustration_hold_s"] = 0.0
                entry["contemplation_time_s"] = 0.0

        rhythm_flags = self._check_rhythm_pattern(base_result["durations"])
        base_result["rhythm_flags"] = rhythm_flags

        total_dur = sum(d["estimated_duration_seconds"] for d in base_result["durations"])
        base_result["total_duration_seconds"] = round(total_dur, 2)

        logger.info(
            "DurationPlanner (hybrid): %d scenes, total=%.1fs, rhythm_issues=%d",
            len(base_result["durations"]), total_dur, len(rhythm_flags),
        )

        return base_result

    def plan_hybrid_and_apply(
        self,
        *,
        spec: dict[str, Any],
        target_duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Plan hybrid durations and write them back into the spec."""
        scenes = spec.get("scenes", [])
        result = self.plan_hybrid(
            scenes=scenes,
            target_duration_seconds=target_duration_seconds,
        )

        by_id = {d["scene_id"]: d for d in result["durations"]}
        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            planned = by_id.get(scene_id)
            if planned:
                scene["duration"] = planned["estimated_duration_seconds"]
                scene["planned_duration_s"] = planned.get("planned_duration_s", planned["estimated_duration_seconds"])
                scene["illustration_hold_s"] = planned.get("illustration_hold_s", 0.0)
                scene["contemplation_time_s"] = planned.get("contemplation_time_s", 0.0)
                scene["pause_after_seconds"] = planned["pause_after_seconds"]

        spec["duration_plan"] = result
        return spec

    @staticmethod
    def _check_rhythm_pattern(
        durations: list[dict[str, Any]],
    ) -> list[str]:
        """Flag if >3 consecutive scenes have similar duration (±3s)."""
        flags: list[str] = []
        if len(durations) < 4:
            return flags

        run_start = 0
        for i in range(1, len(durations)):
            prev_dur = durations[i - 1]["estimated_duration_seconds"]
            curr_dur = durations[i]["estimated_duration_seconds"]
            if abs(prev_dur - curr_dur) > _RHYTHM_SIMILAR_THRESHOLD:
                run_length = i - run_start
                if run_length > _RHYTHM_MAX_CONSECUTIVE_SIMILAR:
                    flags.append(
                        f"MONOTONOUS_RHYTHM: scenes {run_start}-{i - 1} have "
                        f"similar duration ({run_length} consecutive)"
                    )
                run_start = i

        run_length = len(durations) - run_start
        if run_length > _RHYTHM_MAX_CONSECUTIVE_SIMILAR:
            flags.append(
                f"MONOTONOUS_RHYTHM: scenes {run_start}-{len(durations) - 1} "
                f"have similar duration ({run_length} consecutive)"
            )

        return flags

    # ── WPM resolution ──────────────────────────────────────────

    def _resolve_wpm(self, scene: dict[str, Any], tone: str) -> float:
        """Resolve effective WPM from tone_parameters or tone-specific table.

        Priority: tone_parameters.speech_rate multiplier > _TONE_WPM > baseline.
        """
        tp = scene.get("tone_parameters")
        if isinstance(tp, dict):
            rate = tp.get("speech_rate")
            if isinstance(rate, (int, float)) and 0.5 <= rate <= 2.0:
                wpm = self._baseline_wpm * float(rate)
                return max(_MIN_WPM, min(_MAX_WPM, wpm))

        return _TONE_WPM.get(tone, self._baseline_wpm)

    # ── Intensity resolution ──────────────────────────────────────

    @staticmethod
    def _get_intensity(scene: dict[str, Any], tone: str) -> float:
        """Get emotional intensity from tone_parameters or tone estimate."""
        tp = scene.get("tone_parameters")
        if isinstance(tp, dict):
            intensity = tp.get("intensity_scale", {})
            if isinstance(intensity, dict):
                baseline = intensity.get("baseline")
                if isinstance(baseline, (int, float)):
                    return float(baseline)
        return _TONE_INTENSITY.get(tone, 0.3)

    # ── Micro-pause computation ───────────────────────────────────

    @staticmethod
    def _compute_micro_pauses(
        narration: str,
        speech_seconds: float,
    ) -> float:
        """Sum punctuation-driven micro-pauses, capped to avoid drama."""
        if not narration:
            return 0.0

        total = 0.0

        for pattern, pause in sorted(
            _PUNCT_PAUSES.items(), key=lambda kv: -len(kv[0]),
        ):
            count = narration.count(pattern)
            if pattern in (".", "!", "?"):
                count = max(0, count - narration.count("...") - narration.count("…"))
            for _ in range(count):
                capped = min(pause, _MAX_MICRO_PAUSE)
                total += capped

        budget = speech_seconds * _MICRO_PAUSE_BUDGET_RATIO
        return min(total, max(budget, 0.5))

    # ── Breathing room ────────────────────────────────────────────

    @staticmethod
    def _apply_breathing_room(
        scenes: list[dict[str, Any]],
        durations: list[dict[str, Any]],
        intensities: list[float],
    ) -> None:
        """Add breathing pauses after high-intensity scenes and tone transitions.

        - intensity > 0.7: 2-4s breathing pause
        - Climax (highest intensity): 3-5s breathing pause
        - Same tone consecutive: 0.5s inter-scene pause
        - Different tone consecutive: 1.5s inter-scene pause
        """
        n = len(scenes)
        if n == 0:
            return

        climax_idx = max(range(n), key=lambda i: intensities[i])

        for i in range(n):
            is_last = (i == n - 1)
            tone = scenes[i].get("tone", "neutral")
            intensity = intensities[i]

            if is_last:
                durations[i]["pause_after_seconds"] = 0.0
                durations[i]["breathing_pause_seconds"] = 0.0
                continue

            next_tone = scenes[i + 1].get("tone", "neutral")

            if tone == next_tone:
                pause_after = _SAME_TONE_PAUSE
            else:
                pause_after = _DIFF_TONE_PAUSE
            durations[i]["pause_after_seconds"] = round(pause_after, 2)

            breathing = 0.0
            if i == climax_idx:
                t = min((intensity - _BREATHING_THRESHOLD) / 0.3, 1.0)
                t = max(t, 0.5)
                breathing = _CLIMAX_BREATHING_MIN + t * (
                    _CLIMAX_BREATHING_MAX - _CLIMAX_BREATHING_MIN
                )
            elif intensity > _BREATHING_THRESHOLD:
                t = (intensity - _BREATHING_THRESHOLD) / (1.0 - _BREATHING_THRESHOLD)
                breathing = _BREATHING_PAUSE_MIN + t * (
                    _BREATHING_PAUSE_MAX - _BREATHING_PAUSE_MIN
                )
            durations[i]["breathing_pause_seconds"] = round(breathing, 2)

    # ── Silence moments ───────────────────────────────────────────

    @staticmethod
    def _apply_silence_moments(
        scenes: list[dict[str, Any]],
        durations: list[dict[str, Any]],
        intensities: list[float],
    ) -> None:
        """Add intentional silence holds (3-5s image-only) after key scenes.

        Places silence after:
          1. The most emotionally intense scene
          2. Any scene about loss (tone == "loss")
        Ensures at least _MIN_SILENCE_MOMENTS silences.
        """
        n = len(scenes)
        if n == 0:
            return

        silence_indices: set[int] = set()

        climax_idx = max(range(n), key=lambda i: intensities[i])
        silence_indices.add(climax_idx)

        for i, scene in enumerate(scenes):
            if scene.get("tone", "") == "loss":
                silence_indices.add(i)

        if len(silence_indices) < _MIN_SILENCE_MOMENTS:
            ranked = sorted(range(n), key=lambda i: intensities[i], reverse=True)
            for idx in ranked:
                if idx not in silence_indices:
                    silence_indices.add(idx)
                if len(silence_indices) >= _MIN_SILENCE_MOMENTS:
                    break

        for idx in silence_indices:
            intensity = intensities[idx]
            t = min(intensity, 1.0)
            hold = _SILENCE_HOLD_MIN + t * (_SILENCE_HOLD_MAX - _SILENCE_HOLD_MIN)
            durations[idx]["intentional_silence_seconds"] = round(hold, 2)

    # ── Target duration adjustment ────────────────────────────────

    @staticmethod
    def _apply_target_duration(
        durations: list[dict[str, Any]],
        total_narration: float,
        target: float,
    ) -> None:
        """Scale pauses to approximate the target total duration.

        If narration < target, extra time is distributed proportionally
        across all pause types. If narration > target, pauses are
        minimized but narration is never truncated.
        """
        current_pause = sum(
            d["pause_after_seconds"]
            + d["breathing_pause_seconds"]
            + d["intentional_silence_seconds"]
            for d in durations
        )
        current_total = total_narration + current_pause
        needed_pause = target - total_narration

        if needed_pause <= 0:
            logger.warning(
                "DurationPlanner: narration (%.1fs) exceeds target (%.1fs) — "
                "minimizing pauses",
                total_narration, target,
            )
            for d in durations:
                d["pause_after_seconds"] = max(0.3, d["pause_after_seconds"] * 0.3)
                d["breathing_pause_seconds"] = max(0.0, d["breathing_pause_seconds"] * 0.3)
            return

        if current_pause <= 0:
            return

        scale = needed_pause / current_pause

        for d in durations:
            d["pause_after_seconds"] = round(
                d["pause_after_seconds"] * scale, 2,
            )
            d["breathing_pause_seconds"] = round(
                d["breathing_pause_seconds"] * scale, 2,
            )
            d["intentional_silence_seconds"] = round(
                d["intentional_silence_seconds"] * scale, 2,
            )

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate duration plan output. Returns list of issues (empty = ok).

        Checks:
          - No scene shorter than 3 seconds
          - No scene longer than 60 seconds
          - Total pause time doesn't exceed 30% of total duration
          - At least 1 intentional silence moment exists
        """
        issues: list[str] = []
        durations = result.get("durations", [])

        if not durations:
            issues.append("NO_DURATIONS: planner produced zero entries")
            return issues

        for d in durations:
            sid = d.get("scene_id", "unknown")
            est = d.get("estimated_duration_seconds", 0)

            if est < _MIN_SCENE_DURATION:
                issues.append(
                    f"TOO_SHORT: {sid} duration={est:.2f}s "
                    f"(min={_MIN_SCENE_DURATION}s)"
                )

            if est > _MAX_SCENE_DURATION:
                issues.append(
                    f"TOO_LONG: {sid} duration={est:.2f}s "
                    f"(max={_MAX_SCENE_DURATION}s)"
                )

            wc = d.get("word_count", 0)
            if wc == 0 and est > _MIN_SCENE_DURATION:
                issues.append(
                    f"EMPTY_NARRATION_LONG: {sid} has 0 words but "
                    f"duration={est:.2f}s"
                )

        total_duration = result.get("total_duration_seconds", 0)
        total_pause = result.get("total_pause_seconds", 0)

        if total_duration > 900:
            issues.append(
                f"TOTAL_TOO_LONG: {total_duration:.1f}s exceeds 15-minute cap"
            )

        if total_duration > 0 and total_pause / total_duration > 0.30:
            issues.append(
                f"EXCESSIVE_TOTAL_PAUSE: pause ratio "
                f"{total_pause / total_duration:.1%} exceeds 30% of total"
            )

        silence_count = result.get("silence_moment_count", 0)
        if silence_count < 1:
            issues.append(
                "NO_SILENCE_MOMENTS: at least 1 intentional silence "
                "moment is required for testimony films"
            )

        return issues
