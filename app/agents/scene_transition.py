"""
Scene Transition Validator — validates natural narrative flow between
consecutive scenes.

Hard constraints:
  - **No abrupt topic jumps** without a temporal or spatial bridge.
  - **No tone reversal** without at least one transitional scene
    (e.g. despair → resilience with nothing in between is flagged).
  - **Flag orphan scenes** that share no thematic connection to
    either neighbor.
  - **No content generation** — validation and scoring only.

Six continuity dimensions per transition:
  1. **Lexical continuity** — content-word overlap (Jaccard)
  2. **Tonal continuity** — emotional valence distance
  3. **Bridge presence** — temporal/spatial connectors
  4. **Entity bridge** — shared people/places between scenes
  5. **Temporal continuity** — chronological progression check
  6. **Semantic continuity** — composite of all dimensions (0–1)

Plus:
  - **Transition type recommendation** (dissolve/fade/cut_to_black/long_black)
  - **Named-entity tracking** across scenes
  - **Anachronism detection** for temporal jumps
  - **Hard-break suggestions** with insert-scene recommendations

Usage::

    from app.agents.scene_transition import SceneTransitionValidator

    validator = SceneTransitionValidator()
    result = validator.validate(scenes=spec["scenes"])
    print(result["average_continuity"])
    for t in result["transitions"]:
        print(t["from_scene"], "→", t["to_scene"], t["continuity_score"])
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Stop words for content-word extraction ────────────────────────

_STOP_WORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "in", "on", "at",
    "to", "for", "of", "with", "by", "from", "as", "is", "was",
    "are", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "will", "would", "could", "should", "may",
    "might", "shall", "can", "must", "not", "no", "nor", "so",
    "yet", "both", "either", "neither", "each", "every", "all",
    "any", "some", "such", "than", "too", "very", "just", "about",
    "up", "out", "into", "over", "after", "before", "between",
    "through", "during", "while", "when", "where", "there", "here",
    "then", "also", "still", "even", "now", "back", "much", "many",
    "more", "most", "only", "own", "same", "other", "another",
    "i", "me", "my", "we", "our", "us", "you", "your", "he", "she",
    "him", "her", "his", "it", "its", "they", "them", "their",
    "this", "that", "these", "those", "what", "which", "who",
    "whom", "how", "like", "well", "get", "got", "went", "came",
    "come", "know", "knew", "think", "thought", "see", "saw",
    "tell", "told", "said", "one", "two", "three", "four", "five",
})

# ── Tone valence map (matches duration_planner / emotional_arc) ──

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

_TONE_REVERSAL_THRESHOLD = 1.0
_TONE_JUMP_PENALTY_THRESHOLD = 0.6

# ── Bridge markers ────────────────────────────────────────────────
# Words/phrases at the START of a scene that signal a temporal or
# spatial connection to the preceding scene.

_TEMPORAL_BRIDGES = re.compile(
    r"\b(?:then|later|after(?:ward)?s?|next|soon|eventually|"
    r"meanwhile|suddenly|finally|following|subsequently|"
    r"the\s+next\s+(?:day|morning|night|week|month|year)|"
    r"one\s+(?:day|morning|evening|night)|"
    r"when|once|before\s+long|in\s+time|"
    r"hours?\s+later|days?\s+later|weeks?\s+later|"
    r"months?\s+later|years?\s+later|"
    r"that\s+(?:morning|evening|night|day|same\s+day)|"
    r"by\s+(?:then|now|morning|evening))\b",
    re.IGNORECASE,
)

_SPATIAL_BRIDGES = re.compile(
    r"\b(?:there|here|nearby|outside|inside|upstairs|downstairs|"
    r"across|behind|beyond|along|at\s+the|in\s+the|from\s+the|"
    r"back\s+(?:at|in|to)|arrived|reached|entered|left|"
    r"moved\s+to|went\s+to|came\s+to|returned\s+to)\b",
    re.IGNORECASE,
)

# ── Time marker extraction ────────────────────────────────────────

_YEAR_PATTERN = re.compile(r"\b(1[89]\d{2}|20[0-2]\d)\b")
_AGE_PATTERN = re.compile(
    r"\b(?:age\s+(?:of\s+)?|aged?\s+|(\d{1,2})\s+years?\s+old)\b",
    re.IGNORECASE,
)
_FLASHBACK_MARKERS = re.compile(
    r"\b(?:i\s+remember|looking\s+back|years?\s+(?:before|earlier)|"
    r"back\s+(?:then|when)|at\s+that\s+time|"
    r"before\s+(?:the\s+war|all\s+this))\b",
    re.IGNORECASE,
)

# ── Named entity patterns ────────────────────────────────────────

_PERSON_PATTERNS = re.compile(
    r"\b(?:mother|father|brother|sister|daughter|son|wife|husband|"
    r"grandmother|grandfather|uncle|aunt|cousin|child|children|"
    r"friend|neighbor|teacher|doctor|soldier|guard|"
    r"mengele|hitler|nazi)\b",
    re.IGNORECASE,
)
_PLACE_PATTERNS = re.compile(
    r"\b(?:auschwitz|birkenau|theresienstadt|terezin|treblinka|"
    r"dachau|bergen[- ]?belsen|sobibor|majdanek|"
    r"camp|barracks|ghetto|school|home|house|"
    r"station|train|hospital|church|synagogue|"
    r"england|britain|london|prague|vienna|ostrava|"
    r"poland|czech|germany|austria|hungary|france|"
    r"europe|america|israel|palestine)\b",
    re.IGNORECASE,
)

# ── Transition type thresholds ───────────────────────────────────

_TRANSITION_SAME_TONE = 0.15
_TRANSITION_SIMILAR_TONE = 0.45
_TRANSITION_DIFFERENT_TONE = 0.80

# ── Thresholds ────────────────────────────────────────────────────

_ORPHAN_THRESHOLD = 0.05
_HARD_BREAK_THRESHOLD = 0.30
_SEMANTIC_HARD_BREAK = 0.30


def _content_words(text: str) -> set[str]:
    """Extract meaningful words after stripping stops."""
    raw = re.findall(r"[a-zA-Z\u00C0-\u024F]{3,}", text.lower())
    return {w for w in raw if w not in _STOP_WORDS}


def _extract_years(text: str) -> list[int]:
    """Extract 4-digit years from text."""
    return [int(m) for m in _YEAR_PATTERN.findall(text)]


def _extract_entities(text: str) -> dict[str, set[str]]:
    """Extract named entities (people/places) from text."""
    people = {m.lower() for m in _PERSON_PATTERNS.findall(text)}
    places = {m.lower() for m in _PLACE_PATTERNS.findall(text)}
    return {"people": people, "places": places}


def _tone_distance(tone_a: str, tone_b: str) -> float:
    va = _TONE_VALENCE.get(tone_a, 0.0)
    vb = _TONE_VALENCE.get(tone_b, 0.0)
    return abs(va - vb)


class SceneTransitionValidator:
    """Validates natural narrative flow between consecutive scenes."""

    def validate(
        self,
        *,
        scenes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Check transitions between all consecutive scene pairs.

        Returns::

            {
                "transitions": [
                    {
                        "from_scene": "scene_01",
                        "to_scene": "scene_02",
                        "continuity_score": 0.78,
                        "recommended_transition": "dissolve",
                        "bridging_entities": [...],
                        "issues": []
                    },
                    ...
                ],
                "average_continuity": 0.72,
                "hard_breaks": ["scene_03 → scene_04"],
                "suggestions": [...]
            }
        """
        if len(scenes) < 2:
            return {
                "transitions": [],
                "average_continuity": 1.0,
                "hard_breaks": [],
                "suggestions": [],
            }

        prepared = self._prepare(scenes)
        transitions: list[dict[str, Any]] = []
        hard_breaks: list[str] = []
        suggestions: list[dict[str, Any]] = []

        for i in range(len(prepared) - 1):
            a = prepared[i]
            b = prepared[i + 1]

            result = self._evaluate_transition(a, b, i, len(prepared))

            if result["continuity_score"] < _SEMANTIC_HARD_BREAK:
                label = f"{a['scene_id']} \u2192 {b['scene_id']}"
                hard_breaks.append(label)
                suggestions.append({
                    "type": "insert_transition",
                    "between": [i, i + 1],
                    "detail": (
                        f"Insert a transition scene between {a['scene_id']} "
                        f"and {b['scene_id']} — "
                        f"topic shifts from '{a['tone']}' to '{b['tone']}' "
                        f"with no thematic bridge"
                    ),
                })

            transitions.append(result)

        self._detect_orphans(prepared, transitions)
        self._check_temporal_sequence(prepared, transitions, suggestions)

        scores = [t["continuity_score"] for t in transitions]
        avg = sum(scores) / len(scores) if scores else 1.0

        logger.info(
            "SceneTransitionValidator: %d transitions, avg=%.3f, "
            "hard_breaks=%d, suggestions=%d",
            len(transitions), avg, len(hard_breaks), len(suggestions),
        )

        return {
            "transitions": transitions,
            "average_continuity": round(avg, 4),
            "hard_breaks": hard_breaks,
            "suggestions": suggestions,
        }

    # ── Scene preparation ─────────────────────────────────────────

    @staticmethod
    def _prepare(
        scenes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Extract scene metadata for transition analysis."""
        prepared: list[dict[str, Any]] = []
        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))

            narration = ""
            for key in ("narration", "narration_text", "script"):
                val = scene.get(key)
                if val and isinstance(val, str) and val.strip():
                    narration = val.strip()
                    break

            tone = scene.get("tone", "neutral")
            words = _content_words(narration)
            years = _extract_years(narration)
            entities = _extract_entities(narration)
            has_flashback = bool(_FLASHBACK_MARKERS.search(narration))

            prepared.append({
                "scene_id": scene_id,
                "narration": narration,
                "tone": tone,
                "content_words": words,
                "word_count": len(narration.split()),
                "years": years,
                "entities": entities,
                "has_flashback": has_flashback,
            })

        return prepared

    # ── Single transition evaluation ──────────────────────────────

    def _evaluate_transition(
        self,
        a: dict[str, Any],
        b: dict[str, Any],
        index: int = 0,
        total: int = 1,
    ) -> dict[str, Any]:
        """Score a single transition from scene A to scene B.

        Continuity is a weighted blend of five signals:
          - Lexical overlap     (weight 0.25)
          - Tonal smoothness    (weight 0.20)
          - Bridge presence     (weight 0.20)
          - Entity bridge       (weight 0.20)
          - Temporal continuity (weight 0.15)
        """
        issues: list[str] = []

        lex_score = self._lexical_continuity(a, b, issues)
        tone_score = self._tonal_continuity(a, b, issues)
        bridge_score = self._bridge_presence(b, issues)
        entity_score, bridging_entities = self._entity_bridge(a, b, issues)
        temporal_score = self._temporal_continuity(a, b, issues)

        continuity = round(
            lex_score * 0.25
            + tone_score * 0.20
            + bridge_score * 0.20
            + entity_score * 0.20
            + temporal_score * 0.15,
            4,
        )

        recommended = self._recommend_transition(a, b)

        return {
            "from_scene": a["scene_id"],
            "to_scene": b["scene_id"],
            "continuity_score": continuity,
            "recommended_transition": recommended,
            "bridging_entities": bridging_entities,
            "issues": issues,
            "detail": {
                "lexical_score": round(lex_score, 4),
                "tonal_score": round(tone_score, 4),
                "bridge_score": round(bridge_score, 4),
                "entity_score": round(entity_score, 4),
                "temporal_score": round(temporal_score, 4),
            },
        }

    # ── Lexical continuity ────────────────────────────────────────

    @staticmethod
    def _lexical_continuity(
        a: dict[str, Any],
        b: dict[str, Any],
        issues: list[str],
    ) -> float:
        """Content-word overlap between adjacent scenes.

        Uses Jaccard coefficient: |A∩B| / |A∪B|.
        """
        wa = a["content_words"]
        wb = b["content_words"]

        if not wa and not wb:
            return 0.5

        if not wa or not wb:
            issues.append("EMPTY_SCENE: one scene has no content words")
            return 0.0

        intersection = wa & wb
        union = wa | wb
        jaccard = len(intersection) / len(union) if union else 0.0

        if jaccard < 0.02:
            shared = sorted(intersection)[:5]
            issues.append(
                f"TOPIC_JUMP: scenes share almost no vocabulary "
                f"(overlap={jaccard:.1%}"
                + (f", shared: {shared}" if shared else "")
                + ")"
            )

        score = min(1.0, jaccard * 5.0)
        return score

    # ── Tonal continuity ──────────────────────────────────────────

    @staticmethod
    def _tonal_continuity(
        a: dict[str, Any],
        b: dict[str, Any],
        issues: list[str],
    ) -> float:
        """Penalise large emotional jumps without transition.

        A jump from despair (-0.9) to resilience (0.8) = distance 1.7
        which is flagged as a reversal.
        """
        va = _TONE_VALENCE.get(a["tone"], 0.0)
        vb = _TONE_VALENCE.get(b["tone"], 0.0)
        distance = abs(va - vb)

        if distance >= _TONE_REVERSAL_THRESHOLD:
            issues.append(
                f"TONE_REVERSAL: {a['tone']} → {b['tone']} "
                f"(valence distance {distance:.1f}) — "
                f"needs transitional scene between them"
            )

        elif distance >= _TONE_JUMP_PENALTY_THRESHOLD:
            issues.append(
                f"TONE_JUMP: {a['tone']} → {b['tone']} "
                f"(valence distance {distance:.1f}) — "
                f"consider bridging tone"
            )

        max_distance = 1.7
        score = max(0.0, 1.0 - (distance / max_distance))
        return score

    # ── Bridge presence ───────────────────────────────────────────

    @staticmethod
    def _bridge_presence(
        b: dict[str, Any],
        issues: list[str],
    ) -> float:
        """Check if the destination scene opens with temporal or
        spatial bridge language that connects it to the prior scene.
        """
        narration = b["narration"]
        if not narration:
            return 0.0

        opening = narration[:120]

        has_temporal = bool(_TEMPORAL_BRIDGES.search(opening))
        has_spatial = bool(_SPATIAL_BRIDGES.search(opening))

        if has_temporal and has_spatial:
            return 1.0

        if has_temporal or has_spatial:
            return 0.7

        if b["word_count"] < 5:
            return 0.3

        issues.append(
            "NO_BRIDGE: scene opens without temporal or spatial "
            "connector to prior scene"
        )
        return 0.2

    # ── Entity bridge ────────────────────────────────────────────

    @staticmethod
    def _entity_bridge(
        a: dict[str, Any],
        b: dict[str, Any],
        issues: list[str],
    ) -> tuple[float, list[str]]:
        """Score the overlap of named entities (people/places) between scenes.

        Shared entities create narrative continuity — the viewer feels
        grounded when the same person or place appears across a cut.
        """
        a_ents = a.get("entities", {"people": set(), "places": set()})
        b_ents = b.get("entities", {"people": set(), "places": set()})

        shared_people = a_ents["people"] & b_ents["people"]
        shared_places = a_ents["places"] & b_ents["places"]
        all_shared = sorted(shared_people | shared_places)

        a_total = a_ents["people"] | a_ents["places"]
        b_total = b_ents["people"] | b_ents["places"]
        union = a_total | b_total

        if not union:
            return 0.5, []

        overlap_ratio = len(shared_people | shared_places) / len(union)
        score = min(1.0, overlap_ratio * 3.0)

        if not all_shared and (a_total or b_total):
            issues.append(
                "NO_ENTITY_BRIDGE: scenes share no people or places"
            )

        return score, all_shared

    # ── Temporal continuity ───────────────────────────────────────

    @staticmethod
    def _temporal_continuity(
        a: dict[str, Any],
        b: dict[str, Any],
        issues: list[str],
    ) -> float:
        """Verify scenes progress chronologically.

        Allowed exceptions: explicit flashback markers ("I remember…").
        """
        a_years = a.get("years", [])
        b_years = b.get("years", [])

        if not a_years or not b_years:
            return 0.7

        a_latest = max(a_years)
        b_earliest = min(b_years)

        if b_earliest >= a_latest:
            return 1.0

        if b.get("has_flashback", False):
            return 0.8

        gap = a_latest - b_earliest
        issues.append(
            f"ANACHRONISM: scene jumps from {a_latest} to {b_earliest} "
            f"({gap} year{'s' if gap != 1 else ''} backward) "
            f"without flashback framing"
        )
        penalty = min(1.0, gap / 20.0)
        return max(0.0, 1.0 - penalty)

    # ── Transition type recommendation ────────────────────────────

    @staticmethod
    def _recommend_transition(
        a: dict[str, Any],
        b: dict[str, Any],
    ) -> str:
        """Recommend a visual transition style based on tonal shift."""
        dist = _tone_distance(a["tone"], b["tone"])

        if dist < _TRANSITION_SAME_TONE:
            return "dissolve"
        if dist < _TRANSITION_SIMILAR_TONE:
            return "fade"
        if dist < _TRANSITION_DIFFERENT_TONE:
            return "cut_to_black"
        return "long_black"

    # ── Temporal sequence check across all scenes ─────────────────

    @staticmethod
    def _check_temporal_sequence(
        prepared: list[dict[str, Any]],
        transitions: list[dict[str, Any]],
        suggestions: list[dict[str, Any]],
    ) -> None:
        """Global pass: flag non-chronological year sequences."""
        last_max_year: int | None = None

        for i, scene in enumerate(prepared):
            years = scene.get("years", [])
            if not years:
                continue

            current_min = min(years)
            if (
                last_max_year is not None
                and current_min < last_max_year
                and not scene.get("has_flashback", False)
            ):
                if i > 0 and i - 1 < len(transitions):
                    transitions[i - 1].setdefault("issues", []).append(
                        f"TIMELINE_REGRESSION: expected year >= {last_max_year}, "
                        f"got {current_min} in {scene['scene_id']}"
                    )
                suggestions.append({
                    "type": "add_flashback_framing",
                    "scene_index": i,
                    "detail": (
                        f"Scene {scene['scene_id']} references {current_min} "
                        f"after {last_max_year} — add flashback framing "
                        f"('I remember…') or reorder scenes"
                    ),
                })

            last_max_year = max(years) if last_max_year is None else max(last_max_year, max(years))

    # ── Orphan detection ──────────────────────────────────────────

    @staticmethod
    def _detect_orphans(
        prepared: list[dict[str, Any]],
        transitions: list[dict[str, Any]],
    ) -> None:
        """Flag scenes with no thematic connection to either neighbor.

        A scene is an orphan if both its inbound and outbound
        transitions have near-zero lexical scores.
        """
        n = len(prepared)
        if n < 3:
            return

        for i in range(n):
            inbound_lex = 0.5
            outbound_lex = 0.5

            if i > 0:
                inbound_lex = transitions[i - 1]["detail"]["lexical_score"]
            if i < n - 1:
                outbound_lex = transitions[i]["detail"]["lexical_score"]

            if inbound_lex < _ORPHAN_THRESHOLD and outbound_lex < _ORPHAN_THRESHOLD:
                sid = prepared[i]["scene_id"]
                if i > 0:
                    transitions[i - 1]["issues"].append(
                        f"ORPHAN_SCENE: {sid} has no thematic "
                        f"connection to either neighbor"
                    )

    # ── Hybrid transition validation ─────────────────────────────

    def validate_hybrid(
        self,
        *,
        scenes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Validate transitions specific to hybrid films.

        Checks visual, content, emotional, and pacing continuity
        for animation↔footage transitions. Scores each transition
        and flags hard breaks with fix suggestions.
        """
        base = self.validate(scenes=scenes)

        if len(scenes) < 2:
            base["hybrid_transitions"] = []
            base["hard_breaks_hybrid"] = []
            return base

        hybrid_transitions: list[dict[str, Any]] = []
        hard_breaks: list[str] = []
        suggestions: list[dict[str, Any]] = []

        for i in range(len(scenes) - 1):
            a = scenes[i]
            b = scenes[i + 1]

            from_type = a.get("scene_type", "talking_head")
            to_type = b.get("scene_type", "talking_head")
            from_tone = a.get("tone", "neutral")
            to_tone = b.get("tone", "neutral")
            from_dur = a.get("duration", 15)
            to_dur = b.get("duration", 15)

            visual = self._hybrid_visual_score(from_type, to_type)
            content = self._hybrid_content_score(a, b)
            emotional = self._hybrid_emotional_score(from_tone, to_tone, from_type, to_type)
            pacing = self._hybrid_pacing_score(from_dur, to_dur)

            score = round(
                visual["score"] * 0.30
                + content * 0.30
                + emotional["score"] * 0.25
                + pacing * 0.15,
                4,
            )

            issues: list[str] = visual.get("issues", []) + emotional.get("issues", [])

            hybrid_transitions.append({
                "from_scene": a.get("scene_id", a.get("id", f"scene_{i:02d}")),
                "to_scene": b.get("scene_id", b.get("id", f"scene_{i + 1:02d}")),
                "from_type": from_type,
                "to_type": to_type,
                "score": score,
                "detail": {
                    "visual": round(visual["score"], 4),
                    "content": round(content, 4),
                    "emotional": round(emotional["score"], 4),
                    "pacing": round(pacing, 4),
                },
                "issues": issues,
            })

            if score < 0.4:
                label = (
                    f"{a.get('scene_id', f'scene_{i:02d}')} → "
                    f"{b.get('scene_id', f'scene_{i + 1:02d}')}"
                )
                hard_breaks.append(label)
                suggestions.append({
                    "type": "fix_hybrid_transition",
                    "between": [i, i + 1],
                    "suggestions": [
                        "Consider adding a 1s black hold before this transition",
                        "Consider changing scene_type to 'composite' for smoother blend",
                        "Consider swapping scene order to improve emotional flow",
                    ],
                })

        base["hybrid_transitions"] = hybrid_transitions
        base["hard_breaks_hybrid"] = hard_breaks
        base["hybrid_suggestions"] = suggestions

        logger.info(
            "SceneTransitionValidator (hybrid): %d transitions, "
            "%d hard breaks",
            len(hybrid_transitions), len(hard_breaks),
        )

        return base

    @staticmethod
    def _hybrid_visual_score(
        from_type: str,
        to_type: str,
    ) -> dict[str, Any]:
        """Check visual transition type requirements."""
        issues: list[str] = []
        score = 1.0

        valid_transitions = {
            ("talking_head", "animated"): "fade",
            ("animated", "talking_head"): "fadeblack",
            ("talking_head", "composite"): "dissolve",
            ("composite", "animated"): "fade",
            ("animated", "composite"): "fade",
        }

        key = (from_type, to_type)
        if key in valid_transitions and from_type != to_type:
            pass
        elif from_type == to_type:
            pass
        else:
            issues.append(
                f"JARRING_TRANSITION: {from_type} → {to_type} "
                f"may need special handling"
            )
            score -= 0.2

        return {"score": score, "issues": issues}

    @staticmethod
    def _hybrid_content_score(
        a: dict[str, Any],
        b: dict[str, Any],
    ) -> float:
        """Narration flow across type transitions."""
        nar_a = a.get("narration", "")
        nar_b = b.get("narration", "")

        if not nar_a or not nar_b:
            return 0.5

        words_a = set(_content_words(nar_a))
        words_b = set(_content_words(nar_b))

        if not words_a or not words_b:
            return 0.5

        overlap = len(words_a & words_b) / len(words_a | words_b)
        return min(1.0, overlap * 5.0)

    @staticmethod
    def _hybrid_emotional_score(
        from_tone: str,
        to_tone: str,
        from_type: str,
        to_type: str,
    ) -> dict[str, Any]:
        """Score emotional continuity at type transitions."""
        issues: list[str] = []
        dist = _tone_distance(from_tone, to_tone)
        score = max(0.0, 1.0 - (dist / 1.7))

        if from_type != to_type and dist > 0.6:
            issues.append(
                f"EMOTIONAL_WHIPLASH: {from_tone} → {to_tone} "
                f"without bridge (distance={dist:.1f})"
            )
            score -= 0.2

        return {"score": max(0.0, score), "issues": issues}

    @staticmethod
    def _hybrid_pacing_score(
        from_dur: float,
        to_dur: float,
    ) -> float:
        """Pacing continuity based on scene durations."""
        if from_dur == 0 or to_dur == 0:
            return 0.5

        short = from_dur < 15 and to_dur < 15
        long_ = from_dur > 25 and to_dur > 25

        if short or long_:
            return 0.8
        return 0.6

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate transition analysis output. Returns issues (empty = ok)."""
        issues: list[str] = []

        transitions = result.get("transitions", [])
        avg = result.get("average_continuity", 0.0)
        hard_breaks = result.get("hard_breaks", [])

        if not (0.0 <= avg <= 1.0):
            issues.append(
                f"INVALID_AVG: average_continuity={avg} not in [0,1]"
            )

        for t in transitions:
            score = t.get("continuity_score", 0.0)
            if not (0.0 <= score <= 1.0):
                issues.append(
                    f"INVALID_SCORE: {t.get('from_scene', '?')} → "
                    f"{t.get('to_scene', '?')} score={score}"
                )

            if not t.get("from_scene") or not t.get("to_scene"):
                issues.append(
                    "MISSING_SCENE_ID: transition has empty scene reference"
                )

            detail = t.get("detail", {})
            for key in (
                "lexical_score", "tonal_score", "bridge_score",
                "entity_score", "temporal_score",
            ):
                val = detail.get(key, 0.0)
                if not (0.0 <= val <= 1.0):
                    issues.append(
                        f"INVALID_DETAIL: {t.get('from_scene', '?')} → "
                        f"{t.get('to_scene', '?')} {key}={val}"
                    )

            rec = t.get("recommended_transition", "")
            valid_transitions = {"dissolve", "fade", "cut_to_black", "long_black"}
            if rec and rec not in valid_transitions:
                issues.append(
                    f"INVALID_TRANSITION_TYPE: '{rec}' not in {valid_transitions}"
                )

        if transitions:
            actual_scores = [t["continuity_score"] for t in transitions]
            actual_avg = sum(actual_scores) / len(actual_scores)
            if abs(actual_avg - avg) > 0.01:
                issues.append(
                    f"AVG_MISMATCH: reported average={avg:.4f} "
                    f"but computed={actual_avg:.4f}"
                )

        for hb in hard_breaks:
            if "\u2192" not in hb:
                issues.append(
                    f"MALFORMED_BREAK: hard_break '{hb}' missing arrow"
                )

        if avg < 0.3 and len(transitions) >= 3:
            issues.append(
                f"CRITICAL_FLOW: average continuity {avg:.3f} — "
                f"narrative flow is severely broken"
            )

        return issues
