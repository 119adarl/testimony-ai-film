"""
Transcript Integrity Validator — verifies that every narration sentence
exists verbatim in the original transcript.

Hard constraints (in strict mode):
  - **Character-level comparison** after whitespace normalisation.
  - **Exact substring match only** — each narration sentence must
    appear as a contiguous substring of the normalised transcript.
  - **Flag every deviation** with position and diff detail.

Tolerance modes:
  - ``strict``  (default): exact substring match, archival safe.
  - ``normal``: ignores punctuation and whitespace differences.
  - ``relaxed``: allows up to 2 word-level edits per sentence
    (handles cleaned filler words like "um", "uh", "you know").

Features:
  - O(n log n) binary-search ``_longest_common_run`` (was O(n²)).
  - Auto-repair suggestions for ``modified`` violations.
  - Batch validation for comparing multiple filmspec versions.
  - Statistics: ``coverage_ratio``, ``verbatim_ratio``, word counts.
  - **Timestamp-grounded validation** with Whisper segment alignment.
  - **Gap detection**: finds transcript text skipped between scenes,
    flags when >20 % of testimony is omitted.
  - **Importance-weighted coverage**: flags skipped names, dates, and
    places vs. harmless filler-word gaps.
  - **Coverage visualisation**: block-char bar showing covered vs
    skipped regions.

Usage::

    from app.agents.transcript_integrity import TranscriptIntegrityValidator

    validator = TranscriptIntegrityValidator()
    result = validator.validate(
        scenes=spec["scenes"],
        transcript=transcript,
    )
    print(result["integrity_score"])

    # Timestamp-grounded:
    ts_result = validator.validate_with_timestamps(
        scenes=spec["scenes"],
        transcript=transcript,
        whisper_segments=whisper_segments,
    )
    print(ts_result["coverage_ratio"], ts_result["gap_text_ratio"])
    print(ts_result["coverage_visualization"])
"""

from __future__ import annotations

import difflib
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_VALID_TOLERANCES = frozenset({"strict", "normal", "relaxed"})

_FILLER_WORDS = frozenset({
    "uh", "um", "er", "ah", "hmm", "hm", "mm", "mhm", "uh-huh",
    "you know", "like", "i mean", "well", "so", "yeah", "okay",
    "right", "anyway", "basically",
})

_PROPER_NOUN_RE = re.compile(
    r"\b[A-Z][a-z]{2,}\b",
)

_YEAR_RE = re.compile(r"\b\d{4}\b")

_KNOWN_PLACES_RE = re.compile(
    r"\b(?:auschwitz|treblinka|bergen-belsen|dachau|sobibor|birkenau"
    r"|majdanek|theresienstadt|buchenwald|ravensbrück|mauthausen"
    r"|warsaw|lodz|krakow|budapest|prague|vienna|berlin)\b",
    re.IGNORECASE,
)


def _normalise(text: str) -> str:
    """Collapse all whitespace to single spaces and strip."""
    return " ".join(text.split())


def _normalise_lower(text: str) -> str:
    """Normalise whitespace and lowercase for matching."""
    return _normalise(text).lower()


def _strip_punct(text: str) -> str:
    """Remove punctuation (keep letters, digits, spaces, apostrophes), lowercase."""
    return " ".join(re.sub(r"[^\w\s']", " ", text).lower().split())


