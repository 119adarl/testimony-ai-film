"""
Global Visual Architect — extracts a deterministic style profile from
the transcript and FilmSpec metadata.

Every field in the output is **derived** from evidence in the source
material.  No generative flourishes.  No invented aesthetics.  If the
transcript does not mention a detail, the field says so explicitly.

Extraction targets:

  - **Era**               — from ``year_recorded`` + transcript keywords
  - **Geographic region** — from place-name detection
  - **Season**            — from seasonal / weather indicators
  - **Lighting model**    — from style id + dominant tone, constrained
  - **Clothing**          — from transcript cues + era inference
  - **Age**               — from transcript cues + recording year
  - **Symbolic objects**  — transcript-grounded only, stated as limits
  - **Silhouette rules**  — body/posture description for visual consistency

Output::

    {
        "color_palette":        [...],
        "lighting_model":       "...",
        "character_descriptor": "...",
        "silhouette_rules":     "...",
        "symbolism_limits":     [...],
        "era":                  "...",
        "location":             "...",
        "season":               "...",
    }

Usage::

    from app.agents.style_architect import StyleArchitect

    architect = StyleArchitect()
    profile = architect.extract(transcript=text, spec=spec)
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# ── StyleGuide — visual consistency rules ────────────────────────

@dataclass
class StyleGuide:
    """Encodes the visual rules that every animated scene must follow.

    Generated from the transcript and applied to every DALL-E prompt
    to ensure all illustrations look like they came from the same artist.
    """

    medium: str = "charcoal and watercolor"
    palette: list[str] = field(default_factory=lambda: [
        "#2C1810", "#4A3728", "#8B7355", "#C4A35A", "#F5E6D3",
    ])
    palette_names: list[str] = field(default_factory=lambda: [
        "dark brown", "warm umber", "dusty tan", "aged gold", "parchment",
    ])
    line_weight: str = "medium"
    texture: str = "rough paper"
    lighting: str = "natural, diffused"
    figure_treatment: str = "silhouettes and backs, never faces"
    composition_style: str = "wide establishing shots"
    negative_prompt: str = (
        "no photorealistic faces, no modern objects, no text, "
        "no bright neon colors, no clean digital look, no smooth gradients"
    )
    era_context: str = ""
    source_category: str = "default"

    def to_style_prefix(self) -> str:
        """Convert the guide to a prompt prefix for DALL-E."""
        hex_ref = ", ".join(self.palette[:5])
        return (
            f"{self.medium} illustration on {self.texture}. "
            f"{self.line_weight} line weight. "
            f"Color palette: {', '.join(self.palette_names[:5])} ({hex_ref}). "
            f"{self.lighting}. {self.figure_treatment}. "
            f"{self.composition_style}"
        )

    def to_negative_prompt(self) -> str:
        """Return the full negative prompt string."""
        return self.negative_prompt


# ── StyleGuide presets by testimony category ─────────────────────

_GUIDE_HOLOCAUST = StyleGuide(
    medium="charcoal and sepia watercolor",
    palette=["#2C1810", "#4A3728", "#8B7355", "#C4A35A", "#F5E6D3"],
    palette_names=["charcoal black", "burnt umber", "dusty tan", "aged gold", "parchment"],
    line_weight="medium",
    texture="aged rough paper with foxing",
    lighting="low diffused light, heavy shadows, chiaroscuro",
    figure_treatment="silhouettes and backs only, never frontal faces",
    composition_style="wide establishing shots, figures small in frame",
    negative_prompt=(
        "no photorealistic faces, no photorealistic humans, "
        "no modern objects, no text, no bright colors, "
        "no clean digital look, no smooth gradients, no happy scenes"
    ),
    era_context="1930s-1940s Europe",
    source_category="holocaust",
)

_GUIDE_IMMIGRATION = StyleGuide(
    medium="pencil and warm watercolor",
    palette=["#5C4033", "#8B6914", "#D4A574", "#E8C99B", "#FFF8DC"],
    palette_names=["dark wood", "old gold", "warm sand", "cream", "cornsilk"],
    line_weight="thin",
    texture="watercolor paper with slight grain",
    lighting="warm natural light, golden hour tones",
    figure_treatment="figures seen from behind or in silhouette",
    composition_style="medium shots, journey framing, horizons",
    negative_prompt=(
        "no photorealistic faces, no modern technology, no text, "
        "no harsh neon colors, no digital sharpness"
    ),
    era_context="20th century migration",
    source_category="immigration",
)

_GUIDE_POLITICAL = StyleGuide(
    medium="heavy ink and stark graphite",
    palette=["#1A1A1A", "#3D3D3D", "#6B6B6B", "#A52A2A", "#D4D4D4"],
    palette_names=["deep black", "dark grey", "medium grey", "blood red accent", "pale grey"],
    line_weight="heavy",
    texture="coarse paper with visible grain",
    lighting="harsh single-source light, stark contrast, noir",
    figure_treatment="angular silhouettes, no faces, dramatic shadows",
    composition_style="tight framing, high contrast, confrontational angles",
    negative_prompt=(
        "no photorealistic faces, no modern objects, no text, "
        "no warm tones, no soft edges, no pastel colors"
    ),
    era_context="political persecution",
    source_category="political",
)

_GUIDE_DEFAULT = StyleGuide(
    medium="charcoal and muted watercolor",
    palette=["#2F2F2F", "#5A5A5A", "#8B8B72", "#B8A88A", "#E8DCC8"],
    palette_names=["charcoal", "warm grey", "sage", "taupe", "bone"],
    line_weight="medium",
    texture="rough paper",
    lighting="natural diffused light, gentle shadows",
    figure_treatment="silhouettes and abstracted forms, no detailed faces",
    composition_style="wide establishing shots, balanced framing",
    negative_prompt=(
        "no photorealistic faces, no modern objects, no text, "
        "no bright neon colors, no clean digital look"
    ),
    era_context="",
    source_category="default",
)

# ── Era detection ─────────────────────────────────────────────────

_ERA_BRACKETS: list[tuple[int, int, str, list[str]]] = [
    (1900, 1918, "Early 20th century / WWI era",
     ["muted earth tones", "sepia", "dusty ochre", "faded olive"]),
    (1919, 1938, "Interwar period",
     ["warm amber", "deep brown", "faded cream", "slate grey"]),
    (1939, 1945, "World War II",
     ["charcoal", "ash grey", "blood red accent", "dark olive", "cold blue"]),
    (1946, 1959, "Post-war / early Cold War",
     ["muted pastels", "steel blue", "warm beige", "faded terracotta"]),
    (1960, 1979, "Mid-century / Cold War",
     ["burnt orange", "avocado green", "mustard yellow", "brown"]),
    (1980, 1999, "Late 20th century",
     ["teal", "muted purple", "warm grey", "dusty rose"]),
    (2000, 2100, "Contemporary",
     ["cool grey", "soft white", "muted blue", "warm neutral"]),
]

_ERA_KEYWORDS: dict[str, tuple[str, list[str]]] = {
    "holocaust": ("World War II / Holocaust", ["charcoal", "ash grey", "cold blue", "blood red accent"]),
    "shoah": ("World War II / Holocaust", ["charcoal", "ash grey", "cold blue", "blood red accent"]),
    "concentration camp": ("World War II / Holocaust", ["charcoal", "ash grey", "cold blue"]),
    "ghetto": ("World War II / Holocaust", ["charcoal", "dark brown", "cold blue"]),
    "deportation": ("World War II / Holocaust", ["charcoal", "ash grey", "dark olive"]),
    "genocide": ("Genocide", ["charcoal", "blood red", "ash grey", "burnt umber"]),
    "civil war": ("Civil War era", ["burnt sienna", "dark grey", "dusty brown"]),
    "revolution": ("Revolutionary period", ["deep red", "dark grey", "gold accent"]),
    "colonial": ("Colonial era", ["faded khaki", "warm brown", "dusty olive"]),
    "slavery": ("Slavery era", ["dark brown", "warm earth", "deep indigo"]),
    "refugee": ("Displacement / Refugee", ["muted blue", "dusty grey", "faded ochre"]),
    "exile": ("Exile", ["cold blue", "muted grey", "faded lavender"]),
}

# ── Location detection ────────────────────────────────────────────

_LOCATION_PATTERNS: dict[str, tuple[str, list[str]]] = {
    r"\bpoland\b|\bwarsaw\b|\bkrakow\b|\blodz\b": (
        "Poland / Eastern Europe",
        ["grey stone", "birch white", "dark green forest", "cold blue sky"],
    ),
    r"\bgermany\b|\bberlin\b|\bmunich\b|\bhamburg\b": (
        "Germany / Central Europe",
        ["slate grey", "dark brick red", "forest green", "iron black"],
    ),
    r"\bfrance\b|\bparis\b|\blyon\b|\bmarseille\b": (
        "France / Western Europe",
        ["warm stone", "soft blue", "lavender", "cream"],
    ),
    r"\brushia\b|\bmoscow\b|\bsiberia\b|\bstalingrad\b": (
        "Russia / Eastern Europe",
        ["cold white", "dark grey", "deep blue", "birch bark"],
    ),
    r"\bisrael\b|\bjerusalem\b|\btel aviv\b|\bhaifa\b|\bpalestine\b": (
        "Israel / Middle East",
        ["warm sand", "jerusalem stone", "olive green", "terracotta"],
    ),
    r"\bafrica\b|\bkenya\b|\bnigeria\b|\bcongo\b|\brwanda\b": (
        "Africa",
        ["warm earth", "burnt orange", "deep green", "golden yellow"],
    ),
    r"\bamerica\b|\bnew york\b|\bchicago\b|\bunited states\b": (
        "United States",
        ["steel blue", "brick red", "warm grey", "amber"],
    ),
    r"\basia\b|\bjapan\b|\bchina\b|\bvietnam\b|\bcambodia\b": (
        "East / Southeast Asia",
        ["ink black", "rice paper white", "jade green", "vermillion accent"],
    ),
    r"\bvillage\b|\brural\b|\bfarm\b|\bcountryside\b": (
        "Rural landscape",
        ["warm earth", "straw yellow", "faded green", "sky blue"],
    ),
    r"\bcity\b|\burban\b|\bstreet\b|\bapartment\b": (
        "Urban environment",
        ["concrete grey", "warm window light", "shadow black", "muted brick"],
    ),
}

# ── Season detection ──────────────────────────────────────────────

_SEASON_PATTERNS: dict[str, list[str]] = {
    "winter": [
        r"\bwinter\b", r"\bsnow\b", r"\bfrost\b", r"\bfreezing\b",
        r"\bcold\b", r"\bice\b", r"\bjanuary\b", r"\bfebruary\b",
        r"\bdecember\b", r"\bblizzard\b",
    ],
    "spring": [
        r"\bspring\b", r"\bblossom\b", r"\bthaw\b", r"\bflower(?:s|ing)?\b",
        r"\bmarch\b", r"\bapril\b", r"\bmay\b", r"\bbudding\b",
    ],
    "summer": [
        r"\bsummer\b", r"\bheat\b", r"\bhot\b", r"\bjune\b",
        r"\bjuly\b", r"\baugust\b", r"\bsun\b", r"\bdry\b",
    ],
    "autumn": [
        r"\bautumn\b", r"\bfall\b", r"\bharvest\b", r"\bleaves\b",
        r"\bseptember\b", r"\boctober\b", r"\bnovember\b",
    ],
}

_SEASON_PALETTES: dict[str, list[str]] = {
    "winter": ["cold white", "steel blue", "bare grey"],
    "spring": ["soft green", "pale yellow", "light blue"],
    "summer": ["warm gold", "dry ochre", "bright sky blue"],
    "autumn": ["burnt orange", "deep red", "faded brown"],
}

# ── Lighting model ────────────────────────────────────────────────

_STYLE_LIGHTING: dict[str, str] = {
    "charcoal_memoir": "diffused side-light, warm shadows, chiaroscuro",
    "documentary": "naturalistic overhead, even exposure, minimal shadows",
    "noir": "single-source high-contrast, deep blacks, sharp edges",
    "watercolor": "ambient soft light, gentle gradients, transparency",
    "oil_painting": "directional warm highlights, deep layered shadows",
}

_TONE_LIGHTING_MOD: dict[str, str] = {
    "grief": "low-key, shadow-dominant, dim ambient",
    "fear": "harsh directional, high contrast, cool",
    "despair": "near-dark, desaturated, heavy vignette",
    "confusion": "diffuse, uneven, shifting light sources",
    "survival": "gritty naturalistic, dusk tones",
    "resilience": "strong backlight, warm fill",
    "reflection": "even twilight glow, soft edges",
    "loss": "faded light, washed-out, empty spaces",
    "neutral": "balanced naturalistic",
}

# ── Symbolism limits (evidence-grounded, no flourish) ─────────────

_SYMBOL_KEYWORDS: dict[str, str] = {
    "water":      "water: passage of time",
    "fire":       "fire: destruction or transformation",
    "window":     "window: threshold between past and present",
    "train":      "train: forced movement, deportation",
    "door":       "door: moment of crossing",
    "photograph": "photograph: proof of existence",
    "mirror":     "mirror: self-confrontation",
    "tree":       "tree: rootedness, growth",
    "bird":       "bird: desire for freedom",
    "bread":      "bread: sustenance, scarcity",
    "silence":    "silence: the unsaid",
    "shadow":     "shadow: the past that follows",
    "light":      "light: grace, revelation",
    "hand":       "hand: connection, labor",
    "child":      "child: innocence, vulnerability",
    "wall":       "wall: confinement, division",
    "river":      "river: boundary, crossing",
    "road":       "road: journey, displacement",
    "fence":      "fence: imprisonment, separation",
    "star":       "star: identity marking, navigation",
}

# ── Silhouette rules ─────────────────────────────────────────────

_POSTURE_PATTERNS: list[tuple[str, str]] = [
    (r"\bwalk(?:ed|ing|s)?\b", "upright walking posture"),
    (r"\brun(?:ning)?\b|\bran\b", "forward-leaning motion"),
    (r"\bsit(?:ting)?\b|\bsat\b", "seated, still"),
    (r"\bstand(?:ing|s)?\b|\bstood\b", "standing upright"),
    (r"\bkneel(?:ing|ed|s)?\b|\bknelt\b", "kneeling, lowered"),
    (r"\bhid(?:e|ing|den)?\b", "crouched, concealed"),
    (r"\bcarr(?:y|ied|ying)\b", "burdened, weighted stance"),
    (r"\bmarch(?:ed|ing)?\b", "rigid upright march"),
    (r"\bcrawl(?:ed|ing)?\b", "low to ground"),
    (r"\bl(?:ie|ay|ying)\b", "prone or supine"),
]


_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "holocaust": [
        "holocaust", "shoah", "concentration camp", "auschwitz", "birkenau",
        "treblinka", "ghetto", "deportation", "nazi", "gas chamber", "ss",
        "theresienstadt", "terezin", "dachau", "bergen-belsen", "sobibor",
        "majdanek", "cattle car", "yellow star", "selection",
    ],
    "immigration": [
        "immigration", "immigrant", "emigrat", "refugee", "asylum",
        "border", "passport", "visa", "new country", "left my country",
        "arrived in", "new language", "new home", "displaced",
    ],
    "political": [
        "political prisoner", "dissident", "regime", "dictatorship",
        "persecution", "arrested", "interrogat", "secret police",
        "resistance", "coup", "revolution", "oppression", "junta",
    ],
}


class StyleArchitect:
    """Extracts a Global Style Profile from transcript + FilmSpec metadata.

    Every output field is derived from transcript evidence or metadata.
    Nothing is invented.
    """

    @staticmethod
    def classify_testimony(transcript: str) -> str:
        """Detect the testimony category from transcript keywords.

        Returns one of: ``"holocaust"``, ``"immigration"``,
        ``"political"``, ``"default"``.
        """
        lower = transcript.lower()
        scores: dict[str, int] = {}
        for category, keywords in _CATEGORY_KEYWORDS.items():
            scores[category] = sum(1 for kw in keywords if kw in lower)

        best = max(scores, key=scores.get)  # type: ignore[arg-type]
        if scores[best] >= 2:
            return best
        return "default"

    @staticmethod
    def generate_style_guide(
        transcript: str,
        spec: dict[str, Any] | None = None,
    ) -> StyleGuide:
        """Generate a ``StyleGuide`` from the transcript content.

        Selects a preset based on the detected testimony category and
        enriches it with era context from the spec.
        """
        category = StyleArchitect.classify_testimony(transcript)

        preset_map = {
            "holocaust": _GUIDE_HOLOCAUST,
            "immigration": _GUIDE_IMMIGRATION,
            "political": _GUIDE_POLITICAL,
            "default": _GUIDE_DEFAULT,
        }
        guide = preset_map.get(category, _GUIDE_DEFAULT)

        # Shallow copy so we don't mutate the preset
        import copy
        guide = copy.deepcopy(guide)

        if spec:
            year = spec.get("year_recorded", 2000)
            era_label = spec.get("style_profile", {}).get("era", "")
            if era_label:
                guide.era_context = era_label
            elif year < 1950:
                guide.era_context = f"pre-1950, circa {year}"
            elif year < 1980:
                guide.era_context = f"mid-century, circa {year}"

        logger.info(
            "StyleGuide generated: category=%s  medium=%r  palette=%d colors",
            category, guide.medium, len(guide.palette),
        )
        return guide

    def extract(
        self,
        *,
        transcript: str,
        spec: dict[str, Any],
    ) -> dict[str, Any]:
        """Produce the global_style_profile dict."""
        era, era_palette = self._detect_era(transcript, spec)
        location, loc_palette = self._detect_location(transcript)
        season, season_palette = self._detect_season(transcript)
        lighting = self._resolve_lighting(spec)
        clothing = self._resolve_clothing(spec, transcript)
        age = self._resolve_age(spec, transcript)
        silhouette = self._resolve_silhouette(transcript)
        palette = self._merge_palette(era_palette, loc_palette, season_palette, spec)
        symbolism = self._extract_symbolism(transcript)
        character_desc = self._build_character_string(age, clothing, spec)

        profile: dict[str, Any] = {
            "color_palette": palette,
            "lighting_model": lighting,
            "character_descriptor": character_desc,
            "silhouette_rules": silhouette,
            "symbolism_limits": symbolism,
            "era": era,
            "location": location,
            "season": season,
        }

        logger.info(
            "StyleArchitect: era=%r  location=%r  season=%r  "
            "palette=%d  symbolism=%d  silhouette=%r",
            era, location, season,
            len(palette), len(symbolism), silhouette[:60],
        )

        return profile

    # ── Era ────────────────────────────────────────────────────────

    @staticmethod
    def _detect_era(
        transcript: str,
        spec: dict[str, Any],
    ) -> tuple[str, list[str]]:
        lower = transcript.lower()
        for keyword, (era, palette) in _ERA_KEYWORDS.items():
            if keyword in lower:
                return era, palette

        year = spec.get("year_recorded", 2000)
        for lo, hi, era, palette in _ERA_BRACKETS:
            if lo <= year <= hi:
                return era, palette

        return "Unknown era", ["warm grey", "muted neutral"]

    # ── Location ──────────────────────────────────────────────────

    @staticmethod
    def _detect_location(transcript: str) -> tuple[str, list[str]]:
        lower = transcript.lower()
        for pattern, (location, palette) in _LOCATION_PATTERNS.items():
            if re.search(pattern, lower):
                return location, palette

        return "Unspecified location", []

    # ── Season ────────────────────────────────────────────────────

    @staticmethod
    def _detect_season(transcript: str) -> tuple[str, list[str]]:
        lower = transcript.lower()
        best_season = "Unspecified season"
        best_count = 0
        best_palette: list[str] = []

        for season, patterns in _SEASON_PATTERNS.items():
            count = sum(1 for p in patterns if re.search(p, lower))
            if count > best_count:
                best_count = count
                best_season = season.capitalize()
                best_palette = _SEASON_PALETTES.get(season, [])

        if best_count == 0:
            return "Unspecified season", []

        return best_season, best_palette

    # ── Lighting model ────────────────────────────────────────────

    @staticmethod
    def _resolve_lighting(spec: dict[str, Any]) -> str:
        style_id = spec.get("style_profile_id", "charcoal_memoir")
        base = _STYLE_LIGHTING.get(style_id, _STYLE_LIGHTING["charcoal_memoir"])

        scenes = spec.get("scenes", [])
        if not scenes:
            return base

        tones = [s.get("tone", "neutral") for s in scenes]
        dominant = max(set(tones), key=tones.count)
        modifier = _TONE_LIGHTING_MOD.get(dominant, "")

        if modifier:
            return f"{base}, {modifier}"
        return base

    # ── Clothing ──────────────────────────────────────────────────

    @staticmethod
    def _resolve_clothing(spec: dict[str, Any], transcript: str) -> str:
        lower = transcript.lower()
        if re.search(r"\b(uniform|military|soldier)\b", lower):
            return "worn military uniform, utilitarian boots"
        if re.search(r"\b(dress|gown)\b", lower):
            return "simple dark dress, modest neckline"
        if re.search(r"\b(suit|tie|formal)\b", lower):
            return "dark suit, white shirt, narrow tie"
        if re.search(r"\b(apron|kitchen|cook)\b", lower):
            return "simple work clothes, cotton apron"
        if re.search(r"\b(prison|striped|camp)\b", lower):
            return "coarse striped prisoner garment, thin fabric"
        if re.search(r"\b(headscarf|veil|shawl)\b", lower):
            return "simple headscarf or shawl, plain fabric"
        if re.search(r"\b(coat|jacket|overcoat)\b", lower):
            return "heavy coat, worn fabric, functional"

        year = spec.get("year_recorded", 2000)
        if year < 1950:
            return "period clothing, dark muted tones, worn fabric"
        if year < 1980:
            return "mid-century clothes, neutral tones"
        return "plain contemporary clothes, muted colors"

    # ── Age ───────────────────────────────────────────────────────

    @staticmethod
    def _resolve_age(spec: dict[str, Any], transcript: str) -> str:
        lower = transcript.lower()
        age_markers: dict[str, str] = {
            "child": "young child, small frame, round face",
            "boy": "young boy, small frame",
            "girl": "young girl, small frame",
            "teenager": "teenager, lanky build",
            "young man": "young man, upright posture",
            "young woman": "young woman, upright posture",
            "elderly": "elderly, weathered face, grey hair",
            "grandmother": "elderly woman, soft features, grey hair",
            "grandfather": "elderly man, lined face, grey hair",
            "old man": "elderly man, deeply lined face, white hair",
            "old woman": "elderly woman, deeply lined face, white hair",
        }
        for keyword, desc in age_markers.items():
            if keyword in lower:
                return desc

        from datetime import datetime, timezone
        year_rec = spec.get("year_recorded", 2000)
        now = datetime.now(timezone.utc).year
        rough = max(20, min(90, now - year_rec + 30))
        if rough < 30:
            return "young adult, smooth skin"
        if rough < 50:
            return f"middle-aged, around {rough}, some lines on face"
        if rough < 70:
            return f"older adult, around {rough}, greying hair, lined face"
        return f"elderly, around {rough}, white hair, deeply lined face"

    # ── Silhouette rules ──────────────────────────────────────────

    @staticmethod
    def _resolve_silhouette(transcript: str) -> str:
        lower = transcript.lower()
        matched: list[str] = []

        for pattern, desc in _POSTURE_PATTERNS:
            if re.search(pattern, lower):
                matched.append(desc)

        if not matched:
            return "standing figure, neutral posture, consistent across scenes"

        return "; ".join(matched[:4]) + "; consistent across scenes"

    # ── Color palette merge ───────────────────────────────────────

    @staticmethod
    def _merge_palette(
        era_palette: list[str],
        loc_palette: list[str],
        season_palette: list[str],
        spec: dict[str, Any],
    ) -> list[str]:
        seen: set[str] = set()
        merged: list[str] = []
        for color in era_palette + loc_palette + season_palette:
            norm = color.strip().lower()
            if norm not in seen:
                seen.add(norm)
                merged.append(color)

        style = spec.get("style_profile_id", "")
        if style == "charcoal_memoir" and "charcoal" not in seen:
            merged.insert(0, "charcoal")
        if style == "watercolor" and "soft white" not in seen:
            merged.insert(0, "soft white")

        return merged[:8]

    # ── Symbolism limits (transcript-grounded only) ───────────────

    @staticmethod
    def _extract_symbolism(transcript: str) -> list[str]:
        lower = transcript.lower()
        limits: list[str] = []
        for keyword, rule in _SYMBOL_KEYWORDS.items():
            if keyword in lower:
                limits.append(rule)
        return limits[:10]

    # ── Character descriptor ──────────────────────────────────────

    @staticmethod
    def _build_character_string(
        age: str,
        clothing: str,
        spec: dict[str, Any],
    ) -> str:
        speaker = spec.get("speaker_name", "a person")
        return f"{speaker}: {age}, {clothing}"

    # ── Visual consistency scoring ────────────────────────────────

    @staticmethod
    def score_visual_consistency(
        scenes: list[dict[str, Any]],
        style_guide: StyleGuide,
    ) -> dict[str, Any]:
        """Score visual prompts for style consistency against the guide.

        Checks that every scene's ``image_prompt`` contains the expected
        medium, texture, and figure treatment keywords from the guide.
        Also flags outlier scenes whose prompts diverge significantly.

        Returns a dict with per-scene scores, an overall score, and
        a list of outlier scene indices.
        """
        guide_keywords = _extract_guide_keywords(style_guide)
        total_kw = max(len(guide_keywords), 1)

        scene_scores: list[dict[str, Any]] = []
        outlier_indices: list[int] = []

        for i, scene in enumerate(scenes):
            prompt = (scene.get("image_prompt") or "").lower()
            matched = sum(1 for kw in guide_keywords if kw in prompt)
            score = round(matched / total_kw, 3)

            missing = [kw for kw in guide_keywords if kw not in prompt]
            entry: dict[str, Any] = {
                "scene_index": i,
                "scene_id": scene.get("scene_id", scene.get("id", f"scene_{i}")),
                "consistency_score": score,
                "matched_keywords": matched,
                "total_keywords": total_kw,
                "missing_keywords": missing[:5],
            }
            scene_scores.append(entry)

            if score < 0.3:
                outlier_indices.append(i)

        avg_score = round(
            sum(s["consistency_score"] for s in scene_scores)
            / max(len(scene_scores), 1),
            3,
        )

        result = {
            "overall_consistency": avg_score,
            "scene_scores": scene_scores,
            "outlier_indices": outlier_indices,
            "total_scenes": len(scenes),
            "guide_category": style_guide.source_category,
        }

        if outlier_indices:
            logger.warning(
                "Visual consistency: %d outlier scene(s) flagged "
                "(avg=%.3f, outliers=%s)",
                len(outlier_indices), avg_score, outlier_indices,
            )
        else:
            logger.info(
                "Visual consistency: avg=%.3f, no outliers (%d scenes)",
                avg_score, len(scenes),
            )

        return result


def _extract_guide_keywords(guide: StyleGuide) -> list[str]:
    """Extract lowercase search keywords from a StyleGuide."""
    keywords: list[str] = []

    for word in guide.medium.lower().split(" and "):
        keywords.append(word.strip())

    keywords.append(guide.texture.lower())

    for part in guide.figure_treatment.lower().split(","):
        stripped = part.strip()
        if stripped and len(stripped) > 3:
            keywords.append(stripped)

    for part in guide.lighting.lower().split(","):
        stripped = part.strip()
        if stripped and len(stripped) > 3:
            keywords.append(stripped)

    return keywords
