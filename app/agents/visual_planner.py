"""
Visual Narrative Planner (Non-Dramatic Mode).

Generates a restrained visual description for each scene in a FilmSpec.
Every visual concept is grounded strictly in the transcript segment —
no invented imagery, no theatrical lighting, no hyper-real faces.

Hard constraints:
  - **No graphic imagery**       — violence, gore, injury are never depicted
  - **No photorealism**          — all imagery is illustrative / abstract
  - **No sensationalization**    — dignity over spectacle
  - **No invented visual details** — only what the transcript grounds
  - **No theatrical lighting**   — naturalistic or symbolic only
  - **No hyper-real faces**      — figures are silhouettes or abstracted

Symbolic elements are allowed only when directly grounded in the
transcript (e.g. "a suitcase" if the speaker mentions carrying one).

Usage::

    from app.agents.visual_planner import VisualPlanner

    planner = VisualPlanner()
    result = planner.plan(scenes=spec["scenes"], transcript=transcript)
    for v in result["visual_plans"]:
        print(v["scene_id"], v["visual_concept"])
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Forbidden content patterns ────────────────────────────────────
# Any visual concept containing these is rejected and regenerated.

_FORBIDDEN_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bphoto(?:realistic|graph)\b",
        r"\bhyper[- ]?real\b",
        r"\bblood(?:y|ied)?\b",
        r"\bgore\b",
        r"\bwound(?:s|ed)?\b",
        r"\bcorpse(?:s)?\b",
        r"\bmutilat\w+\b",
        r"\btortur\w+\b",
        r"\bexecut(?:ion|ed)\b",
        r"\bhanging\b",
        r"\bgunshot\b",
        r"\bexplosion\b",
        r"\bdramatic\s+lighting\b",
        r"\btheatrical\b",
        r"\bcinematic\s+close[- ]?up\b",
        r"\bdetailed\s+face\b",
        r"\bportrait\s+photo\b",
        r"\bspotlight\b",
        r"\bHDR\b",
        r"\b4[kK]\b",
        r"\b8[kK]\b",
    ]
]

# ── Environmental context by tone ─────────────────────────────────
# Restrained, non-dramatic defaults when the transcript gives no
# specific location cues.

_TONE_ENVIRONMENTS: dict[str, str] = {
    "grief":      "muted interior space, soft diffused light, still air",
    "fear":       "enclosed space, low ambient light, shadows at edges",
    "despair":    "barren landscape, overcast, no horizon detail",
    "confusion":  "indistinct space, shifting perspective, soft blur",
    "survival":   "sparse terrain, dawn light, minimal shelter",
    "resilience": "open ground, steady natural light, upright forms",
    "reflection": "quiet room, window light, warm muted tones",
    "loss":       "empty space where something once was, faded edges",
    "neutral":    "plain setting, even natural light, no embellishment",
}

# ── Character presence templates ──────────────────────────────────

_CHARACTER_PRESENCE: dict[str, str] = {
    "grief":      "solitary silhouette, head bowed, still posture",
    "fear":       "figure in motion or crouched, abstracted form",
    "despair":    "seated or collapsed silhouette, weight visible",
    "confusion":  "figure turning or partially obscured",
    "survival":   "figure moving forward, carrying suggestion of burden",
    "resilience": "upright figure, facing forward, grounded stance",
    "reflection": "seated or standing figure, gaze directed inward",
    "loss":       "figure with empty hands or facing away",
    "neutral":    "standing figure, neutral posture",
}

# ── Era-specific visual vocabulary ────────────────────────────────
# Transcript keyword triggers → era label → architectural, clothing,
# and atmospheric details to inject into the visual concept.

_ERA_VISUAL_DETAILS: dict[str, str] = {
    "1940s europe": (
        "cobblestone streets, gas lamps, brick facades, wooden shutters, "
        "iron railings, bare trees, soot-stained walls"
    ),
    "concentration camp": (
        "wooden barracks, watchtower silhouette, barbed wire, grey sky, "
        "muddy ground, roll call square, concrete posts"
    ),
    "theresienstadt": (
        "fortified town walls, arched gateways, cramped courtyards, "
        "brick archways, narrow windows, makeshift stage"
    ),
    "post-war britain": (
        "brick row houses, school gates, red buses, grey skies, "
        "suburban gardens, terraced streets, wrought-iron fences"
    ),
    "pre-war central europe": (
        "ornate facades, tramlines, covered market halls, "
        "leafy boulevards, stucco buildings, iron balconies"
    ),
    "transport": (
        "cattle wagons on railway tracks, steam rising, dark sky, "
        "1940s European rail infrastructure, wooden freight cars"
    ),
    "liberation": (
        "open gates, barbed wire cut, distant figures on road, "
        "spring light, sparse belongings carried"
    ),
}

_ERA_KEYWORDS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:auschwitz|birkenau|treblinka|sobibor|majdanek|dachau|bergen[- ]?belsen)\b", re.I),
     "concentration camp"),
    (re.compile(r"\b(?:theresienstadt|terezin|therese(?:en)?)\b", re.I),
     "theresienstadt"),
    (re.compile(r"\b(?:transport|cattle\s*(?:car|track|wagon)|kettle\s*track)\b", re.I),
     "transport"),
    (re.compile(r"\b(?:liberat\w+|free(?:d|dom)|allies?\s+(?:came|arrived))\b", re.I),
     "liberation"),
    (re.compile(r"\b(?:england|britain|british|london|kilburn)\b", re.I),
     "post-war britain"),
    (re.compile(r"\b(?:ostrava|prague|czech|bohemia|moravia|vienna)\b", re.I),
     "pre-war central europe"),
    (re.compile(r"\b(?:194[0-5]|wartime|war\s+years?|during\s+the\s+war)\b", re.I),
     "1940s europe"),
]

# ── Symbolic object extraction ────────────────────────────────────
# Keyword → restrained symbolic representation.
# Only emitted when the keyword actually appears in the transcript.

_SYMBOL_MAP: dict[str, str] = {
    "suitcase":     "a single worn suitcase on a platform",
    "bread":        "a piece of bread on bare surface",
    "door":         "a closed heavy door, iron fittings",
    "window":       "light through a window, dust motes",
    "train":        "cattle wagons on railway tracks, steam rising, dark sky, 1940s European rail infrastructure",
    "tracks":       "parallel rail lines receding into grey horizon",
    "shoes":        "a pair of worn shoes, empty",
    "photograph":   "a faded photograph with curled edges",
    "photo":        "a faded photograph with curled edges",
    "letter":       "a folded letter, creased paper",
    "candle":       "a single candle, low flame, wax pooling",
    "book":         "an open book, yellowed pages",
    "key":          "a single iron key",
    "mirror":       "a dim mirror reflection, clouded glass",
    "bridge":       "a bridge in mist",
    "river":        "a still river, grey surface",
    "fence":        "barbed wire fence, wooden posts, grey sky beyond",
    "fire":         "embers glowing in ash, not flame",
    "tree":         "a bare tree, branches against overcast sky",
    "gate":         "an iron gate, heavy hinges",
    "wall":         "a plain wall, peeling plaster",
    "clock":        "a stopped clock, cracked face",
    "blanket":      "a thin folded blanket",
    "cup":          "a dented tin cup",
    "table":        "a bare wooden table, worn surface",
    "chair":        "an empty wooden chair",
    "star":         "a single star in dark sky",
    "road":         "an unpaved road stretching away through flat terrain",
    "field":        "an open field, grass or stubble, wide horizon",
    "smoke":        "distant haze rising, not fire",
    "flag":         "fabric hanging still on a pole",
    "hand":         "an open hand, palm up, lined skin",
    "hands":        "two hands clasped or still",
    "violin":       "a violin resting silent on dark cloth",
    "piano":        "piano keys, untouched, in dim room",
    "garden":       "a small garden, half-tended rows",
    "snow":         "snow on ground, quiet, footprints fading",
    "rain":         "rain on a window, streaked glass",
    "map":          "a worn map, creased at folds",
    "uniform":      "military fabric, folded, insignia absent",
    "doll":         "a simple cloth doll",
    "child":        "a small silhouette, child-height",
    "schoolhouse":  "a brick schoolhouse, 1940s architecture",
    "school":       "a brick schoolhouse, arched windows",
    "church":       "a church outline against grey sky",
    "synagogue":    "a synagogue outline, arched windows",
    "cemetery":     "headstones in rows, weathered stone",
    "grave":        "a single grave marker, simple",
    "forest":       "trees, dark and dense, no undergrowth",
    "mountain":     "a distant mountain ridge, muted tones",
    "boat":         "a small boat on still water",
    "harbor":       "a quiet harbor, rope and timber",
    "sewing":       "needle and thread on rough cloth",
    "market":       "an empty market stall, wooden crates",
    # Testimony-specific symbols
    "gas chamber":      "empty tiled room, low ceiling, single showerhead, drain in floor",
    "gas":              "empty tiled room, low ceiling, single showerhead",
    "selection":        "two diverging paths, figures in line, harsh overhead light",
    "bunk":             "wooden bunk beds stacked three high, thin blankets, rough timber",
    "bucket":           "a single metal bucket on bare floor",
    "barracks":         "long wooden barracks, narrow windows, bare interior",
    "watchtower":       "angular watchtower silhouette against grey sky",
    "roll call":        "figures standing in rows on muddy ground, dawn light",
    "cattle":           "wooden cattle wagon, sliding door half-open, dark interior",
    "showers":          "empty concrete room, overhead pipes, tiled walls",
    "shower":           "empty concrete room, overhead pipes, tiled walls",
    "chimney":          "brick chimney against overcast sky, faint haze",
    "wire":             "barbed wire strands, wooden posts receding",
    "transport":        "freight cars on rail siding, grey dawn, steam",
    "number":           "forearm, faded marking, weathered skin",
    "tattoo":           "forearm, faded ink marking",
    "soup":             "tin bowl, thin liquid, bare hands holding",
    "ration":           "small portion on tin plate, bare table",
    "liberation":       "open gate, barbed wire cut, light beyond",
    "displaced":        "figures on a road with bundled belongings",
    "requiem":          "musicians on makeshift stage, dim hall, sheet music",
    "music":            "instruments arranged on chairs, empty concert space",
    "nationalities":    "wooden board with handwritten columns, dark interior",
    "mother":           "two figures separating, reaching hands, path diverging",
    "mengele":          "figure at fork in path, pointing, harsh light from above",
    "potatoes":         "rough potatoes hidden in fabric, furtive gesture",
    "stockings":        "mended woolen stockings, 1940s clothing",
    "soul":             "light within silhouette, inner glow through dark form",
    "integrity":        "upright figure, unwavering, light behind",
    "survivor":         "figure walking forward on open road, dawn horizon",
    "children":         "small silhouettes clustered, classroom setting",
    "class":            "rows of small desks, chalkboard, group photograph on wall",
}

# ── Location cues ─────────────────────────────────────────────────

_LOCATION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:house|home|apartment|room|kitchen)\b", re.I),
     "domestic interior, simple furnishings"),
    (re.compile(r"\b(?:street|road|alley|path|sidewalk)\b", re.I),
     "outdoor path or road, quiet surroundings"),
    (re.compile(r"\b(?:forest|woods|trees)\b", re.I),
     "wooded area, filtered light through canopy"),
    (re.compile(r"\b(?:camp|barracks|fence|wire)\b", re.I),
     "sparse compound, angular structures, overcast"),
    (re.compile(r"\b(?:train|station|platform|tracks|rails)\b", re.I),
     "rail setting, parallel lines, industrial tone"),
    (re.compile(r"\b(?:school|classroom|teacher)\b", re.I),
     "classroom interior, rows of desks, chalkboard"),
    (re.compile(r"\b(?:field|farm|harvest|crop)\b", re.I),
     "open agricultural land, wide horizon"),
    (re.compile(r"\b(?:river|lake|water|shore|sea|ocean)\b", re.I),
     "waterside, reflective surface, horizon line"),
    (re.compile(r"\b(?:church|synagogue|temple|prayer)\b", re.I),
     "interior of worship space, arched light"),
    (re.compile(r"\b(?:city|town|building|square)\b", re.I),
     "urban setting, building outlines, paved ground"),
    (re.compile(r"\b(?:hospital|doctor|nurse|medicine)\b", re.I),
     "clinical interior, plain walls, institutional light"),
    (re.compile(r"\b(?:border|crossing|checkpoint)\b", re.I),
     "boundary line, open terrain on both sides"),
    (re.compile(r"\b(?:cellar|basement|underground|hiding)\b", re.I),
     "subterranean space, low ceiling, minimal light"),
]

# ── Composition hints by scene position ──────────────────────────

_COMPOSITION_HINTS: dict[str, str] = {
    "opening":    "wide establishing shot, camera at eye level, expansive framing",
    "peak":       "tight framing, shallow depth of field, close detail",
    "transition": "long shot, pulling away, diminishing figure in frame",
    "closing":    "extreme wide shot, figure small in landscape, open horizon",
    "default":    "medium shot, balanced framing, natural perspective",
}

# ── DALL-E style prefixes by tone ────────────────────────────────

_DALLE_STYLE_PREFIX: dict[str, str] = {
    "grief":      "Dark charcoal sketch on aged paper. Heavy shadows. Muted palette",
    "despair":    "Dark charcoal sketch on aged paper. Heavy shadows. Oppressive grey",
    "fear":       "Stark ink wash drawing. High contrast. Ominous shadows. Sharp edges",
    "resilience": "Warm watercolor with charcoal outlines. Morning light. Earth tones",
    "hope":       "Soft watercolor. Golden and amber tones. Gentle light breaking through",
    "survival":   "Gritty charcoal and burnt sienna wash. Harsh light. Textured",
    "neutral":    "Charcoal and graphite illustration. Documentary style. Even tones",
    "reflection": "Sepia-toned pencil drawing. Contemplative composition. Soft edges",
    "confusion":  "Loose ink wash with smudged charcoal. Hazy edges. Disorienting",
    "loss":       "Faded graphite on weathered paper. Washed out. Empty spaces",
}

# ── Negative prompts ─────────────────────────────────────────────

_NEGATIVE_PROMPT_BASE = (
    "no photorealistic faces, no photorealistic humans, no graphic violence, "
    "no gore, no modern technology, no text, no letters, no watermark, "
    "no anachronistic objects, no happy scenes when tone is grief, "
    "no explicit faces, no full frontal faces, no smiling faces"
)

_NEGATIVE_PROMPT_TONE: dict[str, str] = {
    "grief":      "no bright colors, no smiling, no warm palette, no joy",
    "fear":       "no calm scenery, no warm light, no serene atmosphere, no safety",
    "despair":    "no hopeful imagery, no bright sky, no vivid color, no warmth",
    "confusion":  "no sharp focus, no orderly composition, no clarity, no symmetry",
    "survival":   "no luxury, no comfort, no abundance, no ease",
    "resilience": "no darkness, no collapse, no defeat, no despair",
    "reflection": "no harsh light, no busy scene, no movement, no action",
    "loss":       "no fullness, no presence, no bright tones, no crowds",
    "neutral":    "",
    "hope":       "no darkness, no heavy shadows, no desolation",
}


# ── Visual mode detection patterns ────────────────────────────────

_ANIMATE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\b(?:walked|marched|ran|arrived|left|entered|crossed|traveled)\b",
        r"\b(?:train|transport|wagon|truck|boat|ship)\b",
        r"\b(?:camp|barracks|ghetto|village|town|city|forest|field|river)\b",
        r"\b(?:hiding|hid|cellar|attic|basement|underground)\b",
        r"\b(?:street|road|path|bridge|fence|gate|wall|border)\b",
        r"\b(?:building|house|school|church|synagogue|factory)\b",
        r"\b(?:snow|rain|fire|smoke|darkness|dawn|dusk|night)\b",
    ]
]

_FOOTAGE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bi\s+(?:felt|feel|was\s+(?:so|very|terribly))\b",
        r"\bi\s+(?:couldn't|could\s+not|can't|cannot)\b",
        r"\bi\s+(?:cried|wept|screamed|sobbed|trembled)\b",
        r"\b(?:terrified|horrified|devastated|heartbroken|shattered)\b",
        r"\b(?:silence|pause|quiet|still|moment)\b",
        r"\b(?:never\s+forget|always\s+remember|to\s+this\s+day)\b",
        r"\b(?:interviewer|question|asked\s+me|you\s+ask)\b",
    ]
]

_PHOTO_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\b(?:photograph|photo|picture|image|portrait)\b",
        r"\b(?:before\s+the\s+war|pre[- ]war|in\s+those\s+days)\b",
        r"\b(?:family\s+(?:photo|picture|portrait))\b",
        r"\b(?:this\s+(?:photo|picture|image)\s+(?:shows|is))\b",
        r"\b(?:album|frame|snapshot)\b",
    ]
]

_VISUAL_EVENT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\b(?:saw|watched|looked|noticed|observed)\b",
        r"\b(?:the\s+(?:sky|ground|horizon|landscape|room|building))\b",
        r"\b(?:there\s+(?:was|were|stood|lay))\b",
        r"\b(?:it\s+(?:was|looked|appeared|seemed))\b",
    ]
]

_EMOTIONAL_STATEMENT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bi\s+(?:felt|feel|knew|know|thought|think|believed|believe)\b",
        r"\b(?:my\s+heart|my\s+soul|my\s+spirit)\b",
        r"\b(?:pain|grief|sorrow|loss|longing|hope|faith)\b",
    ]
]

_FACTUAL_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\b(?:in\s+\d{4}|on\s+\w+\s+\d{1,2})\b",
        r"\b(?:the\s+(?:name|number|date|time|age))\b",
        r"\b(?:there\s+were\s+\d+|about\s+\d+|approximately)\b",
    ]
]


class VisualPlanner:
    """Generates restrained visual descriptions for testimony scenes."""

    def plan(
        self,
        *,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, Any]:
        """Produce a visual plan for every scene.

        Args:
            scenes: List of scene dicts (from FilmSpec or SceneStructurer).
                    Each must have at least ``scene_id``/``id`` and
                    ``narration``/``scene_summary``.
            transcript: Full raw transcript for grounding checks.

        Returns::

            {
                "visual_plans": [
                    {
                        "scene_id": "scene_01",
                        "visual_concept": "...",
                        "environmental_context": "...",
                        "character_presence": "...",
                        "symbolic_elements": ["..."],
                        "era_details": "...",
                        "composition_hint": "...",
                        "negative_prompt": "..."
                    },
                    ...
                ]
            }
        """
        plans: list[dict[str, Any]] = []
        n = len(scenes)

        for i, scene in enumerate(scenes):
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            text = (
                scene.get("narration", "")
                or scene.get("scene_summary", "")
                or ""
            )
            tone = scene.get("tone", scene.get("dominant_tone", "neutral"))
            position = self._scene_position_label(i, n)

            plan = self._plan_scene(scene_id, text, tone, transcript, position)
            plans.append(plan)

        logger.info(
            "VisualPlanner: planned %d scenes — avg symbols: %.1f",
            len(plans),
            sum(len(p["symbolic_elements"]) for p in plans) / max(len(plans), 1),
        )

        return {"visual_plans": plans}

    def plan_and_apply(
        self,
        *,
        spec: dict[str, Any],
        transcript: str,
        style_profile: dict[str, Any] | None = None,
        style_guide: Any | None = None,
    ) -> dict[str, Any]:
        """Plan visuals and write fields into each scene.

        Sets both ``visual_description`` (detailed text) and
        ``image_prompt`` (full DALL-E prompt with style) for each scene.
        Also tracks visual continuity for recurring elements.

        When *style_guide* (a ``StyleGuide`` instance) is provided, its
        style prefix, palette hex codes, and negative prompts are injected
        into every DALL-E prompt to enforce visual consistency.

        Returns the mutated ``spec``.
        """
        scenes = spec.get("scenes", [])
        result = self.plan(scenes=scenes, transcript=transcript)

        continuity = self._build_visual_continuity(scenes, transcript)
        spec["visual_continuity"] = continuity

        by_id = {p["scene_id"]: p for p in result["visual_plans"]}

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            plan = by_id.get(scene_id)
            if not plan:
                continue

            tone = scene.get("tone", scene.get("dominant_tone", "neutral"))

            vp = self._build_visual_plan(
                scene,
                environment=plan["environmental_context"],
                character=plan["character_presence"],
                symbols=plan["symbolic_elements"],
                era_details=plan["era_details"],
                composition=plan["composition_hint"],
                tone=tone,
                style_guide=style_guide,
            )

            narration = scene.get("narration", "")
            enriched_desc = self._inject_continuity(
                vp["visual_description"], narration, continuity,
            )
            enriched_prompt = self._inject_continuity(
                vp["image_prompt"], narration, continuity,
            )

            scene["visual_description"] = enriched_desc
            scene["image_prompt"] = enriched_prompt
            scene["visual_prompt"] = self._compose_prompt(plan)

            if plan.get("visual_mode"):
                scene["visual_mode"] = plan["visual_mode"]
            if plan.get("visual_weight") is not None:
                scene["visual_weight"] = plan["visual_weight"]

        has_video = any(
            s.get("scene_type") in ("talking_head", "composite")
            or s.get("video_clip_path")
            for s in scenes
        )

        if has_video:
            self._apply_visual_mode_to_scene_type(scenes)

        spec["visual_plan"] = result
        return spec

    @staticmethod
    def _apply_visual_mode_to_scene_type(
        scenes: list[dict[str, Any]],
    ) -> None:
        """Use visual_mode and visual_weight to refine scene_type assignments.

        Only applied when video footage is available. Rules:
          - High visual_weight (>=0.6) + has video → ``"composite"``
          - Low visual_weight (<0.3) + has video → ``"talking_head"``
          - visual_mode == ``"photo"`` → ``"photo"``
          - High visual_weight + no video → ``"animated"``

        Existing ``scene_type`` set by the editor engine or photo extractor
        takes precedence if already set to ``"photo"``.
        """
        for scene in scenes:
            existing_type = scene.get("scene_type", "animated")
            visual_mode = scene.get("visual_mode", "animated")
            visual_weight = scene.get("visual_weight", 0.5)

            if existing_type == "photo":
                continue

            if visual_mode == "photo":
                scene["scene_type"] = "photo"
                continue

            if visual_weight >= 0.6:
                scene["scene_type"] = "composite"
            elif visual_weight < 0.3:
                scene["scene_type"] = "talking_head"

    # ── Visual continuity ────────────────────────────────────────

    @staticmethod
    def _build_visual_continuity(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, dict[str, Any]]:
        """Track recurring visual elements across scenes.

        Returns a dict mapping element name to a canonical description
        and the list of scene indices where it appears.
        """
        element_scenes: dict[str, list[int]] = {}

        for i, scene in enumerate(scenes):
            text = (scene.get("narration", "") or "").lower()
            for keyword in _SYMBOL_MAP:
                if keyword in text:
                    element_scenes.setdefault(keyword, []).append(i)

        continuity: dict[str, dict[str, Any]] = {}
        for keyword, indices in element_scenes.items():
            if len(indices) >= 2:
                continuity[keyword] = {
                    "canonical_description": _SYMBOL_MAP[keyword],
                    "scenes": indices,
                }

        if continuity:
            logger.info(
                "Visual continuity: %d recurring elements tracked across scenes",
                len(continuity),
            )
        return continuity

    @staticmethod
    def _inject_continuity(
        prompt: str,
        narration: str,
        continuity: dict[str, dict[str, Any]],
    ) -> str:
        """Inject canonical descriptions for recurring elements into a prompt."""
        if not continuity:
            return prompt

        lower_narr = narration.lower()
        additions: list[str] = []
        for keyword, info in continuity.items():
            if keyword in lower_narr:
                canonical = info["canonical_description"]
                if canonical not in prompt:
                    additions.append(canonical)

        if additions:
            return prompt + ". " + ". ".join(additions[:3])
        return prompt

    # ── Per-scene planning ────────────────────────────────────────

    def _plan_scene(
        self,
        scene_id: str,
        text: str,
        tone: str,
        transcript: str,
        position: str = "default",
    ) -> dict[str, Any]:
        environment = self._resolve_environment(text, tone)
        character = self._resolve_character(text, tone)
        symbols = self._extract_symbols(text, transcript)
        era_details = self._detect_era(text, transcript)
        composition = _COMPOSITION_HINTS.get(position, _COMPOSITION_HINTS["default"])
        negative = self._build_negative_prompt(tone)

        concept = self._build_concept(text, tone, environment, symbols, era_details, composition)
        concept = self._enforce_restraint(concept)

        visual_weight = self._compute_visual_weight(text, tone, symbols)
        visual_mode = self._recommend_visual_mode(text, tone, visual_weight)

        return {
            "scene_id": scene_id,
            "visual_concept": concept,
            "environmental_context": environment,
            "character_presence": character,
            "symbolic_elements": symbols,
            "era_details": era_details,
            "composition_hint": composition,
            "negative_prompt": negative,
            "visual_mode": visual_mode,
            "visual_weight": visual_weight,
        }

    # ── Visual mode recommendation ────────────────────────────────

    @staticmethod
    def _recommend_visual_mode(
        text: str,
        tone: str,
        visual_weight: float,
    ) -> str:
        """Decide whether a scene benefits from animation, original footage, or photos.

        Decision rules:
          - **animated**: places, events, metaphorical/symbolic content,
            high visual_weight
          - **talking_head**: direct emotional statements, dialogue,
            silence/pausing, strong emotion
          - **photo**: references to photographs, pre-war family life

        Returns ``"animated"``, ``"talking_head"``, or ``"photo"``.
        """
        photo_score = sum(1 for p in _PHOTO_PATTERNS if p.search(text))
        if photo_score >= 2:
            return "photo"

        footage_score = sum(1 for p in _FOOTAGE_PATTERNS if p.search(text))
        animate_score = sum(1 for p in _ANIMATE_PATTERNS if p.search(text))

        if tone in ("grief", "despair", "fear") and footage_score >= 2:
            return "talking_head"

        if footage_score >= 3:
            return "talking_head"

        if animate_score >= 3:
            return "animated"

        if visual_weight >= 0.7:
            return "animated"

        if visual_weight <= 0.3:
            return "talking_head"

        if animate_score > footage_score:
            return "animated"
        if footage_score > animate_score:
            return "talking_head"

        return "animated"

    # ── Visual weight scoring ─────────────────────────────────────

    @staticmethod
    def _compute_visual_weight(
        text: str,
        tone: str,
        symbols: list[str],
    ) -> float:
        """Score how much a scene NEEDS visual illustration (0.0 - 1.0).

        - Visual event narration: high weight (~0.9)
        - Emotional statement: low weight (~0.2)
        - Factual recounting: medium weight (~0.5)
        - Silence/pause: very low weight (~0.1)
        """
        score = 0.5

        visual_event_hits = sum(1 for p in _VISUAL_EVENT_PATTERNS if p.search(text))
        animate_hits = sum(1 for p in _ANIMATE_PATTERNS if p.search(text))
        emotional_hits = sum(1 for p in _EMOTIONAL_STATEMENT_PATTERNS if p.search(text))
        factual_hits = sum(1 for p in _FACTUAL_PATTERNS if p.search(text))
        footage_hits = sum(1 for p in _FOOTAGE_PATTERNS if p.search(text))

        score += visual_event_hits * 0.10
        score += animate_hits * 0.08
        score += len(symbols) * 0.05

        score -= emotional_hits * 0.12
        score -= footage_hits * 0.08

        score += factual_hits * 0.03

        words = text.split()
        word_count = len(words)
        if word_count < 10:
            score -= 0.3

        if tone in ("reflection", "loss"):
            score -= 0.05
        if tone in ("survival", "fear"):
            score += 0.05

        return round(max(0.0, min(1.0, score)), 3)

    # ── Environment resolution ────────────────────────────────────

    @staticmethod
    def _resolve_environment(text: str, tone: str) -> str:
        """Derive environment from transcript cues, fall back to tone default."""
        for pattern, description in _LOCATION_PATTERNS:
            if pattern.search(text):
                return description

        return _TONE_ENVIRONMENTS.get(tone, _TONE_ENVIRONMENTS["neutral"])

    # ── Character presence ────────────────────────────────────────

    @staticmethod
    def _resolve_character(text: str, tone: str) -> str:
        """Determine character presence/posture from tone and cues."""
        lower = text.lower()

        if re.search(r"\b(?:we|us|our|together|family|group)\b", lower):
            base = _CHARACTER_PRESENCE.get(tone, _CHARACTER_PRESENCE["neutral"])
            return base.replace("solitary ", "").replace("figure", "figures (small group)")

        if re.search(r"\b(?:alone|myself|only one|solitary)\b", lower):
            return _CHARACTER_PRESENCE.get(tone, _CHARACTER_PRESENCE["neutral"])

        return _CHARACTER_PRESENCE.get(tone, _CHARACTER_PRESENCE["neutral"])

    # ── Symbol extraction ─────────────────────────────────────────

    @staticmethod
    def _extract_symbols(text: str, transcript: str) -> list[str]:
        """Extract symbolic elements grounded in the transcript.

        Only includes symbols whose trigger keyword appears in both
        the scene text AND the full transcript.
        """
        lower_text = text.lower()
        lower_tx = transcript.lower()
        symbols: list[str] = []

        for keyword, representation in _SYMBOL_MAP.items():
            if keyword in lower_text and keyword in lower_tx:
                if representation not in symbols:
                    symbols.append(representation)

        return symbols[:5]

    # ── Era detection ────────────────────────────────────────────

    @staticmethod
    def _detect_era(text: str, transcript: str) -> str:
        """Detect era-specific visual details from text and transcript cues.

        Checks scene text first, then falls back to full transcript for
        broader era context.
        """
        combined = text + " " + transcript
        matched_eras: list[str] = []

        for pattern, era_label in _ERA_KEYWORDS:
            if pattern.search(text):
                if era_label not in matched_eras:
                    matched_eras.append(era_label)
            elif pattern.search(combined):
                if era_label not in matched_eras:
                    matched_eras.append(era_label)

        if not matched_eras:
            return ""

        details_parts = []
        for era in matched_eras[:2]:
            detail = _ERA_VISUAL_DETAILS.get(era, "")
            if detail:
                details_parts.append(detail)

        return "; ".join(details_parts)

    # ── Position label ────────────────────────────────────────────

    @staticmethod
    def _scene_position_label(index: int, total: int) -> str:
        """Map a scene index to a composition position label."""
        if total <= 0:
            return "default"
        frac = index / total
        if frac < 0.15:
            return "opening"
        if frac > 0.85:
            return "closing"

        tone_peak_zone = 0.55 <= frac <= 0.75
        if tone_peak_zone:
            return "peak"

        is_transition = index > 0 and frac > 0.15
        if is_transition and (0.40 <= frac <= 0.55):
            return "transition"

        return "default"

    # ── Negative prompt builder ───────────────────────────────────

    @staticmethod
    def _build_negative_prompt(tone: str) -> str:
        """Build a negative prompt combining base restrictions with tone-specific ones."""
        tone_extra = _NEGATIVE_PROMPT_TONE.get(tone, "")
        if tone_extra:
            return f"{_NEGATIVE_PROMPT_BASE}, {tone_extra}"
        return _NEGATIVE_PROMPT_BASE

    # ── Concept building ──────────────────────────────────────────

    @staticmethod
    def _build_concept(
        text: str,
        tone: str,
        environment: str,
        symbols: list[str],
        era_details: str = "",
        composition: str = "",
    ) -> str:
        """Compose a restrained visual concept string."""
        parts: list[str] = []

        if composition:
            parts.append(f"{composition}.")

        parts.append(f"Restrained illustration, {environment}.")

        if era_details:
            parts.append(f"Era details: {era_details}.")

        character = _CHARACTER_PRESENCE.get(tone, _CHARACTER_PRESENCE["neutral"])
        parts.append(f"{character.capitalize()}.")

        if symbols:
            sym_str = "; ".join(symbols[:3])
            parts.append(f"Present: {sym_str}.")

        parts.append("No photorealism. No graphic content. Illustrative only.")

        return " ".join(parts)

    @staticmethod
    def _build_visual_plan(
        scene: dict[str, Any],
        *,
        environment: str = "",
        character: str = "",
        symbols: list[str] | None = None,
        era_details: str = "",
        composition: str = "",
        tone: str = "",
        style_guide: Any | None = None,
    ) -> dict[str, str]:
        """Build DALL-E-optimized visual description and image prompt.

        Template: ``{style_prefix}. {composition}. {subject}. {atmosphere}. {era_details}.``

        When *style_guide* is provided, the guide's style prefix, palette,
        and negative prompt override the default tone-based prefix to
        enforce cross-scene consistency.

        Returns a dict with ``visual_description`` and ``image_prompt``.
        """
        if not tone:
            tone = scene.get("tone", scene.get("dominant_tone", "neutral"))

        if style_guide is not None:
            style_prefix = style_guide.to_style_prefix()
            negative_suffix = style_guide.to_negative_prompt()
        else:
            style_prefix = _DALLE_STYLE_PREFIX.get(tone, _DALLE_STYLE_PREFIX["neutral"])
            negative_suffix = "No text. No recognizable faces. Illustrative only"

        text = scene.get("narration", "") or scene.get("scene_summary", "")

        if not composition:
            has_people = bool(re.search(r"\b(?:we|they|people|children|family|mother|father)\b", text, re.I))
            has_objects = bool(re.search(r"\b(?:suitcase|train|door|window|table|chair)\b", text, re.I))
            if has_objects and not has_people:
                composition = "Close view of objects and details"
            elif has_people:
                composition = "Small figures seen from behind, no faces visible"
            else:
                composition = "Wide establishing view"

        subject_parts = []
        if environment:
            subject_parts.append(environment)
        if character:
            subject_parts.append(character)
        if symbols:
            subject_parts.extend(symbols[:3])
        subject = ". ".join(subject_parts) if subject_parts else "empty scene, traces of life"

        atmosphere = _TONE_ENVIRONMENTS.get(tone, _TONE_ENVIRONMENTS["neutral"])

        era_str = era_details if era_details else ""

        description_parts = [p for p in [
            composition,
            subject,
            atmosphere,
        ] if p]
        visual_description = ". ".join(description_parts)

        prompt_parts = [p for p in [
            style_prefix,
            composition,
            subject,
            atmosphere,
            era_str,
            negative_suffix,
        ] if p]
        image_prompt = ". ".join(prompt_parts)

        return {
            "visual_description": visual_description,
            "image_prompt": image_prompt,
        }

    # ── Restraint enforcement ─────────────────────────────────────

    @staticmethod
    def _enforce_restraint(concept: str) -> str:
        """Strip any accidentally included forbidden content."""
        cleaned = concept
        for pattern in _FORBIDDEN_PATTERNS:
            cleaned = pattern.sub("", cleaned)

        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        return cleaned

    # ── Prompt composition ────────────────────────────────────────

    @staticmethod
    def _compose_prompt(plan: dict[str, Any]) -> str:
        """Turn a visual plan into a single visual_prompt string."""
        parts: list[str] = []

        parts.append(plan["visual_concept"])

        if plan["environmental_context"] not in plan["visual_concept"]:
            parts.append(f"Setting: {plan['environmental_context']}.")

        if plan["character_presence"]:
            parts.append(f"Figure: {plan['character_presence']}.")

        negative = plan.get("negative_prompt", "")
        if negative:
            parts.append(f"Negative: {negative}.")

        return " ".join(parts)

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate visual plan output. Returns list of issues (empty = ok)."""
        issues: list[str] = []
        plans = result.get("visual_plans", [])

        if not plans:
            issues.append("NO_PLANS: visual planner produced zero plans")
            return issues

        for plan in plans:
            sid = plan.get("scene_id", "unknown")

            concept = plan.get("visual_concept", "")
            if not concept:
                issues.append(f"EMPTY_CONCEPT: {sid} has no visual concept")
                continue

            for pattern in _FORBIDDEN_PATTERNS:
                match = pattern.search(concept)
                if match:
                    issues.append(
                        f"FORBIDDEN_CONTENT: {sid} contains "
                        f"'{match.group()}' in visual concept"
                    )

            env = plan.get("environmental_context", "")
            if not env:
                issues.append(f"NO_ENVIRONMENT: {sid} has no environmental context")

            if not plan.get("character_presence"):
                issues.append(f"NO_CHARACTER: {sid} has no character presence")

            symbols = plan.get("symbolic_elements", [])
            if len(symbols) > 5:
                issues.append(
                    f"TOO_MANY_SYMBOLS: {sid} has {len(symbols)} "
                    f"symbols (max 5)"
                )

        return issues
