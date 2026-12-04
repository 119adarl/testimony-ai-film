"""
Character Descriptor Stabilizer — extracts neutral, minimal character
descriptors grounded exclusively in transcript language.

Hard constraints:
  - Only describe traits **explicitly mentioned** in the transcript.
  - No inferred age unless the transcript states it.
  - No physical description unless the transcript states it.
  - No emotional inference.
  - Every descriptor carries a ``transcript_reference`` — the exact
    substring that justifies it.

The agent scans the transcript for references to people (by name,
relation, or role) and builds a stable descriptor per character.
Downstream modules (``character_lock.py``, ``VisualPlanner``) can
consume these grounded descriptors instead of guessing.

Usage::

    from app.agents.character_stabilizer import CharacterDescriptorStabilizer

    stabilizer = CharacterDescriptorStabilizer()
    result = stabilizer.extract(transcript=transcript)
    for ch in result["characters"]:
        print(ch["character_id"], ch["descriptor"])
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Relation / role patterns ──────────────────────────────────────
# These detect references to people by familial relation or social
# role.  Each match group captures the relation word.

_RELATION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bmy\s+(mother|father|brother|sister|son|daughter|wife|husband"
                r"|grandmother|grandfather|grandma|grandpa|uncle|aunt"
                r"|cousin|nephew|niece|friend|neighbor|neighbour"
                r"|teacher|doctor|rabbi|priest|pastor)\b", re.IGNORECASE), "relation"),
    (re.compile(r"\b(mother|father|brother|sister|son|daughter|wife|husband"
                r"|grandmother|grandfather|grandma|grandpa|uncle|aunt"
                r"|cousin|nephew|niece)\b", re.IGNORECASE), "family"),
    (re.compile(r"\b(soldier|officer|guard|commander|captain|general"
                r"|nurse|doctor|teacher|priest|rabbi|pastor"
                r"|farmer|worker|cook|driver|tailor)\b", re.IGNORECASE), "role"),
]

# ── Proper name pattern ──────────────────────────────────────────
# Matches capitalised multi-word sequences that look like names,
# excluding common sentence starters.

_NAME_PATTERN = re.compile(
    r"(?:(?<=\s)|(?<=^))"
    r"([A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{1,}"
    r"(?:\s+[A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{1,})+)",
)

_SENTENCE_START = re.compile(r'(?:^|[.!?]\s+)([A-Z][a-z]+)')

# ── Explicit trait patterns ──────────────────────────────────────
# Only traits stated directly in the transcript are captured.

_AGE_EXPLICIT = re.compile(
    r"\b(?:was|were|am|is|aged?|about|around|nearly|almost|over|under)?\s*"
    r"(\d{1,3})\s*(?:years?\s*old|year[- ]old)\b",
    re.IGNORECASE,
)
_AGE_DESCRIPTOR = re.compile(
    r"\b(young|old|elderly|little|small|teenage|adolescent|middle[- ]aged|aged)\s+"
    r"(man|woman|boy|girl|child|person|lady|gentleman)\b",
    re.IGNORECASE,
)

_CLOTHING_PATTERN = re.compile(
    r"\b(?:wore|wearing|dressed\s+in|clad\s+in)\s+"
    r"([^.!?]{3,60}?)(?=[.!?,;]|\s+(?:and|but|who|which|that|when)\b)",
    re.IGNORECASE,
)

_PHYSICAL_PATTERN = re.compile(
    r"\b(?:was|had|with)\s+"
    r"((?:tall|short|thin|heavy|large|small|frail|strong|blind|deaf|"
    r"dark\s+hair|light\s+hair|grey\s+hair|white\s+hair|red\s+hair|"
    r"long\s+hair|short\s+hair|bald|beard|moustache|mustache|"
    r"glasses|spectacles|scar|limping|one\s+arm|one\s+leg)"
    r"[^.!?]{0,40}?)(?=[.!?,;]|\s+(?:and|but|who|which)\b)",
    re.IGNORECASE,
)


def _stable_id(label: str) -> str:
    """Deterministic character ID from the canonical label."""
    normalised = re.sub(r'\s+', '_', label.strip().lower())
    h = hashlib.sha256(normalised.encode()).hexdigest()[:8]
    return f"char_{normalised[:20]}_{h}"


class CharacterDescriptorStabilizer:
    """Extracts neutral, minimal character descriptors from transcript."""

    def extract(
        self,
        *,
        transcript: str,
    ) -> dict[str, Any]:
        """Scan transcript for character references and explicit traits.

        Returns::

            {
                "characters": [
                    {
                        "character_id": "char_my_father_a1b2c3d4",
                        "label": "my father",
                        "descriptor": {
                            "age": "45 years old",
                            "clothing": "worn military uniform",
                            "physical": "tall",
                            "role": null
                        },
                        "transcript_references": [
                            {
                                "trait": "age",
                                "text": "my father was 45 years old",
                                "start": 120,
                                "end": 146
                            }
                        ],
                        "mention_count": 5
                    },
                    ...
                ],
                "total_characters": 3,
                "total_traits": 7
            }
        """
        if not transcript or not transcript.strip():
            return {"characters": [], "total_characters": 0, "total_traits": 0}

        raw_mentions = self._find_mentions(transcript)
        merged = self._merge_mentions(raw_mentions)
        characters = self._enrich_traits(merged, transcript)

        characters.sort(key=lambda c: c["mention_count"], reverse=True)

        total_traits = sum(
            sum(1 for v in c["descriptor"].values() if v is not None)
            for c in characters
        )

        logger.info(
            "CharacterDescriptorStabilizer: %d characters, %d traits",
            len(characters), total_traits,
        )

        return {
            "characters": characters,
            "total_characters": len(characters),
            "total_traits": total_traits,
        }

    # ── Mention discovery ─────────────────────────────────────────

    @staticmethod
    def _find_mentions(
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Find all people references in the transcript."""
        mentions: list[dict[str, Any]] = []

        for pattern, kind in _RELATION_PATTERNS:
            for m in pattern.finditer(transcript):
                label = m.group(0).lower().strip()
                if label.startswith("my "):
                    label = label
                else:
                    label = m.group(1).lower().strip()
                mentions.append({
                    "label": label,
                    "kind": kind,
                    "start": m.start(),
                    "end": m.end(),
                    "context": transcript[max(0, m.start() - 30):m.end() + 50].strip(),
                })

        sentence_starters = {
            m.group(1) for m in _SENTENCE_START.finditer(transcript)
        }
        for m in _NAME_PATTERN.finditer(transcript):
            name = m.group(1)
            first = name.split()[0]
            if first in sentence_starters:
                continue
            mentions.append({
                "label": name,
                "kind": "name",
                "start": m.start(),
                "end": m.end(),
                "context": transcript[max(0, m.start() - 30):m.end() + 50].strip(),
            })

        return mentions

    @staticmethod
    def _merge_mentions(
        mentions: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Merge mentions into unique characters by label."""
        characters: dict[str, dict[str, Any]] = {}

        for m in mentions:
            label = m["label"]
            key = re.sub(r'\s+', ' ', label.strip().lower())
            if key not in characters:
                characters[key] = {
                    "label": label,
                    "kind": m["kind"],
                    "positions": [],
                    "contexts": [],
                    "mention_count": 0,
                }
            characters[key]["positions"].append((m["start"], m["end"]))
            characters[key]["contexts"].append(m["context"])
            characters[key]["mention_count"] += 1

        return characters

    # ── Trait enrichment ──────────────────────────────────────────

    def _enrich_traits(
        self,
        merged: dict[str, dict[str, Any]],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """For each character, scan surrounding context for explicit traits."""
        results: list[dict[str, Any]] = []

        for key, info in merged.items():
            character_id = _stable_id(key)
            descriptor: dict[str, str | None] = {
                "age": None,
                "clothing": None,
                "physical": None,
                "role": None,
            }
            references: list[dict[str, Any]] = []

            search_regions = self._build_search_regions(
                info["positions"], transcript,
            )

            if info["kind"] == "role":
                descriptor["role"] = info["label"]
                first_pos = info["positions"][0]
                references.append({
                    "trait": "role",
                    "text": transcript[first_pos[0]:first_pos[1]],
                    "start": first_pos[0],
                    "end": first_pos[1],
                })

            for region_start, region_end in search_regions:
                region = transcript[region_start:region_end]

                if descriptor["age"] is None:
                    age = self._find_age(region, region_start)
                    if age:
                        descriptor["age"] = age["value"]
                        references.append(age["reference"])

                if descriptor["clothing"] is None:
                    clothing = self._find_clothing(region, region_start)
                    if clothing:
                        descriptor["clothing"] = clothing["value"]
                        references.append(clothing["reference"])

                if descriptor["physical"] is None:
                    physical = self._find_physical(region, region_start)
                    if physical:
                        descriptor["physical"] = physical["value"]
                        references.append(physical["reference"])

            results.append({
                "character_id": character_id,
                "label": info["label"],
                "descriptor": descriptor,
                "transcript_references": references,
                "mention_count": info["mention_count"],
            })

        return results

    @staticmethod
    def _build_search_regions(
        positions: list[tuple[int, int]],
        transcript: str,
        window: int = 150,
    ) -> list[tuple[int, int]]:
        """Build sentence-scoped context windows around mention positions.

        For each mention, finds the enclosing sentence plus the next
        sentence.  This prevents trait bleed from unrelated characters
        whose mentions are nearby in the text.
        """
        sent_bounds = [
            (m.start(), m.end())
            for m in re.finditer(r'[^.!?]*[.!?]', transcript)
        ]
        if not sent_bounds:
            sent_bounds = [(0, len(transcript))]

        regions: list[tuple[int, int]] = []
        for pos_start, pos_end in positions:
            r_start = max(0, pos_start - window)
            r_end = min(len(transcript), pos_end + window)

            for i, (ss, se) in enumerate(sent_bounds):
                if ss <= pos_start < se:
                    r_start = ss
                    next_end = sent_bounds[i + 1][1] if i + 1 < len(sent_bounds) else se
                    r_end = next_end
                    break

            regions.append((r_start, r_end))

        if not regions:
            return []

        regions.sort()
        merged: list[tuple[int, int]] = [regions[0]]
        for s, e in regions[1:]:
            prev_s, prev_e = merged[-1]
            if s <= prev_e:
                merged[-1] = (prev_s, max(prev_e, e))
            else:
                merged.append((s, e))

        return merged

    # ── Individual trait finders ───────────────────────────────────
    # Each returns None or {"value": str, "reference": dict}.

    @staticmethod
    def _find_age(
        region: str,
        offset: int,
    ) -> dict[str, Any] | None:
        m = _AGE_EXPLICIT.search(region)
        if m:
            return {
                "value": f"{m.group(1)} years old",
                "reference": {
                    "trait": "age",
                    "text": m.group(0).strip(),
                    "start": offset + m.start(),
                    "end": offset + m.end(),
                },
            }

        m = _AGE_DESCRIPTOR.search(region)
        if m:
            return {
                "value": f"{m.group(1)} {m.group(2)}",
                "reference": {
                    "trait": "age",
                    "text": m.group(0).strip(),
                    "start": offset + m.start(),
                    "end": offset + m.end(),
                },
            }

        return None

    @staticmethod
    def _find_clothing(
        region: str,
        offset: int,
    ) -> dict[str, Any] | None:
        m = _CLOTHING_PATTERN.search(region)
        if m:
            value = m.group(1).strip().rstrip(",;")
            if len(value) < 3:
                return None
            return {
                "value": value,
                "reference": {
                    "trait": "clothing",
                    "text": m.group(0).strip(),
                    "start": offset + m.start(),
                    "end": offset + m.end(),
                },
            }
        return None

    @staticmethod
    def _find_physical(
        region: str,
        offset: int,
    ) -> dict[str, Any] | None:
        m = _PHYSICAL_PATTERN.search(region)
        if m:
            value = m.group(1).strip().rstrip(",;")
            if len(value) < 3:
                return None
            return {
                "value": value,
                "reference": {
                    "trait": "physical",
                    "text": m.group(0).strip(),
                    "start": offset + m.start(),
                    "end": offset + m.end(),
                },
            }
        return None

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(
        result: dict[str, Any],
        transcript: str,
    ) -> list[str]:
        """Validate character extraction output. Returns issues (empty = ok)."""
        issues: list[str] = []
        characters = result.get("characters", [])

        for ch in characters:
            cid = ch.get("character_id", "unknown")
            label = ch.get("label", "")

            if not label:
                issues.append(f"EMPTY_LABEL: {cid} has no label")

            desc = ch.get("descriptor", {})
            refs = ch.get("transcript_references", [])

            has_trait = any(v is not None for v in desc.values())
            if has_trait and not refs:
                issues.append(
                    f"UNGROUNDED_TRAIT: {cid} ({label}) has traits but "
                    f"no transcript references"
                )

            for ref in refs:
                ref_text = ref.get("text", "")
                start = ref.get("start", 0)
                end = ref.get("end", 0)
                if ref_text:
                    actual = transcript[start:end].strip()
                    if ref_text.lower() not in actual.lower() and actual.lower() not in ref_text.lower():
                        issues.append(
                            f"REF_MISMATCH: {cid} ({label}) trait={ref['trait']} "
                            f"— reference text doesn't match transcript at "
                            f"[{start}:{end}]"
                        )

            if desc.get("age") and not any(r["trait"] == "age" for r in refs):
                issues.append(
                    f"AGE_UNGROUNDED: {cid} ({label}) has age descriptor "
                    f"but no age transcript reference"
                )

        return issues