class TranscriptIntegrityValidator:
    """Verifies narration sentences exist verbatim in the transcript."""

    def validate(
        self,
        *,
        scenes: list[dict[str, Any]],
        transcript: str,
        tolerance: str = "strict",
    ) -> dict[str, Any]:
        """Check every scene's narration against the transcript.

        Args:
            scenes: Scene dicts with narration text.
            transcript: The original transcript text.
            tolerance: ``"strict"`` (default), ``"normal"``, or ``"relaxed"``.

        Returns::

            {
                "scenes_checked": 8,
                "scenes_passed": 6,
                "scenes_failed": 2,
                "violations": [...],
                "integrity_score": 0.875,
                "total_words_in_narration": 500,
                "total_words_in_transcript": 3000,
                "coverage_ratio": 0.167,
                "verbatim_ratio": 0.75,
            }
        """
        if tolerance not in _VALID_TOLERANCES:
            raise ValueError(
                f"tolerance must be one of {_VALID_TOLERANCES}, got '{tolerance}'"
            )

        empty_result: dict[str, Any] = {
            "scenes_checked": 0,
            "scenes_passed": 0,
            "scenes_failed": 0,
            "violations": [],
            "integrity_score": 1.0,
            "total_words_in_narration": 0,
            "total_words_in_transcript": 0,
            "coverage_ratio": 0.0,
            "verbatim_ratio": 1.0,
        }

        if not transcript or not transcript.strip():
            return empty_result

        norm_transcript = _normalise_lower(transcript)
        transcript_word_count = len(norm_transcript.split())

        norm_transcript_no_punct: str | None = None
        if tolerance != "strict":
            norm_transcript_no_punct = _strip_punct(transcript)

        transcript_sentences: list[str] | None = None
        if tolerance == "relaxed":
            transcript_sentences = self._split_sentences(transcript)

        violations: list[dict[str, Any]] = []
        scenes_passed = 0
        scenes_checked = 0
        total_sentences = 0
        matched_sentences = 0
        total_narration_words = 0
        matched_narration_words = 0

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            narration = self._get_narration(scene)

            if not narration:
                continue

            scenes_checked += 1
            sentences = self._split_sentences(narration)
            scene_clean = True

            for sent in sentences:
                total_sentences += 1
                sent_word_count = len(sent.split())
                total_narration_words += sent_word_count

                status, detail, repair = self._check_sentence(
                    sent, norm_transcript, transcript,
                    tolerance, norm_transcript_no_punct,
                    transcript_sentences,
                )

                if status == "exact":
                    matched_sentences += 1
                    matched_narration_words += sent_word_count
                else:
                    scene_clean = False
                    entry: dict[str, Any] = {
                        "scene_id": scene_id,
                        "narration_fragment": sent,
                        "match_status": status,
                        "diff_detail": detail,
                    }
                    if repair:
                        entry["repair_suggestion"] = repair
                    violations.append(entry)

            if scene_clean:
                scenes_passed += 1

        scenes_failed = scenes_checked - scenes_passed
        integrity_score = (
            matched_sentences / total_sentences
            if total_sentences > 0 else 1.0
        )
        coverage_ratio = (
            min(1.0, matched_narration_words / transcript_word_count)
            if transcript_word_count > 0 else 0.0
        )
        verbatim_ratio = (
            matched_sentences / total_sentences
            if total_sentences > 0 else 1.0
        )

        logger.info(
            "TranscriptIntegrityValidator: %d/%d scenes passed, "
            "%d/%d sentences matched, score=%.3f, tolerance=%s",
            scenes_passed, scenes_checked,
            matched_sentences, total_sentences,
            integrity_score, tolerance,
        )

        return {
            "scenes_checked": scenes_checked,
            "scenes_passed": scenes_passed,
            "scenes_failed": scenes_failed,
            "violations": violations,
            "integrity_score": round(integrity_score, 4),
            "total_words_in_narration": total_narration_words,
            "total_words_in_transcript": transcript_word_count,
            "coverage_ratio": round(coverage_ratio, 4),
            "verbatim_ratio": round(verbatim_ratio, 4),
        }

    # ── Batch validation ──────────────────────────────────────────

    def validate_batch(
        self,
        specs: list[dict[str, Any]],
        transcript: str,
        tolerance: str = "strict",
    ) -> dict[str, Any]:
        """Validate multiple filmspec versions against the same transcript.

        Returns a comparative report showing which version has the best
        integrity score.
        """
        results: list[dict[str, Any]] = []

        for i, spec in enumerate(specs):
            scenes = spec.get("scenes", [])
            result = self.validate(
                scenes=scenes, transcript=transcript, tolerance=tolerance,
            )
            result["spec_index"] = i
            results.append(result)

        if not results:
            return {
                "results": [],
                "best_spec_index": -1,
                "best_integrity_score": 0.0,
            }

        best_idx = max(
            range(len(results)),
            key=lambda idx: results[idx]["integrity_score"],
        )

        return {
            "results": results,
            "best_spec_index": best_idx,
            "best_integrity_score": results[best_idx]["integrity_score"],
        }

    # ── Narration extraction ──────────────────────────────────────

    @staticmethod
    def _get_narration(scene: dict[str, Any]) -> str:
        """Resolve the narration text from a scene dict."""
        for key in ("narration", "narration_text", "script"):
            val = scene.get(key)
            if val and isinstance(val, str) and val.strip():
                return val.strip()
        return ""

    # ── Sentence splitting ────────────────────────────────────────

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        """Split narration into sentences, preserving punctuation."""
        parts = re.split(r'(?<=[.!?])\s+', text.strip())
        return [_normalise(p) for p in parts if p.strip()]

    # ── Sentence-level check ──────────────────────────────────────

    def _check_sentence(
        self,
        sentence: str,
        norm_transcript: str,
        raw_transcript: str,
        tolerance: str = "strict",
        norm_transcript_no_punct: str | None = None,
        transcript_sentences: list[str] | None = None,
    ) -> tuple[str, str, dict[str, Any] | None]:
        """Check a single sentence.

        Returns ``(match_status, diff_detail, repair_suggestion_or_None)``.
        """
        norm_sent = _normalise_lower(sentence)

        if not norm_sent:
            return ("exact", "", None)

        # 1. Exact substring match (all modes)
        if norm_sent in norm_transcript:
            return ("exact", "", None)

        # 2. Punctuation-stripped match (normal + relaxed)
        if tolerance in ("normal", "relaxed") and norm_transcript_no_punct:
            sent_no_punct = _strip_punct(sentence)
            if sent_no_punct and sent_no_punct in norm_transcript_no_punct:
                return ("exact", "", None)

        # 3. Word-level fuzzy match (relaxed only, <= 2 edits)
        if tolerance == "relaxed" and transcript_sentences:
            if self._fuzzy_match(sentence, transcript_sentences, max_edits=2):
                return ("exact", "", None)

        # 4. Partial analysis: modified vs missing
        partial_status, partial_detail = self._check_partial(
            norm_sent, norm_transcript,
        )

        # 5. Auto-repair suggestion for modified violations
        repair = None
        if partial_status == "modified":
            tx_sents = transcript_sentences or self._split_sentences(raw_transcript)
            repair = self._find_repair_suggestion(norm_sent, tx_sents)

        return (partial_status, partial_detail, repair)

    # ── Fuzzy matching (relaxed mode) ────────────────────────────

    def _fuzzy_match(
        self,
        sentence: str,
        transcript_sentences: list[str],
        max_edits: int = 2,
    ) -> bool:
        """True if *sentence* matches any transcript sentence within *max_edits*."""
        sent_words = _strip_punct(sentence).split()
        if not sent_words:
            return True

        for ts in transcript_sentences:
            ts_words = _strip_punct(ts).split()
            if abs(len(ts_words) - len(sent_words)) > max_edits:
                continue
            if self._word_edit_count(sent_words, ts_words) <= max_edits:
                return True

        return False

    # ── Partial check (modified vs missing) ──────────────────────

    def _check_partial(
        self,
        norm_sent: str,
        norm_transcript: str,
    ) -> tuple[str, str]:
        """Determine if a non-matching sentence is 'modified' or 'missing'."""
        words = norm_sent.split()
        if not words:
            return ("exact", "")

        best_run, best_start, best_end = self._longest_common_run(
            words, norm_transcript,
        )

        ratio = best_run / len(words) if words else 0.0

        if ratio >= 0.6:
            missing_words = self._find_missing_words(words, norm_transcript)
            added_words = self._find_added_words(words, norm_transcript)

            detail_parts: list[str] = []
            if missing_words:
                detail_parts.append(
                    f"words not in transcript: [{', '.join(missing_words[:5])}]"
                )
            if added_words:
                detail_parts.append(
                    f"words added: [{', '.join(added_words[:5])}]"
                )
            detail_parts.append(
                f"longest matching run: {best_run}/{len(words)} words "
                f"({ratio:.0%})"
            )

            return ("modified", "; ".join(detail_parts))

        missing_words = self._find_missing_words(words, norm_transcript)
        if missing_words:
            return (
                "missing",
                f"Sentence not found in transcript. "
                f"Foreign words: [{', '.join(missing_words[:8])}]",
            )

        return (
            "missing",
            "Sentence not found as contiguous text in transcript",
        )

    # ── Longest common run (binary search — O(n log n)) ──────────

    @staticmethod
    def _longest_common_run(
        words: list[str],
        norm_transcript: str,
    ) -> tuple[int, int, int]:
        """Find the longest contiguous subsequence of *words* that
        appears in *norm_transcript* as a substring.

        Uses binary search on the run length — O(n log n) vs the
        previous O(n²) nested-loop approach.

        Returns ``(length, start_index, end_index)`` into *words*.
        """
        n = len(words)
        if n == 0:
            return (0, 0, 0)

        joined = " ".join(words)
        positions: list[int] = []
        pos = 0
        for w in words:
            positions.append(pos)
            pos += len(w) + 1

        def _fragment(start: int, length: int) -> str:
            begin = positions[start]
            end_pos = positions[start + length - 1] + len(words[start + length - 1])
            return joined[begin:end_pos]

        best_len = 0
        best_start = 0

        lo, hi = 1, n
        while lo <= hi:
            mid = (lo + hi) // 2
            found = False
            for start in range(n - mid + 1):
                if _fragment(start, mid) in norm_transcript:
                    found = True
                    if mid > best_len:
                        best_len = mid
                        best_start = start
                    break

            if found:
                lo = mid + 1
            else:
                hi = mid - 1

        return (best_len, best_start, best_start + best_len)

    # ── Auto-repair suggestions ──────────────────────────────────

    def _find_repair_suggestion(
        self,
        norm_sent: str,
        transcript_sentences: list[str],
    ) -> dict[str, Any] | None:
        """Find the closest transcript sentence and return a word diff."""
        sent_words = norm_sent.split()
        if not sent_words:
            return None

        sent_set = set(sent_words)
        best_score = 0.0
        best_ts = ""

        for ts in transcript_sentences:
            ts_lower = _normalise_lower(ts)
            ts_set = set(ts_lower.split())
            union = sent_set | ts_set
            if not union:
                continue
            score = len(sent_set & ts_set) / len(union)
            if score > best_score:
                best_score = score
                best_ts = ts_lower

        if best_score < 0.3 or not best_ts:
            return None

        changes = self._word_diff(sent_words, best_ts.split())

        return {
            "original": norm_sent,
            "suggested": best_ts,
            "changes": changes,
        }

    @staticmethod
    def _word_diff(
        original_words: list[str],
        suggested_words: list[str],
    ) -> list[dict[str, Any]]:
        """Produce a list of word-level change entries."""
        matcher = difflib.SequenceMatcher(None, original_words, suggested_words)
        changes: list[dict[str, Any]] = []

        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op == "equal":
                continue
            elif op == "replace":
                changes.append({
                    "type": "replaced",
                    "original": " ".join(original_words[i1:i2]),
                    "replacement": " ".join(suggested_words[j1:j2]),
                })
            elif op == "insert":
                changes.append({
                    "type": "added",
                    "text": " ".join(suggested_words[j1:j2]),
                    "position": i1,
                })
            elif op == "delete":
                changes.append({
                    "type": "removed",
                    "text": " ".join(original_words[i1:i2]),
                    "position": i1,
                })

        return changes

    @staticmethod
    def _word_edit_count(words1: list[str], words2: list[str]) -> int:
        """Count word-level edits (replace/insert/delete) between two sequences."""
        matcher = difflib.SequenceMatcher(None, words1, words2)
        edits = 0
        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op != "equal":
                edits += max(i2 - i1, j2 - j1)
        return edits

    # ── Word-level diff helpers ───────────────────────────────────

    @staticmethod
    def _find_missing_words(
        words: list[str],
        norm_transcript: str,
    ) -> list[str]:
        """Find words in the sentence that don't appear anywhere
        in the transcript (not even as individual words)."""
        tx_words = set(re.findall(r"[a-z']+", norm_transcript))
        missing: list[str] = []
        for w in words:
            clean = re.sub(r"[^a-z']", "", w)
            if clean and clean not in tx_words:
                missing.append(clean)
        return missing

    @staticmethod
    def _find_added_words(
        words: list[str],
        norm_transcript: str,
    ) -> list[str]:
        """Find words present in the sentence but that form no
        contiguous pair with their neighbor in the transcript."""
        added: list[str] = []
        for i, w in enumerate(words):
            clean = re.sub(r"[^a-z']", "", w)
            if not clean:
                continue

            has_pair = False
            if i > 0:
                prev = re.sub(r"[^a-z']", "", words[i - 1])
                if prev and f"{prev} {clean}" in norm_transcript:
                    has_pair = True
            if i < len(words) - 1:
                nxt = re.sub(r"[^a-z']", "", words[i + 1])
                if nxt and f"{clean} {nxt}" in norm_transcript:
                    has_pair = True

            if not has_pair and clean not in {"a", "an", "the", "and",
                                               "or", "but", "in", "on",
                                               "at", "to", "of", "is",
                                               "was", "i"}:
                added.append(clean)

        return added

    # ── Timestamp-grounded validation ─────────────────────────────

    def validate_with_timestamps(
        self,
        *,
        scenes: list[dict[str, Any]],
        transcript: str,
        whisper_segments: list[dict[str, Any]] | None = None,
        tolerance: str = "strict",
    ) -> dict[str, Any]:
        """Validate narration fidelity with timestamp checking.

        For each scene:
          1. Verify narration text exists in the transcript (existing).
          2. If *whisper_segments* available, verify the scene's time
             range matches the expected position.
          3. Check for text that was SKIPPED between scenes.

        Returns the standard validation dict plus:
          - ``gap_text_ratio``: fraction of transcript words skipped.
          - ``gaps``: list of gap descriptions.
          - ``timestamp_mismatches``: list of positional errors.
          - ``coverage_visualization``: block-char bar.
          - ``important_omissions``: named entities/dates skipped.
          - ``coverage_percentage``: percentage of transcript covered.
        """
        base = self.validate(
            scenes=scenes, transcript=transcript, tolerance=tolerance,
        )

        gaps = self._detect_gaps(scenes, transcript)
        base["gaps"] = gaps["gaps"]
        base["gap_text_ratio"] = gaps["gap_text_ratio"]
        base["gap_warnings"] = gaps["warnings"]

        viz = self.visualize_coverage(transcript=transcript, scenes=scenes)
        base["coverage_visualization"] = viz

        omissions = self._important_omissions(
            gaps.get("gap_texts_original", gaps["gap_texts"]),
            transcript,
        )
        base["important_omissions"] = omissions

        ts_mismatches: list[dict[str, Any]] = []
        if whisper_segments:
            ts_mismatches = self._check_timestamp_alignment(
                scenes, whisper_segments,
            )
        base["timestamp_mismatches"] = ts_mismatches

        base["coverage_percentage"] = round(
            (1.0 - gaps["gap_text_ratio"]) * 100, 1,
        )

        return base

    # ── Gap detection ─────────────────────────────────────────────

    def _detect_gaps(
        self,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, Any]:
        """Find transcript text between scenes that isn't in ANY scene.

        Returns ``{gaps, gap_text_ratio, gap_texts, gap_texts_original, warnings}``.
        ``gap_texts_original`` preserves the original case for entity detection.
        """
        norm_tx = _normalise_lower(transcript)
        orig_tx = _normalise(transcript)
        tx_words = norm_tx.split()
        orig_words = orig_tx.split()
        total_words = len(tx_words)

        if total_words == 0:
            return {
                "gaps": [],
                "gap_text_ratio": 0.0,
                "gap_texts": [],
                "gap_texts_original": [],
                "warnings": [],
            }

        covered = [False] * total_words

        for scene in scenes:
            narration = self._get_narration(scene)
            if not narration:
                continue
            norm_narr = _normalise_lower(narration)
            idx = norm_tx.find(norm_narr)
            if idx == -1:
                continue
            start_word = len(norm_tx[:idx].split())
            narr_word_count = len(norm_narr.split())
            for wi in range(start_word, min(start_word + narr_word_count, total_words)):
                covered[wi] = True

        gaps: list[dict[str, Any]] = []
        gap_texts: list[str] = []
        gap_texts_original: list[str] = []
        skipped_words = 0
        i = 0
        while i < total_words:
            if not covered[i]:
                gap_start = i
                while i < total_words and not covered[i]:
                    i += 1
                gap_end = i
                gap_word_list = tx_words[gap_start:gap_end]
                orig_gap_words = orig_words[gap_start:gap_end]
                gap_text = " ".join(gap_word_list)
                orig_text = " ".join(orig_gap_words)

                is_filler = all(
                    w in _FILLER_WORDS or len(w) <= 2 for w in gap_word_list
                )
                skipped_words += len(gap_word_list)

                gaps.append({
                    "start_word": gap_start,
                    "end_word": gap_end,
                    "word_count": len(gap_word_list),
                    "text_preview": orig_text[:120],
                    "is_filler_only": is_filler,
                })
                gap_texts.append(gap_text)
                gap_texts_original.append(orig_text)
            else:
                i += 1

        gap_ratio = skipped_words / total_words if total_words > 0 else 0.0

        warnings: list[str] = []
        if gap_ratio > 0.20:
            warnings.append(
                f"{gap_ratio:.0%} of testimony omitted — "
                f"important content may be missing"
            )

        return {
            "gaps": gaps,
            "gap_text_ratio": round(gap_ratio, 4),
            "gap_texts": gap_texts,
            "gap_texts_original": gap_texts_original,
            "warnings": warnings,
        }

    # ── Coverage visualisation ────────────────────────────────────

    def visualize_coverage(
        self,
        *,
        transcript: str,
        scenes: list[dict[str, Any]],
        width: int = 60,
    ) -> str:
        """Return a text visualisation of what's covered.

        ::

            ████████░░░████████████░░████████████████░░░░████████
            [scene1]     [scene2]     [scene3]            [scene4]
            █ = covered, ░ = skipped
        """
        norm_tx = _normalise_lower(transcript)
        tx_chars = len(norm_tx)
        if tx_chars == 0:
            return "░" * width + "\n(empty transcript)"

        covered = [False] * tx_chars

        for scene in scenes:
            narration = self._get_narration(scene)
            if not narration:
                continue
            norm_narr = _normalise_lower(narration)
            idx = norm_tx.find(norm_narr)
            if idx != -1:
                for ci in range(idx, min(idx + len(norm_narr), tx_chars)):
                    covered[ci] = True

        bucket_size = max(1, tx_chars // width)
        bar_chars: list[str] = []
        for b in range(width):
            start = b * bucket_size
            end = min(start + bucket_size, tx_chars)
            bucket_covered = sum(1 for ci in range(start, end) if covered[ci])
            ratio = bucket_covered / max(1, end - start)
            bar_chars.append("█" if ratio >= 0.5 else "░")

        bar = "".join(bar_chars)

        label_line_chars = [" "] * width
        scene_positions: list[tuple[int, str]] = []
        for si, scene in enumerate(scenes):
            narration = self._get_narration(scene)
            if not narration:
                continue
            norm_narr = _normalise_lower(narration)
            idx = norm_tx.find(norm_narr)
            if idx == -1:
                continue
            bucket_idx = min(idx * width // max(tx_chars, 1), width - 1)
            label = f"[s{si + 1}]"
            scene_positions.append((bucket_idx, label))

        for pos, label in scene_positions:
            for ci, ch in enumerate(label):
                target = pos + ci
                if 0 <= target < width:
                    label_line_chars[target] = ch

        label_line = "".join(label_line_chars)
        legend = "█ = covered, ░ = skipped"

        return f"{bar}\n{label_line}\n{legend}"

    # ── Importance-weighted coverage ──────────────────────────────

    @staticmethod
    def _important_omissions(
        gap_texts_original: list[str],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Flag important entities (names, dates, places) in gaps.

        Uses original-case gap texts so proper nouns can be detected
        by capitalisation.
        """
        omissions: list[dict[str, Any]] = []
        seen: set[str] = set()

        for gap_text in gap_texts_original:
            for m in _PROPER_NOUN_RE.finditer(gap_text):
                value = m.group(0)
                if value.lower() in seen:
                    continue
                seen.add(value.lower())
                omissions.append({
                    "entity": value,
                    "type": "name",
                    "context": gap_text[:100],
                    "message": (
                        f"Important omission: name "
                        f"'{value}' not in any scene"
                    ),
                })

            for m in _YEAR_RE.finditer(gap_text):
                value = m.group(0)
                yr = int(value)
                if yr < 1800 or yr > 2100:
                    continue
                if value in seen:
                    continue
                seen.add(value)
                omissions.append({
                    "entity": value,
                    "type": "date",
                    "context": gap_text[:100],
                    "message": (
                        f"Important omission: year "
                        f"'{value}' not in any scene"
                    ),
                })

            for m in _KNOWN_PLACES_RE.finditer(gap_text):
                value = m.group(0)
                if value.lower() in seen:
                    continue
                seen.add(value.lower())
                omissions.append({
                    "entity": value,
                    "type": "place",
                    "context": gap_text[:100],
                    "message": (
                        f"Important omission: place "
                        f"'{value}' not in any scene"
                    ),
                })

        return omissions

    # ── Timestamp alignment check ─────────────────────────────────

    @staticmethod
    def _check_timestamp_alignment(
        scenes: list[dict[str, Any]],
        whisper_segments: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Verify that scene time ranges align with Whisper segments.

        Each scene is matched to the Whisper segment(s) whose text
        overlaps the scene narration. If the scene's ``start_time``
        or ``end_time`` diverges from the Whisper segment by > 2 s,
        a mismatch is recorded.
        """
        mismatches: list[dict[str, Any]] = []

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            narration = (
                scene.get("narration", "")
                or scene.get("narration_text", "")
                or ""
            ).strip()
            if not narration:
                continue

            norm_narr = _normalise_lower(narration)

            scene_start = scene.get("start_time")
            scene_end = scene.get("end_time")
            if scene_start is None or scene_end is None:
                continue

            best_seg: dict[str, Any] | None = None
            best_overlap = 0

            for seg in whisper_segments:
                seg_text = _normalise_lower(seg.get("text", ""))
                if not seg_text:
                    continue
                overlap = len(set(norm_narr.split()) & set(seg_text.split()))
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_seg = seg

            if best_seg is None:
                continue

            seg_start = best_seg.get("start", 0)
            seg_end = best_seg.get("end", 0)

            start_delta = abs(float(scene_start) - float(seg_start))
            end_delta = abs(float(scene_end) - float(seg_end))

            if start_delta > 2.0 or end_delta > 2.0:
                mismatches.append({
                    "scene_id": scene_id,
                    "scene_range": [scene_start, scene_end],
                    "whisper_range": [seg_start, seg_end],
                    "start_delta_s": round(start_delta, 2),
                    "end_delta_s": round(end_delta, 2),
                    "message": (
                        f"Scene {scene_id} time range "
                        f"[{scene_start}–{scene_end}] diverges from "
                        f"Whisper [{seg_start}–{seg_end}] by "
                        f"{max(start_delta, end_delta):.1f}s"
                    ),
                })

        return mismatches

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate the integrity check output. Returns issues (empty = ok)."""
        issues: list[str] = []

        checked = result.get("scenes_checked", 0)
        passed = result.get("scenes_passed", 0)
        failed = result.get("scenes_failed", 0)

        if checked > 0 and (passed + failed) != checked:
            issues.append(
                f"COUNT_MISMATCH: passed({passed}) + failed({failed}) "
                f"!= checked({checked})"
            )

        score = result.get("integrity_score", 0.0)
        if not (0.0 <= score <= 1.0):
            issues.append(
                f"INVALID_SCORE: integrity_score={score} not in [0,1]"
            )

        violations = result.get("violations", [])
        valid_statuses = {"exact", "missing", "modified"}
        for v in violations:
            status = v.get("match_status", "")
            if status not in valid_statuses:
                issues.append(
                    f"INVALID_STATUS: violation for {v.get('scene_id', '?')} "
                    f"has status '{status}'"
                )

            if not v.get("narration_fragment"):
                issues.append(
                    f"EMPTY_FRAGMENT: violation for "
                    f"{v.get('scene_id', '?')} has no fragment"
                )

            if status != "exact" and not v.get("diff_detail"):
                issues.append(
                    f"MISSING_DIFF: violation for "
                    f"{v.get('scene_id', '?')} has no diff_detail"
                )

        if score < 0.5 and checked > 0:
            issues.append(
                f"CRITICAL_FIDELITY: integrity_score={score:.3f} — "
                f"majority of narration is not from transcript"
            )

        return issues
