"""
Hallucination guard — detects invented facts in scene narration.

Compares every scene's ``narration`` against the original transcript
to catch content the LLM (or any generator) fabricated: dates, names,
numbers, visual details, and factual claims that never appeared in the
source material.

Three detection layers:
  1. **Narration fidelity** — word-level sliding-window overlap against
     the transcript.  Flags scenes with <60% overlap.
  2. **Visual prompt grounding** — checks that concrete objects, people,
     and locations in visual prompts are supported by the transcript.
  3. **Factual claims** — verifies that dates, numbers, and proper nouns
     in narration actually appear in the source.

Usage::

    from app.filmspec.hallucination_guard import check_hallucinations

    result = check_hallucinations(transcript, spec)
    if result["hallucinations"]:
        for h in result["hallucinations"]:
            print(h)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# ── Public API ─────────────────────────────────────────────────────


class HallucinationError(Exception):
    """Raised when hallucinations persist after retry."""

    def __init__(self, message: str, hallucinations: list[dict[str, Any]]) -> None:
        self.hallucinations = hallucinations
        super().__init__(message)


@dataclass
class HallucinationReport:
    """Comprehensive hallucination detection report."""

    clean: bool
    hallucinations: list[dict[str, Any]] = field(default_factory=list)
    narration_issues: list[dict[str, Any]] = field(default_factory=list)
    visual_issues: list[dict[str, Any]] = field(default_factory=list)
    factual_issues: list[dict[str, Any]] = field(default_factory=list)
    scenes_checked: int = 0
    fidelity_score: float = 1.0
    narration_fidelity_scores: list[float] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clean": self.clean,
            "hallucinations": self.hallucinations,
            "narration_issues": self.narration_issues,
            "visual_issues": self.visual_issues,
            "factual_issues": self.factual_issues,
            "scenes_checked": self.scenes_checked,
            "fidelity_score": self.fidelity_score,
            "narration_fidelity_scores": self.narration_fidelity_scores,
        }


def _clean_result(scenes_checked: int) -> dict[str, Any]:
    return {
        "clean": True,
        "hallucinations": [],
        "scenes_checked": scenes_checked,
        "fidelity_score": 1.0,
    }


# ── Word-level narration fidelity ─────────────────────────────────

_STOP_WORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "must", "need",
    "i", "me", "my", "mine", "we", "us", "our", "ours",
    "you", "your", "yours", "he", "him", "his", "she", "her", "hers",
    "it", "its", "they", "them", "their", "theirs",
    "this", "that", "these", "those",
    "and", "but", "or", "nor", "for", "yet", "so",
    "in", "on", "at", "to", "of", "by", "from", "with", "about",
    "into", "through", "during", "before", "after", "above", "below",
    "up", "down", "out", "off", "over", "under", "again", "then",
    "not", "no", "very", "just", "also", "too", "here", "there",
    "when", "where", "how", "what", "which", "who", "whom", "why",
    "if", "because", "as", "until", "while", "although", "though",
    "than", "both", "each", "all", "any", "some", "such",
})

_PRONOUN_MAP = {
    "she": "i", "he": "i", "her": "my", "his": "my",
    "they": "we", "them": "us",
}


def _tokenise(text: str) -> list[str]:
    """Lowercase and split into alpha-only tokens."""
    return re.findall(r"[a-z]+", text.lower())


def _content_words(tokens: list[str]) -> set[str]:
    """Filter out stop words to get meaningful content words."""
    return {t for t in tokens if t not in _STOP_WORDS and len(t) > 1}


def _normalise_for_overlap(tokens: list[str]) -> set[str]:
    """Normalise tokens for overlap comparison.

    Handles pronoun changes and basic stemming-like truncation.
    """
    result: set[str] = set()
    for t in tokens:
        if t in _STOP_WORDS:
            continue
        if len(t) <= 1:
            continue
        mapped = _PRONOUN_MAP.get(t, t)
        if len(mapped) > 4:
            mapped = mapped.rstrip("seding")[:max(4, len(mapped) - 3)]
        result.add(mapped)
    return result


def _sliding_window_overlap(
    narration: str,
    transcript: str,
    *,
    threshold: float = 0.60,
) -> float:
    """Compute best Jaccard overlap between narration words and a
    sliding window of transcript words.

    Returns the best overlap ratio found (0.0–1.0).
    """
    narr_tokens = _tokenise(narration)
    trans_tokens = _tokenise(transcript)

    if not narr_tokens or not trans_tokens:
        return 0.0

    narr_set = _normalise_for_overlap(narr_tokens)
    if not narr_set:
        return 1.0

    window_size = len(narr_tokens)
    if window_size > len(trans_tokens):
        trans_set = _normalise_for_overlap(trans_tokens)
        intersection = len(narr_set & trans_set)
        union = len(narr_set | trans_set)
        return intersection / max(union, 1)

    best = 0.0
    step = max(1, window_size // 4)
    for start in range(0, len(trans_tokens) - window_size + 1, step):
        chunk = trans_tokens[start : start + window_size]
        chunk_set = _normalise_for_overlap(chunk)
        intersection = len(narr_set & chunk_set)
        union = len(narr_set | chunk_set)
        overlap = intersection / max(union, 1)
        if overlap > best:
            best = overlap
        if best > 0.95:
            break

    return best


def check_narration_fidelity(
    spec: dict[str, Any],
    transcript: str,
    *,
    threshold: float = 0.60,
) -> list[dict[str, Any]]:
    """Check each scene's narration against the transcript using
    word-level sliding-window overlap.

    Returns a list of issues (one per low-fidelity scene).
    """
    issues: list[dict[str, Any]] = []
    scenes = spec.get("scenes", [])

    for scene in scenes:
        idx = scene.get("index", 0)
        narration = scene.get("narration", "")
        if not narration:
            continue

        overlap = _sliding_window_overlap(narration, transcript, threshold=threshold)

        if overlap < threshold:
            issues.append({
                "scene_index": idx,
                "type": "low_narration_fidelity",
                "overlap": round(overlap, 3),
                "threshold": threshold,
                "context": narration[:120] + ("..." if len(narration) > 120 else ""),
            })

    return issues


# ── Visual prompt hallucination checking ──────────────────────────

# Whitelists: terms allowed in visual prompts even if absent from transcript

_STYLE_TERMS = frozenset({
    "charcoal", "watercolor", "pencil", "ink", "sepia", "graphite",
    "illustration", "sketch", "drawing", "wash", "muted", "desaturated",
    "monochrome", "palette", "tones", "hues", "brushstroke", "textured",
    "grainy", "documentary", "archival", "noir", "etching",
})

_COMPOSITION_TERMS = frozenset({
    "wide", "shot", "close", "closeup", "silhouette", "behind",
    "distant", "view", "overhead", "establishing", "tight",
    "framing", "perspective", "angle", "composition", "foreground",
    "background", "midground", "panoramic", "profile", "figure",
    "figures", "posture", "stance", "gaze", "inward", "forward",
    "facing", "upright", "seated", "crouched", "kneeling", "bowed",
})

_ATMOSPHERIC_TERMS = frozenset({
    "misty", "dark", "shadow", "shadows", "light", "lighting",
    "dawn", "dusk", "fog", "rain", "overcast", "grey", "gray",
    "dim", "glow", "haze", "somber", "bleak", "stark", "warm",
    "cool", "cold", "harsh", "soft", "diffused", "ambient",
    "atmosphere", "atmospheric", "mood", "moody", "eerie",
    "quiet", "still", "empty", "barren", "desolate", "faded",
})

_PROMPT_BOILERPLATE = frozenset({
    "restrained", "illustrative", "photorealism", "graphic", "content",
    "domestic", "interior", "simple", "furnishings", "present",
    "standing", "moving", "carrying", "suggestion", "burden",
    "no", "only", "plain", "setting", "even", "natural",
    "surface", "texture", "detail", "outline", "abstract",
    "minimal", "sparse", "period", "appropriate", "worn",
    "weathered", "aged", "era", "historical", "style",
})

_ALL_WHITELISTED = _STYLE_TERMS | _COMPOSITION_TERMS | _ATMOSPHERIC_TERMS | _PROMPT_BOILERPLATE

_VISUAL_OBJECT_PATTERN = re.compile(
    r"\b(bicycle|car|automobile|truck|horse|dog|cat|bird|boat|ship|"
    r"telephone|radio|television|computer|clock|watch|"
    r"sword|rifle|pistol|gun|knife|axe|weapon|"
    r"piano|violin|guitar|drum|"
    r"cross|flag|banner|"
    r"scarred?|tattooed|bearded|bald|blonde|"
    r"crown|throne|medal|badge)\b",
    re.IGNORECASE,
)

_VISUAL_PERSON_PATTERN = re.compile(
    r"\b(guard with|soldier with|woman with|man with|child with|"
    r"officer with|priest|nun|rabbi|doctor|nurse|"
    r"crowd of|group of \w+|"
    r"(?:old|young|tall|short|large|heavy) (?:man|woman|boy|girl))\b",
    re.IGNORECASE,
)

_VISUAL_LOCATION_PATTERN = re.compile(
    r"\b(Paris|London|Moscow|Rome|Madrid|Prague|Budapest|"
    r"Amsterdam|Copenhagen|Stockholm|Athens|"
    r"New York|Chicago|Tokyo|Shanghai|"
    r"mountain|ocean|sea|desert|jungle|beach|island|"
    r"cathedral|mosque|palace|castle|fortress|"
    r"museum|library|theater|cinema|stadium|"
    r"skyscraper|highway|subway|airport)\b",
    re.IGNORECASE,
)

_ANACHRONISM_PATTERN = re.compile(
    r"\b(smartphone|cellphone|cell\s*phone|laptop|computer|internet|"
    r"television|tv|neon|LED|headphones|earbuds|"
    r"airplane|jet|helicopter|satellite|"
    r"plastic|nylon|polyester|"
    r"skyscraper|highway|freeway|"
    r"tank|missile|rocket|nuclear|atomic)\b",
    re.IGNORECASE,
)

_DRAMATIZATION_PATTERN = re.compile(
    r"\b(explosion|exploding|inferno|blaze|blazing|"
    r"blood|bloody|gore|gory|"
    r"screaming|shrieking|wailing|"
    r"apocalyptic|cataclysmic|devastating|"
    r"dramatic|theatrical|cinematic|"
    r"heroic|epic|spectacular|magnificent)\b",
    re.IGNORECASE,
)


def check_visual_hallucinations(
    spec_or_transcript: dict[str, Any] | str,
    transcript_or_scenes: str | list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Check visual prompts for details not grounded in the transcript.

    Supports two call signatures for backward compatibility:
      - ``check_visual_hallucinations(spec, transcript)``
      - ``check_visual_hallucinations(transcript, scenes)``

    For each scene's ``image_prompt``, ``visual_description``, and
    ``visual_prompt``:
      - Extract content words (nouns, adjectives)
      - Check each against the transcript
      - Skip whitelisted style/composition/atmospheric terms
      - Classify ungrounded terms by type and severity

    Hallucination types:
      - INVENTED_OBJECT (MEDIUM): object not in transcript
      - WRONG_LOCATION (MEDIUM): scene set in wrong place
      - ADDED_PEOPLE (HIGH): people not mentioned by survivor
      - ANACHRONISM (HIGH): modern objects in historical scenes
      - DRAMATIZATION (HIGH): Hollywood embellishments not in testimony

    Severity:
      - HIGH: invented people, events, anachronisms (misrepresents)
      - MEDIUM: invented objects or locations (embellishment)
      - LOW: atmospheric additions (acceptable artistic license)
    """
    if isinstance(spec_or_transcript, dict):
        spec = spec_or_transcript
        transcript = str(transcript_or_scenes or "")
        scenes = spec.get("scenes", [])
    else:
        transcript = str(spec_or_transcript)
        scenes = list(transcript_or_scenes) if isinstance(transcript_or_scenes, list) else []

    issues: list[dict[str, Any]] = []
    tx_lower = transcript.lower()
    tx_words = set(_tokenise(transcript))

    for scene in scenes:
        idx = scene.get("index", 0)

        prompts_to_check: list[str] = []
        for field in ("image_prompt", "visual_description", "visual_prompt"):
            val = scene.get(field, "")
            if val and val not in prompts_to_check:
                prompts_to_check.append(val)

        combined = " ".join(prompts_to_check)
        if not combined.strip():
            continue

        for match in _ANACHRONISM_PATTERN.finditer(combined):
            term = match.group(1)
            if term.lower() not in tx_lower:
                issues.append({
                    "scene_index": idx,
                    "type": "ANACHRONISM",
                    "severity": "HIGH",
                    "value": term,
                    "context": _excerpt(combined, term),
                })

        for match in _DRAMATIZATION_PATTERN.finditer(combined):
            term = match.group(1)
            if term.lower() not in tx_lower:
                issues.append({
                    "scene_index": idx,
                    "type": "DRAMATIZATION",
                    "severity": "HIGH",
                    "value": term,
                    "context": _excerpt(combined, term),
                })

        for match in _VISUAL_PERSON_PATTERN.finditer(combined):
            desc = match.group(1).lower()
            key_words = _content_words(_tokenise(desc))
            grounded = sum(1 for w in key_words if w in tx_words or w in _ALL_WHITELISTED)
            if key_words and grounded < len(key_words) * 0.5:
                issues.append({
                    "scene_index": idx,
                    "type": "ADDED_PEOPLE",
                    "severity": "HIGH",
                    "value": match.group(1),
                    "context": _excerpt(combined, match.group(1)),
                })

        _flagged_this_scene: set[str] = {
            i["value"].lower() for i in issues if i["scene_index"] == idx
        }

        for match in _VISUAL_LOCATION_PATTERN.finditer(combined):
            loc = match.group(1).lower()
            if loc in _flagged_this_scene:
                continue
            if loc not in tx_lower:
                issues.append({
                    "scene_index": idx,
                    "type": "WRONG_LOCATION",
                    "severity": "MEDIUM",
                    "value": match.group(1),
                    "context": _excerpt(combined, match.group(1)),
                })
                _flagged_this_scene.add(loc)

        for match in _VISUAL_OBJECT_PATTERN.finditer(combined):
            obj = match.group(1).lower()
            if obj in _ALL_WHITELISTED or obj in _flagged_this_scene:
                continue
            if obj not in tx_lower and obj not in tx_words:
                issues.append({
                    "scene_index": idx,
                    "type": "INVENTED_OBJECT",
                    "severity": "MEDIUM",
                    "value": match.group(1),
                    "context": _excerpt(combined, match.group(1)),
                })
                _flagged_this_scene.add(obj)

        prompt_words = _content_words(_tokenise(combined))
        for word in prompt_words:
            if word in _ALL_WHITELISTED:
                continue
            if len(word) < 4:
                continue
            if word in tx_words:
                continue
            if any(word in existing["value"].lower() for existing in issues if existing["scene_index"] == idx):
                continue

    return issues


