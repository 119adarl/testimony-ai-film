"""
Character and visual-entity consistency across scenes.

When a testimony mentions a speaker or characters, their physical
appearance must remain identical in every generated image.  This
module extracts a ``CharacterDescriptor`` from the FilmSpec metadata
and transcript, then *compiles* each scene's ``visual_prompt`` by
prepending the locked descriptors.  The result is stored in
``visual_prompt_compiled`` — the field the image generator should
read instead of the raw ``visual_prompt``.

Additionally, the **visual entity locking** system ensures that
recurring locations, objects, and person details (hands, silhouettes)
maintain consistent descriptions across scenes.  If "the camp gate"
appears in scenes 1, 4, and 7, each scene's compiled prompt contains
the exact same locked description for that entity.

Usage::

    from app.filmspec.character_lock import (
        extract_character_descriptor,
        compile_visual_prompts,
        lock_visual_entities,
        verify_visual_consistency,
    )

    descriptor = extract_character_descriptor(spec)
    entities = lock_visual_entities(spec, transcript)
    spec = compile_visual_prompts(spec, descriptor, entities=entities)
    warnings = verify_visual_consistency(spec, entities)
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


# ── Visual Entity Locking ──────────────────────────────────────────


@dataclass
class VisualEntity:
    """A recurring visual element locked to a single description."""

    name: str
    entity_type: str          # "location", "person_detail", "object"
    description: str          # canonical visual description
    first_scene: int          # scene where first mentioned
    scenes: list[int] = field(default_factory=list)


_LOCATION_PATTERNS = re.compile(
    r"\b(the (?:camp|ghetto|cellar|attic|street|road|forest|river|"
    r"station|train station|gate|fence|barracks|kitchen|school|"
    r"apartment|house|synagogue|church|factory|market|bridge|"
    r"room|hall|yard|garden|hospital|prison|border|field|village|"
    r"town|city)|"
    r"Auschwitz|Theresienstadt|Thereseen|Treblinka|Bergen-Belsen|"
    r"Dachau|Buchenwald|Sobibor|Majdanek|Ravensbrück|"
    r"Warsaw|Krakow|Prague|Vienna|Berlin|Budapest|"
    r"Ostrava|England|London)\b",
    re.IGNORECASE,
)

_PERSON_DETAIL_PATTERNS = re.compile(
    r"\b((?:my |our |the )?"
    r"(?:mother|father|brother|sister|grandmother|grandfather|"
    r"uncle|aunt|son|daughter|husband|wife|child|children|baby|"
    r"mother\'s hands|father\'s hands)|"
    r"the (?:soldiers|guards|officer|doctor|commander)|"
    r"Mengele)\b",
    re.IGNORECASE,
)

_OBJECT_PATTERNS = re.compile(
    r"\b(the (?:train|cattle car|wagon|truck|"
    r"photograph|letter|document|suitcase|"
    r"piano|violin|bucket|board|bench|"
    r"uniform|boots|bread|soup|potatoes)|"
    r"a (?:photograph|letter|suitcase))\b",
    re.IGNORECASE,
)

_ENTITY_VISUAL_MAP: dict[str, str] = {
    "the camp": "stark grey compound, barbed wire, bare ground, low barracks, cold overcast sky",
    "auschwitz": "vast grey compound, watchtowers, barbed wire, smokestacks, oppressive sky",
    "theresienstadt": "fortified town walls, crowded stone buildings, grey courtyard",
    "thereseen": "fortified town walls, crowded stone buildings, grey courtyard",
    "the ghetto": "narrow cramped street, crumbling walls, overcrowded, dim light",
    "the cellar": "low stone ceiling, damp walls, single candle glow, cramped hiding space",
    "the attic": "sloped wooden beams, dusty air, narrow window light, hidden space",
    "the street": "cobblestone lane, period buildings, empty except for distant silhouettes",
    "the station": "railway platform, iron canopy, steam, crowds of shadowy figures",
    "the train station": "railway platform, iron canopy, steam, crowds of shadowy figures",
    "the train": "dark cattle car interior, slatted walls, faint light through gaps",
    "the cattle car": "dark cattle car interior, slatted walls, crammed figures, single bucket",
    "the gate": "heavy iron gate, guard tower silhouette, barbed wire coils",
    "the fence": "tall barbed wire fence, wooden posts, grey sky beyond",
    "the barracks": "long wooden building, rows of bunks, bare timber, dim interior",
    "the kitchen": "simple period kitchen, wooden table, dim warm light, plain utensils",
    "the school": "plain schoolroom, rows of desks, chalkboard, tall windows",
    "the forest": "dense birch forest, dappled light, undergrowth, sense of hiding",
    "the river": "grey river, reeds along bank, mist, low light",
    "the garden": "small fenced garden plot, earth rows, a few vegetable plants",
    "the market": "open-air market stalls, wooden crates, sparse produce",
    "my mother": "silhouetted female figure, gentle posture, worn hands, no face detail",
    "our mother": "silhouetted female figure, gentle posture, worn hands, no face detail",
    "the mother": "silhouetted female figure, gentle posture, worn hands, no face detail",
    "my father": "silhouetted male figure, upright bearing, strong hands, no face detail",
    "our father": "silhouetted male figure, upright bearing, strong hands, no face detail",
    "my brother": "silhouetted young male figure, slight build, no face detail",
    "my sister": "silhouetted young female figure, slight build, no face detail",
    "my grandmother": "silhouetted elderly female figure, stooped, gentle hands, no face detail",
    "my grandfather": "silhouetted elderly male figure, stooped, weathered hands, no face detail",
    "the soldiers": "dark uniformed figures, boots, angular shadows, faceless",
    "the guards": "dark uniformed figures, boots, angular shadows, faceless",
    "the officer": "single uniformed figure, rigid posture, shadow across face",
    "mengele": "single uniformed figure, rigid posture, pointing hand, shadow across face",
    "the photograph": "faded sepia photograph, curled edges, soft focus, in someone's hands",
    "a photograph": "faded sepia photograph, curled edges, soft focus, in someone's hands",
    "the letter": "aged paper, handwritten script, folded creases, held by worn hands",
    "the suitcase": "battered leather suitcase, travel labels, scuffed corners",
    "the piano": "upright dark piano, worn ivory keys, dim room",
    "the bucket": "plain metal bucket, scratched, bare floor beside it",
    "the bench": "rough wooden bench, long row, dim cramped space",
    "the board": "plain wooden board, faded writing, mounted on bare wall",
    "the uniform": "coarse striped prisoner garment, thin fabric, numbered patch",
    "the boots": "heavy black military boots, polished leather, muddy soles",
    "the bread": "small dark bread loaf, coarse texture, broken in half",
}


def _normalise_entity_name(raw: str) -> str:
    """Normalise entity mentions for grouping."""
    name = raw.lower().strip()
    name = re.sub(r"^(my|our|the|a)\s+", "", name)
    name = re.sub(r"'s\s+hands$", "", name)
    return name


def _fuzzy_match(a: str, b: str) -> bool:
    """Check if two entity names refer to the same thing."""
    na = _normalise_entity_name(a)
    nb = _normalise_entity_name(b)
    if na == nb:
        return True
    if na in nb or nb in na:
        return True
    return False


def _classify_entity(raw: str) -> str:
    """Classify an entity as location, person_detail, or object."""
    if _LOCATION_PATTERNS.fullmatch(raw.strip()):
        return "location"
    if _PERSON_DETAIL_PATTERNS.fullmatch(raw.strip()):
        return "person_detail"
    return "object"


def _get_visual_description(name: str, entity_type: str) -> str:
    """Generate a canonical visual description for an entity."""
    key = name.lower().strip()
    if key in _ENTITY_VISUAL_MAP:
        return _ENTITY_VISUAL_MAP[key]

    norm = _normalise_entity_name(key)
    for map_key, desc in _ENTITY_VISUAL_MAP.items():
        if _normalise_entity_name(map_key) == norm:
            return desc

    if entity_type == "location":
        return f"atmospheric view of {norm}, period-appropriate, muted tones, documentary style"
    if entity_type == "person_detail":
        return f"silhouetted figure ({norm}), no face detail, abstract, warm side-light"
    return f"{norm}, period-appropriate, textured, worn, documentary style"


def lock_visual_entities(
    spec: dict[str, Any],
    transcript: str,
) -> list[VisualEntity]:
    """Extract recurring visual elements and lock their descriptions.

    Scans narration across all scenes for recurring locations, objects,
    and person details. Groups mentions of the same entity via fuzzy
    matching and assigns a single canonical visual description to each.

    Args:
        spec:       A FilmSpec dict with a ``scenes`` list.
        transcript: The raw transcript text.

    Returns:
        A list of ``VisualEntity`` objects, one per unique entity
        that appears in 1+ scenes.
    """
    scenes = spec.get("scenes", [])
    raw_mentions: list[tuple[str, int]] = []

    for scene in scenes:
        idx = scene.get("index", 0)
        narration = scene.get("narration", "")
        if not narration:
            continue

        for pattern in (_LOCATION_PATTERNS, _PERSON_DETAIL_PATTERNS, _OBJECT_PATTERNS):
            for match in pattern.finditer(narration):
                raw_mentions.append((match.group(0), idx))

    groups: dict[str, list[tuple[str, int]]] = {}
    for raw_name, scene_idx in raw_mentions:
        norm = _normalise_entity_name(raw_name)
        matched = False
        for group_key in groups:
            if _fuzzy_match(raw_name, group_key):
                groups[group_key].append((raw_name, scene_idx))
                matched = True
                break
        if not matched:
            groups[raw_name] = [(raw_name, scene_idx)]

    entities: list[VisualEntity] = []
    for canonical_name, mentions in groups.items():
        scene_indices = sorted({si for _, si in mentions})
        most_common_form = Counter(n for n, _ in mentions).most_common(1)[0][0]
        entity_type = _classify_entity(most_common_form)
        description = _get_visual_description(most_common_form, entity_type)

        entities.append(VisualEntity(
            name=most_common_form,
            entity_type=entity_type,
            description=description,
            first_scene=scene_indices[0],
            scenes=scene_indices,
        ))

    entities.sort(key=lambda e: (-len(e.scenes), e.first_scene))

    logger.info(
        "Locked %d visual entities across %d scenes",
        len(entities), len(scenes),
    )
    return entities


def _entities_for_scene(
    scene_idx: int,
    entities: list[VisualEntity],
) -> list[VisualEntity]:
    """Return entities that appear in a given scene."""
    return [e for e in entities if scene_idx in e.scenes]


def _build_entity_block(entities: list[VisualEntity]) -> str:
    """Format entity descriptions into a prompt consistency block."""
    if not entities:
        return ""
    parts = ["[VISUAL LOCK:"]
    for e in entities[:5]:
        parts.append(f"{e.name}({e.description}),")
    last = parts[-1]
    if last.endswith(","):
        parts[-1] = last[:-1]
    parts.append("]")
    return " ".join(parts)


def _build_character_lock_dict(
    entities: list[VisualEntity],
) -> dict[str, dict[str, Any]]:
    """Build the ``character_lock`` dict stored on the FilmSpec.

    Format::

        {
            "mother": {"description": "...", "scenes": [2, 5, 8], "type": "person_detail"},
            "the_house": {"description": "...", "scenes": [1, 4], "type": "location"},
        }
    """
    result: dict[str, dict[str, Any]] = {}
    for entity in entities:
        key = _normalise_entity_name(entity.name).replace(" ", "_")
        result[key] = {
            "name": entity.name,
            "description": entity.description,
            "scenes": entity.scenes,
            "type": entity.entity_type,
        }
    return result


def verify_visual_consistency(
    spec: dict[str, Any],
    entities: list[VisualEntity],
) -> list[str]:
    """Check that all scene prompts reference their entities consistently.

    For multi-scene entities, compares the compiled prompt across every
    pair of scenes to detect drift. Returns a list of warning strings.
    """
    warnings: list[str] = []
    scenes = spec.get("scenes", [])

    scene_by_idx: dict[int, dict[str, Any]] = {
        s.get("index", i): s for i, s in enumerate(scenes)
    }

    multi_scene_entities = [e for e in entities if len(e.scenes) > 1]

    for entity in multi_scene_entities:
        desc_words = set(entity.description.lower().split()[:6])
        scene_match_counts: dict[int, int] = {}

        for scene_idx in entity.scenes:
            scene = scene_by_idx.get(scene_idx)
            if not scene:
                continue

            compiled = scene.get("visual_prompt_compiled", "")
            if not compiled:
                warnings.append(
                    f"Scene {scene_idx}: missing compiled prompt, "
                    f"cannot verify entity '{entity.name}'"
                )
                continue

            compiled_lower = compiled.lower()
            matched = sum(1 for w in desc_words if w in compiled_lower)
            scene_match_counts[scene_idx] = matched

            if matched < len(desc_words) * 0.5:
                warnings.append(
                    f"Scene {scene_idx}: entity '{entity.name}' description "
                    f"may be inconsistent (only {matched}/{len(desc_words)} "
                    f"key words found in compiled prompt)"
                )

        scored = list(scene_match_counts.items())
        for i, (idx_a, count_a) in enumerate(scored):
            for idx_b, count_b in scored[i + 1:]:
                if abs(count_a - count_b) >= 2:
                    warnings.append(
                        f"'{entity.name}' described differently in "
                        f"scenes {idx_a} vs {idx_b} "
                        f"(keyword hits: {count_a} vs {count_b})"
                    )

    return warnings


# ── Descriptor ──────────────────────────────────────────────────────


def extract_character_descriptor(
    spec: dict[str, Any],
    *,
    transcript: str | None = None,
) -> dict[str, str]:
    """Derive a locked character descriptor from FilmSpec metadata.

    The descriptor has four fields that are injected verbatim into
    every scene's compiled visual prompt:

    * **silhouette** — body type, posture, distinguishing outline
    * **clothing** — what the figure wears (locked across scenes)
    * **age** — apparent age range, skin/hair markers
    * **lighting_style** — consistent lighting direction/quality

    If the spec already contains a ``character_descriptor`` dict at
    the top level, it is used as-is (allowing manual overrides).
    Otherwise a sensible default is synthesised from ``speaker_name``,
    ``year_recorded``, ``style_profile_id``, and (optionally) the
    raw transcript text.

    Returns:
        A dict with keys ``silhouette``, ``clothing``, ``age``,
        ``lighting_style``.
    """
    existing = spec.get("character_descriptor")
    if isinstance(existing, dict) and all(
        k in existing for k in ("silhouette", "clothing", "age", "lighting_style")
    ):
        logger.info("Using existing character_descriptor from spec")
        return existing

    speaker = spec.get("speaker_name", "a person")
    year_rec = spec.get("year_recorded", 2000)
    style = spec.get("style_profile_id", "charcoal_memoir")

    age_str = _infer_age(speaker, year_rec, transcript)
    silhouette = _infer_silhouette(speaker, age_str, transcript)
    clothing = _infer_clothing(speaker, year_rec, transcript)
    lighting = _style_to_lighting(style)

    descriptor = {
        "silhouette": silhouette,
        "clothing": clothing,
        "age": age_str,
        "lighting_style": lighting,
    }
    logger.info(
        "Extracted character descriptor: silhouette=%r  age=%r  lighting=%r",
        silhouette[:60], age_str[:40], lighting[:40],
    )
    return descriptor


# ── Prompt compilation ──────────────────────────────────────────────


def compile_visual_prompts(
    spec: dict[str, Any],
    descriptor: dict[str, str] | None = None,
    *,
    transcript: str | None = None,
    style_profile: dict[str, Any] | None = None,
    entities: list[VisualEntity] | None = None,
) -> dict[str, Any]:
    """Inject character descriptor, style profile, and locked entity
    descriptions into every scene's visual prompt.

    For each scene, builds ``visual_prompt_compiled`` by prepending a
    *style block*, a *character lock block*, and a per-scene *entity
    lock block* to the existing ``visual_prompt``.  The character and
    style blocks are identical across all scenes; the entity block
    varies per scene but uses the same locked descriptions for
    recurring entities.

    If ``entities`` is ``None`` and a transcript is available, entities
    are extracted automatically via ``lock_visual_entities()``.

    Args:
        spec:           A FilmSpec dict with a ``scenes`` list.
        descriptor:     A character descriptor dict.  If ``None``, one
                        is extracted automatically.
        transcript:     Optional raw transcript text, forwarded to
                        ``extract_character_descriptor`` and
                        ``lock_visual_entities`` for richer inference.
        style_profile:  A Global Style Profile dict from
                        ``StyleArchitect.extract()``.  If provided, a
                        style conditioning block is prepended to every
                        scene alongside the character lock.
        entities:       Pre-computed list of ``VisualEntity`` objects.
                        If ``None`` and transcript is available, they
                        are extracted automatically.

    Returns:
        The same ``spec`` dict (mutated in-place) with
        ``visual_prompt_compiled`` on every scene and
        ``character_descriptor`` (and optionally ``style_profile``)
        at the top level.

    Raises:
        ValueError: A scene has an empty or missing ``visual_prompt``.
    """
    if descriptor is None:
        descriptor = extract_character_descriptor(spec, transcript=transcript)

    spec["character_descriptor"] = descriptor

    if style_profile is not None:
        spec["style_profile"] = style_profile

    if entities is None and transcript:
        entities = lock_visual_entities(spec, transcript)

    spec["character_lock"] = _build_character_lock_dict(entities or [])

    lock_block = _build_lock_block(descriptor)
    style_block = _build_style_block(style_profile) if style_profile else ""

    scenes = spec.get("scenes", [])
    for scene in scenes:
        base_prompt = scene.get("visual_prompt", "")
        if not base_prompt or not base_prompt.strip():
            raise ValueError(
                f"Scene {scene.get('index', '?')} has no visual_prompt — "
                f"cannot compile character-locked prompt."
            )

        entity_block = ""
        if entities:
            scene_entities = _entities_for_scene(scene.get("index", 0), entities)
            entity_block = _build_entity_block(scene_entities)

        parts = [p for p in (style_block, lock_block, entity_block, base_prompt) if p]
        scene["visual_prompt_compiled"] = " ".join(parts)

    logger.info(
        "Compiled visual prompts for %d scenes (lock=%d chars, style=%d chars, "
        "entities=%d)",
        len(scenes), len(lock_block), len(style_block),
        len(entities) if entities else 0,
    )
    return spec


# ── Internal helpers ────────────────────────────────────────────────


def _build_lock_block(descriptor: dict[str, str]) -> str:
    """Format the descriptor into a stable prompt prefix.

    The block is structured so Stable Diffusion (and similar models)
    treats it as a strong conditioning signal that overrides any
    conflicting detail in the scene-specific portion.
    """
    parts = [
        f"[CHARACTER LOCK: {descriptor['silhouette']},",
        f"wearing {descriptor['clothing']},",
        f"apparent age {descriptor['age']},",
        f"lighting: {descriptor['lighting_style']}]",
    ]
    return " ".join(parts)


_AGE_KEYWORDS = {
    "child": ("young child, small frame, round face", 8),
    "boy": ("young boy, small frame", 10),
    "girl": ("young girl, small frame", 10),
    "teen": ("teenager, lanky build", 15),
    "young": ("young adult, upright posture", 25),
    "elderly": ("elderly person, weathered face, grey hair", 75),
    "old": ("elderly person, weathered face, grey hair, stooped posture", 78),
    "grandmother": ("elderly woman, soft features, grey hair", 72),
    "grandfather": ("elderly man, lined face, grey hair", 75),
}


def _infer_age(
    speaker: str,
    year_recorded: int,
    transcript: str | None,
) -> str:
    """Best-effort age inference from name, year, and transcript cues."""
    lower_speaker = speaker.lower()
    for keyword, (desc, _) in _AGE_KEYWORDS.items():
        if keyword in lower_speaker:
            return desc

    if transcript:
        lower_tx = transcript.lower()
        for keyword, (desc, _) in _AGE_KEYWORDS.items():
            if keyword in lower_tx:
                return desc

    now_year = datetime.now(timezone.utc).year
    rough_age = max(20, min(90, now_year - year_recorded + 30))
    if rough_age < 30:
        return "young adult in their 20s, smooth skin"
    if rough_age < 50:
        return f"middle-aged, around {rough_age}, some lines on face"
    if rough_age < 70:
        return f"older adult, around {rough_age}, greying hair, lined face"
    return f"elderly, around {rough_age}, white hair, deeply lined face, stooped"


def _infer_silhouette(
    speaker: str,
    age_str: str,
    transcript: str | None,
) -> str:
    """Derive a stable body-outline description."""
    base = "single figure"

    if any(w in age_str.lower() for w in ("elderly", "old", "stooped")):
        base = "single figure, thin build, slightly stooped posture"
    elif "child" in age_str.lower():
        base = "single small figure, child proportions"
    elif "young" in age_str.lower():
        base = "single figure, upright posture, medium build"
    else:
        base = "single figure, medium build"

    if transcript:
        lower = transcript.lower()
        if re.search(r"\b(tall|large|big)\b", lower):
            base = base.replace("medium build", "tall, broad build")
        elif re.search(r"\b(thin|frail|small|slight)\b", lower):
            base = base.replace("medium build", "thin, slight build")

    return base


def _infer_clothing(
    speaker: str,
    year_recorded: int,
    transcript: str | None,
) -> str:
    """Derive era-appropriate clothing from recording year and cues."""
    if transcript:
        lower = transcript.lower()
        if re.search(r"\b(uniform|military|soldier)\b", lower):
            return "worn military uniform, utilitarian boots"
        if re.search(r"\b(dress|gown)\b", lower):
            return "simple dark dress, modest neckline"
        if re.search(r"\b(suit|tie|formal)\b", lower):
            return "dark suit, white shirt, narrow tie"
        if re.search(r"\b(apron|kitchen|cook)\b", lower):
            return "simple work clothes, cotton apron"

    if year_recorded < 1950:
        return "period clothing, dark muted tones, worn fabric"
    if year_recorded < 1980:
        return "simple mid-century clothes, neutral tones"
    return "plain contemporary clothes, muted colors"


_STYLE_LIGHTING: dict[str, str] = {
    "charcoal_memoir": "soft diffused side-lighting, deep warm shadows, Rembrandt-style",
    "documentary":     "naturalistic overhead lighting, even exposure",
    "noir":            "high-contrast chiaroscuro, single hard light source",
    "watercolor":      "soft ambient light, gentle gradients, no harsh shadows",
}


def _style_to_lighting(style_id: str) -> str:
    return _STYLE_LIGHTING.get(style_id, _STYLE_LIGHTING["charcoal_memoir"])


def _build_style_block(profile: dict[str, Any]) -> str:
    """Format a Global Style Profile into a stable prompt prefix.

    The block conditions the image model on palette, lighting,
    silhouette, and symbolism so every scene shares a cohesive
    visual identity.
    """
    parts: list[str] = ["[STYLE PROFILE:"]

    palette = profile.get("color_palette", [])
    if palette:
        parts.append(f"palette({', '.join(palette[:6])}),")

    lighting = profile.get("lighting_model", "") or profile.get("lighting_style", "")
    if lighting:
        parts.append(f"lighting({lighting}),")

    silhouette = profile.get("silhouette_rules", "")
    if silhouette:
        parts.append(f"silhouette({silhouette}),")

    era = profile.get("era", "")
    if era:
        parts.append(f"era({era}),")

    location = profile.get("location", "")
    if location:
        parts.append(f"setting({location}),")

    season = profile.get("season", "")
    if season and season != "Unspecified season":
        parts.append(f"season({season}),")

    symbolism = profile.get("symbolism_limits", []) or profile.get("symbolism_rules", [])
    if symbolism:
        parts.append(f"symbolism({'; '.join(symbolism[:3])})")

    parts.append("]")
    return " ".join(parts)
