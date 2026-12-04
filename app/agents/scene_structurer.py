"""
High-Fidelity Scene Structuring Engine.

Segments a raw transcript into 8–14 scenes based on:

  1. **Natural event transitions**    — new actions or events beginning
  2. **Temporal shifts**              — time markers ("later", "the next day"…)
  3. **Emotional inflection points**  — shift in tone-indicative language
  4. **Explicit changes in subject**  — topic/entity discontinuity
  5. **Location changes**             — new place mentioned
  6. **Person introductions**         — new person referenced
  7. **Tense shifts**                 — past ↔ present transitions
  8. **Narrative ↔ reflection**       — shift between storytelling and commentary

Each scene receives a thematic label (introduction, arrival, trauma,
loss, survival, reflection, resilience, wisdom, closing) that helps
downstream agents make better editorial decisions.

Usage::

    from app.agents.scene_structurer import SceneStructurer

    engine = SceneStructurer()
    result = engine.segment(transcript, target_scenes=12)
    for scene in result["scenes"]:
        print(f"[{scene['label']}] {scene['scene_summary'][:60]}...")
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────

_MIN_SCENES = 8
_MAX_SCENES = 12

# ── Tone vocabulary (mirrors filmspec generator / emotional_arc) ──

VALID_TONES = frozenset({
    "grief", "fear", "despair", "confusion", "survival",
    "resilience", "reflection", "loss", "neutral",
})

_TONE_LEXICON: dict[str, list[str]] = {
    "grief": [
        "died", "death", "killed", "mourned", "funeral", "wept",
        "tears", "crying", "buried", "grave", "grief", "sorrow",
        "weeping", "passed away", "corpse", "lifeless",
    ],
    "fear": [
        "afraid", "scared", "terrified", "panic", "hiding", "ran",
        "flee", "fled", "escape", "danger", "soldiers", "shooting",
        "bomb", "explosion", "screamed", "raid", "chase", "trembling",
    ],
    "despair": [
        "hopeless", "nothing left", "abandoned", "alone", "starving",
        "hunger", "darkness", "agony", "broken", "destroyed",
        "unbearable", "endless", "hell", "suffering",
    ],
    "confusion": [
        "confused", "didn't know", "why", "bewildered", "shock",
        "stunned", "disbelief", "surreal", "chaos", "uncertain",
        "unexpected", "strange",
    ],
    "survival": [
        "survived", "alive", "kept going", "endured", "escaped",
        "managed", "shelter", "journey", "walked", "hid",
        "protected", "saved", "crossed",
    ],
    "resilience": [
        "strong", "courage", "determined", "persevere", "overcame",
        "rebuilt", "rebuild", "recovered", "despite", "refused",
        "never gave up", "spirit", "fought",
    ],
    "reflection": [
        "remember", "memory", "looking back", "years later", "think",
        "realize", "today", "grateful", "thankful", "lesson",
        "meaning", "wonder", "never forget", "story", "learned",
    ],
    "loss": [
        "lost", "gone", "missing", "taken", "never saw", "separated",
        "left behind", "destroyed", "empty", "vanished", "no more",
        "disappeared", "home", "village",
    ],
}

# ── Temporal boundary markers ─────────────────────────────────────

_TEMPORAL_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\b(?:the\s+)?next\s+(?:day|morning|week|month|year)\b",
        r"\byears?\s+later\b",
        r"\bmonths?\s+later\b",
        r"\bweeks?\s+later\b",
        r"\bdays?\s+later\b",
        r"\bafter\s+(?:that|the\s+war|liberation|a\s+while)\b",
        r"\bby\s+(?:then|that\s+time|the\s+time)\b",
        r"\bin\s+(?:19|20)\d{2}\b",
        r"\bthat\s+(?:night|morning|evening|winter|summer|spring|autumn)\b",
        r"\bone\s+(?:day|night|morning|evening)\b",
        r"\bwhen\s+(?:I|we|they)\s+(?:arrived|came|got|reached|returned)\b",
        r"\bmeanwhile\b",
        r"\beventually\b",
        r"\bfinally\b",
        r"\bsuddenly\b",
        r"\buntil\b",
    ]
]

# ── Event transition markers ─────────────────────────────────────

_EVENT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bwe\s+(?:moved|left|arrived|traveled|went|came)\b",
        r"\bthey\s+(?:took|came|arrested|deported|forced)\b",
        r"\bI\s+(?:decided|started|began|found|met|saw|heard)\b",
        r"\bit\s+was\s+(?:there|then|at\s+that\s+point)\b",
        r"\bthe\s+(?:war|fighting|bombing|shooting)\s+(?:started|began|ended|stopped)\b",
        r"\bwe\s+were\s+(?:taken|moved|sent|separated|reunited)\b",
    ]
]

# ── Location change markers ───────────────────────────────────────

_LOCATION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bin\s+(?:Auschwitz|Theresienstadt|Thereseen|Treblinka|Bergen-Belsen|"
        r"Dachau|Buchenwald|Warsaw|Krakow|Prague|Vienna|Berlin|Budapest|"
        r"Ostrava|England|London|America|Israel)\b",
        r"\b(?:arrived|came|went|moved|taken|deported|sent)\s+to\b",
        r"\bin\s+(?:the\s+)?(?:camp|ghetto|cellar|attic|station|barracks|"
        r"school|hospital|prison|forest|village|town|city)\b",
        r"\bat\s+(?:the\s+)?(?:gate|fence|border|crossing|station|port)\b",
    ]
]

# ── Person introduction markers ──────────────────────────────────

_PERSON_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bmy\s+(?:mother|father|brother|sister|grandmother|grandfather|"
        r"uncle|aunt|husband|wife|son|daughter|friend|neighbor)\b",
        r"\b(?:Mengele|the\s+(?:doctor|officer|commander|guard|soldier))\b",
        r"\ba\s+(?:man|woman|boy|girl|child|soldier|guard|officer)\s+(?:who|came|told)\b",
    ]
]

# ── Hybrid-aware transition markers ──────────────────────────────

_PREAMBLE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bI\s+remember\b",
        r"\bmy\s+(?:mother|father|grandmother|grandfather|sister|brother)\s+told\s+me\b",
        r"\bone\s+(?:day|night|morning|evening|time)\b",
        r"\bthere\s+was\s+(?:a\s+)?time\b",
        r"\bI\s+(?:can\s+)?still\s+(?:see|hear|feel|smell)\b",
        r"\bI\s+(?:will\s+)?never\s+forget\b",
        r"\blet\s+me\s+tell\s+you\b",
        r"\bwhat\s+(?:I\s+)?remember\s+(?:is|most)\b",
        r"\bit\s+was\s+(?:around|about|during)\b",
    ]
]

_DESCRIPTIVE_PASSAGE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bthere\s+(?:was|were)\s+(?:a\s+)?(?:train|truck|bus|house|building|camp|gate)\b",
        r"\bthe\s+(?:train|truck|road|street|sky|snow|rain|river|forest|field|mountain)\b",
        r"\bwe\s+(?:walked|marched|traveled|crossed|climbed|entered)\b",
        r"\bI\s+(?:could\s+)?see\s+(?:the|a)\b",
        r"\bthe\s+(?:soldiers|guards|officers)\s+(?:were|came|stood|marched)\b",
        r"\beverything\s+was\b",
        r"\bthe\s+(?:whole|entire)\s+(?:place|area|city|town|village)\b",
        r"\bit\s+(?:was|looked)\s+like\b",
    ]
]

_PERSONAL_EMOTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bI\s+(?:never|didn't|couldn't|can't)\s+(?:see|saw|forget|forgive)\b",
        r"\bI\s+(?:felt|feel|thought|knew|realized)\b",
        r"\bmy\s+heart\b",
        r"\bI\s+(?:was\s+)?(?:so\s+)?(?:scared|afraid|terrified|sad|angry|happy|relieved)\b",
        r"\bthat\s+was\s+the\s+(?:last|worst|hardest|most)\b",
        r"\bI\s+(?:lost|miss|loved|needed|wanted)\b",
        r"\bI\s+(?:still|always|sometimes|often|never)\s+(?:think|dream|cry|wonder)\b",
        r"\bto\s+this\s+day\b",
    ]
]

_INTERVIEWER_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"^\s*Q\s*:",
        r"^\s*(?:Interviewer|Question)\s*:",
        r"\b(?:can|could)\s+you\s+(?:tell|describe|explain|talk\s+about)\b",
        r"\bwhat\s+happened\s+(?:after|next|then|when)\b",
        r"\bhow\s+did\s+(?:you|that|it)\b",
        r"\bdo\s+you\s+remember\b",
    ]
]

# ── Tense shift detection ────────────────────────────────────────

_PAST_MARKERS = re.compile(
    r"\b(I was|we were|they were|I had|we had|it was|there was|"
    r"I went|we went|I saw|I heard|I felt|I knew|"
    r"he was|she was|came|took|gave|made|told|asked|said)\b",
    re.IGNORECASE,
)
_PRESENT_MARKERS = re.compile(
    r"\b(I think|I believe|I feel|I realize|I understand|"
    r"I know|I am|I have|you know|people can|people are|"
    r"today|now I|looking back|the lesson|the meaning|"
    r"it's something|it is|one can|one has)\b",
    re.IGNORECASE,
)

# ── Thematic labels ──────────────────────────────────────────────

_LABEL_KEYWORDS: dict[str, list[str]] = {
    "introduction": [
        "my name", "I am", "born", "this is a photo", "I was born",
        "from", "years old", "first",
    ],
    "arrival": [
        "arrived", "transport", "came to", "took us", "deported",
        "cattle car", "train", "journey", "sent to",
    ],
    "trauma": [
        "selection", "gas", "chamber", "shaved", "undress", "stripped",
        "shot", "killed", "beaten", "punishment", "mengele",
    ],
    "loss": [
        "mother", "father", "family", "lost", "never saw", "separated",
        "gone", "didn't come", "taken away", "goodbye",
    ],
    "survival": [
        "survived", "alive", "managed", "hid", "smuggled", "escaped",
        "food", "work", "kept going", "endured",
    ],
    "reflection": [
        "remember", "looking back", "years later", "I think", "realize",
        "understand", "psychology", "learned", "meaning",
    ],
    "resilience": [
        "not a victim", "survivor", "strong", "didn't succeed",
        "courage", "integrity", "soul", "inner self", "spirit",
    ],
    "wisdom": [
        "people are", "born neither", "potential", "destructiveness",
        "learn from", "lesson", "believe", "capacity",
    ],
    "closing": [
        "if you", "the best way", "never felt", "people can",
        "important", "must remember",
    ],
}

# ── Stop words for entity extraction ──────────────────────────────

_STOP_WORDS = frozenset({
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to",
    "for", "of", "with", "by", "from", "is", "was", "were", "are",
    "be", "been", "being", "have", "has", "had", "do", "does", "did",
    "will", "would", "could", "should", "may", "might", "shall",
    "can", "not", "no", "so", "if", "this", "that", "it", "its",
    "i", "me", "my", "we", "our", "us", "you", "your", "he", "she",
    "him", "her", "his", "they", "them", "their", "what", "which",
    "who", "whom", "how", "where", "there", "here", "very", "just",
    "about", "up", "out", "all", "some", "any", "each", "every",
    "into", "over", "after", "before", "between", "through", "during",
    "than", "then", "also", "too", "only", "still", "even", "now",
    "back", "much", "many", "more", "most", "such", "when", "while",
    "said", "told", "went", "got", "came", "one", "two", "like",
    "know", "knew", "think", "thought", "see", "saw", "tell",
})


class SceneStructurer:
    """Segments a transcript into scenes using linguistic boundary detection."""

    def segment(
        self,
        transcript: str,
        *,
        target_scenes: int | None = None,
        min_scenes: int = _MIN_SCENES,
        max_scenes: int = _MAX_SCENES,
        hybrid: bool = False,
    ) -> dict[str, Any]:
        """Segment *transcript* into scenes.

        Args:
            transcript:     Raw transcript text.
            target_scenes:  Target number of scenes. When set, overrides
                            min/max and uses merge/split to hit the target
                            while respecting natural boundaries.
            min_scenes:     Minimum number of scenes (used if target not set).
            max_scenes:     Maximum number of scenes (used if target not set).
            hybrid:         When True, applies additional boundary signals
                            optimised for hybrid-film visual transitions.

        Returns::

            {
                "scenes": [
                    {
                        "scene_id": "scene_01",
                        "index": 0,
                        "transcript_reference_start": <int>,
                        "transcript_reference_end": <int>,
                        "text": "<str>",
                        "scene_summary": "<str>",
                        "dominant_tone": "<str>",
                        "label": "<str>",
                        "key_entities": [<str>, ...]
                    },
                    ...
                ]
            }
        """
        if not transcript or not transcript.strip():
            return {"scenes": []}

        sentences = self._split_sentences(transcript)
        if not sentences:
            return {"scenes": []}

        if target_scenes is not None:
            eff_min = max(4, target_scenes - 2)
            eff_max = target_scenes + 2
        else:
            eff_min = min_scenes
            eff_max = max_scenes

        boundary_scores = self._score_boundaries(
            sentences, transcript, hybrid=hybrid,
        )
        boundaries = self._select_boundaries(
            boundary_scores, len(sentences), eff_min, eff_max,
        )

        scenes = self._build_scenes(sentences, boundaries, transcript)

        if target_scenes is not None:
            scenes = self._adjust_to_target(scenes, target_scenes, transcript)

        for i, scene in enumerate(scenes):
            scene["index"] = i
            scene["scene_id"] = f"scene_{i + 1:02d}"

        logger.info(
            "SceneStructurer: %d sentences → %d scenes  "
            "(target=%s, min=%d, max=%d, hybrid=%s)",
            len(sentences), len(scenes),
            target_scenes or "auto", eff_min, eff_max, hybrid,
        )

        return {"scenes": scenes}

    # ── Hybrid-aware entry point ──────────────────────────────────

    def segment_hybrid(
        self,
        transcript: str,
        *,
        target_scenes: int | None = None,
        words_per_second: float = 2.5,
    ) -> dict[str, Any]:
        """Segment *transcript* with hybrid-film-aware scene breaks.

        Adds transition hints, enforces hybrid duration constraints,
        and moves preamble phrases to the start of scenes.
        """
        result = self.segment(
            transcript,
            target_scenes=target_scenes,
            min_scenes=_MIN_SCENES,
            max_scenes=_MAX_SCENES,
            hybrid=True,
        )

        scenes = result.get("scenes", [])
        if not scenes:
            return result

        self._add_transition_hints(scenes)
        self._fix_preamble_placement(scenes, transcript)
        self._enforce_hybrid_duration(scenes, transcript, words_per_second)

        for i, scene in enumerate(scenes):
            scene["index"] = i
            scene["scene_id"] = f"scene_{i + 1:02d}"

        logger.info(
            "SceneStructurer (hybrid): %d scenes with transition hints",
            len(scenes),
        )
        result["scenes"] = scenes
        return result

    # ── Sentence splitting ────────────────────────────────────────

    @staticmethod
    def _split_sentences(transcript: str) -> list[dict[str, Any]]:
        """Split transcript into sentence-level segments with char offsets."""
        results: list[dict[str, Any]] = []
        pattern = re.compile(
            r'[^.!?\n]+(?:[.!?]+["\')\]]?\s*|\n+|$)',
            re.DOTALL,
        )
        for m in pattern.finditer(transcript):
            text = m.group().strip()
            if not text:
                continue
            results.append({
                "text": text,
                "start": m.start(),
                "end": m.end(),
            })
        return results

    # ── Boundary scoring ──────────────────────────────────────────

    def _score_boundaries(
        self,
        sentences: list[dict[str, Any]],
        transcript: str,
        *,
        hybrid: bool = False,
    ) -> list[float]:
        """Assign a boundary strength score (0.0–1.0) between consecutive sentences.

        ``scores[i]`` represents the strength of the boundary *before*
        sentence ``i`` (i.e. between sentence ``i-1`` and ``i``).
        ``scores[0]`` is always 0.0 (no boundary before the first sentence).

        When *hybrid* is True, additional signals boost breaks at points
        where the film should transition between talking-head and animation.
        """
        n = len(sentences)
        scores = [0.0] * n

        for i in range(1, n):
            prev_text = sentences[i - 1]["text"]
            curr_text = sentences[i]["text"]
            score = 0.0

            score += self._temporal_signal(curr_text) * 0.20
            score += self._event_signal(curr_text) * 0.15
            score += self._tone_shift_signal(prev_text, curr_text) * 0.15
            score += self._subject_shift_signal(prev_text, curr_text) * 0.10
            score += self._paragraph_signal(sentences[i - 1], sentences[i], transcript) * 0.08
            score += self._location_shift_signal(prev_text, curr_text) * 0.12
            score += self._person_shift_signal(prev_text, curr_text) * 0.08
            score += self._tense_shift_signal(prev_text, curr_text) * 0.12

            if hybrid:
                score += self._emotion_to_description_signal(prev_text, curr_text) * 0.20
                score += self._description_to_emotion_signal(prev_text, curr_text) * 0.18
                score += self._interviewer_break_signal(curr_text) * 0.25

            scores[i] = min(1.0, score)

        return scores

    @staticmethod
    def _temporal_signal(text: str) -> float:
        for pat in _TEMPORAL_PATTERNS:
            if pat.search(text):
                return 1.0
        return 0.0

    @staticmethod
    def _event_signal(text: str) -> float:
        for pat in _EVENT_PATTERNS:
            if pat.search(text):
                return 1.0
        return 0.0

    @staticmethod
    def _tone_shift_signal(prev: str, curr: str) -> float:
        """Detect emotional tone change between two sentences."""
        def _dominant(text: str) -> str | None:
            lower = text.lower()
            best_tone: str | None = None
            best_count = 0
            for tone, keywords in _TONE_LEXICON.items():
                count = sum(1 for kw in keywords if kw in lower)
                if count > best_count:
                    best_count = count
                    best_tone = tone
            return best_tone if best_count > 0 else None

        t_prev = _dominant(prev)
        t_curr = _dominant(curr)

        if t_prev is None or t_curr is None:
            return 0.0
        if t_prev == t_curr:
            return 0.0
        return 1.0

    @staticmethod
    def _subject_shift_signal(prev: str, curr: str) -> float:
        """Detect vocabulary discontinuity between consecutive sentences."""
        def _words(text: str) -> set[str]:
            return {
                w.lower()
                for w in re.findall(r"[a-zA-Z\u00C0-\u024F]{3,}", text)
                if w.lower() not in _STOP_WORDS
            }

        w_prev = _words(prev)
        w_curr = _words(curr)

        if not w_prev or not w_curr:
            return 0.0

        overlap = w_prev & w_curr
        smaller = min(len(w_prev), len(w_curr))
        overlap_ratio = len(overlap) / smaller if smaller else 0.0

        if overlap_ratio < 0.1:
            return 1.0
        if overlap_ratio < 0.25:
            return 0.5
        return 0.0

    @staticmethod
    def _paragraph_signal(
        prev: dict[str, Any],
        curr: dict[str, Any],
        transcript: str,
    ) -> float:
        """Detect paragraph breaks (double newlines) between sentences."""
        gap = transcript[prev["end"]:curr["start"]]
        if "\n\n" in gap or "\r\n\r\n" in gap:
            return 1.0
        if "\n" in gap:
            return 0.4
        return 0.0

    @staticmethod
    def _location_shift_signal(prev: str, curr: str) -> float:
        """Detect when a new location is mentioned."""
        def _locations(text: str) -> set[str]:
            locs: set[str] = set()
            for pat in _LOCATION_PATTERNS:
                for m in pat.finditer(text):
                    locs.add(m.group(0).lower())
            return locs

        prev_locs = _locations(prev)
        curr_locs = _locations(curr)
        if curr_locs and not curr_locs & prev_locs:
            return 1.0
        return 0.0

    @staticmethod
    def _person_shift_signal(prev: str, curr: str) -> float:
        """Detect when a new person is introduced."""
        def _persons(text: str) -> set[str]:
            persons: set[str] = set()
            for pat in _PERSON_PATTERNS:
                for m in pat.finditer(text):
                    persons.add(m.group(0).lower())
            return persons

        prev_p = _persons(prev)
        curr_p = _persons(curr)
        if curr_p and not curr_p & prev_p:
            return 1.0
        return 0.0

    @staticmethod
    def _tense_shift_signal(prev: str, curr: str) -> float:
        """Detect shift between past tense (narrative) and present tense (reflection)."""
        prev_past = len(_PAST_MARKERS.findall(prev))
        prev_present = len(_PRESENT_MARKERS.findall(prev))
        curr_past = len(_PAST_MARKERS.findall(curr))
        curr_present = len(_PRESENT_MARKERS.findall(curr))

        prev_is_past = prev_past > prev_present
        prev_is_present = prev_present > prev_past
        curr_is_past = curr_past > curr_present
        curr_is_present = curr_present > curr_past

        if (prev_is_past and curr_is_present) or (prev_is_present and curr_is_past):
            return 1.0
        return 0.0

    # ── Hybrid-aware boundary signals ────────────────────────────

    @staticmethod
    def _emotion_to_description_signal(prev: str, curr: str) -> float:
        """Break BEFORE a descriptive passage starts.

        The personal/emotional statement stays as talking_head; the
        visual description that follows becomes an animated scene.
        """
        prev_emotional = any(p.search(prev) for p in _PERSONAL_EMOTION_PATTERNS)
        curr_descriptive = any(p.search(curr) for p in _DESCRIPTIVE_PASSAGE_PATTERNS)
        if prev_emotional and curr_descriptive:
            return 1.0
        if curr_descriptive and any(p.search(curr) for p in _PREAMBLE_PATTERNS):
            return 0.8
        if curr_descriptive:
            return 0.4
        return 0.0

    @staticmethod
    def _description_to_emotion_signal(prev: str, curr: str) -> float:
        """Break BEFORE a return to personal emotion.

        The descriptive/visual passage stays animated; the personal
        emotional reflection that follows becomes talking_head.
        """
        prev_descriptive = any(p.search(prev) for p in _DESCRIPTIVE_PASSAGE_PATTERNS)
        curr_emotional = any(p.search(curr) for p in _PERSONAL_EMOTION_PATTERNS)
        if prev_descriptive and curr_emotional:
            return 1.0
        if curr_emotional:
            return 0.3
        return 0.0

    @staticmethod
    def _interviewer_break_signal(text: str) -> float:
        """Break BEFORE interviewer questions."""
        for pat in _INTERVIEWER_PATTERNS:
            if pat.search(text):
                return 1.0
        return 0.0

    # ── Transition hints ─────────────────────────────────────────

    def _add_transition_hints(self, scenes: list[dict[str, Any]]) -> None:
        """Add a ``transition_hint`` to each scene describing the recommended
        visual transition at its boundary with the next scene.

        Values:
          - ``emotion_to_description``: talking_head → animated
          - ``description_to_emotion``: animated → talking_head
          - ``continuation``: same visual type as previous
        """
        for i, scene in enumerate(scenes):
            if i == len(scenes) - 1:
                scene["transition_hint"] = "continuation"
                continue

            curr_text = scene.get("text", "")
            next_text = scenes[i + 1].get("text", "")

            curr_emotional = any(p.search(curr_text) for p in _PERSONAL_EMOTION_PATTERNS)
            curr_descriptive = any(p.search(curr_text) for p in _DESCRIPTIVE_PASSAGE_PATTERNS)
            next_emotional = any(p.search(next_text) for p in _PERSONAL_EMOTION_PATTERNS)
            next_descriptive = any(p.search(next_text) for p in _DESCRIPTIVE_PASSAGE_PATTERNS)
            next_interviewer = any(p.search(next_text) for p in _INTERVIEWER_PATTERNS)

            if next_interviewer:
                scene["transition_hint"] = "description_to_emotion"
            elif (curr_emotional or not curr_descriptive) and next_descriptive:
                scene["transition_hint"] = "emotion_to_description"
            elif curr_descriptive and (next_emotional or not next_descriptive):
                scene["transition_hint"] = "description_to_emotion"
            else:
                scene["transition_hint"] = "continuation"

    # ── Preamble placement ───────────────────────────────────────

    _WORDS_PER_SECOND = 2.5

    def _fix_preamble_placement(
        self,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> None:
        """Ensure preamble phrases sit at the START of a scene, not the end.

        If a preamble appears in the final sentence of a scene, move that
        sentence to the beginning of the next scene.
        """
        i = 0
        while i < len(scenes) - 1:
            text = scenes[i].get("text", "")
            sentences = self._split_sentences(text)
            if len(sentences) < 2:
                i += 1
                continue

            last_sent = sentences[-1]["text"]
            has_preamble = any(p.search(last_sent) for p in _PREAMBLE_PATTERNS)

            if has_preamble:
                remaining = " ".join(s["text"] for s in sentences[:-1])
                scenes[i]["text"] = remaining
                scenes[i]["scene_summary"] = self._summarise(remaining)
                scenes[i]["transcript_reference_end"] = (
                    scenes[i]["transcript_reference_start"] + len(remaining)
                )

                next_text = last_sent + " " + scenes[i + 1].get("text", "")
                scenes[i + 1]["text"] = next_text
                scenes[i + 1]["scene_summary"] = self._summarise(next_text)
                scenes[i + 1]["transcript_reference_start"] = (
                    scenes[i]["transcript_reference_end"]
                )

                logger.debug(
                    "Moved preamble '%s' from end of scene %d to start of scene %d",
                    last_sent[:40], i, i + 1,
                )

            i += 1

    # ── Hybrid duration enforcement ──────────────────────────────

    _HYBRID_MIN_S = 10.0
    _HYBRID_MAX_S = 45.0
    _TARGET_ANIMATED = (15.0, 25.0)
    _TARGET_TALKING_HEAD = (20.0, 35.0)

    def _enforce_hybrid_duration(
        self,
        scenes: list[dict[str, Any]],
        transcript: str,
        words_per_second: float = 2.5,
    ) -> None:
        """Split or merge scenes that fall outside hybrid duration bounds.

        Estimated duration = word_count / words_per_second.
        """
        changed = True
        iterations = 0
        while changed and iterations < 5:
            changed = False
            iterations += 1
            new_scenes: list[dict[str, Any]] = []

            for scene in scenes:
                text = scene.get("text", "")
                wc = len(text.split())
                est_duration = wc / max(words_per_second, 0.1)
                scene["estimated_duration_s"] = round(est_duration, 1)

                if est_duration > self._HYBRID_MAX_S:
                    split = self._try_split_scene(scene, transcript)
                    if split and len(split) == 2:
                        for s in split:
                            s_wc = len(s.get("text", "").split())
                            s["estimated_duration_s"] = round(
                                s_wc / max(words_per_second, 0.1), 1,
                            )
                        new_scenes.extend(split)
                        changed = True
                        continue

                new_scenes.append(scene)

            scenes.clear()
            scenes.extend(new_scenes)

            i = 0
            while i < len(scenes) - 1:
                text = scenes[i].get("text", "")
                wc = len(text.split())
                est = wc / max(words_per_second, 0.1)

                if est < self._HYBRID_MIN_S:
                    merged = self._merge_pair(scenes[i], scenes[i + 1])
                    m_wc = len(merged.get("text", "").split())
                    merged["estimated_duration_s"] = round(
                        m_wc / max(words_per_second, 0.1), 1,
                    )
                    scenes[i:i + 2] = [merged]
                    changed = True
                else:
                    i += 1

    def _merge_pair(
        self,
        a: dict[str, Any],
        b: dict[str, Any],
    ) -> dict[str, Any]:
        """Merge two adjacent scenes into one."""
        combined = a.get("text", "") + " " + b.get("text", "")
        return {
            "scene_id": a.get("scene_id", "scene_00"),
            "index": a.get("index", 0),
            "transcript_reference_start": a.get("transcript_reference_start", 0),
            "transcript_reference_end": b.get("transcript_reference_end", 0),
            "text": combined,
            "scene_summary": self._summarise(combined),
            "dominant_tone": self._dominant_tone(combined),
            "label": a.get("label", "reflection"),
            "key_entities": (
                a.get("key_entities", []) + b.get("key_entities", [])
            )[:8],
            "transition_hint": b.get("transition_hint", "continuation"),
        }

    # ── Boundary selection ────────────────────────────────────────

    @staticmethod
    def _select_boundaries(
        scores: list[float],
        n_sentences: int,
        min_scenes: int,
        max_scenes: int,
    ) -> list[int]:
        """Choose which boundaries to cut at, targeting min–max scenes.

        A cut at index *i* means a new scene starts at sentence *i*.
        Scene 0 always starts at sentence 0 (implicit).
        """
        if n_sentences <= min_scenes:
            return list(range(1, n_sentences))

        indexed = sorted(
            ((i, s) for i, s in enumerate(scores) if i > 0 and s > 0),
            key=lambda t: t[1],
            reverse=True,
        )

        target = min(max_scenes - 1, len(indexed))
        target = max(target, min_scenes - 1)

        candidates = sorted(i for i, _ in indexed[:target])

        if len(candidates) < min_scenes - 1:
            candidates = _fill_uniform(candidates, n_sentences, min_scenes - 1)

        candidates = _enforce_min_segment(candidates, n_sentences, min_size=2)

        return candidates

    # ── Scene construction ────────────────────────────────────────

    def _build_scenes(
        self,
        sentences: list[dict[str, Any]],
        boundaries: list[int],
        transcript: str,
    ) -> list[dict[str, Any]]:
        cuts = [0] + boundaries + [len(sentences)]
        scenes: list[dict[str, Any]] = []

        for idx in range(len(cuts) - 1):
            start_sent = cuts[idx]
            end_sent = cuts[idx + 1]
            segment_sents = sentences[start_sent:end_sent]

            if not segment_sents:
                continue

            text = " ".join(s["text"] for s in segment_sents)
            ref_start = segment_sents[0]["start"]
            ref_end = segment_sents[-1]["end"]

            scene = {
                "scene_id": f"scene_{idx + 1:02d}",
                "index": idx,
                "transcript_reference_start": ref_start,
                "transcript_reference_end": ref_end,
                "text": text,
                "scene_summary": self._summarise(text),
                "dominant_tone": self._dominant_tone(text),
                "label": self._assign_label(text, idx, len(cuts) - 1),
                "key_entities": self._extract_entities(text),
            }
            scenes.append(scene)

        return scenes

    # ── Tone assignment ───────────────────────────────────────────

    @staticmethod
    def _dominant_tone(text: str) -> str:
        lower = text.lower()
        best_tone = "neutral"
        best_count = 0

        for tone, keywords in _TONE_LEXICON.items():
            count = sum(1 for kw in keywords if kw in lower)
            if count > best_count:
                best_count = count
                best_tone = tone

        return best_tone

    # ── Summarisation ─────────────────────────────────────────────

    @staticmethod
    def _summarise(text: str) -> str:
        """Extract the first two sentences as a compact summary."""
        sents = re.split(r'(?<=[.!?])\s+', text.strip())
        summary_sents = sents[:2]
        summary = " ".join(summary_sents).strip()

        if len(summary) > 200:
            summary = summary[:197] + "..."

        return summary

    # ── Entity extraction ─────────────────────────────────────────

    @staticmethod
    def _extract_entities(text: str) -> list[str]:
        """Extract key entities: capitalised proper nouns and significant words."""
        entities: list[str] = []

        names = re.findall(
            r"(?:(?<=\s)|(?<=^))([A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,}"
            r"(?:\s+[A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,})*)",
            text,
        )
        sentence_starters = {
            m.group(1)
            for m in re.finditer(r'(?:^|[.!?]\s+)([A-Z][a-z]+)', text)
        }
        for name in names:
            first_word = name.split()[0]
            if first_word not in sentence_starters and name not in entities:
                entities.append(name)

        content_words = [
            w.lower()
            for w in re.findall(r"[a-zA-Z\u00C0-\u024F]{4,}", text)
            if w.lower() not in _STOP_WORDS
        ]
        freq = Counter(content_words)
        for word, count in freq.most_common(5):
            if count >= 2 and word not in [e.lower() for e in entities]:
                entities.append(word)

        return entities[:8]

    # ── Scene labeling ────────────────────────────────────────────

    @staticmethod
    def _assign_label(text: str, scene_idx: int, total_scenes: int) -> str:
        """Assign a thematic label to a scene."""
        lower = text.lower()

        if scene_idx == 0:
            for kw in _LABEL_KEYWORDS["introduction"]:
                if kw in lower:
                    return "introduction"

        if scene_idx == total_scenes - 1:
            for kw in _LABEL_KEYWORDS["closing"]:
                if kw in lower:
                    return "closing"

        best_label = "reflection"
        best_hits = 0
        for label, keywords in _LABEL_KEYWORDS.items():
            if label in ("introduction", "closing"):
                continue
            hits = sum(1 for kw in keywords if kw in lower)
            if hits > best_hits:
                best_hits = hits
                best_label = label

        pos_ratio = scene_idx / max(total_scenes - 1, 1)
        if best_hits == 0:
            if pos_ratio < 0.15:
                return "introduction"
            if pos_ratio > 0.85:
                return "closing"
            return "reflection"

        return best_label

    # ── Scene merging / splitting ─────────────────────────────────

    def _adjust_to_target(
        self,
        scenes: list[dict[str, Any]],
        target: int,
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Merge or split scenes to reach the target count."""
        scenes = self._merge_short_scenes(scenes)
        scenes = self._split_long_scenes(scenes, transcript)

        while len(scenes) > target and len(scenes) > 4:
            scenes = self._merge_weakest_pair(scenes)

        while len(scenes) < target:
            longest = max(range(len(scenes)),
                          key=lambda i: len(scenes[i].get("text", "")))
            split = self._try_split_scene(scenes[longest], transcript)
            if split and len(split) == 2:
                scenes = scenes[:longest] + split + scenes[longest + 1:]
            else:
                break

        return scenes

    def _merge_short_scenes(
        self,
        scenes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Merge consecutive short scenes (<30 words) with the same label."""
        if len(scenes) <= 2:
            return scenes

        merged: list[dict[str, Any]] = [scenes[0]]
        for scene in scenes[1:]:
            prev = merged[-1]
            prev_wc = len(prev.get("text", "").split())
            curr_wc = len(scene.get("text", "").split())

            if (prev_wc < 30 and curr_wc < 30 and
                    prev.get("label") == scene.get("label")):
                combined_text = prev.get("text", "") + " " + scene.get("text", "")
                prev["text"] = combined_text
                prev["transcript_reference_end"] = scene["transcript_reference_end"]
                prev["scene_summary"] = self._summarise(combined_text)
                prev["dominant_tone"] = self._dominant_tone(combined_text)
                prev["key_entities"] = self._extract_entities(combined_text)
                logger.debug("Merged short scenes: %s + %s",
                             prev.get("scene_id"), scene.get("scene_id"))
            else:
                merged.append(scene)

        return merged

    def _split_long_scenes(
        self,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Split scenes longer than 200 words at internal topic shifts."""
        result: list[dict[str, Any]] = []
        for scene in scenes:
            text = scene.get("text", "")
            if len(text.split()) > 200:
                split = self._try_split_scene(scene, transcript)
                if split:
                    result.extend(split)
                    continue
            result.append(scene)
        return result

    def _try_split_scene(
        self,
        scene: dict[str, Any],
        transcript: str,
    ) -> list[dict[str, Any]] | None:
        """Try to split a scene at the best internal boundary."""
        text = scene.get("text", "")
        sentences = self._split_sentences(text)
        if len(sentences) < 4:
            return None

        best_idx = -1
        best_score = 0.0
        mid_range = range(len(sentences) // 4, len(sentences) * 3 // 4 + 1)

        for i in mid_range:
            if i == 0 or i >= len(sentences):
                continue
            prev_t = sentences[i - 1]["text"]
            curr_t = sentences[i]["text"]
            score = (
                self._tense_shift_signal(prev_t, curr_t) * 0.3
                + self._location_shift_signal(prev_t, curr_t) * 0.25
                + self._subject_shift_signal(prev_t, curr_t) * 0.2
                + self._tone_shift_signal(prev_t, curr_t) * 0.15
                + self._person_shift_signal(prev_t, curr_t) * 0.1
            )
            if score > best_score:
                best_score = score
                best_idx = i

        if best_idx < 0 or best_score < 0.1:
            mid = len(sentences) // 2
            best_idx = mid

        text_a = " ".join(s["text"] for s in sentences[:best_idx])
        text_b = " ".join(s["text"] for s in sentences[best_idx:])
        ref_start = scene["transcript_reference_start"]
        ref_end = scene["transcript_reference_end"]
        mid_offset = ref_start + len(text_a) + 1

        scene_a = {
            "scene_id": scene["scene_id"],
            "index": scene.get("index", 0),
            "transcript_reference_start": ref_start,
            "transcript_reference_end": min(mid_offset, ref_end),
            "text": text_a,
            "scene_summary": self._summarise(text_a),
            "dominant_tone": self._dominant_tone(text_a),
            "label": self._assign_label(text_a, scene.get("index", 0),
                                         scene.get("index", 0) + 2),
            "key_entities": self._extract_entities(text_a),
        }
        scene_b = {
            "scene_id": scene["scene_id"] + "b",
            "index": scene.get("index", 0) + 1,
            "transcript_reference_start": min(mid_offset, ref_end),
            "transcript_reference_end": ref_end,
            "text": text_b,
            "scene_summary": self._summarise(text_b),
            "dominant_tone": self._dominant_tone(text_b),
            "label": self._assign_label(text_b, scene.get("index", 0) + 1,
                                         scene.get("index", 0) + 2),
            "key_entities": self._extract_entities(text_b),
        }
        return [scene_a, scene_b]

    @staticmethod
    def _merge_weakest_pair(
        scenes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Merge the pair of consecutive scenes with the most similar labels."""
        if len(scenes) <= 2:
            return scenes

        best_pair = 0
        best_similarity = -1.0

        for i in range(len(scenes) - 1):
            sim = 0.0
            if scenes[i].get("label") == scenes[i + 1].get("label"):
                sim += 1.0
            if scenes[i].get("dominant_tone") == scenes[i + 1].get("dominant_tone"):
                sim += 0.5
            w_a = len(scenes[i].get("text", "").split())
            w_b = len(scenes[i + 1].get("text", "").split())
            sim += 1.0 / (1 + abs(w_a - w_b) / max(w_a, w_b, 1))
            if sim > best_similarity:
                best_similarity = sim
                best_pair = i

        a = scenes[best_pair]
        b = scenes[best_pair + 1]
        combined = a.get("text", "") + " " + b.get("text", "")
        merged = {
            "scene_id": a["scene_id"],
            "index": a.get("index", 0),
            "transcript_reference_start": a["transcript_reference_start"],
            "transcript_reference_end": b["transcript_reference_end"],
            "text": combined,
            "scene_summary": combined[:200].rsplit(".", 1)[0] + "." if "." in combined[:200] else combined[:200],
            "dominant_tone": a.get("dominant_tone", "neutral"),
            "label": a.get("label", "reflection"),
            "key_entities": (a.get("key_entities", []) + b.get("key_entities", []))[:8],
        }

        return scenes[:best_pair] + [merged] + scenes[best_pair + 2:]

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(
        result: dict[str, Any],
        transcript: str,
    ) -> list[str]:
        """Validate structuring output. Returns list of issues (empty = ok)."""
        issues: list[str] = []
        scenes = result.get("scenes", [])

        if not scenes:
            issues.append("NO_SCENES: structuring produced zero scenes")
            return issues

        if len(scenes) < _MIN_SCENES:
            issues.append(
                f"TOO_FEW_SCENES: {len(scenes)} < minimum {_MIN_SCENES}"
            )
        if len(scenes) > _MAX_SCENES:
            issues.append(
                f"TOO_MANY_SCENES: {len(scenes)} > maximum {_MAX_SCENES}"
            )

        prev_end = -1
        for i, scene in enumerate(scenes):
            start = scene.get("transcript_reference_start", -1)
            end = scene.get("transcript_reference_end", -1)

            if start < 0 or end < 0 or end <= start:
                issues.append(f"INVALID_REFS: scene_{i+1:02d} has bad indices")
                continue

            if start < prev_end:
                issues.append(
                    f"OVERLAPPING: scene_{i+1:02d} starts at {start} "
                    f"but previous scene ends at {prev_end}"
                )

            referenced_text = transcript[start:end].strip()
            if not referenced_text:
                issues.append(
                    f"EMPTY_REFERENCE: scene_{i+1:02d} maps to empty transcript slice"
                )

            if scene.get("dominant_tone", "") not in VALID_TONES:
                issues.append(
                    f"INVALID_TONE: scene_{i+1:02d} has tone "
                    f"'{scene.get('dominant_tone')}'"
                )

            prev_end = end

        total_coverage = sum(
            s["transcript_reference_end"] - s["transcript_reference_start"]
            for s in scenes
        )
        tx_len = len(transcript.strip())
        if tx_len > 0 and total_coverage / tx_len < 0.5:
            issues.append(
                f"LOW_COVERAGE: scenes cover only "
                f"{total_coverage / tx_len:.0%} of the transcript"
            )

        return issues


# ── Helpers ───────────────────────────────────────────────────────

def _fill_uniform(
    existing: list[int],
    n_sentences: int,
    target_count: int,
) -> list[int]:
    """Add evenly-spaced boundaries to reach *target_count* cuts."""
    result = set(existing)
    if n_sentences <= 1:
        return sorted(result)

    step = n_sentences / (target_count + 1)
    for k in range(1, target_count + 1):
        candidate = int(round(step * k))
        if 0 < candidate < n_sentences:
            result.add(candidate)
        if len(result) >= target_count:
            break

    return sorted(result)[:target_count]


def _enforce_min_segment(
    boundaries: list[int],
    n_sentences: int,
    min_size: int = 2,
) -> list[int]:
    """Drop boundaries that would create segments shorter than *min_size*."""
    if not boundaries:
        return boundaries

    filtered: list[int] = []
    prev = 0
    for b in sorted(boundaries):
        if b - prev >= min_size:
            filtered.append(b)
            prev = b

    if n_sentences - prev < min_size and filtered:
        filtered.pop()

    return filtered