def fix_visual_hallucinations(
    scenes: list[dict[str, Any]],
    issues: list[dict[str, Any]],
) -> int:
    """Remove HIGH-severity hallucinated terms from visual prompts in-place.

    For each HIGH-severity issue, strips the offending term from all
    visual prompt fields on the affected scene.

    Returns the number of terms removed.
    """
    high_issues = [i for i in issues if i.get("severity") == "HIGH"]
    if not high_issues:
        return 0

    scene_by_idx: dict[int, dict[str, Any]] = {
        s.get("index", i): s for i, s in enumerate(scenes)
    }

    fixes = 0
    for issue in high_issues:
        idx = issue["scene_index"]
        scene = scene_by_idx.get(idx)
        if not scene:
            continue

        term = issue["value"]
        pattern = re.compile(re.escape(term), re.IGNORECASE)

        for field in ("image_prompt", "visual_description", "visual_prompt"):
            val = scene.get(field, "")
            if not val:
                continue
            new_val = pattern.sub("", val)
            new_val = re.sub(r"\s{2,}", " ", new_val).strip()
            new_val = re.sub(r",\s*,", ",", new_val)
            new_val = re.sub(r"^\s*,\s*", "", new_val)
            new_val = re.sub(r"\s*,\s*$", "", new_val)
            if new_val != val:
                scene[field] = new_val
                fixes += 1
                logger.info(
                    "Visual hallucination fix: scene %d — removed %r "
                    "(%s) from %s",
                    idx, term, issue["type"], field,
                )

    return fixes


