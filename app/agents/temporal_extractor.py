"""
Temporal Anchor Extractor — extracts all explicit time references and
temporal markers from a transcript.

Hard constraints:
  - Only extract **stated** dates, years, seasons, time-of-day, or
    sequence words.
  - **No inferred timelines** — if the speaker doesn't say it, it
    doesn't exist.
  - **No estimated durations** — only explicit durations the speaker
    states (e.g. "fourteen months").
  - **No historical context injection** — no Wikipedia dates, no
    "the war started in…" unless the speaker says it.
  - **Preserve original phrasing** — ``text`` is always the exact
    substring from the transcript.

Each marker carries ``transcript_start`` / ``transcript_end`` character
offsets so downstream agents can ground temporal claims.

Usage::

    from app.agents.temporal_extractor import TemporalExtractor

    extractor = TemporalExtractor()
    result = extractor.extract(transcript=text)
    for m in result["temporal_markers"]:
        print(m["marker_id"], m["text"], m["type"])
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


# ── Marker type patterns ──────────────────────────────────────────
#
# Each entry: (compiled regex, marker_type, group index for the
#              matched text — 0 means full match).
#
# Patterns are tried in order; first match per span wins.
# All patterns use IGNORECASE for natural transcript language.

_PATTERNS: list[tuple[re.Pattern[str], str, int]] = [
    # ── season_year: "winter of 1943", "the spring of 1945" ────
    (re.compile(
        r"\b(?:the\s+)?"
        r"((?:winter|spring|summer|autumn|fall)\s+of\s+\d{4})\b",
        re.IGNORECASE,
    ), "season_year", 1),

    # ── season (standalone): "that winter", "in summer" ────────
    (re.compile(
        r"\b(?:that|the|in|during|by)\s+"
        r"(winter|spring|summer|autumn|fall)\b",
        re.IGNORECASE,
    ), "season_year", 0),

    # ── date (full): "March 15, 1944", "15 March 1944" ─────────
    (re.compile(
        r"\b((?:January|February|March|April|May|June|July|August"
        r"|September|October|November|December)"
        r"\s+\d{1,2},?\s+\d{4})\b",
        re.IGNORECASE,
    ), "date", 1),
    (re.compile(
        r"\b(\d{1,2}\s+(?:January|February|March|April|May|June|July"
        r"|August|September|October|November|December)\s+\d{4})\b",
        re.IGNORECASE,
    ), "date", 1),

    # ── date (month + year): "in September 1944" ──────────────
    (re.compile(
        r"\b((?:January|February|March|April|May|June|July|August"
        r"|September|October|November|December)\s+\d{4})\b",
        re.IGNORECASE,
    ), "date", 1),

    # ── date (year with preposition): "in 1939", "by 1945" ────
    (re.compile(
        r"\b((?:in|by|around|circa|before|after|since|until)\s+\d{4})\b",
        re.IGNORECASE,
    ), "date", 1),

    # ── date (bare year in context): ", 1930.", "born … 1930" ──
    (re.compile(
        r"(?:,\s*|born\s+(?:in\s+)?(?:\w+,?\s+)*?)"
        r"(\d{4})\b",
        re.IGNORECASE,
    ), "date", 1),

    # ── time_of_day: "at dawn", "that morning", "at night" ─────
    (re.compile(
        r"\b((?:at|before|after|by|that|every|each|this|next"
        r"|early|late|in\s+the)\s+"
        r"(?:dawn|sunrise|morning|noon|midday|afternoon|dusk"
        r"|twilight|evening|sunset|night|midnight|daybreak"
        r"|nightfall|daylight))\b",
        re.IGNORECASE,
    ), "time_of_day", 1),

    # ── relative (explicit duration): "for fourteen months" ────
    (re.compile(
        r"\b(for\s+(?:\d+|one|two|three|four|five|six|seven|eight"
        r"|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen"
        r"|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty"
        r"|several|many|a\s+few)\s+"
        r"(?:second|minute|hour|day|week|month|year)s?)\b",
        re.IGNORECASE,
    ), "relative", 1),

    # ── relative (temporal clause): "when the war ended" ───────
    (re.compile(
        r"\b(when\s+the\s+war\s+(?:ended|began|started|broke\s+out"
        r"|was\s+over|came))\b",
        re.IGNORECASE,
    ), "relative", 1),

    # ── relative (age at event): "I was fifteen" ──────────────
    (re.compile(
        r"\b(I\s+was\s+(?:\d+|one|two|three|four|five|six|seven"
        r"|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen"
        r"|sixteen|seventeen|eighteen|nineteen|twenty"
        r")(?:\s+years?\s+old)?)\b",
        re.IGNORECASE,
    ), "relative", 1),

    # ── relative (vague temporal): "years later", "long after" ─
    (re.compile(
        r"\b((?:years?|months?|weeks?|days?|hours?)\s+"
        r"(?:later|earlier|before|after|ago))\b",
        re.IGNORECASE,
    ), "relative", 1),
    (re.compile(
        r"\b((?:long|shortly?|soon|much|not\s+long)\s+"
        r"(?:after|before|later|ago))\b",
        re.IGNORECASE,
    ), "relative", 1),

    # ── sequence: "one morning", "then", "finally" ─────────────
    (re.compile(
        r"\b(one\s+(?:morning|evening|night|afternoon|day))\b",
        re.IGNORECASE,
    ), "sequence", 1),
    (re.compile(
        r"\b(the\s+(?:first|second|third|next|last|following|previous"
        r"|final)\s+(?:morning|evening|night|day|week|month|year"
        r"|time|moment))\b",
        re.IGNORECASE,
    ), "sequence", 1),
]

# ── Year extraction for chronological validation ──────────────────

_YEAR_RE = re.compile(r"\b(\d{4})\b")

_AGE_WORDS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20,
}


def _stable_marker_id(text: str, start: int) -> str:
    """Deterministic marker ID from text + position."""
    payload = f"{text.lower().strip()}:{start}"
    h = hashlib.sha256(payload.encode()).hexdigest()[:8]
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower().strip())[:20]
    return f"tm_{slug}_{h}"


class TemporalExtractor:
    """Extracts explicit temporal markers from a transcript."""

    def extract(
        self,
        *,
        transcript: str,
    ) -> dict[str, Any]:
        """Scan the transcript for temporal references.

        Returns::

            {
                "temporal_markers": [
                    {
                        "marker_id": "tm_in_1939_a1b2c3d4",
                        "text": "In 1939",
                        "type": "date",
                        "transcript_start": 245,
                        "transcript_end": 252
                    },
                    ...
                ],
                "chronological_order_valid": true,
                "total_markers": 8
            }
        """
        if not transcript or not transcript.strip():
            return {
                "temporal_markers": [],
                "chronological_order_valid": True,
                "total_markers": 0,
            }

        raw_markers = self._scan(transcript)
        markers = self._deduplicate(raw_markers)
        markers.sort(key=lambda m: m["transcript_start"])

        chrono_valid = self._check_chronological(markers)

        logger.info(
            "TemporalExtractor: %d markers, chronological=%s",
            len(markers), chrono_valid,
        )

        return {
            "temporal_markers": markers,
            "chronological_order_valid": chrono_valid,
            "total_markers": len(markers),
        }

    # ── Pattern scanning ──────────────────────────────────────────

    def _scan(self, transcript: str) -> list[dict[str, Any]]:
        """Apply all patterns and collect raw marker hits."""
        results: list[dict[str, Any]] = []
        for pattern, marker_type, group_idx in _PATTERNS:
            for m in pattern.finditer(transcript):
                text = m.group(group_idx).strip()
                start = m.start(group_idx)
                end = m.end(group_idx)

                if not text:
                    continue

                results.append({
                    "marker_id": _stable_marker_id(text, start),
                    "text": text,
                    "type": marker_type,
                    "transcript_start": start,
                    "transcript_end": end,
                })

        return results

    # ── Deduplication ─────────────────────────────────────────────

    @staticmethod
    def _deduplicate(
        markers: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Remove overlapping markers, keeping the longest match."""
        if not markers:
            return []

        markers.sort(key=lambda m: (m["transcript_start"], -len(m["text"])))

        kept: list[dict[str, Any]] = []
        for m in markers:
            overlaps = False
            for k in kept:
                if (m["transcript_start"] < k["transcript_end"]
                        and m["transcript_end"] > k["transcript_start"]):
                    overlaps = True
                    if len(m["text"]) > len(k["text"]):
                        kept.remove(k)
                        kept.append(m)
                    break
            if not overlaps:
                kept.append(m)

        return kept

    # ── Chronological validation ──────────────────────────────────

    @staticmethod
    def _check_chronological(
        markers: list[dict[str, Any]],
    ) -> bool:
        """Check if explicit years appear in non-decreasing order."""
        years: list[int] = []
        for m in markers:
            year_match = _YEAR_RE.search(m["text"])
            if year_match:
                y = int(year_match.group(1))
                if 1800 <= y <= 2100:
                    years.append(y)

        if len(years) < 2:
            return True

        return all(a <= b for a, b in zip(years, years[1:]))

    # ── Era guide for visual prompts ─────────────────────────────

    def extract_with_era_guide(
        self,
        *,
        transcript: str,
    ) -> dict[str, Any]:
        """Extract temporal markers and generate era-appropriate visual cues.

        Maps each decade/year range to visual descriptors that can be
        injected into image generation prompts.
        """
        base = self.extract(transcript=transcript)

        era_guide: dict[str, dict[str, str]] = {}
        year_re = re.compile(r"\b(\d{4})\b")

        for marker in base.get("temporal_markers", []):
            years_found = year_re.findall(marker["text"])
            for y_str in years_found:
                y = int(y_str)
                if y < 1800 or y > 2100:
                    continue

                if y_str not in era_guide:
                    era_guide[y_str] = {
                        "visual_cues": self._era_visual_cues(y),
                        "year": y_str,
                    }

        base["era_guide"] = era_guide
        return base

    @staticmethod
    def _era_visual_cues(year: int) -> str:
        """Map a year to era-appropriate visual description cues."""
        if year <= 1920:
            return "early 20th century, sepia tones, gaslight, horse-drawn carriages"
        if year <= 1933:
            return "interwar period, art deco, cobblestones, trams, European cafes"
        if year <= 1938:
            return "pre-war Europe, cobblestones, trams, cafes, growing unease"
        if year <= 1941:
            return "early war, soldiers, marching, yellow stars, restrictions, fear"
        if year <= 1944:
            return "wartime, soldiers, trains, darkness, barbed wire, crowded spaces"
        if year == 1945:
            return "liberation, rubble, hope, open gates, tattered clothing, relief"
        if year <= 1950:
            return "post-war, displaced persons, rebuilding, emigration, ships"
        if year <= 1970:
            return "mid-century, new life, suburban homes, family gatherings"
        if year <= 1995:
            return "modern interview setting, elderly speaker, warm lighting"
        return "contemporary, modern interior, soft lighting"

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(
        result: dict[str, Any],
        transcript: str,
    ) -> list[str]:
        """Validate extraction output. Returns issues (empty = ok)."""
        issues: list[str] = []
        markers = result.get("temporal_markers", [])

        if not markers and len(transcript.split()) > 100:
            issues.append(
                "NO_MARKERS: transcript has 100+ words but no "
                "temporal markers detected"
            )

        seen_ids: set[str] = set()
        for m in markers:
            mid = m.get("marker_id", "")
            text = m.get("text", "")
            mtype = m.get("type", "")
            start = m.get("transcript_start", 0)
            end = m.get("transcript_end", 0)

            if mid in seen_ids:
                issues.append(f"DUPLICATE_ID: {mid}")
            seen_ids.add(mid)

            if mtype not in {"date", "season_year", "time_of_day",
                             "relative", "sequence"}:
                issues.append(
                    f"INVALID_TYPE: marker {mid} has type '{mtype}'"
                )

            if not text:
                issues.append(f"EMPTY_TEXT: marker {mid} has no text")
                continue

            actual = transcript[start:end]
            if text != actual:
                issues.append(
                    f"OFFSET_MISMATCH: marker {mid} text={text!r} but "
                    f"transcript[{start}:{end}]={actual!r}"
                )

        if not result.get("chronological_order_valid", True):
            years_found = []
            for m in markers:
                ym = _YEAR_RE.search(m.get("text", ""))
                if ym:
                    y = int(ym.group(1))
                    if 1800 <= y <= 2100:
                        years_found.append(y)
            if len(years_found) >= 2:
                issues.append(
                    f"CHRONOLOGY_BREAK: year sequence {years_found} is "
                    f"not monotonically non-decreasing"
                )

        return issues
