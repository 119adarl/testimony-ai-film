"""
Visual prompt engineering for Holocaust testimony imagery.

Transforms raw narration text into evocative, respectful, era-accurate
visual descriptions suitable for DALL-E 3 and other image generators.

Rules enforced by every prompt:
  1. No real people's faces or names
  2. Focus on SETTINGS, OBJECTS, ATMOSPHERE — not people
  3. Era-appropriate details (1940s Europe by default)
  4. Emotional tone matched with visual language
  5. Max 300 characters for DALL-E compatibility
  6. No graphic violence — atmosphere only

Usage::

    from app.image.prompt_engineer import craft_visual_prompt

    prompt = craft_visual_prompt(
        narration="I remember when I came to Auschwitz",
        tone="fear",
        era="1940s",
        location="Poland",
    )
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Tone → visual atmosphere ──────────────────────────────────────

_TONE_ATMOSPHERE: dict[str, str] = {
    "grief":      "muted charcoal tones, soft shadows, empty spaces",
    "fear":       "harsh shadows, narrow corridors, dim emergency lighting",
    "despair":    "desaturated tones, heavy grain, oppressive stillness",
    "confusion":  "blurred edges, disorienting angles, hazy light",
    "survival":   "dawn light breaking through, resilient nature",
    "resilience": "warm earth tones, steady natural light, quiet strength",
    "reflection": "soft golden hour, contemplative stillness",
    "loss":       "faded tones, edges darkened, nostalgic grain",
    "hope":       "warm sepia glow, gentle light breaking through clouds",
    "neutral":    "muted documentary tones, even natural light",
}

# ── Composition hints by narrative position ───────────────────────

_POSITION_COMPOSITION: dict[str, str] = {
    "opening":    "wide establishing shot",
    "early":      "medium shot, setting the scene",
    "middle":     "intimate close-up of objects or hands",
    "climax":     "tight framing, dramatic atmosphere",
    "late":       "medium-wide, connecting spaces",
    "closing":    "wide contemplative shot, horizon visible",
}

# ── Place-name extraction ─────────────────────────────────────────

_PLACE_PATTERNS = re.compile(
    r"\b(Auschwitz|Birkenau|Theresienstadt|Treblinka|Bergen-Belsen|"
    r"Dachau|Buchenwald|Mauthausen|Sobibor|Majdanek|Ravensbrück|"
    r"Warsaw|Krakow|Prague|Vienna|Berlin|Budapest|Lodz|Vilna|"
    r"Ostrava|Munich|Hamburg|Amsterdam|Paris|London|"
    r"ghetto|barracks|camp|station|cellar|attic|forest|river|"
    r"church|synagogue|school|factory|bridge|market|harbor|"
    r"kitchen|courtyard|garden|hospital|border|checkpoint|"
    r"train|tracks|platform|fence|gate|wall|road|field)\b",
    re.IGNORECASE,
)

# ── Concrete object extraction ────────────────────────────────────

_OBJECT_PATTERNS = re.compile(
    r"\b(suitcase|bread|candle|photograph|letter|book|key|mirror|"
    r"blanket|cup|table|chair|violin|piano|shoes|clock|doll|"
    r"window|door|bucket|bench|stove|lamp|coat|hat|scarf|"
    r"needle|thread|basket|wagon|cart|bicycle|bowl|spoon|"
    r"flag|star|ring|necklace|watch|glasses|comb|broom|"
    r"shovel|axe|rope|bag|trunk|bundle|pillow|mattress|"
    r"stocking|bra|tomato|potato|fruit)\b",
    re.IGNORECASE,
)

# ── Action/atmosphere extraction ──────────────────────────────────

_ACTION_PATTERNS = re.compile(
    r"\b(hiding|running|walking|marching|standing|sitting|"
    r"waiting|sleeping|working|praying|singing|reading|"
    r"whispering|crying|shivering|carrying|smuggling|"
    r"crowding|undressing|shaving|selecting|arriving|"
    r"departing|escaping|crossing|climbing)\b",
    re.IGNORECASE,
)

# ── Names to strip (common in testimony) ─────────────────────────

_NAME_PATTERN = re.compile(
    r"\b(?:Mengele|Hitler|Eichmann|Himmler|Goebbels|"
    r"Mr\.\s+\w+|Mrs\.\s+\w+|Dr\.\s+\w+|"
    r"[A-Z][a-z]+\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\b"
)

_PRONOUN_PATTERN = re.compile(
    r"\b(I |I'm |my |me |we |our |us |they |them |their |"
    r"he |she |his |her |him )\b",
    re.IGNORECASE,
)

# ── Forbidden content ────────────────────────────────────────────

_FORBIDDEN = re.compile(
    r"\b(blood|gore|wound|corpse|mutilat|torture|execution|"
    r"hanging|gunshot|explosion|naked|nude)\w*\b",
    re.IGNORECASE,
)

# ── Era markers ──────────────────────────────────────────────────

_ERA_MARKERS: dict[str, str] = {
    "1930s": "1930s European architecture, period clothing, vintage grain",
    "1940s": "1940s European architecture, wartime austerity, vintage grain",
    "1950s": "1950s post-war setting, period details, muted colour",
    "1960s": "1960s setting, mid-century details",
}


def _determine_position(scene_index: int, total_scenes: int) -> str:
    """Map scene index to narrative position label."""
    if total_scenes <= 1:
        return "middle"
    ratio = scene_index / max(total_scenes - 1, 1)
    if scene_index == 0:
        return "opening"
    if ratio < 0.2:
        return "early"
    if ratio > 0.9:
        return "closing"
    if ratio > 0.7:
        return "late"
    if 0.5 <= ratio <= 0.7:
        return "climax"
    return "middle"


def _extract_places(text: str) -> list[str]:
    """Pull unique place/setting nouns from narration."""
    matches = _PLACE_PATTERNS.findall(text)
    seen: set[str] = set()
    result: list[str] = []
    for m in matches:
        low = m.lower()
        if low not in seen:
            seen.add(low)
            result.append(m)
    return result[:3]


def _extract_objects(text: str) -> list[str]:
    """Pull unique concrete object nouns from narration."""
    matches = _OBJECT_PATTERNS.findall(text)
    seen: set[str] = set()
    result: list[str] = []
    for m in matches:
        low = m.lower()
        if low not in seen:
            seen.add(low)
            result.append(m.lower())
    return result[:3]


def _extract_actions(text: str) -> list[str]:
    """Pull atmosphere-evoking action words from narration."""
    matches = _ACTION_PATTERNS.findall(text)
    seen: set[str] = set()
    result: list[str] = []
    for m in matches:
        low = m.lower()
        if low not in seen:
            seen.add(low)
            result.append(low)
    return result[:2]


def _strip_names_and_pronouns(text: str) -> str:
    """Remove personal names and first/third-person pronouns."""
    cleaned = _NAME_PATTERN.sub("", text)
    cleaned = _PRONOUN_PATTERN.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def _sanitize(text: str) -> str:
    """Remove forbidden violent/graphic content."""
    return _FORBIDDEN.sub("", text).strip()


def craft_visual_prompt(
    narration: str,
    tone: str = "neutral",
    era: str = "1940s",
    location: str = "",
    style_profile: dict[str, Any] | None = None,
    scene_index: int = 0,
    total_scenes: int = 1,
) -> str:
    """Transform narration text into an effective image generation prompt.

    Extracts concrete visual subjects from the narration text and
    combines them with tone-matched atmosphere, era markers, and
    compositional hints to produce a respectful, evocative prompt
    suitable for DALL-E 3.

    Args:
        narration:     Raw narration/transcript text for this scene.
        tone:          Emotional tone (grief, fear, survival, etc.).
        era:           Historical era string (e.g. "1940s").
        location:      Optional location hint (e.g. "Prague").
        style_profile: Optional style profile dict from StyleArchitect.
        scene_index:   Zero-based position within the film.
        total_scenes:  Total number of scenes in the film.

    Returns:
        A visual prompt string, max 300 characters.
    """
    if not narration or not narration.strip():
        atmosphere = _TONE_ATMOSPHERE.get(tone, _TONE_ATMOSPHERE["neutral"])
        return f"Documentary illustration, {atmosphere}, {era} Europe."

    places = _extract_places(narration)
    objects = _extract_objects(narration)
    actions = _extract_actions(narration)

    atmosphere = _TONE_ATMOSPHERE.get(tone, _TONE_ATMOSPHERE["neutral"])
    position = _determine_position(scene_index, total_scenes)
    composition = _POSITION_COMPOSITION.get(position, "medium shot")
    era_marker = _ERA_MARKERS.get(era, f"{era} period setting")

    if style_profile:
        lighting = style_profile.get("lighting_model", "")
        if lighting:
            atmosphere = f"{atmosphere}, {lighting.split(',')[0]}"

    parts: list[str] = []

    if places:
        loc_str = ", ".join(places[:2])
        parts.append(loc_str)
    elif location:
        parts.append(location)

    if objects:
        parts.append(", ".join(objects[:2]))

    if actions:
        parts.append(actions[0])

    subject = "; ".join(parts) if parts else "empty scene, traces of life"

    prompt = f"{composition}, {subject}. {atmosphere}. {era_marker}."
    prompt = _sanitize(prompt)
    prompt = _strip_names_and_pronouns(prompt)
    prompt = re.sub(r"\s{2,}", " ", prompt).strip()

    if len(prompt) > 300:
        cut = prompt[:297]
        last_space = cut.rfind(" ")
        if last_space > 200:
            cut = cut[:last_space]
        prompt = cut.rstrip(" ,;.—-") + "."

    return prompt


def craft_prompts_for_filmspec(spec: dict[str, Any]) -> list[str]:
    """Generate visual prompts for all scenes in a FilmSpec.

    Reads each scene's narration, tone, and metadata to produce
    a tailored visual prompt.  Stores the result back into each
    scene dict as ``visual_prompt_engineered``.

    Args:
        spec: A FilmSpec dict with a ``scenes`` key.

    Returns:
        A list of prompt strings, one per scene.
    """
    scenes = spec.get("scenes", [])
    total = len(scenes)

    style_profile = spec.get("global_style_profile") or spec.get("style_profile")

    era = "1940s"
    if style_profile and style_profile.get("era"):
        era_raw = style_profile["era"]
        for decade in ("1930s", "1940s", "1950s", "1960s"):
            if decade in era_raw:
                era = decade
                break

    location = ""
    if style_profile and style_profile.get("location"):
        location = style_profile["location"]

    prompts: list[str] = []

    for scene in scenes:
        idx = scene.get("index", len(prompts))
        narration = scene.get("narration", "")
        tone = scene.get("tone", "neutral")

        prompt = craft_visual_prompt(
            narration=narration,
            tone=tone,
            era=era,
            location=location,
            style_profile=style_profile,
            scene_index=idx,
            total_scenes=total,
        )

        scene["visual_prompt_engineered"] = prompt
        prompts.append(prompt)

    logger.info(
        "Prompt engineer: crafted %d prompts (avg %d chars)",
        len(prompts),
        sum(len(p) for p in prompts) // max(len(prompts), 1),
    )

    return prompts