def visual_hallucination_summary(issues: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a summary dict with counts by type and severity."""
    high = [i for i in issues if i.get("severity") == "HIGH"]
    medium = [i for i in issues if i.get("severity") == "MEDIUM"]
    low = [i for i in issues if i.get("severity") == "LOW"]

    type_counts: dict[str, int] = {}
    for i in issues:
        t = i.get("type", "UNKNOWN")
        type_counts[t] = type_counts.get(t, 0) + 1

    return {
        "total": len(issues),
        "high_severity_count": len(high),
        "medium_severity_count": len(medium),
        "low_severity_count": len(low),
        "type_counts": type_counts,
        "issues": issues,
        "clean": len(issues) == 0,
    }


# ── Factual claims checking ───────────────────────────────────────


def check_factual_claims(
    spec: dict[str, Any],
    transcript: str,
) -> list[dict[str, Any]]:
    """Flag dates, numbers, and proper nouns in narration not found
    in the transcript.

    This is the original entity-checking logic, now separated into
    its own function for composability.
    """
    issues: list[dict[str, Any]] = []
    scenes = spec.get("scenes", [])

    tx_entities = _extract_entities(transcript)
    tx_lower = transcript.lower()
    tx_words = set(re.findall(r"[a-zA-Z]+", tx_lower))

    for scene in scenes:
        idx = scene.get("index", 0)
        narration = scene.get("narration", "")
        if not narration:
            continue

        scene_entities = _extract_entities(narration)

        for entity_type, values in scene_entities.items():
            source_values = tx_entities.get(entity_type, set())
            for val in values:
                if not _is_grounded(val, entity_type, source_values, tx_lower, tx_words):
                    issues.append({
                        "scene_index": idx,
                        "type": f"ungrounded_{entity_type}",
                        "value": val,
                        "context": _excerpt(narration, val),
                    })

    return issues


# ── Combined check (original signature preserved) ─────────────────


def check_hallucinations(
    transcript: str,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Compare transcript against every scene narration for invented content.

    Runs all three detection layers — narration fidelity, visual prompt
    grounding, and factual claim checking — and returns a combined result.

    Returns a dict with:
      - ``clean``           (bool): True if no hallucinations detected.
      - ``hallucinations``  (list[dict]): all detected issues combined.
      - ``narration_issues``(list[dict]): low-fidelity narration scenes.
      - ``visual_issues``   (list[dict]): ungrounded visual prompt details.
      - ``factual_issues``  (list[dict]): ungrounded facts (dates/names/numbers).
      - ``scenes_checked``  (int): how many scenes were analysed.
      - ``fidelity_score``  (float 0.0–1.0): average narration overlap.
      - ``narration_fidelity_scores`` (list[float]): per-scene overlap scores.
    """
    scenes = spec.get("scenes", [])
    if not scenes:
        return _clean_result(0)

    narration_issues = check_narration_fidelity(spec, transcript)
    visual_issues = check_visual_hallucinations(spec, transcript)
    factual_issues = check_factual_claims(spec, transcript)

    per_scene_scores: list[float] = []
    for scene in scenes:
        narration = scene.get("narration", "")
        if narration:
            per_scene_scores.append(
                _sliding_window_overlap(narration, transcript)
            )
        else:
            per_scene_scores.append(0.0)

    avg_fidelity = (
        sum(per_scene_scores) / len(per_scene_scores)
        if per_scene_scores else 1.0
    )

    all_issues = narration_issues + visual_issues + factual_issues
    clean = len(all_issues) == 0

    penalty = (
        len(narration_issues) * 0.15
        + len(factual_issues) * 0.10
        + len(visual_issues) * 0.05
    )
    fidelity = round(max(0.0, min(1.0, avg_fidelity - penalty)), 3)

    logger.info(
        "Hallucination check: %d scenes, %d narration issues, "
        "%d visual issues, %d factual issues, fidelity=%.3f",
        len(scenes), len(narration_issues), len(visual_issues),
        len(factual_issues), fidelity,
    )

    report = HallucinationReport(
        clean=clean,
        hallucinations=all_issues,
        narration_issues=narration_issues,
        visual_issues=visual_issues,
        factual_issues=factual_issues,
        scenes_checked=len(scenes),
        fidelity_score=fidelity,
        narration_fidelity_scores=[round(s, 3) for s in per_scene_scores],
    )

    return report.to_dict()


# ── Entity extraction ──────────────────────────────────────────────

_MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
_MONTH_PATTERN = "|".join(_MONTH_NAMES)

_DATE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b"),
    re.compile(rf"\b((?:{_MONTH_PATTERN})\s+\d{{1,2}}(?:,?\s+\d{{4}})?)\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2}\s+(?:" + _MONTH_PATTERN + r")(?:\s+\d{4})?)\b", re.IGNORECASE),
    re.compile(r"\b((?:19|20)\d{2})\b"),
]

