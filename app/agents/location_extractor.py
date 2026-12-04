"""
Geographic Reference Agent — extracts all explicitly named locations
and spatial references from a transcript.

Hard constraints:
  - Only locations the speaker **names directly**.
  - **No geocoding** — no coordinates, no map lookups.
  - **No inferred geography** — if the speaker says "Krakow" we do
    not add "Lesser Poland Voivodeship" or "Europe".
  - **No historical map overlays** — no boundary reconciliation.
  - **No modern-name substitutions** — preserve original spelling
    exactly as the speaker uses it (e.g. "Lemberg" stays "Lemberg").
  - **Preserve original phrasing** — ``transcript_reference`` is
    always the exact substring from the transcript.

Each location carries character offsets (``transcript_start`` /
``transcript_end``) so downstream agents can ground spatial claims.

The agent also produces a ``movement_sequence`` — an ordered list of
*distinct* location names in the order they first appear, showing the
speaker's spatial journey through the narrative.

Usage::

    from app.agents.location_extractor import LocationExtractor

    extractor = LocationExtractor()
    result = extractor.extract(transcript=text)
    for loc in result["locations"]:
        print(loc["location_id"], loc["name"], loc["type"])
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


# ── Location type: "building" ─────────────────────────────────────
# Nouns that denote physical structures or bounded spaces when
# preceded by an article/possessive.

_BUILDING_NOUNS = (
    "apartment|flat|house|home|room|cellar|basement|attic|barn|"
    "barracks|bunker|shelter|camp|factory|warehouse|station|"
    "church|synagogue|mosque|temple|cathedral|chapel|"
    "school|hospital|prison|jail|orphanage|"
    "kitchen|bedroom|courtyard|yard|garden|"
    "shop|store|market|bakery|office|"
    "ghetto|fortress|palace|castle|tower|gate|"
    "cemetery|graveyard"
)

_BUILDING_PATTERN = re.compile(
    r"\b((?:the|a|an|our|my|his|her|their|its|that|this|one|"
    r"the\s+old|the\s+small|the\s+big|the\s+main)\s+"
    r"(?:" + _BUILDING_NOUNS + r"))\b",
    re.IGNORECASE,
)

# ── Location type: "relative" ────────────────────────────────────
# Spatial references that are relative rather than named.

_RELATIVE_NOUNS = (
    "neighborhood|neighbourhood|street|road|alley|lane|"
    "corner|square|plaza|bridge|river|lake|forest|"
    "woods|field|fields|hill|mountain|valley|border|"
    "countryside|outskirts|edge\s+of\s+town|"
    "next\s+door|across\s+the\s+street|down\s+the\s+road"
)

_RELATIVE_PATTERN = re.compile(
    r"\b((?:the|a|an|our|my|his|her|their|its|that|this)\s+"
    r"(?:" + _RELATIVE_NOUNS + r"))\b",
    re.IGNORECASE,
)

# ── Location type: named places via spatial prepositions ──────────
# Catches "in Krakow", "to Warsaw", "from Poland", etc.
# The place name must be a capitalised word (or multi-word sequence).

_SPATIAL_PREPS = (
    r"(?:in|to|from|near|at|outside|inside|through|across|toward|"
    r"towards|via|between|beyond|around|past|along|behind|"
    r"left|arrived\s+in|born\s+in|lived\s+in|moved\s+to|"
    r"fled\s+to|escaped\s+to|deported\s+to|transported\s+to|"
    r"returned\s+to|came\s+to|went\s+to|traveled\s+to|"
    r"reached|entered)"
)

_NAMED_PLACE_PATTERN = re.compile(
    r"\b" + _SPATIAL_PREPS + r"\s+"
    r"([A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,}"
    r"(?:[\s-][A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,})*)\b",
    re.UNICODE,
)

# ── Location type: standalone named places after comma ────────────
# Catches "Krakow, Poland" — the second element following a comma
# after an already-matched place name.

_COMMA_PLACE_PATTERN = re.compile(
    r"([A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,})"
    r",\s+"
    r"([A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,}"
    r"(?:[\s-][A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,})*)",
    re.UNICODE,
)

# ── Location type: "village/town/city of X" ──────────────────────

_TYPED_PLACE_PATTERN = re.compile(
    r"\b(?:the\s+)?"
    r"((?:village|town|city|port|region|province|district|county"
    r"|state|country|republic|kingdom|empire)\s+of\s+"
    r"[A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,}"
    r"(?:[\s-][A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,})*)\b",
    re.UNICODE,
)

# ── Words that look like place names but aren't ──────────────────

_PERSON_EXCLUSIONS = frozenset({
    "god", "christ", "jesus", "moses", "allah", "buddha",
    "mrs", "mr", "miss", "dr", "sir", "lord", "lady",
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday",
    "red", "cross",
})

# ── Country / major geography indicators ─────────────────────────
# Used for type classification when a bare proper noun is found.

_COUNTRY_NAMES = frozenset({
    "poland", "germany", "france", "russia", "ukraine", "hungary",
    "austria", "czechoslovakia", "romania", "lithuania", "latvia",
    "estonia", "belgium", "netherlands", "holland", "italy", "spain",
    "england", "britain", "scotland", "ireland", "sweden", "norway",
    "denmark", "finland", "switzerland", "greece", "turkey", "japan",
    "china", "india", "israel", "palestine", "egypt", "canada",
    "america", "argentina", "brazil", "australia", "cuba", "mexico",
})

_REGION_INDICATORS = frozenset({
    "region", "province", "district", "county", "state",
    "territory", "republic", "kingdom", "empire",
    "galicia", "silesia", "moravia", "bohemia", "transylvania",
    "transnistria", "bessarabia", "bukovina",
})


def _stable_location_id(name: str, start: int) -> str:
    """Deterministic location ID from name + position."""
    payload = f"{name.lower().strip()}:{start}"
    h = hashlib.sha256(payload.encode()).hexdigest()[:8]
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower().strip())[:20]
    return f"loc_{slug}_{h}"


def _classify_named(name: str, context: str) -> str:
    """Classify a proper noun place name into a location type."""
    lower = name.lower()
    ctx_lower = context.lower()

    if lower in _COUNTRY_NAMES:
        return "country"

    if lower in _REGION_INDICATORS:
        return "region"

    type_indicators = {
        "village": "village",
        "town": "city",
        "city": "city",
        "port": "city",
        "region": "region",
        "province": "region",
        "district": "region",
    }
    for indicator, loc_type in type_indicators.items():
        if f"{indicator} of {lower}" in ctx_lower:
            return loc_type

    if re.search(r"\b(?:village|small\s+town)\b", ctx_lower):
        return "village"

    return "city"


class LocationExtractor:
    """Extracts explicit geographic references from a transcript."""

    def extract(
        self,
        *,
        transcript: str,
    ) -> dict[str, Any]:
        """Scan the transcript for location references.

        Returns::

            {
                "locations": [
                    {
                        "location_id": "loc_krakow_a1b2c3d4",
                        "name": "Krakow",
                        "type": "city",
                        "transcript_reference": "born in Krakow",
                        "transcript_start": 22,
                        "transcript_end": 28
                    },
                    ...
                ],
                "movement_sequence": ["Krakow", "the ghetto", ...],
                "total_locations": 6
            }
        """
        if not transcript or not transcript.strip():
            return {
                "locations": [],
                "movement_sequence": [],
                "total_locations": 0,
            }

        raw = []
        raw.extend(self._find_named_places(transcript))
        raw.extend(self._find_comma_places(transcript, raw))
        raw.extend(self._find_typed_places(transcript))
        raw.extend(self._find_buildings(transcript))
        raw.extend(self._find_relative(transcript))

        locations = self._deduplicate(raw)
        locations.sort(key=lambda loc: loc["transcript_start"])

        movement = self._build_movement_sequence(locations)

        logger.info(
            "LocationExtractor: %d locations, %d movement steps",
            len(locations), len(movement),
        )

        return {
            "locations": locations,
            "movement_sequence": movement,
            "total_locations": len(locations),
        }

    # ── Named place extraction ────────────────────────────────────

    def _find_named_places(
        self, transcript: str,
    ) -> list[dict[str, Any]]:
        """Extract places following spatial prepositions."""
        results: list[dict[str, Any]] = []

        for m in _NAMED_PLACE_PATTERN.finditer(transcript):
            name = m.group(1).strip()
            if name.lower() in _PERSON_EXCLUSIONS:
                continue
            if len(name) < 3:
                continue

            name_start = m.start(1)
            name_end = m.end(1)
            ctx_start = max(0, m.start() - 20)
            ctx_end = min(len(transcript), m.end() + 20)
            context = transcript[ctx_start:ctx_end].strip()

            loc_type = _classify_named(name, context)

            ref_start = max(0, m.start())
            ref_end = m.end()
            ref_text = transcript[ref_start:ref_end].strip()

            results.append({
                "location_id": _stable_location_id(name, name_start),
                "name": name,
                "type": loc_type,
                "transcript_reference": ref_text,
                "transcript_start": name_start,
                "transcript_end": name_end,
            })

        return results

    def _find_comma_places(
        self,
        transcript: str,
        already_found: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Extract "City, Country" patterns where the second element
        is not yet captured."""
        already_spans = {
            (loc["transcript_start"], loc["transcript_end"])
            for loc in already_found
        }
        results: list[dict[str, Any]] = []

        for m in _COMMA_PLACE_PATTERN.finditer(transcript):
            for group_idx in (1, 2):
                name = m.group(group_idx).strip()
                name_start = m.start(group_idx)
                name_end = m.end(group_idx)

                if name.lower() in _PERSON_EXCLUSIONS:
                    continue
                if len(name) < 3:
                    continue

                overlaps = any(
                    name_start < es and name_end > ss
                    for ss, se in already_spans
                    for es in [se]
                )
                if overlaps:
                    continue

                already_in = any(
                    name_start == ss and name_end == se
                    for ss, se in already_spans
                )
                if already_in:
                    continue

                ctx_start = max(0, m.start() - 20)
                ctx_end = min(len(transcript), m.end() + 20)
                context = transcript[ctx_start:ctx_end].strip()
                loc_type = _classify_named(name, context)

                full_ref = m.group(0).strip()
                results.append({
                    "location_id": _stable_location_id(name, name_start),
                    "name": name,
                    "type": loc_type,
                    "transcript_reference": full_ref,
                    "transcript_start": name_start,
                    "transcript_end": name_end,
                })
                already_spans.add((name_start, name_end))

        return results

    # ── Typed place extraction ("village of X") ───────────────────

    @staticmethod
    def _find_typed_places(
        transcript: str,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for m in _TYPED_PLACE_PATTERN.finditer(transcript):
            text = m.group(1).strip()
            parts = text.split(" of ", 1)
            if len(parts) == 2:
                type_word = parts[0].strip().lower()
                name = parts[1].strip()
            else:
                type_word = ""
                name = text

            type_map = {
                "village": "village", "town": "city", "city": "city",
                "port": "city", "region": "region", "province": "region",
                "district": "region", "county": "region",
                "state": "region", "country": "country",
                "republic": "country", "kingdom": "country",
                "empire": "country",
            }
            loc_type = type_map.get(type_word, "city")

            results.append({
                "location_id": _stable_location_id(name, m.start(1)),
                "name": name,
                "type": loc_type,
                "transcript_reference": transcript[m.start():m.end()].strip(),
                "transcript_start": m.start(1),
                "transcript_end": m.end(1),
            })

        return results

    # ── Building / structure extraction ───────────────────────────

    @staticmethod
    def _find_buildings(
        transcript: str,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for m in _BUILDING_PATTERN.finditer(transcript):
            text = m.group(1).strip()
            results.append({
                "location_id": _stable_location_id(text, m.start(1)),
                "name": text,
                "type": "building",
                "transcript_reference": text,
                "transcript_start": m.start(1),
                "transcript_end": m.end(1),
            })
        return results

    # ── Relative spatial references ───────────────────────────────

    @staticmethod
    def _find_relative(
        transcript: str,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for m in _RELATIVE_PATTERN.finditer(transcript):
            text = m.group(1).strip()
            results.append({
                "location_id": _stable_location_id(text, m.start(1)),
                "name": text,
                "type": "relative",
                "transcript_reference": text,
                "transcript_start": m.start(1),
                "transcript_end": m.end(1),
            })
        return results

    # ── Deduplication ─────────────────────────────────────────────

    @staticmethod
    def _deduplicate(
        locations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Remove overlapping locations, keeping the most specific."""
        if not locations:
            return []

        locations.sort(
            key=lambda loc: (loc["transcript_start"], -len(loc["name"])),
        )

        kept: list[dict[str, Any]] = []
        for loc in locations:
            overlaps = False
            for k in kept:
                if (loc["transcript_start"] < k["transcript_end"]
                        and loc["transcript_end"] > k["transcript_start"]):
                    overlaps = True
                    if len(loc["name"]) > len(k["name"]):
                        kept.remove(k)
                        kept.append(loc)
                    break
            if not overlaps:
                kept.append(loc)

        return kept

    # ── Movement sequence ─────────────────────────────────────────

    @staticmethod
    def _build_movement_sequence(
        locations: list[dict[str, Any]],
    ) -> list[str]:
        """Build an ordered list of distinct location names as they
        first appear, representing the speaker's spatial journey."""
        seen: set[str] = set()
        sequence: list[str] = []
        for loc in locations:
            key = loc["name"].lower().strip()
            if key not in seen:
                seen.add(key)
                sequence.append(loc["name"])
        return sequence

    # ── Hybrid scene hints ─────────────────────────────────────────

    def extract_with_scene_hints(
        self,
        *,
        transcript: str,
        scenes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Extract locations and add scene_type hints.

        Locations with visual potential → animated.
        Abstract or interview locations → talking_head.
        """
        base = self.extract(transcript=transcript)

        _ABSTRACT_KEYWORDS = frozenset({
            "heart", "mind", "soul", "memory", "dream", "thought",
            "feeling", "imagination", "spirit",
        })
        _INTERVIEW_KEYWORDS = frozenset({
            "interview", "studio", "camera", "recording",
        })

        scene_hints: list[dict[str, Any]] = []
        locations = base.get("locations", [])

        for loc in locations:
            name_lower = loc["name"].lower()
            loc_type = loc["type"]

            best_scene = None
            for i, scene in enumerate(scenes):
                narration = scene.get("narration", "")
                if loc["name"].lower() in narration.lower():
                    best_scene = i
                    break

            if any(kw in name_lower for kw in _ABSTRACT_KEYWORDS):
                hint = "talking_head — abstract location"
                visualizable = False
            elif any(kw in name_lower for kw in _INTERVIEW_KEYWORDS):
                hint = "talking_head — no visual value in illustrating a room"
                visualizable = False
            elif loc_type in ("city", "country", "village", "region"):
                hint = "animated — can illustrate the location"
                visualizable = True
            elif loc_type == "building":
                if "camp" in name_lower or "barracks" in name_lower:
                    hint = "animated — restrained illustration"
                else:
                    hint = "animated — can illustrate the building"
                visualizable = True
            else:
                hint = "animated — general visual"
                visualizable = True

            scene_hints.append({
                "scene_index": best_scene,
                "location": loc["name"],
                "location_type": loc_type,
                "visualizable": visualizable,
                "hint": hint,
            })

        base["scene_hints"] = scene_hints
        return base

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(
        result: dict[str, Any],
        transcript: str,
    ) -> list[str]:
        """Validate extraction output. Returns issues (empty = ok)."""
        issues: list[str] = []
        locations = result.get("locations", [])

        if not locations and len(transcript.split()) > 100:
            issues.append(
                "NO_LOCATIONS: transcript has 100+ words but no "
                "locations detected"
            )

        valid_types = {"city", "village", "country", "region",
                       "building", "relative"}

        seen_ids: set[str] = set()
        for loc in locations:
            lid = loc.get("location_id", "")
            name = loc.get("name", "")
            loc_type = loc.get("type", "")
            start = loc.get("transcript_start", 0)
            end = loc.get("transcript_end", 0)

            if lid in seen_ids:
                issues.append(f"DUPLICATE_ID: {lid}")
            seen_ids.add(lid)

            if loc_type not in valid_types:
                issues.append(
                    f"INVALID_TYPE: location {lid} ({name!r}) "
                    f"has type '{loc_type}'"
                )

            if not name:
                issues.append(f"EMPTY_NAME: location {lid}")
                continue

            actual = transcript[start:end]
            if name != actual:
                issues.append(
                    f"OFFSET_MISMATCH: location {lid} name={name!r} "
                    f"but transcript[{start}:{end}]={actual!r}"
                )

        movement = result.get("movement_sequence", [])
        location_names = {loc.get("name", "").lower() for loc in locations}
        for step in movement:
            if step.lower() not in location_names:
                issues.append(
                    f"MOVEMENT_ORPHAN: '{step}' in movement_sequence "
                    f"but not found in locations"
                )

        return issues
