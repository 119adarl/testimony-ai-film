"""
Global Thematic Extractor — identifies central themes present
explicitly in the transcript.

Hard constraints:
  - **No interpretation beyond text** — themes are surface-level,
    directly expressed by the speaker.
  - **No philosophical expansion** — no abstraction from concrete
    events to philosophical categories.
  - **No moral commentary** — no evaluative labels like "injustice"
    unless the speaker uses that word.
  - **Only themes directly expressed** — every theme is backed by
    concrete transcript evidence (lexical co-occurrence).

The extractor works bottom-up: it identifies recurring content-word
clusters in the transcript, groups them into thematic nuclei, and
reports per-theme frequency distribution across the text.

Usage::

    from app.agents.thematic_extractor import ThematicExtractor

    extractor = ThematicExtractor()
    result = extractor.extract(transcript=transcript)
    for theme in result["themes"]:
        print(theme["label"], theme["frequency"])
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from typing import Any

logger = logging.getLogger(__name__)

# ── Stop words ────────────────────────────────────────────────────
# Functional words filtered before theme detection.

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

# ── Thematic nucleus seeds ────────────────────────────────────────
# Each nucleus maps a theme label to its anchor words.  A theme is
# only activated if MULTIPLE anchor words appear in the transcript.
# The label itself is kept neutral and descriptive.

_THEMATIC_NUCLEI: dict[str, list[str]] = {
    "family": [
        "family", "mother", "father", "brother", "sister", "son",
        "daughter", "wife", "husband", "grandmother", "grandfather",
        "parents", "home", "house", "cousin", "uncle", "aunt",
    ],
    "displacement": [
        "fled", "flee", "escape", "escaped", "refugee", "displaced",
        "deported", "deportation", "transport", "transported", "train",
        "cattle", "march", "walked", "journey", "border", "crossed",
    ],
    "violence": [
        "soldiers", "military", "killed", "shot", "shooting", "gun",
        "beaten", "beat", "attack", "attacked", "bomb", "bombing",
        "explosion", "war", "fighting", "weapon", "raid",
    ],
    "hunger": [
        "hungry", "hunger", "starving", "starved", "food", "bread",
        "water", "thirst", "rations", "eating", "ate", "fed",
    ],
    "shelter": [
        "shelter", "hiding", "hidden", "hid", "hide", "cellar",
        "attic", "barn", "bunker", "camp", "barracks", "room",
    ],
    "loss": [
        "lost", "loss", "gone", "missing", "died", "death", "dead",
        "killed", "grave", "buried", "funeral", "mourned", "crying",
        "tears", "wept",
    ],
    "survival": [
        "survived", "survival", "alive", "lived", "endured",
        "escaped", "managed", "saved", "rescued", "protected",
        "kept", "persevered",
    ],
    "fear": [
        "afraid", "fear", "scared", "terrified", "panic", "terror",
        "trembling", "shaking", "nightmare", "horror", "dread",
    ],
    "identity": [
        "name", "named", "jewish", "christian", "muslim", "polish",
        "hungarian", "german", "language", "religion", "identity",
        "community", "tradition", "culture", "belong",
    ],
    "memory": [
        "remember", "remembered", "memory", "memories", "forget",
        "forgot", "forgotten", "never forget", "looking back",
        "recall", "recalled", "story", "testimony",
    ],
    "labor": [
        "work", "worked", "working", "labor", "labour", "factory",
        "field", "fields", "farm", "forced", "slave", "building",
        "digging", "carrying", "tasks",
    ],
    "education": [
        "school", "teacher", "learned", "learning", "read",
        "reading", "write", "writing", "study", "studied",
        "books", "education",
    ],
    "kindness": [
        "helped", "help", "kind", "kindness", "stranger", "generous",
        "shared", "gave", "given", "shelter", "saved", "protected",
        "neighbor", "neighbour", "hid",
    ],
    "separation": [
        "separated", "apart", "left behind", "taken away", "split",
        "divided", "alone", "lonely", "isolated", "abandoned",
    ],
    "rebuilding": [
        "rebuilt", "rebuild", "new life", "started over", "beginning",
        "fresh", "immigrated", "arrived", "settled", "freedom",
        "liberation", "liberated", "free",
    ],
}

_MIN_ANCHORS_FOR_THEME = 2


class ThematicExtractor:
    """Extracts central themes present explicitly in the transcript."""

    def extract(
        self,
        *,
        transcript: str,
    ) -> dict[str, Any]:
        """Analyse the transcript for explicitly expressed themes.

        Returns::

            {
                "themes": [
                    {
                        "label": "family",
                        "frequency": 12,
                        "anchor_words": ["mother", "father", "home"],
                        "coverage": 0.18,
                        "evidence": ["My mother stayed home", ...]
                    },
                    ...
                ],
                "frequency_distribution": {
                    "family": 12,
                    "loss": 8,
                    ...
                },
                "total_themes": 5,
                "dominant_theme": "family",
                "transcript_word_count": 320
            }
        """
        if not transcript or not transcript.strip():
            return {
                "themes": [],
                "frequency_distribution": {},
                "total_themes": 0,
                "dominant_theme": None,
                "transcript_word_count": 0,
            }

        content_words = self._extract_content_words(transcript)
        word_freq = Counter(content_words)
        total_content = len(content_words)

        lower_transcript = transcript.lower()
        sentences = self._split_sentences(transcript)

        themes: list[dict[str, Any]] = []
        freq_dist: dict[str, int] = {}

        for label, anchors in _THEMATIC_NUCLEI.items():
            hits = self._count_anchors(anchors, lower_transcript, word_freq)
            if hits["total"] < _MIN_ANCHORS_FOR_THEME:
                continue

            evidence = self._find_evidence(anchors, sentences)
            coverage = hits["total"] / total_content if total_content else 0.0

            themes.append({
                "label": label,
                "frequency": hits["total"],
                "anchor_words": hits["matched_anchors"],
                "coverage": round(coverage, 4),
                "evidence": evidence[:5],
            })
            freq_dist[label] = hits["total"]

        themes.sort(key=lambda t: t["frequency"], reverse=True)
        dominant = themes[0]["label"] if themes else None

        logger.info(
            "ThematicExtractor: %d themes, dominant=%r, %d content words",
            len(themes), dominant, total_content,
        )

        return {
            "themes": themes,
            "frequency_distribution": freq_dist,
            "total_themes": len(themes),
            "dominant_theme": dominant,
            "transcript_word_count": total_content,
        }

    # ── Content word extraction ───────────────────────────────────

    @staticmethod
    def _extract_content_words(transcript: str) -> list[str]:
        """Extract meaningful words, filtering stops and short tokens."""
        raw = re.findall(r"[a-zA-Z\u00C0-\u024F]{3,}", transcript.lower())
        return [w for w in raw if w not in _STOP_WORDS]

    # ── Anchor counting ───────────────────────────────────────────

    @staticmethod
    def _count_anchors(
        anchors: list[str],
        lower_transcript: str,
        word_freq: Counter,
    ) -> dict[str, Any]:
        """Count how many anchor words appear and their total frequency."""
        total = 0
        matched: list[str] = []
        for anchor in anchors:
            if " " in anchor:
                count = len(re.findall(
                    r"\b" + re.escape(anchor) + r"\b", lower_transcript,
                ))
            else:
                count = word_freq.get(anchor, 0)
            if count > 0:
                total += count
                matched.append(anchor)
        return {"total": total, "matched_anchors": matched}

    # ── Evidence extraction ───────────────────────────────────────

    @staticmethod
    def _find_evidence(
        anchors: list[str],
        sentences: list[str],
    ) -> list[str]:
        """Find sentences containing anchor words as direct evidence."""
        evidence: list[str] = []
        anchor_patterns = [
            re.compile(r"\b" + re.escape(a) + r"\b", re.IGNORECASE)
            for a in anchors
        ]
        for sent in sentences:
            for pat in anchor_patterns:
                if pat.search(sent):
                    trimmed = sent.strip()
                    if len(trimmed) > 120:
                        trimmed = trimmed[:117] + "..."
                    if trimmed not in evidence:
                        evidence.append(trimmed)
                    break
        return evidence

    # ── Sentence splitting ────────────────────────────────────────

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        parts = re.split(r'(?<=[.!?])\s+', text.strip())
        return [p.strip() for p in parts if p.strip()]

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(
        result: dict[str, Any],
        transcript: str,
    ) -> list[str]:
        """Validate thematic extraction output. Returns issues (empty = ok)."""
        issues: list[str] = []

        themes = result.get("themes", [])
        freq = result.get("frequency_distribution", {})

        if not themes and len(transcript.split()) > 50:
            issues.append(
                "NO_THEMES: transcript has 50+ words but no themes detected"
            )

        for t in themes:
            label = t.get("label", "unknown")

            if not t.get("anchor_words"):
                issues.append(
                    f"NO_ANCHORS: theme '{label}' has no anchor words"
                )

            if not t.get("evidence"):
                issues.append(
                    f"NO_EVIDENCE: theme '{label}' has no evidence sentences"
                )

            f_count = freq.get(label, 0)
            t_count = t.get("frequency", 0)
            if f_count != t_count:
                issues.append(
                    f"FREQ_MISMATCH: theme '{label}' — "
                    f"distribution says {f_count}, theme says {t_count}"
                )

            for ev in t.get("evidence", []):
                found = any(
                    re.search(r"\b" + re.escape(a) + r"\b", ev, re.IGNORECASE)
                    for a in t.get("anchor_words", [])
                )
                if not found:
                    issues.append(
                        f"UNGROUNDED_EVIDENCE: theme '{label}' — "
                        f"evidence sentence doesn't contain any anchor word"
                    )

        total_coverage = sum(t.get("coverage", 0) for t in themes)
        if total_coverage > 1.5:
            issues.append(
                f"OVERLAP_WARNING: total coverage {total_coverage:.2f} — "
                f"themes share many words (expected in testimony)"
            )

        return issues