_NUMBER_PATTERN = re.compile(
    r"\b(\d{2,})\b"
)

_NAME_PATTERN = re.compile(
    r"(?:(?<=\s)|(?<=^))([A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,}"
    r"(?:\s+[A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,})*)",
    re.UNICODE,
)

_STOPWORDS = frozenset({
    "The", "This", "That", "These", "Those", "There", "Then",
    "They", "Their", "When", "Where", "What", "Which", "While",
    "With", "Without", "Within", "Would", "Will", "Was", "Were",
    "Have", "Has", "Had", "Here", "How", "His", "Her", "Its",
    "Just", "But", "And", "For", "Not", "You", "Your", "Our",
    "All", "Any", "Some", "Many", "Much", "Most", "More",
    "Each", "Every", "Other", "Another", "Before", "After",
    "About", "Again", "Also", "Always", "Away", "Back",
    "Because", "Been", "Being", "Between", "Both", "Came",
    "Come", "Could", "Did", "Does", "Done", "Down", "During",
    "Even", "Ever", "Far", "Few", "First", "From", "Get",
    "Give", "Going", "Gone", "Got", "Great", "Into",
    "Keep", "Kept", "Know", "Knew", "Last", "Let", "Life",
    "Like", "Long", "Look", "Made", "Make", "Man", "Men",
    "Never", "New", "Next", "Night", "Now", "Old", "One",
    "Only", "Open", "Out", "Over", "Own", "Part",
    "Place", "Put", "Right", "Room", "Said", "Same", "See",
    "She", "Should", "Show", "Small", "Still", "Such",
    "Take", "Tell", "Than", "Them", "Think", "Time",
    "Too", "Under", "Until", "Very", "Want", "Way", "Well",
    "Went", "Who", "Why", "Work", "World", "Year",
    "Dark", "Warm", "Soft", "High", "Bold", "Clean",
    "Stand", "Notice", "Look", "Come", "Let", "Sometimes",
    "Take", "Perhaps", "Maybe", "Suddenly", "Slowly",
    "Quietly", "Finally", "Everything", "Something", "Nothing",
    "Everyone", "Someone", "Imagine", "Remember", "Today",
    "Tomorrow", "Yesterday",
})


