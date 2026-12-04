"""
Tone Mapping Agent — maps scene emotional tone to voice parameters.

Each scene in a FilmSpec has a ``tone`` label (somber, hopeful, etc.).
This agent resolves that label into a detailed voice configuration
that the TTS engine consumes:

  - **speech_rate**          — words-per-second multiplier (0.5–2.0)
  - **pitch_range**          — ``{base, variance}`` semitone model
  - **pause_distribution**   — per-punctuation pause durations
  - **breath_control**       — breath frequency, depth, audibility
  - **intensity_scale**      — ``{baseline, peak, attack}`` model
  - **background_music**     — suggested underscore description

The mapping is loaded from ``config/tone_mapping.yaml`` when available,
with hardcoded defaults as a fallback.  The agent can map an entire
FilmSpec in one call, annotating every scene with its resolved config.

Position-aware mapping (``map_filmspec_with_position``) adjusts
parameters based on where a scene falls in the overall arc:
opening → building → climax → closing.

Usage::

    from app.agents.tone_mapper import ToneMappingAgent

    mapper = ToneMappingAgent()

    params = mapper.map_tone("somber")
    print(params.to_dict())

    spec = mapper.map_filmspec(spec)           # static mapping
    spec = mapper.map_filmspec_with_position(spec)  # position-aware
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

_TONE_MAPPING_PATH = (
    Path(__file__).resolve().parent.parent.parent / "config" / "tone_mapping.yaml"
)

# ── Voice assignment per tone (canonical 9-tone enum, matches schema.json) ──

_TONE_VOICES: dict[str, str] = {
    "grief": "onyx",
    "fear": "echo",
    "despair": "onyx",
    "confusion": "fable",
    "survival": "nova",
    "resilience": "nova",
    "reflection": "shimmer",
    "loss": "onyx",
    "neutral": "alloy",
}

# ── Hardcoded defaults (canonical 9-tone enum, matches schema.json) ──

_DEFAULTS: dict[str, dict[str, Any]] = {
    "grief": {
        "speech_rate": 0.80,
        "pitch_range": {"base": -2, "variance": 1},
        "pause_distribution": {
            "sentence_end": 1.8,
            "clause_break": 0.9,
            "emphasis_before": 0.5,
            "breath_after": 0.6,
        },
        "breath_control": {
            "frequency": 2,
            "depth": "deep",
            "audible": True,
        },
        "intensity_scale": {
            "baseline": 0.75,
            "peak": 0.95,
            "attack": "gradual",
        },
    },
    "fear": {
        "speech_rate": 1.10,
        "pitch_range": {"base": 1, "variance": 3},
        "pause_distribution": {
            "sentence_end": 0.6,
            "clause_break": 0.3,
            "emphasis_before": 0.2,
            "breath_after": 0.2,
        },
        "breath_control": {
            "frequency": 4,
            "depth": "shallow",
            "audible": False,
        },
        "intensity_scale": {
            "baseline": 0.8,
            "peak": 1.0,
            "attack": "sudden",
        },
    },
    "despair": {
        "speech_rate": 0.75,
        "pitch_range": {"base": -3, "variance": 1},
        "pause_distribution": {
            "sentence_end": 2.0,
            "clause_break": 1.0,
            "emphasis_before": 0.5,
            "breath_after": 0.7,
        },
        "breath_control": {
            "frequency": 2,
            "depth": "deep",
            "audible": True,
        },
        "intensity_scale": {
            "baseline": 0.8,
            "peak": 0.95,
            "attack": "gradual",
        },
    },
    "confusion": {
        "speech_rate": 0.95,
        "pitch_range": {"base": 0, "variance": 3},
        "pause_distribution": {
            "sentence_end": 1.0,
            "clause_break": 0.6,
            "emphasis_before": 0.4,
            "breath_after": 0.3,
        },
        "breath_control": {
            "frequency": 3,
            "depth": "normal",
            "audible": False,
        },
        "intensity_scale": {
            "baseline": 0.5,
            "peak": 0.75,
            "attack": "steady",
        },
    },
    "survival": {
        "speech_rate": 0.95,
        "pitch_range": {"base": 0, "variance": 2},
        "pause_distribution": {
            "sentence_end": 1.1,
            "clause_break": 0.5,
            "emphasis_before": 0.3,
            "breath_after": 0.3,
        },
        "breath_control": {
            "frequency": 3,
            "depth": "normal",
            "audible": False,
        },
        "intensity_scale": {
            "baseline": 0.6,
            "peak": 0.85,
            "attack": "steady",
        },
    },
    "resilience": {
        "speech_rate": 0.95,
        "pitch_range": {"base": 0, "variance": 2},
        "pause_distribution": {
            "sentence_end": 1.1,
            "clause_break": 0.5,
            "emphasis_before": 0.3,
            "breath_after": 0.3,
        },
        "breath_control": {
            "frequency": 3,
            "depth": "normal",
            "audible": False,
        },
        "intensity_scale": {
            "baseline": 0.65,
            "peak": 0.9,
            "attack": "steady",
        },
    },
    "reflection": {
        "speech_rate": 0.90,
        "pitch_range": {"base": -1, "variance": 1},
        "pause_distribution": {
            "sentence_end": 1.4,
            "clause_break": 0.7,
            "emphasis_before": 0.5,
            "breath_after": 0.4,
        },
        "breath_control": {
            "frequency": 2,
            "depth": "normal",
            "audible": True,
        },
        "intensity_scale": {
            "baseline": 0.5,
            "peak": 0.75,
            "attack": "steady",
        },
    },
    "loss": {
        "speech_rate": 0.85,
        "pitch_range": {"base": -2, "variance": 1},
        "pause_distribution": {
            "sentence_end": 1.5,
            "clause_break": 0.8,
            "emphasis_before": 0.4,
            "breath_after": 0.5,
        },
        "breath_control": {
            "frequency": 2,
            "depth": "deep",
            "audible": True,
        },
        "intensity_scale": {
            "baseline": 0.7,
            "peak": 0.90,
            "attack": "gradual",
        },
    },
    "neutral": {
        "speech_rate": 1.0,
        "pitch_range": {"base": 0, "variance": 1},
        "pause_distribution": {
            "sentence_end": 1.2,
            "clause_break": 0.5,
            "emphasis_before": 0.2,
            "breath_after": 0.3,
        },
        "breath_control": {
            "frequency": 3,
            "depth": "normal",
            "audible": False,
        },
        "intensity_scale": {
            "baseline": 0.4,
            "peak": 0.6,
            "attack": "steady",
        },
    },
}

_FALLBACK = _DEFAULTS["neutral"]

# ── Background music suggestions ─────────────────────────────────

_BACKGROUND_MUSIC: dict[str, str] = {
    "grief": "soft cello drone, pp",
    "fear": "low dissonant strings, tremolo",
    "despair": "single sustained bass note",
    "confusion": "atonal piano fragments",
    "survival": "slow rhythmic pulse, muted percussion",
    "resilience": "warm string chord, gradual crescendo",
    "reflection": "solo piano, sparse notes",
    "loss": "fading reverb, empty space",
    "neutral": "silence or very faint room tone",
}

# ── Position arc segments ────────────────────────────────────────

_POSITION_LABELS = ("opening", "building", "climax", "closing")

_POSITION_BOUNDARIES = {
    "opening":  (0.0, 0.20),
    "building": (0.20, 0.60),
    "climax":   (0.60, 0.80),
    "closing":  (0.80, 1.01),
}

_CONTRAST_RATE_VARIANCE = 0.03

# ── Tone valence for transition mood computation ─────────────────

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
}

# ── Ambient audio selection per tone ─────────────────────────────

_AMBIENT_AUDIO: dict[str, dict[str, Any]] = {
    "grief":      {"track": "low_cello_drone", "description": "low cello drone, very quiet", "volume": 0.05},
    "fear":       {"track": "tense_strings", "description": "tense strings, slightly louder", "volume": 0.10},
    "despair":    {"track": "low_cello_drone", "description": "deep bass drone", "volume": 0.05},
    "confusion":  {"track": "room_tone", "description": "minimal room tone", "volume": 0.08},
    "survival":   {"track": "soft_piano", "description": "soft piano, medium", "volume": 0.10},
    "resilience": {"track": "soft_piano", "description": "soft piano, medium", "volume": 0.10},
    "reflection": {"track": "warm_strings", "description": "warm strings, gentle swell", "volume": 0.12},
    "loss":       {"track": "low_cello_drone", "description": "low cello drone, very quiet", "volume": 0.05},
    "neutral":    {"track": "room_tone", "description": "minimal room tone only", "volume": 0.03},
}

# ── Transition mood types ────────────────────────────────────────

_TRANSITION_MOODS = {
    "rising":   {"hold_seconds": 0.3, "description": "previous darker, this lighter"},
    "falling":  {"hold_seconds": 0.8, "description": "previous lighter, this darker"},
    "steady":   {"hold_seconds": 0.5, "description": "same emotional register"},
    "contrast": {"hold_seconds": 1.0, "description": "sharp emotional shift"},
}

_TRANSITION_MOOD_CONTRAST_THRESHOLD = 0.8
_TRANSITION_MOOD_CHANGE_THRESHOLD = 0.1


# ── Data classes ──────────────────────────────────────────────────

@dataclass(frozen=True)
class PitchRange:
    base: int
    variance: int

    def to_dict(self) -> dict[str, int]:
        return {"base": self.base, "variance": self.variance}


@dataclass(frozen=True)
class PauseDistribution:
    sentence_end: float
    clause_break: float
    emphasis_before: float
    breath_after: float

    def to_dict(self) -> dict[str, float]:
        return {
            "sentence_end": self.sentence_end,
            "clause_break": self.clause_break,
            "emphasis_before": self.emphasis_before,
            "breath_after": self.breath_after,
        }


@dataclass(frozen=True)
class BreathControl:
    frequency: int
    depth: str
    audible: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "frequency": self.frequency,
            "depth": self.depth,
            "audible": self.audible,
        }


@dataclass(frozen=True)
class IntensityScale:
    baseline: float
    peak: float
    attack: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline,
            "peak": self.peak,
            "attack": self.attack,
        }


@dataclass(frozen=True)
class ToneParameters:
    """Full resolved voice configuration for a single scene."""

    speech_rate: float
    pitch_range: PitchRange
    pause_distribution: PauseDistribution
    breath_control: BreathControl
    intensity_scale: IntensityScale
    voice: str
    tone: str
    background_music: str = ""
    position_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "speech_rate": self.speech_rate,
            "pitch_range": self.pitch_range.to_dict(),
            "pause_distribution": self.pause_distribution.to_dict(),
            "breath_control": self.breath_control.to_dict(),
            "intensity_scale": self.intensity_scale.to_dict(),
            "voice": self.voice,
            "tone": self.tone,
            "background_music": self.background_music,
        }
        if self.position_label:
            d["position_label"] = self.position_label
        return d

    @property
    def voice_speed(self) -> float:
        """Backward-compat alias for TTS consumers expecting voice_speed."""
        return self.speech_rate

    @property
    def emotional_intensity(self) -> float:
        """Backward-compat alias returning baseline intensity."""
        return self.intensity_scale.baseline


class ToneMappingAgent:
    """Maps scene tone labels to detailed voice parameters."""

    def __init__(self, config_path: Path | None = None) -> None:
        self._config_path = config_path or _TONE_MAPPING_PATH
        self._yaml_cache: dict[str, Any] | None = None

    def _load_yaml(self) -> dict[str, Any]:
        if self._yaml_cache is not None:
            return self._yaml_cache

        if self._config_path.exists():
            raw = yaml.safe_load(
                self._config_path.read_text(encoding="utf-8")
            )
            self._yaml_cache = raw if isinstance(raw, dict) else {}
        else:
            logger.warning(
                "Tone mapping YAML not found at %s — using hardcoded defaults",
                self._config_path,
            )
            self._yaml_cache = {}

        return self._yaml_cache

    def map_tone(self, tone: str) -> ToneParameters:
        """Resolve a single tone label to voice parameters."""
        cfg = self._load_yaml()
        yaml_map = cfg.get("tone_map", {})

        raw: dict[str, Any]
        if tone in yaml_map:
            raw = dict(yaml_map[tone])
        elif tone in _DEFAULTS:
            raw = dict(_DEFAULTS[tone])
        else:
            raw = dict(_FALLBACK)

        speech_rate = float(raw.get("speech_rate", raw.get("voice_speed", 1.0)))

        pitch_raw = raw.get("pitch_range", {})
        if isinstance(pitch_raw, dict):
            pitch_range = PitchRange(
                base=int(pitch_raw.get("base", raw.get("pitch", 0))),
                variance=int(pitch_raw.get("variance", 1)),
            )
        else:
            pitch_range = PitchRange(base=int(pitch_raw), variance=1)

        pause_raw = raw.get("pause_distribution", {})
        if isinstance(pause_raw, dict):
            pause_dist = PauseDistribution(
                sentence_end=float(pause_raw.get("sentence_end", raw.get("pause_length", 1.2))),
                clause_break=float(pause_raw.get("clause_break", 0.5)),
                emphasis_before=float(pause_raw.get("emphasis_before", 0.3)),
                breath_after=float(pause_raw.get("breath_after", 0.3)),
            )
        else:
            pl = float(pause_raw) if pause_raw else float(raw.get("pause_length", 1.2))
            pause_dist = PauseDistribution(
                sentence_end=pl,
                clause_break=round(pl * 0.5, 2),
                emphasis_before=round(pl * 0.25, 2),
                breath_after=round(pl * 0.25, 2),
            )

        breath_raw = raw.get("breath_control", {})
        if isinstance(breath_raw, dict):
            breath = BreathControl(
                frequency=int(breath_raw.get("frequency", 3)),
                depth=str(breath_raw.get("depth", "normal")),
                audible=bool(breath_raw.get("audible", False)),
            )
        else:
            breath = BreathControl(frequency=3, depth="normal", audible=False)

        intensity_raw = raw.get("intensity_scale", {})
        if isinstance(intensity_raw, dict):
            intensity = IntensityScale(
                baseline=float(intensity_raw.get("baseline", raw.get("emotional_intensity", 0.5))),
                peak=float(intensity_raw.get("peak", 0.8)),
                attack=str(intensity_raw.get("attack", "steady")),
            )
        else:
            ei = float(intensity_raw) if intensity_raw else float(raw.get("emotional_intensity", 0.5))
            intensity = IntensityScale(baseline=ei, peak=min(1.0, ei + 0.2), attack="steady")

        voice = _TONE_VOICES.get(tone, "alloy")
        music = raw.get("background_music", _BACKGROUND_MUSIC.get(tone, ""))

        result = ToneParameters(
            speech_rate=speech_rate,
            pitch_range=pitch_range,
            pause_distribution=pause_dist,
            breath_control=breath,
            intensity_scale=intensity,
            voice=voice,
            tone=tone,
            background_music=music,
        )

        logger.debug(
            "ToneMapper: %s → rate=%.2f pitch=%d±%d pause=%.1f "
            "breath=%d/%s intensity=%.2f–%.2f/%s voice=%s",
            tone, speech_rate,
            pitch_range.base, pitch_range.variance,
            pause_dist.sentence_end,
            breath.frequency, breath.depth,
            intensity.baseline, intensity.peak, intensity.attack,
            voice,
        )

        return result

    def map_filmspec(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Annotate every scene in a FilmSpec with resolved tone parameters.

        Returns the same ``spec`` dict (mutated in-place).
        """
        scenes = spec.get("scenes", [])

        for scene in scenes:
            tone = scene.get("tone", "neutral")
            params = self.map_tone(tone)
            scene["tone_parameters"] = params.to_dict()

        logger.info(
            "ToneMapper: annotated %d scenes with voice parameters",
            len(scenes),
        )

        return spec

    def map_filmspec_hybrid(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Hybrid-aware tone mapping that accounts for scene_type.

        For talking_head scenes: original audio is used, tone mapping
        only informs ambient audio selection.
        For animated scenes: full tone parameters apply if TTS is used.
        For composite scenes: single dominant tone for the full scene.

        Also computes transition_mood between scenes.
        """
        self.map_filmspec_with_position(spec)
        scenes = spec.get("scenes", [])
        n = len(scenes)

        for i, scene in enumerate(scenes):
            scene_type = scene.get("scene_type", "talking_head")
            tone = scene.get("tone", "neutral")
            tp = scene.get("tone_parameters", {})

            ambient = _AMBIENT_AUDIO.get(tone, _AMBIENT_AUDIO["neutral"])
            tp["ambient_audio"] = ambient

            if scene_type == "talking_head":
                tp["use_original_audio"] = True
            elif scene_type == "animated":
                tp["use_original_audio"] = True
                tp["ambient_volume"] = ambient["volume"]
            elif scene_type == "composite":
                tp["use_original_audio"] = True

            if i > 0:
                prev_tone = scenes[i - 1].get("tone", "neutral")
                mood = self._compute_transition_mood(prev_tone, tone)
                tp["transition_mood"] = mood["mood"]
                tp["transition_hold_seconds"] = mood["hold_seconds"]
            else:
                tp["transition_mood"] = "steady"
                tp["transition_hold_seconds"] = 0.0

            scene["tone_parameters"] = tp

        logger.info(
            "ToneMapper: hybrid-aware mapping applied to %d scenes", n,
        )
        return spec

    @staticmethod
    def _compute_transition_mood(
        prev_tone: str,
        curr_tone: str,
    ) -> dict[str, Any]:
        """Determine the emotional shift between two scenes."""
        prev_val = _TONE_VALENCE.get(prev_tone, 0.0)
        curr_val = _TONE_VALENCE.get(curr_tone, 0.0)
        delta = curr_val - prev_val
        distance = abs(delta)

        if distance >= _TRANSITION_MOOD_CONTRAST_THRESHOLD:
            mood = "contrast"
        elif delta > _TRANSITION_MOOD_CHANGE_THRESHOLD:
            mood = "rising"
        elif delta < -_TRANSITION_MOOD_CHANGE_THRESHOLD:
            mood = "falling"
        else:
            mood = "steady"

        hold = _TRANSITION_MOODS[mood]["hold_seconds"]
        return {"mood": mood, "hold_seconds": hold, "valence_delta": round(delta, 2)}

    def map_filmspec_with_position(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Position-aware tone mapping.

        Scenes at different positions in the film get modified parameters:
          - OPENING  (first 20%): more restrained, slower, softer
          - BUILDING (20-60%): increasing intensity
          - CLIMAX   (60-80%): full emotional weight, peak intensity
          - CLOSING  (80-100%): gentler, slower, reflective

        Also applies contrast adjustments for consecutive same-tone
        scenes and increased pauses between drastic tone shifts.

        Backward-compatible: calls ``map_filmspec`` first, then applies
        position and contrast modifiers on top.
        """
        self.map_filmspec(spec)
        scenes = spec.get("scenes", [])
        n = len(scenes)
        if n == 0:
            return spec

        for i, scene in enumerate(scenes):
            position = i / n
            label = self._position_label(position)
            tp = scene.get("tone_parameters", {})
            tp = self._apply_position_modifier(tp, label)
            tp["position_label"] = label
            scene["tone_parameters"] = tp

        self._apply_contrast_adjustments(scenes)

        logger.info(
            "ToneMapper: position-aware mapping applied to %d scenes",
            n,
        )

        return spec

    # ── Position helpers ──────────────────────────────────────────

    @staticmethod
    def _position_label(position: float) -> str:
        """Return the arc label for a normalised position (0.0–1.0)."""
        for label, (lo, hi) in _POSITION_BOUNDARIES.items():
            if lo <= position < hi:
                return label
        return "closing"

    @staticmethod
    def _apply_position_modifier(
        tp: dict[str, Any],
        label: str,
    ) -> dict[str, Any]:
        """Apply position-based modifier to a tone_parameters dict."""
        tp = copy.deepcopy(tp)

        rate = tp.get("speech_rate", 1.0)
        intensity = tp.get("intensity_scale", {})
        pauses = tp.get("pause_distribution", {})

        if label == "opening":
            tp["speech_rate"] = round(rate * 0.95, 3)
            intensity["baseline"] = round(
                max(0.0, intensity.get("baseline", 0.5) - 0.10), 3
            )

        elif label == "building":
            intensity["baseline"] = round(
                min(1.0, intensity.get("baseline", 0.5) + 0.05), 3
            )

        elif label == "climax":
            tp["speech_rate"] = round(rate * 0.90, 3)
            intensity["peak"] = 1.0

        elif label == "closing":
            tp["speech_rate"] = round(rate * 0.92, 3)
            pauses["sentence_end"] = round(
                pauses.get("sentence_end", 1.2) * 1.3, 3
            )

        tp["intensity_scale"] = intensity
        tp["pause_distribution"] = pauses
        return tp

    # ── Contrast helpers ──────────────────────────────────────────

    @staticmethod
    def _apply_contrast_adjustments(scenes: list[dict[str, Any]]) -> None:
        """Adjust parameters to avoid monotony and mark tone transitions.

        - Consecutive same-tone scenes: vary speech_rate by ±3%
        - Large tone shifts: increase the transition pause
        """
        for i in range(1, len(scenes)):
            prev = scenes[i - 1]
            curr = scenes[i]
            prev_tone = prev.get("tone", "neutral")
            curr_tone = curr.get("tone", "neutral")
            tp = curr.get("tone_parameters", {})

            if prev_tone == curr_tone:
                rate = tp.get("speech_rate", 1.0)
                sign = 1 if i % 2 == 0 else -1
                tp["speech_rate"] = round(
                    rate * (1 + sign * _CONTRAST_RATE_VARIANCE), 3
                )
            else:
                prev_intensity = (
                    prev.get("tone_parameters", {})
                    .get("intensity_scale", {})
                    .get("baseline", 0.5)
                )
                curr_intensity = (
                    tp.get("intensity_scale", {}).get("baseline", 0.5)
                )
                shift = abs(prev_intensity - curr_intensity)
                if shift > 0.15:
                    pauses = tp.get("pause_distribution", {})
                    pauses["sentence_end"] = round(
                        pauses.get("sentence_end", 1.2) + shift, 3
                    )
                    tp["pause_distribution"] = pauses

            curr["tone_parameters"] = tp
