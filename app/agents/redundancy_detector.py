"""
Redundancy Detector — flags duplicate or near-duplicate content
across scene narrations.

Hard constraints:
  - Flag scene pairs sharing **>40%** of content words.
  - Flag repeated phrases (**3+ consecutive words**) appearing in
    multiple scenes.
  - **No semantic similarity** — lexical overlap only.
  - **No removal** — detection and flagging only; the agent never
    modifies narration text.

Content words are computed after stripping functional/stop words,
so structural similarity from common articles and prepositions
does not inflate overlap ratios.

Usage::

    from app.agents.redundancy_detector import RedundancyDetector

    detector = RedundancyDetector()
    result = detector.detect(scenes=spec["scenes"])
    for pair in result["redundancy_pairs"]:
        print(pair["scene_a"], pair["scene_b"], pair["overlap_ratio"])
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any

logger = logging.getLogger(__name__)

_OVERLAP_THRESHOLD = 0.40
_MIN_PHRASE_LEN = 3

# ── Stop words ────────────────────────────────────────────────────
# Functional words filtered before content-word comparison.
# Shared with thematic_extractor for consistency.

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
    "first", "last", "next", "because", "since", "until", "though",
    "already", "enough", "really", "quite", "again", "always",
    "never", "often", "sometimes", "away", "around", "down",
    "something", "someone", "nothing", "everything", "anything",
    "everyone", "take", "took", "make", "made", "thing", "things",
    "way", "time", "times", "day", "days", "year", "years",
    "people", "man", "men", "woman", "women", "child", "children",
})


def _extract_content_words(text: str) -> list[str]:
    """Extract meaningful words, filtering stops and short tokens."""
    raw = re.findall(r"[a-zA-Z\u00C0-\u024F]{3,}", text.lower())
    return [w for w in raw if w not in _STOP_WORDS]


def _extract_all_words(text: str) -> list[str]:
    """Extract all lowercased words (including stops) for phrase matching."""
    return re.findall(r"[a-z']+", text.lower())


def _ngrams(words: list[str], n: int) -> list[tuple[str, ...]]:
    """Generate n-grams from a word list."""
    return [tuple(words[i : i + n]) for i in range(len(words) - n + 1)]


class RedundancyDetector:
    """Detects duplicate or near-duplicate content across scenes."""

    def detect(
        self,
        *,
        scenes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Analyse all scene narrations for redundancy.

        Returns::

            {
                "redundancy_pairs": [
                    {
                        "scene_a": "scene_01",
                        "scene_b": "scene_03",
                        "overlap_ratio": 0.52,
                        "shared_phrases": [
                            "my mother grabbed",
                            "the fear in her eyes"
                        ]
                    },
                    ...
                ],
                "total_redundant_pairs": 1,
                "max_overlap_ratio": 0.52
            }
        """
        if len(scenes) < 2:
            return {
                "redundancy_pairs": [],
                "total_redundant_pairs": 0,
                "max_overlap_ratio": 0.0,
            }

        scene_data = self._prepare_scenes(scenes)
        pairs = self._compare_all_pairs(scene_data)

        max_ratio = max(
            (p["overlap_ratio"] for p in pairs), default=0.0,
        )

        logger.info(
            "RedundancyDetector: %d pairs flagged out of %d comparisons, "
            "max_overlap=%.3f",
            len(pairs),
            len(scene_data) * (len(scene_data) - 1) // 2,
            max_ratio,
        )

        return {
            "redundancy_pairs": pairs,
            "total_redundant_pairs": len(pairs),
            "max_overlap_ratio": round(max_ratio, 4),
        }

    # ── Scene preparation ─────────────────────────────────────────

    @staticmethod
    def _prepare_scenes(
        scenes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Extract narration text, content words, and all-words from
        each scene for comparison."""
        prepared: list[dict[str, Any]] = []
        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            narration = ""
            for key in ("narration", "narration_text", "script"):
                val = scene.get(key)
                if val and isinstance(val, str) and val.strip():
                    narration = val.strip()
                    break

            if not narration:
                continue

            content_words = _extract_content_words(narration)
            all_words = _extract_all_words(narration)

            prepared.append({
                "scene_id": scene_id,
                "narration": narration,
                "content_words": content_words,
                "content_set": set(content_words),
                "content_counter": Counter(content_words),
                "all_words": all_words,
            })

        return prepared

    # ── Pairwise comparison ───────────────────────────────────────

    def _compare_all_pairs(
        self,
        scene_data: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Compare every pair of scenes for content overlap and
        repeated phrases."""
        pairs: list[dict[str, Any]] = []

        for i in range(len(scene_data)):
            for j in range(i + 1, len(scene_data)):
                a = scene_data[i]
                b = scene_data[j]

                overlap_ratio = self._content_overlap(a, b)
                shared_phrases = self._shared_phrases(a, b)

                if (overlap_ratio > _OVERLAP_THRESHOLD
                        or shared_phrases):
                    pairs.append({
                        "scene_a": a["scene_id"],
                        "scene_b": b["scene_id"],
                        "overlap_ratio": round(overlap_ratio, 4),
                        "shared_phrases": shared_phrases,
                    })

        pairs.sort(key=lambda p: p["overlap_ratio"], reverse=True)
        return pairs

    # ── Content word overlap ──────────────────────────────────────

    @staticmethod
    def _content_overlap(
        a: dict[str, Any],
        b: dict[str, Any],
    ) -> float:
        """Compute the Jaccard-like overlap ratio of content words
        between two scenes.

        Uses multiset intersection divided by multiset union to
        handle repeated words fairly.
        """
        ca: Counter = a["content_counter"]
        cb: Counter = b["content_counter"]

        if not ca or not cb:
            return 0.0

        intersection = sum((ca & cb).values())
        union = sum((ca | cb).values())

        if union == 0:
            return 0.0

        return intersection / union

    # ── Shared phrase detection ───────────────────────────────────

    @staticmethod
    def _shared_phrases(
        a: dict[str, Any],
        b: dict[str, Any],
    ) -> list[str]:
        """Find phrases of 3+ consecutive words that appear in both
        scenes' narrations.

        Uses all words (including stops) because phrase matching
        must be exact lexical sequence matching.
        """
        words_a = a["all_words"]
        words_b = b["all_words"]

        if len(words_a) < _MIN_PHRASE_LEN or len(words_b) < _MIN_PHRASE_LEN:
            return []

        grams_b: set[tuple[str, ...]] = set()
        for n in range(_MIN_PHRASE_LEN, min(len(words_b), 12) + 1):
            grams_b.update(_ngrams(words_b, n))

        shared: list[str] = []
        seen_subs: set[str] = set()

        for n in range(min(len(words_a), 12), _MIN_PHRASE_LEN - 1, -1):
            for gram in _ngrams(words_a, n):
                if gram in grams_b:
                    phrase = " ".join(gram)
                    is_sub = any(phrase in existing for existing in seen_subs)
                    if not is_sub:
                        seen_subs.add(phrase)
                        shared.append(phrase)

        shared.sort(key=len, reverse=True)
        return shared[:10]

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate redundancy detection output. Returns issues (empty = ok)."""
        issues: list[str] = []

        pairs = result.get("redundancy_pairs", [])
        total = result.get("total_redundant_pairs", 0)

        if len(pairs) != total:
            issues.append(
                f"COUNT_MISMATCH: redundancy_pairs has {len(pairs)} "
                f"entries but total_redundant_pairs={total}"
            )

        max_ratio = result.get("max_overlap_ratio", 0.0)
        if not (0.0 <= max_ratio <= 1.0):
            issues.append(
                f"INVALID_RATIO: max_overlap_ratio={max_ratio} "
                f"not in [0,1]"
            )

        seen_pair_keys: set[str] = set()
        for pair in pairs:
            sa = pair.get("scene_a", "?")
            sb = pair.get("scene_b", "?")
            ratio = pair.get("overlap_ratio", 0.0)
            phrases = pair.get("shared_phrases", [])

            pair_key = f"{sa}::{sb}"
            if pair_key in seen_pair_keys:
                issues.append(f"DUPLICATE_PAIR: {sa} / {sb} appears twice")
            seen_pair_keys.add(pair_key)

            if not (0.0 <= ratio <= 1.0):
                issues.append(
                    f"INVALID_PAIR_RATIO: {sa}/{sb} ratio={ratio}"
                )

            if ratio > max_ratio + 0.001:
                issues.append(
                    f"MAX_INCONSISTENCY: pair {sa}/{sb} ratio={ratio:.4f} "
                    f"> max_overlap_ratio={max_ratio:.4f}"
                )

            for phrase in phrases:
                word_count = len(phrase.split())
                if word_count < _MIN_PHRASE_LEN:
                    issues.append(
                        f"SHORT_PHRASE: {sa}/{sb} phrase '{phrase}' "
                        f"has {word_count} words (min={_MIN_PHRASE_LEN})"
                    )

        return issues