def _extract_entities(text: str) -> dict[str, set[str]]:
    """Pull dates, numbers, and proper-noun candidates from text."""
    entities: dict[str, set[str]] = {
        "date": set(),
        "number": set(),
        "name": set(),
    }

    for pattern in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            entities["date"].add(m.group(1).strip().lower())

    for m in _NUMBER_PATTERN.finditer(text):
        val = m.group(1)
        if not _is_year(val):
            entities["number"].add(val)

    for m in _NAME_PATTERN.finditer(text):
        name = m.group(1).strip()
        if name not in _STOPWORDS and not all(w in _STOPWORDS for w in name.split()):
            entities["name"].add(name)

    return entities


# ── Grounding check ────────────────────────────────────────────────


def _is_grounded(
    value: str,
    entity_type: str,
    source_values: set[str],
    tx_lower: str,
    tx_words: set[str],
) -> bool:
    """Return True if *value* can be traced back to the transcript."""
    val_lower = value.lower()

    if val_lower in source_values:
        return True

    if val_lower in tx_lower:
        return True

    if entity_type == "name":
        name_parts = value.split()
        return all(p.lower() in tx_words for p in name_parts)

    if entity_type == "number":
        return value in tx_lower

    return False


def _is_year(val: str) -> bool:
    """Check if a numeric string looks like a year (handled by date patterns)."""
    try:
        n = int(val)
        return 1800 <= n <= 2100
    except ValueError:
        return False


def _excerpt(text: str, value: str, window: int = 60) -> str:
    """Return a short window of text around *value* for context."""
    idx = text.lower().find(value.lower())
    if idx < 0:
        return text[:window] + "…" if len(text) > window else text
    start = max(0, idx - 20)
    end = min(len(text), idx + len(value) + 40)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"
