"""
Emotional Tone Labeling Specialist — classifies segmented scenes.

Assigns a dominant tone (and optional secondary tone) from a strict enum
to each scene, based solely on transcript language. No exaggeration,
no dramatization, no stacking of multiple tones.

Tone enum::

    grief, fear, despair, confusion, survival, resilience,
    reflection, loss, neutral, hope, gratitude

Features:
- Negation awareness: "I was not afraid" does NOT score as fear and
  reduces emotional intensity by 0.2.
- Context windowing: keyword density within 50-word sliding windows
  produces stronger signal than keywords spread across the text.
- Secondary tone detection: when the gap between #1 and #2 is < 0.15,
  the secondary tone and a mixed_tone flag are returned.
- Density-based confidence calibration: hits-per-100-words scaling.
- Scene-type recommendation: ``talking_head``, ``animated``,
  ``composite``, or ``photo`` based on emotional intensity, tone,
  and text content.  Previous-scene context prevents repetitive types.

Usage::

    from app.agents.emotional_classifier import EmotionalClassifier

    classifier = EmotionalClassifier()
    result = classifier.classify(scenes=scenes_list)
    for r in result["classifications"]:
        print(r["scene_id"], r["dominant_tone"], r["scene_type_recommendation"])

    # Single-string convenience:
    single = classifier.classify_text("I remember the fear.")
    print(single["tone"], single["scene_type_recommendation"])
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Canonical tone enum ───────────────────────────────────────────

TONE_ENUM = frozenset({
    "grief", "fear", "despair", "confusion", "survival",
    "resilience", "reflection", "loss", "neutral",
    "hope", "gratitude",
})

# ── Negation window ──────────────────────────────────────────────

_NEGATION_WORDS = frozenset({
    "not", "no", "never", "didn't", "wasn't", "couldn't",
    "wouldn't", "don't", "can't", "won't", "isn't", "aren't",
    "neither", "nor", "without",
})

_NEGATION_WINDOW = 3  # look-back distance in words

# ── Keyword lexicons per tone ─────────────────────────────────────

_TONE_LEXICON: dict[str, list[str]] = {
    "grief": [
        "died", "death", "killed", "mourned", "funeral", "wept",
        "tears", "crying", "buried", "grave", "coffin", "grief",
        "grieving", "sorrow", "sorrowful", "weeping", "passed away",
        "body", "corpse", "lifeless", "goodbye",
    ],
    "fear": [
        "afraid", "scared", "terrified", "terror", "panic", "hiding",
        "hide", "ran", "run", "flee", "fled", "escape", "danger",
        "soldiers", "shooting", "bomb", "explosion", "alarm",
        "screamed", "shout", "raid", "chase", "hunted", "threat",
        "nightmare", "trembling", "shaking", "silent",
    ],
    "despair": [
        "hopeless", "nothing left", "no hope", "abandoned", "alone",
        "empty", "starving", "hunger", "freezing", "dying", "waited",
        "darkness", "agony", "torment", "endless", "hell", "broken",
        "collapse", "surrender", "gave up", "never again",
        "unbearable", "crushed", "destroyed",
    ],
    "confusion": [
        "confused", "understand", "didn't know", "why", "lost",
        "bewildered", "strange", "sudden", "unexpected", "shock",
        "stunned", "disbelief", "couldn't believe", "surreal",
        "chaos", "disorder", "uncertain", "mixed", "unclear",
        "question", "wondering",
    ],
    "survival": [
        "survived", "survive", "alive", "made it", "kept going",
        "endured", "held on", "managed", "food", "water", "shelter",
        "ration", "smuggled", "escaped", "crossed", "border",
        "journey", "walked", "traveled", "carried", "hid",
        "protected", "saved",
    ],
    "resilience": [
        "strong", "strength", "courage", "brave", "determined",
        "persevere", "refused", "never gave up", "overcame",
        "fought", "stood", "rebuilt", "rebuild", "recovered",
        "despite", "regardless", "continued", "insisted",
        "defiant", "unbroken", "spirit",
    ],
    "reflection": [
        "remember", "memory", "memories", "looking back", "years later",
        "think", "realize", "understand now", "today",
        "lesson", "meaning", "perspective", "wonder",
        "still", "always", "never forget", "tell", "story",
        "know now", "learned",
    ],
    "loss": [
        "lost", "gone", "missing", "taken", "never saw", "separated",
        "left behind", "destroyed", "empty", "absence", "vanished",
        "disappeared", "no more", "everything", "nothing",
        "home", "village", "family", "father", "mother", "children",
        "brother", "sister", "friends", "neighbors",
    ],
    "hope": [
        "better", "someday", "believe", "future", "dream", "wish",
        "maybe", "can", "possible", "hopeful", "looking forward",
        "one day", "tomorrow", "optimistic", "bright",
    ],
    "gratitude": [
        "thankful", "grateful", "blessed", "lucky", "fortunate",
        "appreciate", "owe", "saved me", "thank god", "thanks to",
        "indebted", "gift",
    ],
}

# Multi-word keywords sorted longest-first so we match them before
# their constituent single words.
_MULTI_WORD_KEYWORDS: list[tuple[str, str]] = sorted(
    [
        (kw, tone)
        for tone, keywords in _TONE_LEXICON.items()
        for kw in keywords
        if " " in kw
    ],
    key=lambda pair: -len(pair[0]),
)

# ── Scene-type inference constants ────────────────────────────────

_HIGH_EMOTION_TONES = frozenset({"grief", "despair", "fear", "anger", "joy"})
_NARRATIVE_TONES = frozenset({"neutral", "reflection"})
_MODERATE_TONES = frozenset({"resilience", "nostalgia", "survival", "hope", "gratitude", "confusion", "loss"})

_FIRST_PERSON_EMOTIONAL = re.compile(
    r"\bi\s+(?:felt|feel|cried|cry|was\s+afraid|was\s+happy|was\s+terrified|"
    r"was\s+scared|couldn't\s+stop|wept|sobbed|screamed|trembled|broke\s+down|"
    r"was\s+shaking|couldn't\s+breathe)\b",
    re.IGNORECASE,
)

_DESCRIPTIVE_PATTERNS = re.compile(
    r"\b(?:there\s+was\s+a|we\s+saw|the\s+camp|the\s+train|the\s+building|"
    r"the\s+road|the\s+house|the\s+village|the\s+city|the\s+town|"
    r"there\s+were|it\s+looked\s+like|we\s+walked|we\s+arrived)\b",
    re.IGNORECASE,
)

_PHOTO_PATTERNS = re.compile(
    r"\b(?:this\s+is\s+a\s+picture|here\s+you\s+can\s+see|in\s+this\s+photo|"
    r"this\s+photograph|this\s+picture\s+shows|you\s+can\s+see\s+here|"
    r"this\s+is\s+a\s+photo|the\s+picture\s+shows|in\s+the\s+photo|"
    r"that\s+is\s+my|this\s+is\s+my\s+(?:mother|father|family|sister|brother))\b",
    re.IGNORECASE,
)

_NEGATION_INTENSITY_PENALTY = 0.2

_STOP_WORDS = frozenset({
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to",
    "for", "of", "with", "by", "from", "is", "was", "were", "are",
    "be", "been", "being", "have", "has", "had", "do", "does", "did",
    "will", "would", "could", "should", "may", "might", "shall",
    "can", "not", "no", "so", "if", "this", "that", "it", "its",
})

_WINDOW_SIZE = 50


class EmotionalClassifier:
    """Assigns a dominant (and optional secondary) tone to each scene."""

    def classify(
        self,
        *,
        scenes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Classify every scene and return structured results.

        Args:
            scenes: List of scene dicts, each containing at least
                    ``scene_id`` and ``narration`` (or ``scene_summary``).

        Returns::

            {
                "classifications": [
                    {
                        "scene_id": "scene_01",
                        "dominant_tone": "grief",
                        "tone_confidence_score": 0.82,
                        "secondary_tone": "loss",       # may be None
                        "secondary_tone_confidence": 0.70,
                        "mixed_tone": True
                    },
                    ...
                ]
            }
        """
        classifications: list[dict[str, Any]] = []
        previous_scene_type: str | None = None

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            text = (
                scene.get("narration", "")
                or scene.get("scene_summary", "")
                or ""
            )

            result = self._classify_text(
                text, previous_scene_type=previous_scene_type,
            )

            entry: dict[str, Any] = {
                "scene_id": scene_id,
                "dominant_tone": result["dominant_tone"],
                "tone_confidence_score": result["confidence"],
                "intensity": result["intensity"],
                "scene_type_recommendation": result["scene_type_recommendation"],
                "scene_type_reason": result["scene_type_reason"],
            }

            if result.get("secondary_tone"):
                entry["secondary_tone"] = result["secondary_tone"]
                entry["secondary_tone_confidence"] = result["secondary_confidence"]
                entry["mixed_tone"] = result["mixed_tone"]
            else:
                entry["secondary_tone"] = None
                entry["secondary_tone_confidence"] = 0.0
                entry["mixed_tone"] = False

            classifications.append(entry)
            previous_scene_type = result["scene_type_recommendation"]

        logger.info(
            "EmotionalClassifier: classified %d scenes — tones: %s",
            len(classifications),
            ", ".join(c["dominant_tone"] for c in classifications),
        )

        return {"classifications": classifications}

    def classify_and_apply(
        self,
        *,
        scenes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Classify scenes and inject tone fields directly into each dict."""
        result = self.classify(scenes=scenes)

        by_id: dict[str, dict[str, Any]] = {
            c["scene_id"]: c for c in result["classifications"]
        }

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            cls = by_id.get(scene_id)
            if cls:
                scene["tone"] = cls["dominant_tone"]
                scene["tone_confidence_score"] = cls["tone_confidence_score"]
                scene["intensity"] = cls["intensity"]
                scene["scene_type_recommendation"] = cls["scene_type_recommendation"]
                scene["scene_type_reason"] = cls["scene_type_reason"]
                if cls.get("secondary_tone"):
                    scene["secondary_tone"] = cls["secondary_tone"]
                    scene["mixed_tone"] = cls["mixed_tone"]

        return scenes

    # ── Core classification logic ─────────────────────────────────

    def _classify_text(
        self,
        text: str,
        *,
        previous_scene_type: str | None = None,
    ) -> dict[str, Any]:
        """Return classification dict for a text segment.

        Args:
            text: The narration/scene text.
            previous_scene_type: The scene-type recommendation of the
                preceding scene (used for variety).
        """
        if not text or not text.strip():
            return {
                "dominant_tone": "neutral",
                "confidence": 0.0,
                "intensity": 0.0,
                "secondary_tone": None,
                "secondary_confidence": 0.0,
                "mixed_tone": False,
                "scene_type_recommendation": "animated",
                "scene_type_reason": "No text — default to animated",
            }

        lower = text.lower()
        words = lower.split()
        word_count = len(words)

        tone_hits = self._count_hits_negation_aware(lower, words)
        negation_count = self._count_negations(lower, words)

        window_densities = self._sliding_window_densities(words)

        tone_scores: dict[str, float] = {}
        for tone in _TONE_LEXICON:
            raw_hits = tone_hits.get(tone, 0.0)
            window_max = window_densities.get(tone, 0.0)
            tone_scores[tone] = raw_hits * (1.0 + window_max)

        total = sum(tone_scores.values())
        if total == 0:
            scene_type, scene_reason = self._recommend_scene_type(
                "neutral", 0.0, text, previous_scene_type,
            )
            return {
                "dominant_tone": "neutral",
                "confidence": 0.0,
                "intensity": 0.0,
                "secondary_tone": None,
                "secondary_confidence": 0.0,
                "mixed_tone": False,
                "scene_type_recommendation": scene_type,
                "scene_type_reason": scene_reason,
            }

        ranked = sorted(tone_scores.items(), key=lambda t: -t[1])
        best_tone, best_score = ranked[0]
        second_tone, second_score = ranked[1] if len(ranked) > 1 else ("neutral", 0.0)

        best_confidence = self._calibrate_confidence(
            tone_hits.get(best_tone, 0.0), word_count,
            window_densities.get(best_tone, 0.0),
        )
        second_confidence = self._calibrate_confidence(
            tone_hits.get(second_tone, 0.0), word_count,
            window_densities.get(second_tone, 0.0),
        )

        gap = best_confidence - second_confidence
        mixed = gap < 0.15 and second_confidence > 0.0

        intensity = self._compute_intensity(
            best_tone, best_confidence, text, negation_count,
        )

        scene_type, scene_reason = self._recommend_scene_type(
            best_tone, intensity, text, previous_scene_type,
        )

        return {
            "dominant_tone": best_tone,
            "confidence": best_confidence,
            "intensity": intensity,
            "secondary_tone": second_tone if mixed else None,
            "secondary_confidence": second_confidence if mixed else 0.0,
            "mixed_tone": mixed,
            "scene_type_recommendation": scene_type,
            "scene_type_reason": scene_reason,
        }

    # ── Single-string convenience ────────────────────────────────

    def classify_text(self, text: str) -> dict[str, Any]:
        """Classify a single text string and return a flat result dict.

        Returns a dict with keys: tone, confidence, intensity,
        secondary_tone, scene_type_recommendation, scene_type_reason.
        """
        raw = self._classify_text(text)
        return {
            "tone": raw["dominant_tone"],
            "confidence": raw["confidence"],
            "intensity": raw["intensity"],
            "secondary_tone": raw.get("secondary_tone"),
            "mixed_tone": raw.get("mixed_tone", False),
            "scene_type_recommendation": raw["scene_type_recommendation"],
            "scene_type_reason": raw["scene_type_reason"],
        }

    # ── Intensity computation ─────────────────────────────────────

    @staticmethod
    def _compute_intensity(
        tone: str,
        confidence: float,
        text: str,
        negation_count: int,
    ) -> float:
        """Derive emotional intensity from confidence, tone type, and text cues.

        High-emotion tones (grief, fear, despair) amplify intensity.
        First-person emotional phrases boost it.
        Negations reduce it by ``_NEGATION_INTENSITY_PENALTY`` each.
        """
        if tone in _HIGH_EMOTION_TONES:
            tone_weight = 1.0
        elif tone in _MODERATE_TONES:
            tone_weight = 0.7
        else:
            tone_weight = 0.4

        base = confidence * tone_weight

        first_person_hits = len(_FIRST_PERSON_EMOTIONAL.findall(text))
        if first_person_hits:
            base += min(0.2, first_person_hits * 0.08)

        base -= negation_count * _NEGATION_INTENSITY_PENALTY

        return round(max(0.0, min(1.0, base)), 2)

    # ── Negation counter ──────────────────────────────────────────

    @staticmethod
    def _count_negations(lower: str, words: list[str]) -> int:
        """Count how many negation words appear near emotional keywords."""
        count = 0
        for i, word in enumerate(words):
            clean = re.sub(r"[^a-z']", "", word)
            if clean in _NEGATION_WORDS:
                lookahead = words[i + 1 : i + 1 + _NEGATION_WINDOW]
                lookahead_clean = [re.sub(r"[^a-z']", "", w) for w in lookahead]
                single_kw_map = {
                    kw: t
                    for t, kws in _TONE_LEXICON.items()
                    for kw in kws
                    if " " not in kw
                }
                if any(w in single_kw_map for w in lookahead_clean):
                    count += 1
        return count

    # ── Scene-type recommendation ─────────────────────────────────

    @staticmethod
    def _recommend_scene_type(
        tone: str,
        intensity: float,
        text: str,
        previous_type: str | None,
    ) -> tuple[str, str]:
        """Recommend a scene type based on intensity, tone, and text cues.

        Returns (scene_type, reason).
        """
        if _PHOTO_PATTERNS.search(text):
            return (
                "photo",
                "Text references a photograph or family picture",
            )

        first_person = bool(_FIRST_PERSON_EMOTIONAL.search(text))
        descriptive = bool(_DESCRIPTIVE_PATTERNS.search(text))

        if intensity > 0.7 or (tone in _HIGH_EMOTION_TONES and first_person):
            preferred = "talking_head"
            reason = (
                f"High emotional intensity ({intensity}) — "
                f"face conveys {tone} better than illustration"
            )
        elif intensity < 0.4 or (tone in _NARRATIVE_TONES and descriptive):
            preferred = "animated"
            reason = (
                f"Low emotional intensity ({intensity}) — "
                f"descriptive/narrative content suits illustration"
            )
        else:
            preferred = "composite"
            reason = (
                f"Moderate intensity ({intensity}) — "
                f"mixes personal emotion with visual description"
            )

        if previous_type and preferred == previous_type:
            if preferred == "talking_head":
                preferred = "composite"
                reason += " (shifted from talking_head for variety)"
            elif preferred == "animated":
                preferred = "composite"
                reason += " (shifted from animated for variety)"
            elif preferred == "composite":
                preferred = "talking_head" if intensity >= 0.5 else "animated"
                reason += f" (shifted from composite for variety)"

        return preferred, reason

    # ── Negation-aware hit counting ──────────────────────────────

    def _count_hits_negation_aware(
        self, lower: str, words: list[str],
    ) -> dict[str, float]:
        """Count keyword hits while skipping negated occurrences.

        Multi-word phrases are matched first against the raw string.
        Single-word keywords are matched per-token with a negation look-back
        of ``_NEGATION_WINDOW`` words.
        """
        hits: dict[str, float] = {tone: 0.0 for tone in _TONE_LEXICON}

        masked = lower

        for phrase, tone in _MULTI_WORD_KEYWORDS:
            start = 0
            while True:
                idx = masked.find(phrase, start)
                if idx == -1:
                    break
                prefix_text = masked[:idx].rstrip()
                prefix_words = prefix_text.split()
                lookback = prefix_words[-_NEGATION_WINDOW:] if prefix_words else []
                if not any(w in _NEGATION_WORDS for w in lookback):
                    hits[tone] += 1.0
                placeholder = "\x00" * len(phrase)
                masked = masked[:idx] + placeholder + masked[idx + len(phrase):]
                start = idx + len(placeholder)

        single_kw_map: dict[str, str] = {}
        for tone, keywords in _TONE_LEXICON.items():
            for kw in keywords:
                if " " not in kw:
                    single_kw_map[kw] = tone

        for i, word in enumerate(words):
            clean = re.sub(r"[^a-z']", "", word)
            if not clean:
                continue
            if clean in single_kw_map:
                lookback = words[max(0, i - _NEGATION_WINDOW):i]
                lookback_clean = [re.sub(r"[^a-z']", "", w) for w in lookback]
                if any(w in _NEGATION_WORDS for w in lookback_clean):
                    continue
                hits[single_kw_map[clean]] += 1.0

        return hits

    # ── Sliding-window density ───────────────────────────────────

    def _sliding_window_densities(
        self, words: list[str],
    ) -> dict[str, float]:
        """Compute max keyword density within any 50-word window per tone."""
        if len(words) <= _WINDOW_SIZE:
            return {}

        single_kw_map: dict[str, str] = {}
        for tone, keywords in _TONE_LEXICON.items():
            for kw in keywords:
                if " " not in kw:
                    single_kw_map[kw] = tone

        clean_words = [re.sub(r"[^a-z']", "", w) for w in words]

        best: dict[str, float] = {tone: 0.0 for tone in _TONE_LEXICON}

        for start in range(len(clean_words) - _WINDOW_SIZE + 1):
            window = clean_words[start : start + _WINDOW_SIZE]
            counts: dict[str, int] = {}
            for w in window:
                if w in single_kw_map:
                    tone = single_kw_map[w]
                    counts[tone] = counts.get(tone, 0) + 1
            for tone, cnt in counts.items():
                density = cnt / _WINDOW_SIZE
                if density > best[tone]:
                    best[tone] = density

        return best

    # ── Confidence calibration ───────────────────────────────────

    @staticmethod
    def _calibrate_confidence(
        raw_hits: float,
        word_count: int,
        window_density: float,
    ) -> float:
        """Density-based confidence: hits per 100 words, with clustering bonus."""
        if raw_hits == 0:
            return 0.0

        per_100 = (raw_hits / max(word_count, 1)) * 100.0

        if per_100 <= 0:
            base = 0.0
        elif per_100 < 1:
            base = 0.15 + 0.15 * per_100
        elif per_100 < 3:
            base = 0.3 + 0.1 * (per_100 - 1)
        elif per_100 < 6:
            base = 0.5 + (0.25 / 3) * (per_100 - 3)
        else:
            base = 0.75 + min(0.25, 0.05 * (per_100 - 6))

        cluster_bonus = 0.1 if window_density > 0.06 else 0.0

        return round(min(1.0, base + cluster_bonus), 2)

    # ── Verification ──────────────────────────────────────────────

    _VALID_SCENE_TYPES = frozenset({
        "talking_head", "animated", "composite", "photo",
    })

    @classmethod
    def verify(cls, result: dict[str, Any]) -> list[str]:
        """Validate classification output. Returns list of issues (empty = ok)."""
        issues: list[str] = []
        classifications = result.get("classifications", [])

        if not classifications:
            issues.append("NO_CLASSIFICATIONS: empty result")
            return issues

        for c in classifications:
            tone = c.get("dominant_tone", "")
            if tone not in TONE_ENUM:
                issues.append(
                    f"INVALID_TONE: {c.get('scene_id')} has tone '{tone}'"
                )

            conf = c.get("tone_confidence_score", -1)
            if not (0.0 <= conf <= 1.0):
                issues.append(
                    f"INVALID_CONFIDENCE: {c.get('scene_id')} has "
                    f"confidence {conf}"
                )

            secondary = c.get("secondary_tone")
            if secondary is not None and secondary not in TONE_ENUM:
                issues.append(
                    f"INVALID_SECONDARY_TONE: {c.get('scene_id')} has "
                    f"secondary tone '{secondary}'"
                )

            intensity = c.get("intensity", -1)
            if not (0.0 <= intensity <= 1.0):
                issues.append(
                    f"INVALID_INTENSITY: {c.get('scene_id')} has "
                    f"intensity {intensity}"
                )

            scene_type = c.get("scene_type_recommendation", "")
            if scene_type not in cls._VALID_SCENE_TYPES:
                issues.append(
                    f"INVALID_SCENE_TYPE: {c.get('scene_id')} has "
                    f"scene_type '{scene_type}'"
                )

        return issues
