"""Narrative analyzer — scores every scene on multiple editorial dimensions.

Produces a per-scene ``SceneProfile`` that the editor engine uses to make
professional editorial decisions: where to hold on the speaker's face,
where to cut to imagery, where to breathe, where to accelerate.

Dimensions scored (each 0.0–1.0):
    emotional_intensity — how raw / powerful the moment is
    visual_potential    — how much the text evokes a concrete image
    narrative_weight    — how structurally important the scene is
    intimacy            — how personal / direct-address the moment is
    tension             — rising stakes, danger, conflict
    resolution          — closure, peace, acceptance

No LLM required — uses lexical heuristics calibrated on testimony text.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

# ── Lexicons ──────────────────────────────────────────────────────────────

_EMOTION_WORDS: dict[str, float] = {
    "killed": 1.0, "died": 1.0, "death": 1.0, "murdered": 1.0,
    "crying": 0.9, "tears": 0.9, "wept": 0.9, "sobbing": 0.9,
    "terrified": 0.9, "screaming": 0.9, "panic": 0.8, "afraid": 0.8,
    "haunts": 0.9, "nightmare": 0.85, "horror": 0.9,
    "love": 0.7, "loved": 0.7, "beautiful": 0.5, "joy": 0.6,
    "lost": 0.8, "gone": 0.7, "never": 0.6, "forever": 0.6,
    "survived": 0.8, "alive": 0.7, "miracle": 0.8,
    "remember": 0.6, "memory": 0.6, "forget": 0.7, "forgive": 0.7,
    "brave": 0.6, "courage": 0.6, "hope": 0.5, "hopeless": 0.8,
    "goodbye": 0.8, "last time": 0.9, "final": 0.7,
    "pain": 0.8, "suffer": 0.8, "agony": 0.9,
    "child": 0.5, "children": 0.5, "baby": 0.6, "mother": 0.6,
    "father": 0.6, "brother": 0.5, "sister": 0.5, "family": 0.5,
}

_VISUAL_WORDS: dict[str, float] = {
    "saw": 0.7, "looked": 0.6, "watched": 0.7, "stared": 0.7,
    "fire": 0.8, "smoke": 0.8, "flames": 0.9, "burning": 0.8,
    "snow": 0.7, "rain": 0.6, "dark": 0.5, "light": 0.6,
    "blood": 0.8, "wound": 0.7, "body": 0.6, "face": 0.6,
    "train": 0.8, "cattle car": 0.9, "wagon": 0.7,
    "gate": 0.7, "fence": 0.7, "wall": 0.5, "tower": 0.6,
    "uniform": 0.7, "boots": 0.7, "soldiers": 0.8, "gun": 0.8,
    "river": 0.6, "forest": 0.6, "field": 0.5, "road": 0.5,
    "house": 0.5, "apartment": 0.5, "cellar": 0.7, "attic": 0.7,
    "photograph": 0.8, "letter": 0.7, "document": 0.6,
    "hand": 0.5, "hands": 0.5, "eyes": 0.6, "forehead": 0.5,
    "kitchen": 0.5, "table": 0.4, "piano": 0.6,
    "cobblestones": 0.7, "dawn": 0.6, "night": 0.5,
    "ghetto": 0.8, "camp": 0.8, "barracks": 0.7,
}

_INTIMACY_MARKERS = re.compile(
    r"\b(I |my |me |we |our |us )"
    r"|"
    r"(remember|think about|still |haunts|carry|never forget)",
    re.IGNORECASE,
)

_TENSION_WORDS: dict[str, float] = {
    "soldiers": 0.9, "came": 0.6, "took": 0.7, "grabbed": 0.8,
    "forced": 0.8, "hiding": 0.8, "hid": 0.7, "fled": 0.8,
    "ran": 0.7, "escape": 0.8, "danger": 0.8, "caught": 0.9,
    "shot": 0.9, "bomb": 0.9, "explosion": 0.9,
    "silence": 0.5, "whisper": 0.6, "quiet": 0.4,
    "risked": 0.8, "secret": 0.7, "terrified": 0.9,
    "last time": 0.8, "never": 0.5, "didn't know": 0.6,
}

_RESOLUTION_WORDS: dict[str, float] = {
    "after the war": 0.9, "years later": 0.8, "eventually": 0.7,
    "found": 0.6, "reunited": 0.9, "survived": 0.8,
    "remember": 0.5, "carry": 0.6, "grateful": 0.7,
    "never forget": 0.8, "legacy": 0.7, "children": 0.5,
    "rebuilt": 0.7, "new life": 0.8, "freedom": 0.8,
    "peace": 0.6, "forgive": 0.7, "hope": 0.6,
    "think about": 0.5, "looking back": 0.7,
    "thank": 0.5, "blessed": 0.6, "stories": 0.5,
}

_HOOK_PATTERNS = re.compile(
    r"(^\s*I remember|^.*the first time|^.*that day|^.*everything changed"
    r"|^.*never forget|^.*still hear|^.*still see|^.*haunts me"
    r"|^.*didn't know|^.*the last time)",
    re.IGNORECASE | re.MULTILINE,
)

_MEMORY_MARKERS = re.compile(
    r"\b(I remember|when I was|back then|in those days|at that time|"
    r"years ago|long ago|as a child|as a boy|as a girl|"
    r"we used to|we had|they took|they came|they forced|"
    r"I was \d+|I had|my mother|my father|my family|"
    r"before the war|during the war|in the camp|in the ghetto)\b",
    re.IGNORECASE,
)

_REFLECTION_MARKERS = re.compile(
    r"\b(now I|today I|looking back|in retrospect|I understand|"
    r"I realize|I learned|I think|I believe|I feel|"
    r"years later|after the war|when I came to|"
    r"the lesson|the meaning|people can|people should|"
    r"never again|must remember|important to)\b",
    re.IGNORECASE,
)


@dataclass
class SceneProfile:
    """Multi-dimensional editorial profile for one scene."""

    scene_index: int
    word_count: int
    sentence_count: int
    emotional_intensity: float = 0.0
    visual_potential: float = 0.0
    narrative_weight: float = 0.0
    intimacy: float = 0.0
    tension: float = 0.0
    resolution: float = 0.0
    has_hook: bool = False
    is_opening: bool = False
    is_closing: bool = False
    is_memory: bool = False
    is_reflection: bool = False
    dominant_tone: str = "neutral"

    @property
    def editorial_power(self) -> float:
        """Composite score — how editorially significant this scene is."""
        return (
            self.emotional_intensity * 0.30
            + self.tension * 0.25
            + self.narrative_weight * 0.20
            + self.intimacy * 0.15
            + self.visual_potential * 0.10
        )


@dataclass
class NarrativeAnalysis:
    """Complete editorial analysis of a testimony."""

    profiles: list[SceneProfile]
    hook_scene: int
    climax_scene: int
    arc_shape: str
    total_words: int
    recommended_strategy: str
    editorial_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "profiles": [
                {
                    "scene_index": p.scene_index,
                    "word_count": p.word_count,
                    "emotional_intensity": round(p.emotional_intensity, 3),
                    "visual_potential": round(p.visual_potential, 3),
                    "narrative_weight": round(p.narrative_weight, 3),
                    "intimacy": round(p.intimacy, 3),
                    "tension": round(p.tension, 3),
                    "resolution": round(p.resolution, 3),
                    "has_hook": p.has_hook,
                    "is_memory": p.is_memory,
                    "is_reflection": p.is_reflection,
                    "dominant_tone": p.dominant_tone,
                    "editorial_power": round(p.editorial_power, 3),
                }
                for p in self.profiles
            ],
            "hook_scene": self.hook_scene,
            "climax_scene": self.climax_scene,
            "arc_shape": self.arc_shape,
            "total_words": self.total_words,
            "recommended_strategy": self.recommended_strategy,
            "editorial_notes": self.editorial_notes,
        }


def _score_lexicon(text: str, lexicon: dict[str, float]) -> float:
    """Return 0.0–1.0 score based on matching words from a lexicon."""
    text_lower = text.lower()
    words = text_lower.split()
    total = len(words) or 1
    score_sum = 0.0
    hits = 0
    for term, weight in lexicon.items():
        if " " in term:
            count = text_lower.count(term)
        else:
            count = sum(1 for w in words if w.strip(".,;:!?\"'()") == term)
        if count > 0:
            score_sum += weight * min(count, 3)
            hits += min(count, 3)
    raw = score_sum / max(hits, 1) * min(hits / max(total * 0.1, 1), 1.0)
    return min(1.0, raw)


def _count_sentences(text: str) -> int:
    return max(1, len(re.split(r'[.!?]+', text.strip())) - 1) or 1


def analyze_scenes(scenes: list[dict]) -> NarrativeAnalysis:
    """Analyze a list of filmspec scenes and return editorial profiles.

    Each scene dict must have at least a ``narration`` key.
    """
    n = len(scenes)
    if n == 0:
        return NarrativeAnalysis(
            profiles=[], hook_scene=0, climax_scene=0,
            arc_shape="empty", total_words=0,
            recommended_strategy="chronological",
        )

    profiles: list[SceneProfile] = []
    total_words = 0

    for i, scene in enumerate(scenes):
        text = scene.get("narration", "")
        words = text.split()
        wc = len(words)
        total_words += wc
        sc = _count_sentences(text)

        profile = SceneProfile(
            scene_index=i,
            word_count=wc,
            sentence_count=sc,
            emotional_intensity=_score_lexicon(text, _EMOTION_WORDS),
            visual_potential=_score_lexicon(text, _VISUAL_WORDS),
            tension=_score_lexicon(text, _TENSION_WORDS),
            resolution=_score_lexicon(text, _RESOLUTION_WORDS),
            intimacy=min(1.0, len(_INTIMACY_MARKERS.findall(text)) / max(sc, 1) * 0.5),
            has_hook=bool(_HOOK_PATTERNS.search(text)),
            is_opening=(i == 0),
            is_closing=(i == n - 1),
            is_memory=len(_MEMORY_MARKERS.findall(text)) >= 2,
            is_reflection=len(_REFLECTION_MARKERS.findall(text)) >= 2,
            dominant_tone=scene.get("tone", "neutral"),
        )

        position_ratio = i / max(n - 1, 1)
        if position_ratio < 0.15:
            profile.narrative_weight = 0.7
        elif position_ratio > 0.85:
            profile.narrative_weight = 0.8
        else:
            profile.narrative_weight = 0.3 + profile.emotional_intensity * 0.4

        profiles.append(profile)

    powers = [p.editorial_power for p in profiles]
    climax_idx = powers.index(max(powers))
    hook_idx = next(
        (i for i, p in enumerate(profiles) if p.has_hook and i < n // 2),
        0,
    )

    climax_position = climax_idx / max(n - 1, 1)
    if climax_position < 0.3:
        arc = "front-loaded"
    elif climax_position > 0.7:
        arc = "back-loaded"
    else:
        arc = "centered"

    tension_scores = [p.tension for p in profiles]
    if len(tension_scores) >= 3:
        first_third = sum(tension_scores[:n // 3]) / max(n // 3, 1)
        last_third = sum(tension_scores[2 * n // 3:]) / max(n - 2 * n // 3, 1)
        if first_third > last_third * 1.5:
            arc = "front-loaded"

    notes: list[str] = []
    if profiles[0].emotional_intensity > 0.7:
        notes.append("Strong opening — hold on speaker's face longer")
    if any(p.tension > 0.7 for p in profiles[1:-1]):
        notes.append("High-tension middle — use tighter cuts to B-roll")
    if profiles[-1].resolution > 0.5:
        notes.append("Reflective closing — slow pace, speaker close-up")
    if climax_idx > 0 and climax_idx < n - 1:
        notes.append(
            f"Climax at scene {climax_idx} — build toward it, "
            f"then release"
        )

    strategy = "documentary"
    if arc == "front-loaded":
        strategy = "chronological"
        notes.append("Story front-loads tension — chronological order works best")
    elif hook_idx > 0:
        strategy = "hook_first"
        notes.append(
            f"Scene {hook_idx} has a natural hook — consider opening with it"
        )

    return NarrativeAnalysis(
        profiles=profiles,
        hook_scene=hook_idx,
        climax_scene=climax_idx,
        arc_shape=arc,
        total_words=total_words,
        recommended_strategy=strategy,
        editorial_notes=notes,
    )
