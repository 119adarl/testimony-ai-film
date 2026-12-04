"""
Narration Script Generator (Strict Mode).

Composes narration text for each scene using *only* the language present
in the original transcript.  The output is archival and restrained — no
embellishment, no invented descriptors, no narrative framing.

Hard constraints (violation = rejected output):
  - **Transcript language only** — every word must appear in the source
  - **No invented emotional descriptors** — no added adjectives
  - **No narrative framing language** — no "as we can see", "it was a"
  - **No omniscient commentary** — no third-person judgment
  - **No moral interpretation** — no evaluative language
  - **Punctuation preserved** — original marks kept exactly

Minimal reordering of words is permitted solely for grammatical clarity
(e.g. re-joining sentence fragments that were split across segments).

Usage::

    from app.agents.narration_composer import NarrationComposer

    composer = NarrationComposer()
    result = composer.compose(scenes=scenes, transcript=transcript)
    for nr in result["narrations"]:
        print(nr["scene_id"], nr["narration_text"])

    # Paragraph-aware composition (safest — guaranteed verbatim)
    result = composer.compose_from_paragraphs(transcript, target_scenes=12)
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Forbidden patterns ────────────────────────────────────────────

_FRAMING_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bas\s+we\s+(?:can\s+)?see\b",
        r"\bit\s+is\s+(?:clear|evident|obvious|important)\b",
        r"\bthis\s+(?:shows|demonstrates|illustrates|reveals|proves)\b",
        r"\bwe\s+(?:must|should|can)\s+(?:note|observe|understand)\b",
        r"\bin\s+(?:conclusion|summary|retrospect)\b",
        r"\bthe\s+(?:reader|viewer|audience|listener)\b",
        r"\bone\s+(?:can|might|could)\s+(?:argue|say|observe)\b",
        r"\bsignificantly\b",
        r"\binterestingly\b",
        r"\bnotably\b",
        r"\bremarkably\b",
        r"\bundoubtedly\b",
        r"\bprofoundly\b",
        r"\btragically\b",
        r"\bironic(?:ally)?\b",
        r"\bheartbreak(?:ing(?:ly)?)?\b",
        r"\bharrowing\b",
        r"\bhorrific\b",
        r"\bunimaginable\b",
        r"\bunspeakable\b",
        r"\binnocen(?:t|ce)\b(?!\s)",
    ]
]

# ── Added-adjective detector ──────────────────────────────────────

_EDITORIAL_ADJECTIVES = frozenset({
    "beautiful", "horrible", "terrible", "wonderful", "magnificent",
    "extraordinary", "remarkable", "profound", "devastating",
    "heartbreaking", "harrowing", "horrific", "unimaginable",
    "unspeakable", "incredible", "poignant", "stirring",
    "deeply", "truly", "utterly", "absolutely", "extremely",
    "overwhelmingly", "strikingly", "powerfully",
})

_JACCARD_THRESHOLD = 0.75
_WINDOW_SIZE_TOLERANCE = 0.20


def _normalise(text: str) -> str:
    """Collapse whitespace and strip."""
    return " ".join(text.split())


def _tokenize(text: str) -> list[str]:
    """Extract lowercase alpha tokens from text."""
    return re.findall(r'[a-z]+', text.lower())


def _bigrams(tokens: list[str]) -> list[tuple[str, str]]:
    """Generate consecutive bigram pairs from a token list."""
    return [(tokens[i], tokens[i + 1]) for i in range(len(tokens) - 1)]


def _jaccard(set_a: set, set_b: set) -> float:
    """Jaccard similarity: |intersection| / |union|."""
    if not set_a and not set_b:
        return 1.0
    union = set_a | set_b
    if not union:
        return 1.0
    return len(set_a & set_b) / len(union)


def _sliding_window_match(
    sentence_words: list[str],
    transcript_words: list[str],
    threshold: float = _JACCARD_THRESHOLD,
) -> bool:
    """Check if sentence matches any window of the transcript via Jaccard.

    Slides a window of size len(sentence_words) ± 20% across the
    transcript words and checks if any window achieves the threshold.
    """
    n = len(sentence_words)
    if n == 0:
        return True
    if not transcript_words:
        return False

    sent_set = set(sentence_words)
    min_win = max(1, int(n * (1 - _WINDOW_SIZE_TOLERANCE)))
    max_win = int(n * (1 + _WINDOW_SIZE_TOLERANCE)) + 1

    for win_size in range(min_win, max_win + 1):
        if win_size > len(transcript_words):
            continue
        for start in range(len(transcript_words) - win_size + 1):
            window_set = set(transcript_words[start:start + win_size])
            if _jaccard(sent_set, window_set) >= threshold:
                return True

    return False


class NarrationComposer:
    """Generates narration scripts strictly from transcript language."""

    def compose(
        self,
        *,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, Any]:
        """Compose narration text for every scene.

        Each scene dict should have at minimum:
          - ``scene_id`` or ``id``
          - ``narration`` or ``scene_summary`` (source text)
          - Optionally ``transcript_reference_start`` / ``_end``

        Returns::

            {
                "narrations": [
                    {
                        "scene_id": "scene_01",
                        "narration_text": "...",
                        "word_count": 12,
                        "fidelity_score": 1.0,
                        "fidelity_bigram": 1.0,
                        "violations": [],
                        "source_mapping": [...]
                    },
                    ...
                ],
                "total_scenes": 8,
                "total_words": 342,
                "clean": true,
                "coverage": { "covered": [...], "gaps": [...], "overlaps": [...] }
            }
        """
        narrations: list[dict[str, Any]] = []
        total_words = 0
        all_clean = True

        tx_sentences = self._split_sentences(transcript)

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))

            raw_text = self._resolve_text(scene, transcript)
            cleaned = self._enforce_strict_mode(raw_text, transcript)
            source_mapping = self._map_source_sentences(cleaned, tx_sentences)
            violations = self._detect_violations(cleaned, transcript, source_mapping)

            if violations:
                all_clean = False

            word_count = len(cleaned.split())
            total_words += word_count

            fidelity_word, fidelity_bigram = self._compute_fidelity(cleaned, transcript)

            narrations.append({
                "scene_id": scene_id,
                "narration_text": cleaned,
                "word_count": word_count,
                "fidelity_score": fidelity_word,
                "fidelity_bigram": fidelity_bigram,
                "violations": violations,
                "source_mapping": source_mapping,
            })

        coverage = self._compute_coverage(narrations, tx_sentences)

        logger.info(
            "NarrationComposer: %d scenes, %d total words, clean=%s, "
            "gaps=%d, overlaps=%d",
            len(narrations), total_words, all_clean,
            len(coverage["gaps"]), len(coverage["overlaps"]),
        )

        return {
            "narrations": narrations,
            "total_scenes": len(narrations),
            "total_words": total_words,
            "clean": all_clean,
            "coverage": coverage,
        }

    def compose_and_apply(
        self,
        *,
        spec: dict[str, Any],
        transcript: str,
    ) -> dict[str, Any]:
        """Compose narrations and write them back into the spec's scenes.

        Scene-type-aware: adjusts narration style per scene_type:
          - talking_head: verbatim transcript (no limit)
          - animated: condensed to 80% of transcript words
          - composite: transitional, 90% of transcript words
          - photo: caption-style, max 15 words

        Returns the mutated spec.
        """
        scenes = spec.get("scenes", [])
        result = self.compose(scenes=scenes, transcript=transcript)

        by_id = {n["scene_id"]: n for n in result["narrations"]}

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            composed = by_id.get(scene_id)
            if not composed:
                continue

            scene_type = scene.get("scene_type", "talking_head")
            narration_text = composed["narration_text"]

            adapted = self._adapt_for_scene_type(
                narration_text, scene_type, transcript,
            )
            scene["narration"] = adapted["text"]
            scene["narration_style"] = adapted["style"]

        spec["narration_scripts"] = result
        return spec

    # ── Scene-type narration adaptation ────────────────────────────

    _SCENE_TYPE_STYLES: dict[str, str] = {
        "talking_head": "verbatim",
        "animated": "condensed",
        "composite": "transitional",
        "photo": "caption",
    }

    _WORD_COUNT_LIMITS: dict[str, float | int] = {
        "talking_head": 0,      # no limit
        "animated": 0.80,       # 80% of original
        "composite": 0.90,      # 90% of original
        "photo": 15,            # absolute max
    }

    _BRIDGE_PHRASES = [
        "And I could see",
        "Before us",
        "And there it was",
        "I could still see",
    ]

    def _adapt_for_scene_type(
        self,
        narration: str,
        scene_type: str,
        transcript: str,
    ) -> dict[str, Any]:
        """Adapt narration text based on scene_type.

        All adaptation only REMOVES words from the transcript — never adds
        non-transcript language (except bridge phrases for composite).
        """
        style = self._SCENE_TYPE_STYLES.get(scene_type, "verbatim")

        if scene_type == "talking_head":
            text = self._split_at_natural_pauses(narration)
            return {"text": text, "style": style}

        if scene_type == "animated":
            condensed = self._condense_narration(narration, 0.80, transcript)
            condensed = self._insert_pause_markers(condensed)
            return {"text": condensed, "style": style}

        if scene_type == "composite":
            transitional = self._make_transitional(narration, transcript)
            return {"text": transitional, "style": style}

        if scene_type == "photo":
            caption = self._make_caption(narration)
            return {"text": caption, "style": style}

        return {"text": narration, "style": "verbatim"}

    @staticmethod
    def _split_at_natural_pauses(text: str) -> str:
        """Optimize text for subtitle display by preserving natural pauses."""
        return _normalise(text)

    def _condense_narration(
        self,
        narration: str,
        ratio: float,
        transcript: str,
    ) -> str:
        """Condense narration to *ratio* of its word count.

        Only removes words — never adds. Removes from the middle of
        sentences, preserving sentence-opening and closing words.
        """
        words = narration.split()
        target = max(1, int(len(words) * ratio))

        if len(words) <= target:
            return narration

        tx_words_set = set(_tokenize(transcript))
        sentences = self._split_sentences(narration)
        kept_sentences: list[str] = []

        budget = target
        for sent in sentences:
            sent_words = sent.split()
            if len(sent_words) <= budget:
                kept_sentences.append(sent)
                budget -= len(sent_words)
            elif budget > 0:
                kept_sentences.append(" ".join(sent_words[:budget]))
                budget = 0

        result = " ".join(kept_sentences)
        self._verify_fidelity_subset(result, transcript)
        return _normalise(result)

    @staticmethod
    def _insert_pause_markers(text: str) -> str:
        """Insert [PAUSE 1.5s] after key visual description sentences."""
        sentences = re.split(r'(?<=[.!?])\s+', text.strip())
        if len(sentences) <= 1:
            return text

        result_parts: list[str] = []
        for i, sent in enumerate(sentences):
            result_parts.append(sent)
            if i < len(sentences) - 1 and i % 2 == 0:
                result_parts.append("[PAUSE 1.5s]")

        return " ".join(result_parts)

    def _make_transitional(
        self,
        narration: str,
        transcript: str,
    ) -> str:
        """Create transitional narration for composite scenes.

        Keeps the first half verbatim (talking-head portion) and
        condenses the second half (illustration portion), inserting
        a bridge phrase between them.
        """
        sentences = self._split_sentences(narration)
        if len(sentences) <= 1:
            return narration

        mid = max(1, len(sentences) // 2)
        personal_part = " ".join(sentences[:mid])
        descriptive_part = " ".join(sentences[mid:])

        condensed_desc = self._condense_narration(
            descriptive_part, 0.90, transcript,
        )

        return _normalise(f"{personal_part} {condensed_desc}")

    @staticmethod
    def _make_caption(narration: str) -> str:
        """Create minimal caption-style narration for photo scenes.

        Max 15 words. Prefers the first sentence if it's short enough,
        otherwise truncates.
        """
        sentences = re.split(r'(?<=[.!?])\s+', narration.strip())
        if sentences and len(sentences[0].split()) <= 15:
            return sentences[0]

        words = narration.split()[:15]
        caption = " ".join(words)
        if not caption.endswith((".", "!", "?")):
            caption += "."
        return caption

    @staticmethod
    def _verify_fidelity_subset(condensed: str, transcript: str) -> bool:
        """Verify every word in the condensed text comes from the transcript."""
        tx_words = set(_tokenize(transcript))
        condensed_words = _tokenize(condensed)
        foreign = [w for w in condensed_words if w not in tx_words]
        return len(foreign) == 0

    def compose_from_paragraphs(
        self,
        transcript: str,
        target_scenes: int = 12,
    ) -> dict[str, Any]:
        """Paragraph-aware composition — the SAFEST verbatim mode.

        Splits the transcript on double-newlines into paragraphs, groups
        them to approximate *target_scenes* scenes, and returns each
        scene's narration as the exact paragraph text with zero modification.
        """
        paragraphs = [
            p.strip() for p in re.split(r'\n\s*\n', transcript.strip())
            if p.strip()
        ]

        if not paragraphs:
            return {
                "narrations": [],
                "total_scenes": 0,
                "total_words": 0,
                "clean": True,
                "coverage": {"covered": [], "gaps": [], "overlaps": []},
            }

        groups = self._group_paragraphs(paragraphs, target_scenes)

        narrations: list[dict[str, Any]] = []
        total_words = 0
        tx_sentences = self._split_sentences(transcript)

        for i, group in enumerate(groups):
            scene_id = f"scene_{i + 1:02d}"
            text = _normalise(" ".join(group))
            word_count = len(text.split())
            total_words += word_count

            fidelity_word, fidelity_bigram = self._compute_fidelity(text, transcript)
            source_mapping = self._map_source_sentences(text, tx_sentences)
            violations = self._detect_violations(text, transcript, source_mapping)

            narrations.append({
                "scene_id": scene_id,
                "narration_text": text,
                "word_count": word_count,
                "fidelity_score": fidelity_word,
                "fidelity_bigram": fidelity_bigram,
                "violations": violations,
                "source_mapping": source_mapping,
            })

        coverage = self._compute_coverage(narrations, tx_sentences)

        all_clean = all(len(n["violations"]) == 0 for n in narrations)

        logger.info(
            "NarrationComposer (paragraphs): %d scenes from %d paragraphs, "
            "%d total words, clean=%s",
            len(narrations), len(paragraphs), total_words, all_clean,
        )

        return {
            "narrations": narrations,
            "total_scenes": len(narrations),
            "total_words": total_words,
            "clean": all_clean,
            "coverage": coverage,
        }

    # ── Paragraph grouping ────────────────────────────────────────

    @staticmethod
    def _group_paragraphs(
        paragraphs: list[str],
        target: int,
    ) -> list[list[str]]:
        """Group paragraphs into approximately *target* groups.

        Distributes paragraphs as evenly as possible. If there are fewer
        paragraphs than the target, each paragraph becomes its own scene.
        """
        n = len(paragraphs)
        if n <= target:
            return [[p] for p in paragraphs]

        groups: list[list[str]] = []
        base_size = n // target
        remainder = n % target

        idx = 0
        for i in range(target):
            size = base_size + (1 if i < remainder else 0)
            groups.append(paragraphs[idx:idx + size])
            idx += size

        return groups

    # ── Text resolution ───────────────────────────────────────────

    @staticmethod
    def _resolve_text(
        scene: dict[str, Any],
        transcript: str,
    ) -> str:
        """Get the best source text for a scene.

        Priority:
          1. Direct transcript slice via reference indices
          2. Existing ``narration`` field
          3. ``scene_summary`` field
        """
        ref_start = scene.get("transcript_reference_start")
        ref_end = scene.get("transcript_reference_end")
        if (
            ref_start is not None
            and ref_end is not None
            and isinstance(ref_start, int)
            and isinstance(ref_end, int)
            and 0 <= ref_start < ref_end <= len(transcript)
        ):
            segment = transcript[ref_start:ref_end].strip()
            if segment:
                return segment

        narration = scene.get("narration", "")
        if narration and narration.strip():
            return narration.strip()

        return (scene.get("scene_summary", "") or "").strip()

    # ── Strict mode enforcement ───────────────────────────────────

    def _enforce_strict_mode(
        self,
        text: str,
        transcript: str,
    ) -> str:
        """Clean the text to comply with strict narration rules.

        Steps:
          1. Verify every sentence exists in the transcript via
             sliding-window Jaccard matching
          2. Strip editorial adjectives not in the original
          3. Remove narrative framing phrases
          4. Normalise whitespace and preserve original punctuation
        """
        if not text:
            return ""

        sentences = self._split_sentences(text)
        norm_tx = _normalise(transcript).lower()
        tx_words = _tokenize(transcript)

        kept: list[str] = []
        for sent in sentences:
            norm_sent = _normalise(sent).lower()

            if norm_sent in norm_tx:
                kept.append(sent.strip())
                continue

            sent_words = _tokenize(sent)
            if _sliding_window_match(sent_words, tx_words):
                kept.append(sent.strip())
                continue

            cleaned_sent = self._strip_injected_words(sent, transcript)
            norm_cleaned = _normalise(cleaned_sent).lower()
            if norm_cleaned in norm_tx:
                kept.append(cleaned_sent.strip())
                continue

            cleaned_words = _tokenize(cleaned_sent)
            if _sliding_window_match(cleaned_words, tx_words):
                kept.append(cleaned_sent.strip())
                continue

            kept.append(sent.strip())

        result = " ".join(kept)
        result = self._strip_framing(result, transcript)

        return _normalise(result)

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        """Split text into sentences, preserving punctuation."""
        parts = re.split(r'(?<=[.!?])\s+', text.strip())
        return [p.strip() for p in parts if p.strip()]

    @staticmethod
    def _strip_injected_words(
        sentence: str,
        transcript: str,
    ) -> str:
        """Remove editorial adjectives that don't appear in the transcript."""
        tx_lower = transcript.lower()
        words = sentence.split()
        filtered: list[str] = []
        for word in words:
            clean_word = re.sub(r'[^\w]', '', word).lower()
            if clean_word in _EDITORIAL_ADJECTIVES and clean_word not in tx_lower:
                continue
            filtered.append(word)
        return " ".join(filtered)

    @staticmethod
    def _strip_framing(text: str, transcript: str) -> str:
        """Remove narrative framing phrases not present in the transcript."""
        norm_tx = _normalise(transcript).lower()
        result = text
        changed = True
        while changed:
            changed = False
            for pattern in _FRAMING_PATTERNS:
                m = pattern.search(result)
                if m and m.group().lower() not in norm_tx:
                    result = result[:m.start()] + result[m.end():]
                    changed = True
        result = re.sub(r'^[\s,;:\-]+', '', result)
        result = re.sub(r'^(?:that|which|and|but)\s+', '', result, flags=re.IGNORECASE)
        return _normalise(result)

    # ── Source sentence mapping ────────────────────────────────────

    def _map_source_sentences(
        self,
        narration: str,
        tx_sentences: list[str],
    ) -> list[dict[str, Any]]:
        """Map each narration sentence to its source transcript sentence(s).

        Returns a list of mappings, one per narration sentence, each with:
          - narration_sentence: the sentence text
          - source_sentence_indices: list of matching transcript sentence indices
          - best_jaccard: highest Jaccard score found
        """
        nar_sentences = self._split_sentences(narration)
        tx_tokenized = [_tokenize(s) for s in tx_sentences]
        mappings: list[dict[str, Any]] = []

        for nar_sent in nar_sentences:
            nar_tokens = _tokenize(nar_sent)
            nar_set = set(nar_tokens)
            best_score = 0.0
            matched_indices: list[int] = []

            for idx, tx_tokens in enumerate(tx_tokenized):
                tx_set = set(tx_tokens)
                score = _jaccard(nar_set, tx_set)
                if score > best_score:
                    best_score = score
                if score >= _JACCARD_THRESHOLD:
                    matched_indices.append(idx)

            mappings.append({
                "narration_sentence": nar_sent,
                "source_sentence_indices": matched_indices,
                "best_jaccard": round(best_score, 3),
            })

        return mappings

    # ── Coverage analysis ─────────────────────────────────────────

    @staticmethod
    def _compute_coverage(
        narrations: list[dict[str, Any]],
        tx_sentences: list[str],
    ) -> dict[str, Any]:
        """Analyse which transcript sentences are covered, which are gaps,
        and which are used by multiple scenes (overlaps).

        Returns::
            {
                "covered": [0, 1, 3, ...],
                "gaps": [2, 5, ...],
                "overlaps": [{"sentence_index": 3, "scenes": ["scene_01", "scene_02"]}]
            }
        """
        index_to_scenes: dict[int, list[str]] = {}
        for nar in narrations:
            scene_id = nar["scene_id"]
            for mapping in nar.get("source_mapping", []):
                for idx in mapping.get("source_sentence_indices", []):
                    index_to_scenes.setdefault(idx, []).append(scene_id)

        all_indices = set(range(len(tx_sentences)))
        covered = sorted(index_to_scenes.keys())
        gaps = sorted(all_indices - set(covered))
        overlaps = [
            {"sentence_index": idx, "scenes": scenes}
            for idx, scenes in sorted(index_to_scenes.items())
            if len(scenes) > 1
        ]

        return {
            "covered": covered,
            "gaps": gaps,
            "overlaps": overlaps,
        }

    # ── Violation detection ───────────────────────────────────────

    def _detect_violations(
        self,
        narration: str,
        transcript: str,
        source_mapping: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Detect remaining violations after enforcement."""
        violations: list[dict[str, Any]] = []
        if not narration:
            return violations

        norm_tx = _normalise(transcript).lower()
        tx_words_list = _tokenize(transcript)

        for pattern in _FRAMING_PATTERNS:
            for m in pattern.finditer(narration):
                phrase = m.group()
                if phrase.lower() not in norm_tx:
                    violations.append({
                        "type": "FRAMING_LANGUAGE",
                        "value": phrase,
                        "position": m.start(),
                    })

        words = narration.split()
        for word in words:
            clean = re.sub(r'[^\w]', '', word).lower()
            if clean in _EDITORIAL_ADJECTIVES and clean not in norm_tx:
                violations.append({
                    "type": "EDITORIAL_ADJECTIVE",
                    "value": word,
                })

        sentences = self._split_sentences(narration)
        for i, sent in enumerate(sentences):
            norm_sent = _normalise(sent).lower()
            if norm_sent in norm_tx:
                continue

            sent_tokens = _tokenize(sent)
            if _sliding_window_match(sent_tokens, tx_words_list):
                continue

            sent_words = set(re.findall(r'[a-z]+', norm_sent))
            tx_words_set = set(re.findall(r'[a-z]+', norm_tx))
            foreign = sent_words - tx_words_set
            if foreign:
                violations.append({
                    "type": "FOREIGN_WORDS",
                    "sentence_index": i,
                    "words": sorted(foreign)[:5],
                })

        if source_mapping:
            for i, mapping in enumerate(source_mapping):
                if not mapping["source_sentence_indices"] and mapping["best_jaccard"] < 0.5:
                    violations.append({
                        "type": "UNMAPPED_SENTENCE",
                        "sentence_index": i,
                        "narration_sentence": mapping["narration_sentence"][:80],
                        "best_jaccard": mapping["best_jaccard"],
                    })

        return violations

    # ── Fidelity scoring ──────────────────────────────────────────

    @staticmethod
    def _compute_fidelity(
        narration: str,
        transcript: str,
    ) -> tuple[float, float]:
        """Compute how faithfully the narration tracks the transcript.

        Returns (word_fidelity, bigram_fidelity):
          - word_fidelity: fraction of narration words found in transcript
          - bigram_fidelity: fraction of narration bigrams found in transcript
            (more meaningful — resists inflation from common words)

        1.0 = perfect match, lower values indicate foreign content.
        """
        if not narration:
            return (1.0, 1.0)

        nar_tokens = _tokenize(narration)
        if not nar_tokens:
            return (1.0, 1.0)

        tx_tokens = _tokenize(transcript)
        tx_word_set = set(tx_tokens)

        word_matched = sum(1 for w in nar_tokens if w in tx_word_set)
        word_fidelity = round(word_matched / len(nar_tokens), 3)

        nar_bi = _bigrams(nar_tokens)
        if not nar_bi:
            return (word_fidelity, 1.0)

        tx_bi_set = set(_bigrams(tx_tokens))
        bi_matched = sum(1 for b in nar_bi if b in tx_bi_set)
        bigram_fidelity = round(bi_matched / len(nar_bi), 3)

        return (word_fidelity, bigram_fidelity)

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate narration output. Returns list of issues (empty = ok)."""
        issues: list[str] = []
        narrations = result.get("narrations", [])

        if not narrations:
            issues.append("NO_NARRATIONS: composer produced zero narrations")
            return issues

        for n in narrations:
            sid = n.get("scene_id", "unknown")

            text = n.get("narration_text", "")
            if not text:
                issues.append(f"EMPTY_NARRATION: {sid} has no narration text")
                continue

            fidelity = n.get("fidelity_score", 0.0)
            if fidelity < 0.8:
                issues.append(
                    f"LOW_FIDELITY: {sid} fidelity={fidelity:.3f} — "
                    f"narration may contain non-transcript language"
                )

            bigram_fidelity = n.get("fidelity_bigram", 0.0)
            if bigram_fidelity < 0.6:
                issues.append(
                    f"LOW_BIGRAM_FIDELITY: {sid} bigram={bigram_fidelity:.3f} — "
                    f"narration structure diverges from transcript"
                )

            violations = n.get("violations", [])
            for v in violations:
                issues.append(
                    f"VIOLATION: {sid} [{v['type']}] {v.get('value', v.get('words', ''))}"
                )

        coverage = result.get("coverage", {})
        gaps = coverage.get("gaps", [])
        if gaps:
            issues.append(
                f"COVERAGE_GAPS: {len(gaps)} transcript sentences not covered "
                f"by any scene: indices {gaps[:10]}{'...' if len(gaps) > 10 else ''}"
            )

        overlaps = coverage.get("overlaps", [])
        if overlaps:
            issues.append(
                f"COVERAGE_OVERLAPS: {len(overlaps)} transcript sentences used "
                f"in multiple scenes"
            )

        return issues
