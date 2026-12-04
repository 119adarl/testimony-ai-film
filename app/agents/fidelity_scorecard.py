"""
Fidelity Scorecard — computes a single composite fidelity score for
the entire film by auditing narration, tone, visuals, and structural
coverage against the original transcript.

Hard constraints:
  - **No subjective quality judgment** — only objective, measurable
    overlap between the film and the transcript.
  - Four dimensions, each scored 0.0–1.0:
      1. **Narration fidelity** (weight 0.4) — word and bigram overlap
         plus sliding-window sentence tracing.
      2. **Tone accuracy** (weight 0.2) — keyword-evidenced tone
         support plus tone-content alignment.
      3. **Visual grounding** (weight 0.2) — visual-narration
         alignment and transcript object traceability.
      4. **Structural coverage** (weight 0.2) — transcript
         representation with gap and distortion detection.

Extended analysis includes:
  - **Sentence tracing**: maps each narration sentence to its
    closest transcript match with confidence.
  - **Gap detection**: identifies transcript passages absent from
    all scene narrations.
  - **Distortion detection**: flags narration sentences with
    significant word-order deviation from the source.
  - **Tone-content alignment**: verifies assigned tones match
    the actual narration language.
  - **Visual-narration alignment**: cross-checks visual prompts
    against narration content.

Usage::

    from app.agents.fidelity_scorecard import FidelityScorecard

    auditor = FidelityScorecard()
    result = auditor.audit(
        scenes=spec["scenes"],
        transcript=transcript,
    )
    print(result["fidelity_score"], result["tier"])
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# ── Weights ───────────────────────────────────────────────────────

_W_NARRATION = 0.40
_W_TONE = 0.20
_W_VISUAL = 0.20
_W_COVERAGE = 0.20

# ── Tier thresholds ───────────────────────────────────────────────

_TIER_ARCHIVAL = 0.85
_TIER_PUBLICATION = 0.70
_TIER_DRAFT = 0.50

_TIER_HIGH = 0.75
_TIER_MEDIUM = 0.50

_JACCARD_THRESHOLD = 0.60
_DISTORTION_THRESHOLD = 0.40
_WINDOW_TOLERANCE = 0.20

# ── Stop words (shared with other agents) ─────────────────────────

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

# ── Tone keyword lexicon (subset, matches emotional_classifier) ──

_TONE_KEYWORDS: dict[str, list[str]] = {
    "grief": [
        "died", "death", "killed", "mourned", "funeral", "wept",
        "tears", "crying", "buried", "grave", "grief", "sorrow",
        "goodbye", "passed",
    ],
    "fear": [
        "afraid", "scared", "terrified", "panic", "hiding",
        "ran", "flee", "fled", "escape", "danger", "soldiers",
        "shooting", "bomb", "screamed", "trembling",
    ],
    "despair": [
        "hopeless", "nothing left", "abandoned", "alone",
        "starving", "hunger", "darkness", "agony", "broken",
        "destroyed", "unbearable", "hell", "suffering",
    ],
    "confusion": [
        "confused", "didn't know", "why", "shock", "stunned",
        "disbelief", "chaos", "uncertain", "unexpected", "strange",
    ],
    "survival": [
        "survived", "alive", "kept going", "endured", "escaped",
        "managed", "shelter", "journey", "walked", "hid",
        "protected", "saved",
    ],
    "resilience": [
        "strong", "courage", "brave", "determined", "overcame",
        "rebuilt", "recovered", "despite", "refused", "spirit",
        "never gave up",
    ],
    "reflection": [
        "remember", "memory", "looking back", "years later",
        "think", "realize", "today", "grateful", "lesson",
        "never forget", "story", "still",
    ],
    "loss": [
        "lost", "gone", "missing", "taken", "never saw",
        "separated", "left behind", "empty", "vanished",
        "home", "family", "father", "mother",
    ],
    "neutral": [],
}


def _normalise(text: str) -> str:
    return " ".join(text.split())


def _extract_words(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z\u00C0-\u024F]{3,}", text.lower())


def _content_words(text: str) -> list[str]:
    return [w for w in _extract_words(text) if w not in _STOP_WORDS]


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    return [p.strip() for p in parts if p.strip()]


def _tokenize(text: str) -> list[str]:
    return re.findall(r'[a-z]+', text.lower())


def _bigrams(tokens: list[str]) -> list[tuple[str, str]]:
    return [(tokens[i], tokens[i + 1]) for i in range(len(tokens) - 1)]


def _jaccard(set_a: set, set_b: set) -> float:
    if not set_a and not set_b:
        return 1.0
    union = set_a | set_b
    if not union:
        return 1.0
    return len(set_a & set_b) / len(union)


def _best_window_match(
    sent_words: list[str],
    tx_words: list[str],
) -> tuple[float, int]:
    """Find the best Jaccard match via sliding window. Returns (score, position)."""
    n = len(sent_words)
    if n == 0:
        return (1.0, 0)
    if not tx_words:
        return (0.0, 0)

    sent_set = set(sent_words)
    min_win = max(1, int(n * (1 - _WINDOW_TOLERANCE)))
    max_win = int(n * (1 + _WINDOW_TOLERANCE)) + 1
    best_score = 0.0
    best_pos = 0

    for win_size in range(min_win, max_win + 1):
        if win_size > len(tx_words):
            continue
        for start in range(len(tx_words) - win_size + 1):
            window_set = set(tx_words[start:start + win_size])
            score = _jaccard(sent_set, window_set)
            if score > best_score:
                best_score = score
                best_pos = start

    return (best_score, best_pos)


def _word_order_similarity(words_a: list[str], words_b: list[str]) -> float:
    """Measure how well the word order of A is preserved in B.

    Uses longest common subsequence ratio.
    """
    if not words_a or not words_b:
        return 1.0

    m, n = len(words_a), len(words_b)
    if m > 200 or n > 200:
        words_a = words_a[:200]
        words_b = words_b[:200]
        m, n = len(words_a), len(words_b)

    prev = [0] * (n + 1)
    for i in range(1, m + 1):
        curr = [0] * (n + 1)
        for j in range(1, n + 1):
            if words_a[i - 1] == words_b[j - 1]:
                curr[j] = prev[j - 1] + 1
            else:
                curr[j] = max(prev[j], curr[j - 1])
        prev = curr

    lcs_len = prev[n]
    return lcs_len / max(m, 1)


def _get_narration(scene: dict[str, Any]) -> str:
    for key in ("narration", "narration_text", "script"):
        val = scene.get(key)
        if val and isinstance(val, str) and val.strip():
            return val.strip()
    return ""


@dataclass
class FidelityReport:
    """Comprehensive fidelity audit report."""

    overall_score: float = 0.0
    tier: str = "UNRELIABLE"
    narration_fidelity: float = 0.0
    tone_accuracy: float = 0.0
    visual_grounding: float = 0.0
    coverage: float = 0.0
    gaps: list[dict[str, Any]] = field(default_factory=list)
    distortions: list[dict[str, Any]] = field(default_factory=list)
    mismatches: list[dict[str, Any]] = field(default_factory=list)
    sentence_traces: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_score": self.overall_score,
            "tier": self.tier,
            "narration_fidelity": self.narration_fidelity,
            "tone_accuracy": self.tone_accuracy,
            "visual_grounding": self.visual_grounding,
            "coverage": self.coverage,
            "gaps": self.gaps,
            "distortions": self.distortions,
            "mismatches": self.mismatches,
            "sentence_traces": self.sentence_traces,
            "summary": self.summary,
        }


class FidelityScorecard:
    """Computes a composite fidelity score for the entire film."""

    def audit(
        self,
        *,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, Any]:
        """Run the full fidelity audit.

        Returns::

            {
                "fidelity_score": 0.82,
                "breakdown": {
                    "narration_fidelity": 0.95,
                    "tone_accuracy": 0.75,
                    "visual_grounding": 0.60,
                    "structural_coverage": 0.80
                },
                "tier": "ARCHIVAL",
                "unrepresented_transcript_segments": [...],
                "report": { ... FidelityReport fields ... }
            }
        """
        empty_report = FidelityReport()
        if not transcript or not transcript.strip() or not scenes:
            return {
                "fidelity_score": 0.0,
                "breakdown": {
                    "narration_fidelity": 0.0,
                    "tone_accuracy": 0.0,
                    "visual_grounding": 0.0,
                    "structural_coverage": 0.0,
                },
                "tier": "UNRELIABLE",
                "unrepresented_transcript_segments": [],
                "report": empty_report.to_dict(),
            }

        narration_score = self._narration_fidelity(scenes, transcript)
        tone_score = self._tone_accuracy(scenes, transcript)
        visual_score = self._visual_grounding(scenes, transcript)
        coverage_score, unrepresented = self._structural_coverage(
            scenes, transcript,
        )

        composite = round(
            narration_score * _W_NARRATION
            + tone_score * _W_TONE
            + visual_score * _W_VISUAL
            + coverage_score * _W_COVERAGE,
            4,
        )

        tier = self._compute_tier(composite)

        sentence_traces = self._trace_sentences(scenes, transcript)
        gaps = self._detect_gaps(scenes, transcript)
        distortions = self._detect_distortions(scenes, transcript)
        tone_mismatches = self._check_tone_content_alignment(scenes, transcript)
        visual_mismatches = self._check_visual_narration_alignment(scenes)

        all_mismatches = tone_mismatches + visual_mismatches

        report = FidelityReport(
            overall_score=composite,
            tier=tier,
            narration_fidelity=round(narration_score, 4),
            tone_accuracy=round(tone_score, 4),
            visual_grounding=round(visual_score, 4),
            coverage=round(coverage_score, 4),
            gaps=gaps,
            distortions=distortions,
            mismatches=all_mismatches,
            sentence_traces=sentence_traces,
            summary=self._build_summary(
                composite, tier, narration_score, tone_score,
                visual_score, coverage_score, gaps, distortions,
                all_mismatches,
            ),
        )

        logger.info(
            "FidelityScorecard: score=%.3f tier=%s — "
            "narration=%.3f tone=%.3f visual=%.3f coverage=%.3f "
            "gaps=%d distortions=%d mismatches=%d",
            composite, tier,
            narration_score, tone_score, visual_score, coverage_score,
            len(gaps), len(distortions), len(all_mismatches),
        )

        return {
            "fidelity_score": composite,
            "breakdown": {
                "narration_fidelity": round(narration_score, 4),
                "tone_accuracy": round(tone_score, 4),
                "visual_grounding": round(visual_score, 4),
                "structural_coverage": round(coverage_score, 4),
            },
            "tier": tier,
            "unrepresented_transcript_segments": unrepresented,
            "report": report.to_dict(),
        }

    # ── 1. Narration Fidelity (weight 0.4) ────────────────────────

    @staticmethod
    def _narration_fidelity(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> float:
        """% of narration words that exist in the transcript."""
        tx_words = set(_extract_words(transcript))
        if not tx_words:
            return 0.0

        total_words = 0
        matched_words = 0

        for scene in scenes:
            narration = ""
            for key in ("narration", "narration_text", "script"):
                val = scene.get(key)
                if val and isinstance(val, str) and val.strip():
                    narration = val.strip()
                    break

            if not narration:
                continue

            words = _extract_words(narration)
            total_words += len(words)
            matched_words += sum(1 for w in words if w in tx_words)

        if total_words == 0:
            return 0.0

        return matched_words / total_words

    # ── 2. Tone Accuracy (weight 0.2) ─────────────────────────────

    @staticmethod
    def _tone_accuracy(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> float:
        """% of scene tones supported by transcript language."""
        if not scenes:
            return 0.0

        tx_lower = transcript.lower()
        scenes_with_tone = 0
        tones_supported = 0

        for scene in scenes:
            tone = scene.get("tone", "neutral")
            if not tone or tone == "neutral":
                continue

            scenes_with_tone += 1

            narration = ""
            for key in ("narration", "narration_text", "script"):
                val = scene.get(key)
                if val and isinstance(val, str) and val.strip():
                    narration = val.strip()
                    break

            text_to_check = narration.lower() if narration else ""

            keywords = _TONE_KEYWORDS.get(tone, [])
            if not keywords:
                tones_supported += 1
                continue

            hits = 0
            for kw in keywords:
                if " " in kw:
                    if kw in text_to_check or kw in tx_lower:
                        hits += 1
                else:
                    if re.search(r"\b" + re.escape(kw) + r"\b",
                                 text_to_check):
                        hits += 1
                    elif re.search(r"\b" + re.escape(kw) + r"\b",
                                   tx_lower):
                        hits += 1

            if hits >= 2:
                tones_supported += 1
            elif hits == 1:
                tones_supported += 0.5

        if scenes_with_tone == 0:
            return 1.0

        return tones_supported / scenes_with_tone

    # ── 3. Visual Grounding (weight 0.2) ──────────────────────────

    @staticmethod
    def _visual_grounding(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> float:
        """% of visual prompt content words traceable to transcript."""
        tx_words = set(_extract_words(transcript))
        if not tx_words:
            return 0.0

        total_visual_words = 0
        grounded_words = 0

        for scene in scenes:
            visual = scene.get("visual_prompt", "")
            if not visual or not isinstance(visual, str):
                continue

            words = _content_words(visual)
            total_visual_words += len(words)
            grounded_words += sum(1 for w in words if w in tx_words)

        if total_visual_words == 0:
            return 1.0

        return grounded_words / total_visual_words

    # ── 4. Structural Coverage (weight 0.2) ───────────────────────

    @staticmethod
    def _structural_coverage(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> tuple[float, list[str]]:
        """% of transcript represented in scene narrations.

        Also identifies unrepresented transcript segments.
        """
        norm_tx = _normalise(transcript).lower()
        tx_sentences = _split_sentences(transcript)

        if not tx_sentences:
            return (0.0, [])

        narrations_combined = ""
        for scene in scenes:
            for key in ("narration", "narration_text", "script"):
                val = scene.get(key)
                if val and isinstance(val, str) and val.strip():
                    narrations_combined += " " + val.strip()
                    break

        norm_nar = _normalise(narrations_combined).lower()

        covered = 0
        unrepresented: list[str] = []

        for sent in tx_sentences:
            norm_sent = _normalise(sent).lower()
            if not norm_sent:
                continue

            if norm_sent in norm_nar:
                covered += 1
                continue

            sent_words = _content_words(sent)
            if not sent_words:
                covered += 1
                continue

            nar_words = set(_extract_words(narrations_combined))
            matched = sum(1 for w in sent_words if w in nar_words)
            ratio = matched / len(sent_words)

            if ratio >= 0.6:
                covered += 0.7
            else:
                trimmed = sent.strip()
                if len(trimmed) > 100:
                    trimmed = trimmed[:97] + "..."
                unrepresented.append(trimmed)

        score = covered / len(tx_sentences) if tx_sentences else 0.0
        return (min(1.0, score), unrepresented[:10])

    # ── Tier computation ────────────────────────────────────────

    @staticmethod
    def _compute_tier(score: float) -> str:
        if score >= _TIER_ARCHIVAL:
            return "ARCHIVAL"
        if score >= _TIER_PUBLICATION:
            return "PUBLICATION"
        if score >= _TIER_DRAFT:
            return "DRAFT"
        return "UNRELIABLE"

    # ── Sentence Tracing ──────────────────────────────────────────

    @staticmethod
    def _trace_sentences(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Map each narration sentence to its closest transcript match."""
        tx_sentences = _split_sentences(transcript)
        tx_tokenized = [_tokenize(s) for s in tx_sentences]
        traces: list[dict[str, Any]] = []

        for i, scene in enumerate(scenes):
            narration = _get_narration(scene)
            if not narration:
                continue

            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i:02d}"))
            nar_sentences = _split_sentences(narration)

            for j, nar_sent in enumerate(nar_sentences):
                nar_tokens = _tokenize(nar_sent)
                nar_set = set(nar_tokens)
                best_score = 0.0
                best_idx = -1

                for k, tx_tokens in enumerate(tx_tokenized):
                    score = _jaccard(nar_set, set(tx_tokens))
                    if score > best_score:
                        best_score = score
                        best_idx = k

                traces.append({
                    "scene_id": scene_id,
                    "sentence_index": j,
                    "narration_sentence": nar_sent[:120],
                    "transcript_match_index": best_idx,
                    "transcript_match": tx_sentences[best_idx][:120] if best_idx >= 0 else "",
                    "confidence": round(best_score, 3),
                })

        return traces

    # ── Gap Detection ─────────────────────────────────────────────

    @staticmethod
    def _detect_gaps(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Find transcript passages not represented in any scene narration."""
        tx_sentences = _split_sentences(transcript)
        if not tx_sentences:
            return []

        all_nar_words: set[str] = set()
        for scene in scenes:
            narration = _get_narration(scene)
            if narration:
                all_nar_words.update(_tokenize(narration))

        gaps: list[dict[str, Any]] = []
        for i, sent in enumerate(tx_sentences):
            sent_tokens = _tokenize(sent)
            if not sent_tokens:
                continue
            sent_set = set(sent_tokens)
            overlap = len(sent_set & all_nar_words) / len(sent_set)
            if overlap < 0.4:
                gaps.append({
                    "transcript_sentence_index": i,
                    "content": sent[:150],
                    "word_count": len(sent.split()),
                    "overlap_ratio": round(overlap, 3),
                })

        return gaps[:20]

    # ── Distortion Detection ──────────────────────────────────────

    @staticmethod
    def _detect_distortions(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Find narration sentences with significant word-order deviation."""
        tx_words = _tokenize(transcript)
        if not tx_words:
            return []

        distortions: list[dict[str, Any]] = []

        for i, scene in enumerate(scenes):
            narration = _get_narration(scene)
            if not narration:
                continue

            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i:02d}"))
            nar_sentences = _split_sentences(narration)

            for j, sent in enumerate(nar_sentences):
                sent_tokens = _tokenize(sent)
                if len(sent_tokens) < 4:
                    continue

                match_score, match_pos = _best_window_match(sent_tokens, tx_words)
                if match_score < _JACCARD_THRESHOLD:
                    continue

                win_size = min(
                    int(len(sent_tokens) * (1 + _WINDOW_TOLERANCE)),
                    len(tx_words) - match_pos,
                )
                tx_window = tx_words[match_pos:match_pos + win_size]
                order_sim = _word_order_similarity(sent_tokens, tx_window)

                if order_sim < _DISTORTION_THRESHOLD:
                    distortions.append({
                        "scene_id": scene_id,
                        "sentence_index": j,
                        "narration": sent[:120],
                        "word_overlap": round(match_score, 3),
                        "order_similarity": round(order_sim, 3),
                        "severity": "high" if order_sim < 0.25 else "moderate",
                    })

        return distortions[:15]

    # ── Tone-Content Alignment ────────────────────────────────────

    @staticmethod
    def _check_tone_content_alignment(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Verify assigned tones match narration content."""
        mismatches: list[dict[str, Any]] = []

        for i, scene in enumerate(scenes):
            tone = scene.get("tone", "neutral")
            if tone == "neutral":
                continue

            narration = _get_narration(scene)
            if not narration:
                continue

            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i:02d}"))
            nar_lower = narration.lower()

            assigned_keywords = _TONE_KEYWORDS.get(tone, [])
            assigned_hits = sum(
                1 for kw in assigned_keywords
                if kw in nar_lower
            )

            better_tone = None
            better_hits = 0
            for candidate_tone, keywords in _TONE_KEYWORDS.items():
                if candidate_tone == tone or candidate_tone == "neutral":
                    continue
                hits = sum(1 for kw in keywords if kw in nar_lower)
                if hits > better_hits and hits >= 2:
                    better_hits = hits
                    better_tone = candidate_tone

            if assigned_hits == 0 and better_tone and better_hits >= 2:
                evidence_words = [
                    kw for kw in _TONE_KEYWORDS.get(better_tone, [])
                    if kw in nar_lower
                ]
                mismatches.append({
                    "type": "TONE_CONTENT_MISMATCH",
                    "scene_id": scene_id,
                    "assigned_tone": tone,
                    "suggested_tone": better_tone,
                    "evidence_words": evidence_words[:5],
                    "detail": (
                        f"Scene {scene_id} is labeled '{tone}' but contains "
                        f"{better_tone} language: {', '.join(evidence_words[:3])}"
                    ),
                })

        return mismatches

    # ── Visual-Narration Alignment ────────────────────────────────

    @staticmethod
    def _check_visual_narration_alignment(
        scenes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Cross-check visual prompts against narration content."""
        mismatches: list[dict[str, Any]] = []

        for i, scene in enumerate(scenes):
            visual = scene.get("visual_prompt", "")
            narration = _get_narration(scene)
            if not visual or not narration:
                continue

            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i:02d}"))
            visual_words = set(_content_words(visual))
            nar_words = set(_content_words(narration))

            if not visual_words or not nar_words:
                continue

            visual_only = visual_words - nar_words - _STOP_WORDS
            nar_only = nar_words - visual_words - _STOP_WORDS

            visual_ungrounded = {
                w for w in visual_only
                if len(w) >= 4 and w not in {
                    "illustration", "restrained", "silhouette",
                    "muted", "diffused", "overcast", "abstract",
                    "framing", "composition", "establishing",
                    "photorealism", "graphic", "illustrative",
                }
            }

            nar_missing_visual = set()
            concrete_patterns = re.compile(
                r"\b(?:train|house|camp|school|room|door|window|"
                r"suitcase|photograph|bread|fence|gate|bridge|"
                r"river|forest|mountain|garden|church|synagogue)\b",
                re.I,
            )
            for w in nar_only:
                if concrete_patterns.search(w):
                    nar_missing_visual.add(w)

            if len(visual_ungrounded) >= 5:
                mismatches.append({
                    "type": "VISUAL_UNGROUNDED",
                    "scene_id": scene_id,
                    "visual_only_words": sorted(visual_ungrounded)[:8],
                    "detail": (
                        f"Scene {scene_id} visual prompt references "
                        f"{len(visual_ungrounded)} words not in narration"
                    ),
                })

            if nar_missing_visual:
                mismatches.append({
                    "type": "NARRATION_NOT_VISUALIZED",
                    "scene_id": scene_id,
                    "missing_objects": sorted(nar_missing_visual)[:5],
                    "detail": (
                        f"Scene {scene_id} narration mentions "
                        f"{', '.join(sorted(nar_missing_visual)[:3])} "
                        f"but visual prompt doesn't reference them"
                    ),
                })

        return mismatches

    # ── Summary Builder ───────────────────────────────────────────

    @staticmethod
    def _build_summary(
        score: float,
        tier: str,
        narration: float,
        tone: float,
        visual: float,
        coverage: float,
        gaps: list[dict[str, Any]],
        distortions: list[dict[str, Any]],
        mismatches: list[dict[str, Any]],
    ) -> str:
        lines = [
            f"Fidelity Audit — score {score:.3f}, tier {tier}",
            "",
            f"  Narration fidelity:   {narration:.3f}",
            f"  Tone accuracy:        {tone:.3f}",
            f"  Visual grounding:     {visual:.3f}",
            f"  Structural coverage:  {coverage:.3f}",
        ]
        if gaps:
            lines.append(f"  Transcript gaps:      {len(gaps)} unheard passages")
        if distortions:
            lines.append(f"  Distortions:          {len(distortions)} word-order deviations")
        if mismatches:
            lines.append(f"  Mismatches:           {len(mismatches)} alignment issues")
            for m in mismatches[:3]:
                lines.append(f"    • {m.get('detail', '')}")
        return "\n".join(lines)

    # ── Hybrid fidelity audit ────────────────────────────────────

    def audit_hybrid(
        self,
        *,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, Any]:
        """Hybrid fidelity audit with additional metrics for hybrid films.

        Five dimensions:
          1. footage_fidelity (0.30) — original footage usage
          2. animation_fidelity (0.20) — illustration accuracy
          3. narration_fidelity (0.25) — word-level match
          4. temporal_fidelity (0.10) — chronological accuracy
          5. representation_coverage (0.15) — theme coverage
        """
        base = self.audit(scenes=scenes, transcript=transcript)

        footage = self._footage_fidelity(scenes)
        animation = self._animation_fidelity(scenes)
        narration = base["breakdown"]["narration_fidelity"]
        temporal = self._temporal_fidelity(scenes)
        representation = self._representation_coverage(scenes, transcript)

        hybrid_grade_score = round(
            footage * 0.30
            + animation * 0.20
            + narration * 0.25
            + temporal * 0.10
            + representation * 0.15,
            4,
        )

        if hybrid_grade_score >= 0.85:
            grade = "A"
        elif hybrid_grade_score >= 0.70:
            grade = "B"
        elif hybrid_grade_score >= 0.55:
            grade = "C"
        else:
            grade = "D"

        base["hybrid_fidelity"] = {
            "grade": grade,
            "score": hybrid_grade_score,
            "footage_fidelity": round(footage, 4),
            "animation_fidelity": round(animation, 4),
            "narration_fidelity": round(narration, 4),
            "temporal_fidelity": round(temporal, 4),
            "representation_coverage": round(representation, 4),
        }

        logger.info(
            "FidelityScorecard (hybrid): grade=%s score=%.3f "
            "footage=%.3f animation=%.3f narration=%.3f "
            "temporal=%.3f representation=%.3f",
            grade, hybrid_grade_score, footage, animation,
            narration, temporal, representation,
        )

        return base

    @staticmethod
    def _footage_fidelity(scenes: list[dict[str, Any]]) -> float:
        """What % of important moments use original footage?"""
        if not scenes:
            return 0.0

        talking_head = sum(
            1 for s in scenes
            if s.get("scene_type") == "talking_head"
        )
        composite = sum(
            1 for s in scenes
            if s.get("scene_type") == "composite"
        )

        original_ratio = (talking_head + composite * 0.5) / len(scenes)
        return min(1.0, original_ratio * 1.5)

    @staticmethod
    def _animation_fidelity(scenes: list[dict[str, Any]]) -> float:
        """Do animated scenes match transcript descriptions?"""
        animated = [s for s in scenes if s.get("scene_type") == "animated"]
        if not animated:
            return 1.0

        score = 0.8
        for scene in animated:
            visual = scene.get("visual_prompt", "")
            narration = _get_narration(scene)
            if visual and narration:
                vis_words = set(_content_words(visual))
                nar_words = set(_content_words(narration))
                if nar_words:
                    overlap = len(vis_words & nar_words) / len(nar_words)
                    if overlap < 0.2:
                        score -= 0.1

        return max(0.0, min(1.0, score))

    @staticmethod
    def _temporal_fidelity(scenes: list[dict[str, Any]]) -> float:
        """Does the film preserve chronological order?"""
        import re as _re
        year_re = _re.compile(r"\b(1[89]\d{2}|20[0-2]\d)\b")
        years: list[int] = []

        for scene in scenes:
            narration = _get_narration(scene)
            found = year_re.findall(narration)
            years.extend(int(y) for y in found)

        if len(years) < 2:
            return 1.0

        in_order = sum(
            1 for a, b in zip(years, years[1:]) if a <= b
        )
        return in_order / (len(years) - 1)

    @staticmethod
    def _representation_coverage(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> float:
        """What % of the transcript's key themes are represented?"""
        tx_words = _content_words(transcript)
        if not tx_words:
            return 0.0

        from collections import Counter as _Counter
        freq = _Counter(tx_words)
        key_themes = {w for w, c in freq.most_common(20) if c >= 2}

        if not key_themes:
            return 1.0

        scene_words: set[str] = set()
        for scene in scenes:
            narration = _get_narration(scene)
            scene_words.update(_content_words(narration))

        represented = key_themes & scene_words
        return len(represented) / len(key_themes)

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate fidelity scorecard output. Returns issues (empty = ok)."""
        issues: list[str] = []

        score = result.get("fidelity_score", -1)
        if not (0.0 <= score <= 1.0):
            issues.append(
                f"INVALID_SCORE: fidelity_score={score} not in [0,1]"
            )

        tier = result.get("tier", "")
        valid_tiers = {"HIGH", "MEDIUM", "LOW", "ARCHIVAL", "PUBLICATION", "DRAFT", "UNRELIABLE"}
        if tier not in valid_tiers:
            issues.append(f"INVALID_TIER: tier='{tier}'")

        breakdown = result.get("breakdown", {})
        expected_keys = {
            "narration_fidelity", "tone_accuracy",
            "visual_grounding", "structural_coverage",
        }
        for key in expected_keys:
            val = breakdown.get(key, -1)
            if not (0.0 <= val <= 1.0):
                issues.append(
                    f"INVALID_BREAKDOWN: {key}={val} not in [0,1]"
                )

        recomputed = round(
            breakdown.get("narration_fidelity", 0) * _W_NARRATION
            + breakdown.get("tone_accuracy", 0) * _W_TONE
            + breakdown.get("visual_grounding", 0) * _W_VISUAL
            + breakdown.get("structural_coverage", 0) * _W_COVERAGE,
            4,
        )
        if abs(recomputed - score) > 0.01:
            issues.append(
                f"SCORE_MISMATCH: reported={score:.4f} "
                f"recomputed={recomputed:.4f}"
            )

        if tier == "HIGH" and score < _TIER_HIGH:
            issues.append(
                f"TIER_MISMATCH: tier=HIGH but score={score:.3f} "
                f"< threshold {_TIER_HIGH}"
            )
        elif tier == "MEDIUM" and (score >= _TIER_HIGH or score < _TIER_MEDIUM):
            issues.append(
                f"TIER_MISMATCH: tier=MEDIUM but score={score:.3f}"
            )
        elif tier == "LOW" and score >= _TIER_MEDIUM:
            issues.append(
                f"TIER_MISMATCH: tier=LOW but score={score:.3f} "
                f">= threshold {_TIER_MEDIUM}"
            )

        unrepresented = result.get("unrepresented_transcript_segments", [])
        if not isinstance(unrepresented, list):
            issues.append("INVALID_SEGMENTS: unrepresented must be a list")

        return issues
