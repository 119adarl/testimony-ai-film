"""
Structural Critic — evaluates the narrative structure of a FilmSpec.

Ten dimensions across two tiers:

**Tier 1 — Foundational (original 5):**

  1. **Narrative completeness** — transcript arc coverage
  2. **Thematic clarity**       — theme focus and traceability
  3. **Ending strength**        — closure language and callbacks
  4. **Redundancy**             — duplicate/overlapping content
  5. **Scene pacing**           — length distribution and balance

**Tier 2 — Documentary grade (new 5):**

  6. **Opening test**  — does scene 1 establish who/where/when?
  7. **Arc test**      — is there a narrative arc with measurable climax?
  8. **Closure test**  — does the ending reflect, connect, and offer wisdom?
  9. **Pacing test**   — do scene durations create natural rhythm?
  10. **Coverage test** — is the transcript represented fairly?

The composite ``structural_quality_score`` is a weighted average of the
documentary-grade checks (opening=0.15, arc=0.30, closure=0.15,
pacing=0.20, coverage=0.20), plus a letter grade (A/B/C/D/F).

Actionable recommendations are generated for every failed check.

Usage::

    from app.agents.structural_critic import StructuralCritic

    critic = StructuralCritic()
    result = critic.critique(spec=spec, transcript=transcript)
    print(result["structural_quality_score"])  # 0.0–1.0
    print(result["letter_grade"])              # A/B/C/D/F
    print(result["findings"])                  # list[str]
    print(result["recommendations"])           # list[dict]
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any

logger = logging.getLogger(__name__)

# ── Weights (Tier 1 — foundational) ──────────────────────────────

_W_COMPLETENESS = 0.25
_W_THEMATIC = 0.20
_W_ENDING = 0.20
_W_REDUNDANCY = 0.15
_W_PACING = 0.20

# ── Weights (Tier 2 — documentary grade, for composite score) ────

_W_OPENING = 0.15
_W_ARC = 0.30
_W_CLOSURE = 0.15
_W_DOC_PACING = 0.20
_W_COVERAGE = 0.20

# ── Stop words ────────────────────────────────────────────────────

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
})

# ── Closure keywords ─────────────────────────────────────────────

_CLOSURE_MARKERS = [
    r"\bremember\b", r"\bnever forget\b", r"\balways\b",
    r"\btoday\b", r"\bnow\b", r"\blooking back\b",
    r"\bstill\b", r"\beverything\b", r"\bmeaning\b",
    r"\bhope\b", r"\bfuture\b", r"\bsurvive[d]?\b",
    r"\bthankful\b", r"\bgrateful\b", r"\bfree\b",
    r"\btell\b", r"\bstory\b", r"\bworld\b",
    r"\bchildren\b", r"\bnext generation\b",
    r"\bpeace\b", r"\blearn\b", r"\blesson\b",
]

_RESOLUTION_TONES = frozenset({"reflection", "resilience", "survival"})

# ── Opening orientation markers ──────────────────────────────────

_WHO_PATTERNS = [
    re.compile(p, re.I) for p in [
        r"\bmy\s+name\s+is\b",
        r"\bi\s+am\b",
        r"\bi\s+was\s+born\b",
        r"\bi\s+(?:grew|come|came)\b",
        r"\b[A-Z][a-z]+\s+[A-Z][a-z]+\b",  # proper name
    ]
]

_WHERE_PATTERNS = [
    re.compile(p, re.I) for p in [
        r"\bin\s+[A-Z][a-z]+\b",
        r"\bfrom\s+[A-Z][a-z]+\b",
        r"\b(?:city|town|village|country|camp|home|house)\b",
        r"\b(?:poland|czech|germany|austria|hungary|france|england|russia)\b",
    ]
]

_WHEN_PATTERNS = [
    re.compile(p, re.I) for p in [
        r"\b(?:19\d{2}|20\d{2})\b",
        r"\b(?:year|age|old|born|young|child)\b",
        r"\b(?:before|during|after)\s+the\s+war\b",
        r"\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\b",
    ]
]

# ── Wisdom / reflection markers for closure ──────────────────────

_WISDOM_MARKERS = [
    re.compile(p, re.I) for p in [
        r"\blearn(?:ed|t)?\b",
        r"\blesson\b",
        r"\bbelieve\b",
        r"\bunderstand\b",
        r"\bimportant\b",
        r"\bmeaning\b",
        r"\bwisdom\b",
        r"\btruth\b",
        r"\bhumanity\b",
        r"\bhuman\b",
        r"\bpeople\s+(?:can|should|must)\b",
        r"\bif\s+people\b",
    ]
]

_PRESENT_TENSE_MARKERS = [
    re.compile(p, re.I) for p in [
        r"\btoday\b",
        r"\bnow\b",
        r"\bstill\b",
        r"\blooking\s+back\b",
        r"\bi\s+(?:think|believe|feel|know|understand)\b",
        r"\bit\s+(?:is|seems|means)\b",
    ]
]

# ── Tone intensity estimates (for arc analysis) ─────────────────

_TONE_INTENSITY_EST: dict[str, float] = {
    "despair":    0.90,
    "grief":      0.80,
    "fear":       0.75,
    "loss":       0.70,
    "confusion":  0.50,
    "survival":   0.55,
    "resilience": 0.60,
    "reflection": 0.40,
    "neutral":    0.30,
}


def _content_words(text: str) -> list[str]:
    return [
        w.lower()
        for w in re.findall(r"[a-zA-Z\u00C0-\u024F]{3,}", text)
        if w.lower() not in _STOP_WORDS
    ]


def _normalise(text: str) -> str:
    return " ".join(text.lower().split())


class StructuralCritic:
    """Evaluates the narrative structure of a FilmSpec."""

    def critique(
        self,
        *,
        spec: dict[str, Any],
        transcript: str,
    ) -> dict[str, Any]:
        """Run the full structural critique.

        Returns:
          - ``structural_quality_score`` (float 0.0–1.0, documentary-grade)
          - ``letter_grade``             (str A/B/C/D/F)
          - ``findings``                 (list[str])
          - ``recommendations``          (list[dict])
          - ``narrative_completeness``   (dict)
          - ``thematic_clarity``         (dict)
          - ``ending_strength``          (dict)
          - ``redundancy``               (dict)
          - ``scene_pacing``             (dict)
          - ``opening_test``             (dict)
          - ``arc_test``                 (dict)
          - ``closure_test``             (dict)
          - ``doc_pacing_test``          (dict)
          - ``coverage_test``            (dict)
          - ``foundational_score``       (float, tier-1 weighted)
        """
        scenes = spec.get("scenes", [])
        narrations = [s.get("narration", "") for s in scenes]
        tones = [s.get("tone", "neutral") for s in scenes]

        if not scenes:
            return self._empty_result()

        all_findings: list[str] = []
        recommendations: list[dict[str, Any]] = []

        # Tier 1 — foundational checks
        completeness = self._eval_completeness(narrations, transcript, all_findings)
        thematic = self._eval_thematic_clarity(narrations, transcript, all_findings)
        ending = self._eval_ending(narrations, tones, transcript, all_findings)
        redundancy = self._eval_redundancy(narrations, all_findings)
        pacing = self._eval_pacing(narrations, scenes, all_findings)

        foundational_score = round(
            completeness["score"] * _W_COMPLETENESS
            + thematic["score"] * _W_THEMATIC
            + ending["score"] * _W_ENDING
            + redundancy["score"] * _W_REDUNDANCY
            + pacing["score"] * _W_PACING,
            3,
        )

        # Tier 2 — documentary grade checks
        opening = self._eval_opening(narrations, tones, all_findings, recommendations)
        arc = self._eval_arc(narrations, tones, scenes, all_findings, recommendations)
        closure = self._eval_closure(narrations, tones, all_findings, recommendations)
        doc_pacing = self._eval_doc_pacing(narrations, scenes, all_findings, recommendations)
        coverage = self._eval_coverage(narrations, transcript, all_findings, recommendations)

        structural_quality_score = round(
            opening["score"] * _W_OPENING
            + arc["score"] * _W_ARC
            + closure["score"] * _W_CLOSURE
            + doc_pacing["score"] * _W_DOC_PACING
            + coverage["score"] * _W_COVERAGE,
            3,
        )

        letter_grade = self._letter_grade(structural_quality_score)

        logger.info(
            "StructuralCritic: quality=%.3f (%s)  foundational=%.3f  "
            "opening=%.2f  arc=%.2f  closure=%.2f  pacing=%.2f  "
            "coverage=%.2f  findings=%d  recommendations=%d",
            structural_quality_score, letter_grade, foundational_score,
            opening["score"], arc["score"], closure["score"],
            doc_pacing["score"], coverage["score"],
            len(all_findings), len(recommendations),
        )

        return {
            "structural_quality_score": structural_quality_score,
            "letter_grade": letter_grade,
            "findings": all_findings,
            "recommendations": recommendations,
            "foundational_score": foundational_score,
            "narrative_completeness": completeness,
            "thematic_clarity": thematic,
            "ending_strength": ending,
            "redundancy": redundancy,
            "scene_pacing": pacing,
            "opening_test": opening,
            "arc_test": arc,
            "closure_test": closure,
            "doc_pacing_test": doc_pacing,
            "coverage_test": coverage,
        }

    # ── 1. Narrative Completeness ─────────────────────────────────

    @staticmethod
    def _eval_completeness(
        narrations: list[str],
        transcript: str,
        findings: list[str],
    ) -> dict[str, Any]:
        """Does the film cover the full transcript arc?"""
        score = 0.5
        detail: list[str] = []
        n = len(narrations)

        norm_tx = _normalise(transcript)
        tx_words = _content_words(transcript)
        tx_len = len(norm_tx)

        if tx_len == 0:
            return {"score": 0.5, "findings": [], "coverage_ratio": 0.0,
                    "gaps": 0, "orphaned_ratio": 0.0}

        covered_chars = 0
        for nar in narrations:
            norm_nar = _normalise(nar)
            if norm_nar and norm_nar in norm_tx:
                covered_chars += len(norm_nar)

        coverage = min(1.0, covered_chars / tx_len) if tx_len else 0.0

        if coverage >= 0.7:
            score += 0.3
        elif coverage >= 0.4:
            score += 0.1
        else:
            detail.append(
                f"LOW_COVERAGE: only {coverage:.0%} of transcript is "
                f"represented in scene narrations"
            )
            score -= 0.15

        gap_count = 0
        if n >= 3:
            last_end = 0
            for nar in narrations:
                norm_nar = _normalise(nar)
                pos = norm_tx.find(norm_nar, last_end)
                if pos < 0:
                    continue
                gap_size = pos - last_end
                if gap_size > 100:
                    gap_count += 1
                last_end = pos + len(norm_nar)

            if gap_count >= 3:
                detail.append(
                    f"NARRATIVE_GAPS: {gap_count} large gaps between covered "
                    f"sections — parts of the testimony may be lost"
                )
                score -= 0.1
            elif gap_count == 0 and coverage >= 0.5:
                score += 0.1

        nar_words = set()
        for nar in narrations:
            nar_words.update(_content_words(nar))
        tx_word_set = set(tx_words)
        if tx_word_set:
            orphaned = nar_words - tx_word_set
            orphaned_ratio = len(orphaned) / max(len(nar_words), 1)
        else:
            orphaned_ratio = 0.0

        if orphaned_ratio > 0.3:
            detail.append(
                f"ORPHANED_VOCABULARY: {orphaned_ratio:.0%} of narration "
                f"words don't appear in the transcript — possible invention"
            )
            score -= 0.1

        empty = sum(1 for nar in narrations if not nar.strip())
        if empty:
            detail.append(f"EMPTY_SCENES: {empty} scene(s) have no narration")
            score -= 0.15 * min(empty / n, 1.0)

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "coverage_ratio": round(coverage, 3),
            "gaps": gap_count,
            "orphaned_ratio": round(orphaned_ratio, 3),
        }

    # ── 2. Thematic Clarity ───────────────────────────────────────

    @staticmethod
    def _eval_thematic_clarity(
        narrations: list[str],
        transcript: str,
        findings: list[str],
    ) -> dict[str, Any]:
        """Are themes focused and traceable, or muddled and scattered?"""
        score = 0.5
        detail: list[str] = []
        n = len(narrations)

        scene_word_sets: list[set[str]] = []
        all_words: list[str] = []
        for nar in narrations:
            words = _content_words(nar)
            all_words.extend(words)
            scene_word_sets.append(set(words))

        if not all_words:
            detail.append("NO_CONTENT_WORDS: narrations contain no meaningful words")
            findings.extend(detail)
            return {"score": 0.2, "findings": detail, "themes": [],
                    "thread_count": 0, "focus_score": 0.0}

        freq = Counter(all_words)
        themes = [word for word, count in freq.most_common(25) if count >= 2]

        thread_count = 0
        for theme in themes[:15]:
            scenes_with = sum(1 for ws in scene_word_sets if theme in ws)
            if scenes_with >= max(2, n * 0.3):
                thread_count += 1

        if thread_count >= 4:
            score += 0.25
        elif thread_count >= 2:
            score += 0.15
        elif thread_count >= 1:
            score += 0.05
        else:
            detail.append(
                "NO_THEMATIC_THREADS: no recurring words span 30%+ of scenes"
            )
            score -= 0.1

        if n >= 3:
            cohesion_pairs = 0
            total_pairs = 0
            for i in range(n - 1):
                overlap = scene_word_sets[i] & scene_word_sets[i + 1]
                total_pairs += 1
                if len(overlap) >= 1:
                    cohesion_pairs += 1
            cohesion_ratio = cohesion_pairs / total_pairs if total_pairs else 0
            if cohesion_ratio >= 0.7:
                score += 0.15
            elif cohesion_ratio < 0.3:
                detail.append(
                    f"LOW_ADJACENCY_COHESION: only {cohesion_ratio:.0%} of "
                    f"consecutive scene pairs share vocabulary"
                )
                score -= 0.1

        unique_themes = len(set(themes[:10]))
        focus_score = 0.0
        if unique_themes >= 3 and n >= 3:
            top_3_count = sum(freq[t] for t in themes[:3])
            total_content = len(all_words)
            focus_score = top_3_count / total_content if total_content else 0.0
            if focus_score >= 0.15:
                score += 0.1
            elif focus_score < 0.05:
                detail.append(
                    f"SCATTERED_THEMES: top themes cover only {focus_score:.0%} "
                    f"of content — narrative feels unfocused"
                )

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "themes": themes[:10],
            "thread_count": thread_count,
            "focus_score": round(focus_score, 3),
        }

    # ── 3. Ending Strength ────────────────────────────────────────

    @staticmethod
    def _eval_ending(
        narrations: list[str],
        tones: list[str],
        transcript: str,
        findings: list[str],
    ) -> dict[str, Any]:
        """Closure, thematic callback, resolution tone, adequate length."""
        score = 0.5
        detail: list[str] = []
        n = len(narrations)

        last_nar = narrations[-1] if narrations else ""
        last_tone = tones[-1] if tones else "neutral"
        last_lower = last_nar.lower()

        if last_tone in _RESOLUTION_TONES:
            score += 0.15

        closure_hits = 0
        for pat in _CLOSURE_MARKERS:
            if re.search(pat, last_lower):
                closure_hits += 1
        if closure_hits >= 3:
            score += 0.2
        elif closure_hits >= 1:
            score += 0.1
        else:
            detail.append(
                "WEAK_CLOSURE: final scene lacks closure language "
                "(remember, hope, future, still, story...)"
            )

        last_words = set(_content_words(last_nar))

        if n >= 3:
            early_count = max(1, n // 3)
            early_words: set[str] = set()
            for nar in narrations[:early_count]:
                early_words.update(_content_words(nar))
            callback = last_words & early_words
            if len(callback) >= 3:
                score += 0.15
            elif len(callback) >= 1:
                score += 0.05
            elif last_words:
                detail.append(
                    "NO_THEMATIC_CALLBACK: ending shares no vocabulary "
                    "with opening scenes"
                )

        last_len = len(last_nar.split())
        if last_len < 3:
            detail.append(
                f"ABRUPT_ENDING: final scene is only {last_len} word(s)"
            )
            score -= 0.15
        elif last_len >= 10:
            score += 0.05

        if last_nar.strip().endswith((".","…","?")):
            score += 0.05

        if n >= 2:
            penultimate_tone = tones[-2]
            if penultimate_tone in _RESOLUTION_TONES and last_tone in _RESOLUTION_TONES:
                score += 0.05

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "closure_markers": closure_hits,
            "final_tone": last_tone,
            "thematic_callback_words": len(last_words & early_words) if n >= 3 else 0,
        }

    # ── 4. Redundancy ─────────────────────────────────────────────

    @staticmethod
    def _eval_redundancy(
        narrations: list[str],
        findings: list[str],
    ) -> dict[str, Any]:
        """Detect repeated or overlapping content between scenes."""
        score = 1.0
        detail: list[str] = []
        n = len(narrations)

        if n < 2:
            return {"score": 1.0, "findings": [], "duplicate_pairs": 0,
                    "high_overlap_pairs": 0, "repeated_phrases": []}

        normalised = [_normalise(nar) for nar in narrations]

        duplicate_pairs = 0
        for i in range(n):
            for j in range(i + 1, n):
                if normalised[i] and normalised[i] == normalised[j]:
                    duplicate_pairs += 1

        if duplicate_pairs:
            detail.append(
                f"DUPLICATE_SCENES: {duplicate_pairs} pair(s) of scenes "
                f"have identical narration"
            )
            score -= 0.3 * min(duplicate_pairs, 3)

        high_overlap_pairs = 0
        scene_word_sets = [set(_content_words(nar)) for nar in narrations]
        for i in range(n):
            if not scene_word_sets[i]:
                continue
            for j in range(i + 1, n):
                if not scene_word_sets[j]:
                    continue
                overlap = scene_word_sets[i] & scene_word_sets[j]
                smaller = min(len(scene_word_sets[i]), len(scene_word_sets[j]))
                if smaller > 0 and len(overlap) / smaller >= 0.8:
                    high_overlap_pairs += 1

        if high_overlap_pairs and not duplicate_pairs:
            detail.append(
                f"NEAR_DUPLICATE_SCENES: {high_overlap_pairs} pair(s) share "
                f"80%+ of their vocabulary — consider merging"
            )
            score -= 0.15 * min(high_overlap_pairs, 3)

        phrase_counts: Counter[str] = Counter()
        for nar in narrations:
            words = nar.lower().split()
            for length in (3, 4, 5):
                for start in range(len(words) - length + 1):
                    phrase = " ".join(words[start:start + length])
                    if not all(w in _STOP_WORDS for w in phrase.split()):
                        phrase_counts[phrase] += 1

        repeated_phrases = [
            phrase for phrase, count in phrase_counts.most_common(20)
            if count >= 3
        ]

        if len(repeated_phrases) >= 3:
            detail.append(
                f"REPEATED_PHRASES: {len(repeated_phrases)} phrase(s) appear "
                f"3+ times across scenes: "
                + ", ".join(f'"{p}"' for p in repeated_phrases[:3])
            )
            score -= 0.1

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "duplicate_pairs": duplicate_pairs,
            "high_overlap_pairs": high_overlap_pairs,
            "repeated_phrases": repeated_phrases[:5],
        }

    # ── 5. Scene Pacing ───────────────────────────────────────────

    @staticmethod
    def _eval_pacing(
        narrations: list[str],
        scenes: list[dict[str, Any]],
        findings: list[str],
    ) -> dict[str, Any]:
        """Length distribution, front/back loading, balance."""
        score = 0.5
        detail: list[str] = []
        n = len(narrations)

        if n < 2:
            return {"score": 0.7, "findings": [], "avg_words": 0,
                    "cv": 0.0, "front_heavy": False, "back_heavy": False}

        lengths = [len(nar.split()) for nar in narrations]
        avg = sum(lengths) / n
        min_len = min(lengths)
        max_len = max(lengths)

        if avg < 3:
            detail.append("VERY_SHORT_SCENES: average narration under 3 words")
            score -= 0.2
        elif avg > 120:
            detail.append(
                "VERY_LONG_SCENES: average narration over 120 words — "
                "may lose listener attention"
            )
            score -= 0.15

        variance = _variance(lengths)
        std_dev = variance ** 0.5
        cv = std_dev / avg if avg > 0 else 0.0

        if 0.2 <= cv <= 0.8:
            score += 0.2
        elif cv < 0.1 and n >= 4:
            detail.append(
                f"UNIFORM_LENGTH: coefficient of variation {cv:.2f} — "
                f"all scenes nearly identical length, feels mechanical"
            )
            score -= 0.05
        elif cv > 1.5:
            detail.append(
                f"ERRATIC_LENGTH: coefficient of variation {cv:.2f} — "
                f"scene lengths vary wildly (min={min_len}w, max={max_len}w)"
            )
            score -= 0.15

        if n >= 4 and max_len > 0:
            ratio = max_len / max(min_len, 1)
            if ratio > 8:
                detail.append(
                    f"EXTREME_RATIO: longest scene ({max_len}w) is "
                    f"{ratio:.0f}x the shortest ({min_len}w)"
                )
                score -= 0.1

        front_heavy = False
        back_heavy = False
        if n >= 4:
            quarter = max(1, n // 4)
            front_avg = sum(lengths[:quarter]) / quarter
            back_avg = sum(lengths[-quarter:]) / quarter
            mid_avg = sum(lengths[quarter:-quarter]) / max(1, n - 2 * quarter)

            if front_avg > mid_avg * 1.8 and front_avg > back_avg * 1.5:
                front_heavy = True
                detail.append(
                    f"FRONT_LOADED: opening scenes average {front_avg:.0f}w "
                    f"vs {mid_avg:.0f}w middle — pacing is top-heavy"
                )
                score -= 0.1
            elif back_avg > mid_avg * 1.8 and back_avg > front_avg * 1.5:
                back_heavy = True
                detail.append(
                    f"BACK_LOADED: closing scenes average {back_avg:.0f}w "
                    f"vs {mid_avg:.0f}w middle — late dump of content"
                )
                score -= 0.1

        if n >= 3 and not front_heavy and not back_heavy:
            first_len = lengths[0]
            last_len = lengths[-1]
            if first_len <= avg * 1.5 and last_len <= avg * 1.5:
                score += 0.1

        durations = [s.get("duration", 0) for s in scenes]
        if all(d > 0 for d in durations):
            dur_cv = (_variance(durations) ** 0.5) / (sum(durations) / n) if sum(durations) > 0 else 0
            if 0.15 <= dur_cv <= 0.6:
                score += 0.1
            elif dur_cv > 1.0:
                detail.append(
                    f"ERRATIC_DURATION: scene durations vary wildly (cv={dur_cv:.2f})"
                )

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "avg_words": round(avg, 1),
            "cv": round(cv, 3),
            "front_heavy": front_heavy,
            "back_heavy": back_heavy,
        }

    # ── 6. Opening Test (documentary) ────────────────────────────

    @staticmethod
    def _eval_opening(
        narrations: list[str],
        tones: list[str],
        findings: list[str],
        recommendations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Does the first scene establish who, where, and when?"""
        score = 0.0
        detail: list[str] = []
        first = narrations[0] if narrations else ""

        who_hits = sum(1 for p in _WHO_PATTERNS if p.search(first))
        where_hits = sum(1 for p in _WHERE_PATTERNS if p.search(first))
        when_hits = sum(1 for p in _WHEN_PATTERNS if p.search(first))

        if who_hits:
            score += 0.35
        else:
            detail.append("OPENING_MISSING_WHO: first scene doesn't establish who is speaking")
        if where_hits:
            score += 0.35
        else:
            detail.append("OPENING_MISSING_WHERE: first scene doesn't establish location")
        if when_hits:
            score += 0.20
        else:
            detail.append("OPENING_MISSING_WHEN: first scene doesn't establish time period")

        if len(narrations) >= 3 and not who_hits:
            for i in range(1, min(3, len(narrations))):
                if any(p.search(narrations[i]) for p in _WHO_PATTERNS):
                    recommendations.append({
                        "action": "move",
                        "scene_indices": [i, 0],
                        "detail": f"Move scene {i} to position 0 — it establishes "
                                  f"the speaker better than the current opening",
                    })
                    break

        if tones and tones[0] in _RESOLUTION_TONES:
            score += 0.10

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "who_hits": who_hits,
            "where_hits": where_hits,
            "when_hits": when_hits,
        }

    # ── 7. Arc Test (documentary) ────────────────────────────────

    @staticmethod
    def _eval_arc(
        narrations: list[str],
        tones: list[str],
        scenes: list[dict[str, Any]],
        findings: list[str],
        recommendations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Is there a discernible narrative arc with a measurable climax?"""
        score = 0.5
        detail: list[str] = []
        n = len(tones)

        intensities = [
            _TONE_INTENSITY_EST.get(t, 0.3) for t in tones
        ]

        if n < 3:
            findings.extend(detail)
            return {"score": 0.5, "findings": detail, "climax_index": -1,
                    "climax_intensity": 0.0, "arc_shape": "too_few_scenes"}

        climax_idx = max(range(n), key=lambda i: intensities[i])
        climax_intensity = intensities[climax_idx]
        climax_frac = climax_idx / n

        if 0.25 <= climax_frac <= 0.90:
            score += 0.20
        else:
            if climax_frac < 0.25:
                detail.append(
                    f"EARLY_CLIMAX: peak intensity at scene {climax_idx} "
                    f"({climax_frac:.0%}) — climax is too early"
                )
                recommendations.append({
                    "action": "move",
                    "scene_indices": [climax_idx],
                    "detail": f"Move scene {climax_idx} later in the film — "
                              f"climax at {climax_frac:.0%} is premature",
                })
            else:
                detail.append(
                    f"LATE_CLIMAX: peak intensity at scene {climax_idx} "
                    f"({climax_frac:.0%}) — no room for resolution"
                )
                recommendations.append({
                    "action": "add_pause",
                    "scene_indices": [climax_idx],
                    "detail": f"Add a reflective scene after scene {climax_idx} "
                              f"to allow resolution before ending",
                })
            score -= 0.10

        opening_avg = sum(intensities[:max(1, n // 4)]) / max(1, n // 4)
        if opening_avg < climax_intensity:
            score += 0.15
        else:
            detail.append(
                "FLAT_ARC: opening intensity is as high as the climax — "
                "no build-up detected"
            )

        tone_variety = len(set(tones))
        if tone_variety >= 3:
            score += 0.10
        elif tone_variety <= 1:
            detail.append("MONOTONE_ARC: all scenes share the same tone")
            score -= 0.10

        if n >= 4:
            last_quarter = intensities[-(n // 4):]
            if sum(last_quarter) / len(last_quarter) < climax_intensity:
                score += 0.05

        arc_shape = "rising_falling"
        if opening_avg >= climax_intensity * 0.9:
            arc_shape = "flat"
        elif climax_frac < 0.25:
            arc_shape = "front_loaded"
        elif climax_frac > 0.90:
            arc_shape = "back_loaded"

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "climax_index": climax_idx,
            "climax_intensity": round(climax_intensity, 3),
            "arc_shape": arc_shape,
            "tone_variety": tone_variety,
        }

    # ── 8. Closure Test (documentary) ────────────────────────────

    @staticmethod
    def _eval_closure(
        narrations: list[str],
        tones: list[str],
        findings: list[str],
        recommendations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Does the final scene provide genuine closure with reflection?"""
        score = 0.0
        detail: list[str] = []
        last = narrations[-1] if narrations else ""
        last_tone = tones[-1] if tones else "neutral"

        if last_tone in _RESOLUTION_TONES:
            score += 0.25
        else:
            detail.append(
                f"NON_REFLECTIVE_ENDING: final scene tone is '{last_tone}' — "
                f"consider ending with reflection or resilience"
            )
            recommendations.append({
                "action": "change_tone",
                "scene_indices": [len(narrations) - 1],
                "detail": f"Change final scene tone from '{last_tone}' to "
                          f"'reflection' or 'resilience' for closure",
            })

        present_hits = sum(1 for p in _PRESENT_TENSE_MARKERS if p.search(last))
        if present_hits >= 2:
            score += 0.25
        elif present_hits >= 1:
            score += 0.15
        else:
            detail.append(
                "NO_PRESENT_TENSE: final scene lacks present-tense "
                "reflection (today, now, still, I think/believe...)"
            )

        wisdom_hits = sum(1 for p in _WISDOM_MARKERS if p.search(last))
        if wisdom_hits >= 2:
            score += 0.25
        elif wisdom_hits >= 1:
            score += 0.15
        else:
            detail.append(
                "NO_WISDOM_LANGUAGE: final scene lacks wisdom/learning "
                "language (learn, believe, understand, humanity...)"
            )

        closure_hits = sum(
            1 for pat in _CLOSURE_MARKERS if re.search(pat, last.lower())
        )
        if closure_hits >= 2:
            score += 0.15
        elif closure_hits >= 1:
            score += 0.10
        else:
            detail.append(
                "WEAK_CLOSURE_LANGUAGE: final scene lacks closure markers "
                "(remember, hope, future, story, children...)"
            )

        word_count = len(last.split())
        if word_count >= 15:
            score += 0.10
        elif word_count < 5:
            detail.append(f"ABRUPT_CLOSE: final scene is only {word_count} words")

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "final_tone": last_tone,
            "present_tense_hits": present_hits,
            "wisdom_hits": wisdom_hits,
            "closure_hits": closure_hits,
        }

    # ── 9. Documentary Pacing Test ───────────────────────────────

    @staticmethod
    def _eval_doc_pacing(
        narrations: list[str],
        scenes: list[dict[str, Any]],
        findings: list[str],
        recommendations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Do scene durations create natural rhythm and variation?"""
        score = 0.5
        detail: list[str] = []
        n = len(narrations)

        if n < 3:
            return {"score": 0.5, "findings": [], "duration_cv": 0.0,
                    "word_cv": 0.0, "has_short_punchy": False,
                    "has_long_contemplative": False}

        lengths = [len(nar.split()) for nar in narrations]
        avg = sum(lengths) / n

        if avg == 0:
            findings.extend(detail)
            return {"score": 0.3, "findings": detail, "duration_cv": 0.0,
                    "word_cv": 0.0, "has_short_punchy": False,
                    "has_long_contemplative": False}

        word_std = _variance(lengths) ** 0.5
        word_cv = word_std / avg

        all_within_10pct = all(abs(l - avg) <= avg * 0.10 for l in lengths)
        if all_within_10pct and n >= 4:
            detail.append(
                f"METRONOMIC_PACING: all {n} scenes are within ±10% of "
                f"{avg:.0f} words — feels mechanical, not natural"
            )
            score -= 0.15
            recommendations.append({
                "action": "split",
                "scene_indices": [lengths.index(max(lengths))],
                "detail": "Split the longest scene to create variation, "
                          "or merge shorter adjacent scenes",
            })

        has_short = any(l <= avg * 0.5 for l in lengths)
        has_long = any(l >= avg * 1.5 for l in lengths)

        if has_short and has_long:
            score += 0.25
        elif has_short or has_long:
            score += 0.10
        else:
            detail.append(
                "NO_RHYTHM_VARIATION: no short punchy scenes or longer "
                "contemplative ones — add variety"
            )

        durations = [s.get("duration", 0) for s in scenes]
        dur_cv = 0.0
        if all(d > 0 for d in durations):
            dur_avg = sum(durations) / n
            dur_std = _variance(durations) ** 0.5
            dur_cv = dur_std / dur_avg if dur_avg else 0.0
            if 0.15 <= dur_cv <= 0.6:
                score += 0.15
            elif dur_cv < 0.05:
                detail.append("FLAT_DURATIONS: scene durations are nearly identical")
                score -= 0.1

        if n >= 4:
            consecutive_similar = 0
            for i in range(n - 1):
                if avg > 0 and abs(lengths[i] - lengths[i + 1]) < avg * 0.10:
                    consecutive_similar += 1
            if consecutive_similar >= n * 0.6:
                detail.append(
                    f"CONSECUTIVE_SIMILAR: {consecutive_similar} adjacent pairs "
                    f"have nearly identical length"
                )
                score -= 0.1

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "duration_cv": round(dur_cv, 3),
            "word_cv": round(word_cv, 3),
            "has_short_punchy": has_short,
            "has_long_contemplative": has_long,
        }

    # ── 10. Coverage Test (documentary) ──────────────────────────

    @staticmethod
    def _eval_coverage(
        narrations: list[str],
        transcript: str,
        findings: list[str],
        recommendations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Does the film represent the transcript fairly?

        - No more than 30% unrepresented
        - No single scene > 25% of total words
        """
        score = 0.5
        detail: list[str] = []
        n = len(narrations)

        tx_words = _content_words(transcript)
        tx_word_set = set(tx_words)
        tx_len = len(tx_words)

        if tx_len == 0:
            return {"score": 0.5, "findings": [], "coverage_ratio": 0.0,
                    "max_scene_share": 0.0, "unrepresented_ratio": 0.0}

        all_nar_words: list[str] = []
        scene_word_counts: list[int] = []
        for nar in narrations:
            cw = _content_words(nar)
            all_nar_words.extend(cw)
            scene_word_counts.append(len(cw))

        nar_word_set = set(all_nar_words)
        covered = nar_word_set & tx_word_set
        coverage_ratio = len(covered) / tx_len if tx_len else 0.0

        unrepresented = 1.0 - coverage_ratio
        if unrepresented > 0.30:
            detail.append(
                f"LOW_TRANSCRIPT_COVERAGE: {unrepresented:.0%} of transcript "
                f"vocabulary is unrepresented in the film"
            )
            score -= 0.20
        elif unrepresented <= 0.15:
            score += 0.25
        else:
            score += 0.10

        total_nar_words = sum(scene_word_counts)
        max_share = 0.0
        max_share_idx = 0
        if total_nar_words > 0:
            for i, wc in enumerate(scene_word_counts):
                share = wc / total_nar_words
                if share > max_share:
                    max_share = share
                    max_share_idx = i

        if max_share > 0.25:
            detail.append(
                f"DOMINANT_SCENE: scene {max_share_idx} contains "
                f"{max_share:.0%} of total words — consider splitting"
            )
            score -= 0.15
            recommendations.append({
                "action": "split",
                "scene_indices": [max_share_idx],
                "detail": f"Scene {max_share_idx} contains {max_share:.0%} "
                          f"of total content — split for better balance",
            })
        else:
            score += 0.15

        empty = sum(1 for wc in scene_word_counts if wc == 0)
        if empty:
            detail.append(f"EMPTY_SCENES: {empty} scene(s) have zero content words")
            score -= 0.10 * min(empty, 3)

        if n >= 4:
            avg_words = total_nar_words / n if n else 0
            very_short = [
                i for i, wc in enumerate(scene_word_counts)
                if 0 < wc < avg_words * 0.2
            ]
            if very_short:
                detail.append(
                    f"UNDERWEIGHT_SCENES: scene(s) {very_short[:3]} have "
                    f"<20% of average word count — consider merging"
                )
                for idx in very_short[:2]:
                    merge_with = idx + 1 if idx + 1 < n else idx - 1
                    if merge_with >= 0:
                        recommendations.append({
                            "action": "merge",
                            "scene_indices": [idx, merge_with],
                            "detail": f"Scene {idx} is underweight — "
                                      f"merge with scene {merge_with}",
                        })

        score = round(max(0.0, min(1.0, score)), 3)
        findings.extend(detail)
        return {
            "score": score,
            "findings": detail,
            "coverage_ratio": round(coverage_ratio, 3),
            "max_scene_share": round(max_share, 3),
            "unrepresented_ratio": round(unrepresented, 3),
        }

    # ── Hybrid structural critique ─────────────────────────────────

    def critique_hybrid(
        self,
        *,
        spec: dict[str, Any],
        transcript: str,
    ) -> dict[str, Any]:
        """Hybrid-specific structural critique.

        Evaluates scene type distribution, alternation, narrative arc
        alignment with scene types, transition quality, and first/last
        scene rules.
        """
        base = self.critique(spec=spec, transcript=transcript)
        scenes = spec.get("scenes", [])

        if not scenes:
            base["hybrid_structural_score"] = 0.0
            return base

        types = [s.get("scene_type", "talking_head") for s in scenes]
        tones = [s.get("tone", "neutral") for s in scenes]
        n = len(scenes)

        findings: list[str] = []
        recommendations: list[dict[str, Any]] = []

        dist_score = self._eval_hybrid_distribution(types, n, findings)
        alt_score = self._eval_hybrid_alternation(types, n, findings)
        arc_score = self._eval_hybrid_arc(types, tones, n, findings, recommendations)
        trans_score = self._eval_hybrid_transitions(types, tones, n, findings)

        hybrid_score = round(
            dist_score * 0.25
            + alt_score * 0.25
            + arc_score * 0.25
            + trans_score * 0.25,
            3,
        )

        if hybrid_score < 0.4:
            recommendations.append({
                "action": "reorder_scene_types",
                "detail": f"Hybrid score {hybrid_score:.3f} is below threshold — "
                          f"consider rebalancing scene_type assignments",
            })

        base["hybrid_structural_score"] = hybrid_score
        base["hybrid_findings"] = findings
        base["hybrid_recommendations"] = recommendations
        base["findings"].extend(findings)
        base["recommendations"].extend(recommendations)

        logger.info(
            "StructuralCritic (hybrid): score=%.3f dist=%.2f alt=%.2f "
            "arc=%.2f trans=%.2f",
            hybrid_score, dist_score, alt_score, arc_score, trans_score,
        )

        return base

    @staticmethod
    def _eval_hybrid_distribution(
        types: list[str],
        n: int,
        findings: list[str],
    ) -> float:
        """Scene type distribution: 30-70% animation, 30-70% footage."""
        score = 1.0
        from collections import Counter as _Counter
        counts = _Counter(types)

        animated_pct = (counts.get("animated", 0) + counts.get("composite", 0)) / n
        footage_pct = counts.get("talking_head", 0) / n
        photo_pct = counts.get("photo", 0) / n

        if animated_pct > 0.80:
            findings.append(f"IMBALANCED: too much animated ({animated_pct:.0%})")
            score -= 0.4
        elif animated_pct < 0.20:
            findings.append(f"IMBALANCED: too little animated ({animated_pct:.0%})")
            score -= 0.3

        if footage_pct > 0.80:
            findings.append(f"IMBALANCED: too much talking_head ({footage_pct:.0%})")
            score -= 0.4
        elif footage_pct < 0.20:
            findings.append(f"IMBALANCED: too little talking_head ({footage_pct:.0%})")
            score -= 0.3

        if photo_pct > 0.15:
            findings.append(f"IMBALANCED: too many photo scenes ({photo_pct:.0%})")
            score -= 0.2

        return max(0.0, min(1.0, score))

    @staticmethod
    def _eval_hybrid_alternation(
        types: list[str],
        n: int,
        findings: list[str],
    ) -> float:
        """No more than 3 consecutive scenes of the same type."""
        score = 1.0
        if n < 2:
            return score

        max_run = 1
        current_run = 1
        for i in range(1, n):
            if types[i] == types[i - 1]:
                current_run += 1
                max_run = max(max_run, current_run)
            else:
                current_run = 1

        if max_run >= 4:
            run_type = types[0]
            for i in range(n):
                run = 1
                while i + run < n and types[i + run] == types[i]:
                    run += 1
                if run >= 4:
                    run_type = types[i]
                    break
            findings.append(
                f"MONOTONOUS: {max_run} consecutive {run_type} scenes"
            )
            score -= 0.3 * min((max_run - 3), 3)

        return max(0.0, min(1.0, score))

    @staticmethod
    def _eval_hybrid_arc(
        types: list[str],
        tones: list[str],
        n: int,
        findings: list[str],
        recommendations: list[dict[str, Any]],
    ) -> float:
        """Narrative arc alignment with scene types."""
        score = 1.0

        if types[0] not in ("talking_head", "composite"):
            findings.append(
                f"HYBRID_OPENING_FAIL: first scene is '{types[0]}' — "
                f"must show the speaker"
            )
            score -= 0.3
            recommendations.append({
                "action": "change_scene_type",
                "scene_indices": [0],
                "detail": "First scene must be talking_head or composite",
            })

        if types[-1] != "talking_head":
            findings.append(
                f"HYBRID_CLOSING_FAIL: last scene is '{types[-1]}' — "
                f"must be talking_head"
            )
            score -= 0.3
            recommendations.append({
                "action": "change_scene_type",
                "scene_indices": [n - 1],
                "detail": "Last scene must be talking_head",
            })

        if n >= 4:
            intensities = [
                _TONE_INTENSITY_EST.get(t, 0.3) for t in tones
            ]
            climax_idx = max(range(n), key=lambda i: intensities[i])
            climax_type = types[climax_idx]
            if climax_type in ("talking_head", "composite"):
                score += 0.0
            else:
                findings.append(
                    f"CLIMAX_TYPE_MISMATCH: climax scene {climax_idx} is "
                    f"'{climax_type}' — talking_head or composite preferred"
                )
                score -= 0.1

        return max(0.0, min(1.0, score))

    @staticmethod
    def _eval_hybrid_transitions(
        types: list[str],
        tones: list[str],
        n: int,
        findings: list[str],
    ) -> float:
        """Transition quality between scene types."""
        score = 1.0
        if n < 2:
            return score

        for i in range(n - 1):
            from_type = types[i]
            to_type = types[i + 1]
            from_tone = tones[i]
            to_tone = tones[i + 1]

            from_val = _TONE_INTENSITY_EST.get(from_tone, 0.3)
            to_val = _TONE_INTENSITY_EST.get(to_tone, 0.3)
            shift = abs(from_val - to_val)

            if from_type != to_type and shift > 0.4:
                findings.append(
                    f"JARRING_TRANSITION: scene {i} ({from_type}/{from_tone}) "
                    f"→ scene {i + 1} ({to_type}/{to_tone}) — "
                    f"type change with large emotional shift"
                )
                score -= 0.15

        return max(0.0, min(1.0, score))

    # ── Letter grade ──────────────────────────────────────────────

    @staticmethod
    def _letter_grade(score: float) -> str:
        if score >= 0.90:
            return "A"
        if score >= 0.80:
            return "B"
        if score >= 0.65:
            return "C"
        if score >= 0.50:
            return "D"
        return "F"

    # ── Empty fallback ────────────────────────────────────────────

    @staticmethod
    def _empty_result() -> dict[str, Any]:
        return {
            "structural_quality_score": 0.0,
            "letter_grade": "F",
            "findings": ["NO_SCENES: FilmSpec contains no scenes"],
            "recommendations": [],
            "foundational_score": 0.0,
            "narrative_completeness": {"score": 0.0, "findings": ["no scenes"]},
            "thematic_clarity": {"score": 0.0, "findings": ["no scenes"]},
            "ending_strength": {"score": 0.0, "findings": ["no scenes"]},
            "redundancy": {"score": 0.0, "findings": ["no scenes"]},
            "scene_pacing": {"score": 0.0, "findings": ["no scenes"]},
            "opening_test": {"score": 0.0, "findings": ["no scenes"]},
            "arc_test": {"score": 0.0, "findings": ["no scenes"]},
            "closure_test": {"score": 0.0, "findings": ["no scenes"]},
            "doc_pacing_test": {"score": 0.0, "findings": ["no scenes"]},
            "coverage_test": {"score": 0.0, "findings": ["no scenes"]},
        }


# ── Helper ────────────────────────────────────────────────────────

def _variance(values: list[int | float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return sum((v - mean) ** 2 for v in values) / len(values)
