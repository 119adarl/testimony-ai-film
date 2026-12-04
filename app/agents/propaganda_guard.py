"""
Propaganda Guard — detects subtle ideological insertion in narration.

Testimony films must faithfully represent the speaker's words.  If the
LLM (or any generation stage) injects loaded language, political framing,
moral judgments, or manipulative amplification that was **not** present
in the original transcript, those insertions compromise the integrity of
the testimony.

This guard scans every scene narration and flags:

  1. **Loaded language**       — emotionally charged adjectives/adverbs
     that don't appear in the transcript (e.g. "glorious", "evil",
     "heroic", "deplorable").
  2. **Ideological framing**   — political or ideological vocabulary
     absent from the source (e.g. "liberation", "oppressor",
     "regime", "revolution", "comrade").
  3. **Manipulative qualifiers** — hedges or amplifiers designed to
     steer interpretation ("undeniably", "of course", "it is well
     known that", "everyone agrees").
  4. **Inserted moral judgments** — evaluative statements with no
     grounding in the transcript ("this was wrong", "a shameful
     act", "the right thing to do").

Each finding includes the scene index, the flagged phrase, its type,
and the surrounding context.  A composite ``integrity_score`` (0–1) is
returned; 1.0 = no propaganda detected.

Usage::

    from app.agents.propaganda_guard import PropagandaGuard

    guard = PropagandaGuard()
    result = guard.check(transcript=transcript, spec=spec)
    if not result["clean"]:
        for f in result["flags"]:
            print(f)
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


# ── Lexicons ──────────────────────────────────────────────────────

_LOADED_LANGUAGE: list[str] = [
    r"\bglorious\b", r"\bheroic\b", r"\bevil\b", r"\bvillainous\b",
    r"\bdeplorable\b", r"\bshameful\b", r"\bdespicable\b",
    r"\bmagnificent\b", r"\btriumphant\b", r"\bnoble\b",
    r"\bcowardly\b", r"\bdisgraceful\b", r"\bmonster(?:s)?\b",
    r"\bsavage(?:s)?\b", r"\bbarbaric\b", r"\bbrilliant\b",
    r"\bglory\b", r"\babomination\b", r"\batrocious\b",
    r"\bmajestic\b", r"\bsinister\b", r"\bvile\b",
    r"\bwicked\b", r"\brighteous\b", r"\bbenevolent\b",
    r"\bmalevolent\b", r"\bcorrupt\b", r"\bpure\b",
    r"\binfamous\b", r"\bvictorious\b", r"\bvaliant\b",
    r"\bsaintly\b", r"\bdiabolical\b", r"\boutrageous\b",
    r"\bimmortal\b", r"\blegendary\b", r"\bpathetic\b",
]

_IDEOLOGICAL_FRAMING: list[str] = [
    r"\bliberation\b", r"\boppressor(?:s)?\b", r"\boppressed\b",
    r"\bregime\b", r"\brevolution(?:ary)?\b", r"\bcomrade(?:s)?\b",
    r"\bimperialist(?:s)?\b", r"\bimperialism\b",
    r"\bcapitalist(?:s)?\b", r"\bcapitalism\b",
    r"\bcommunist(?:s)?\b", r"\bcommunism\b",
    r"\bfascist(?:s)?\b", r"\bfascism\b",
    r"\bsocialist(?:s)?\b", r"\bsocialism\b",
    r"\bproletariat\b", r"\bbourgeoisie\b",
    r"\bideology\b", r"\bideological\b",
    r"\bpropaganda\b", r"\bindoctrination\b",
    r"\bmartyrs?\b", r"\bjihad\b",
    r"\bcolonialist(?:s)?\b", r"\bcolonialism\b",
    r"\binsurgent(?:s)?\b", r"\binsurgency\b",
    r"\bpatriot(?:s|ic)?\b", r"\bnationalist(?:s|ic)?\b",
    r"\btheocracy\b", r"\bautocracy\b",
    r"\banarchist(?:s)?\b", r"\banarchy\b",
    r"\btotalitarian(?:ism)?\b",
]

_MANIPULATIVE_QUALIFIERS: list[re.Pattern[str]] = [
    re.compile(r"\bundeniably\b", re.I),
    re.compile(r"\bof course\b", re.I),
    re.compile(r"\bit is well known that\b", re.I),
    re.compile(r"\beveryone (?:knows|agrees|understands)\b", re.I),
    re.compile(r"\bno one (?:can|could) deny\b", re.I),
    re.compile(r"\bobviously\b", re.I),
    re.compile(r"\bclearly\b", re.I),
    re.compile(r"\bwithout (?:a )?doubt\b", re.I),
    re.compile(r"\bsurely\b", re.I),
    re.compile(r"\bneedless to say\b", re.I),
    re.compile(r"\bit goes without saying\b", re.I),
    re.compile(r"\bas we all know\b", re.I),
    re.compile(r"\bany (?:reasonable|rational|sane) person\b", re.I),
    re.compile(r"\bunquestionabl[ye]\b", re.I),
    re.compile(r"\bindisputabl[ye]\b", re.I),
    re.compile(r"\birrefutabl[ye]\b", re.I),
    re.compile(r"\bself-evident(?:ly)?\b", re.I),
]

_MORAL_JUDGMENTS: list[re.Pattern[str]] = [
    re.compile(r"\bthis was (?:wrong|right|just|unjust|immoral|moral)\b", re.I),
    re.compile(r"\ba (?:shameful|noble|heroic|disgraceful|glorious) act\b", re.I),
    re.compile(r"\bthe right thing to do\b", re.I),
    re.compile(r"\bhistory will judge\b", re.I),
    re.compile(r"\bjustice (?:demands|requires|dictates)\b", re.I),
    re.compile(r"\bmorally (?:bankrupt|superior|reprehensible)\b", re.I),
    re.compile(r"\bon the right side of history\b", re.I),
    re.compile(r"\bon the wrong side of history\b", re.I),
    re.compile(r"\bduty to\b", re.I),
    re.compile(r"\bdeserved? (?:what|punishment|justice)\b", re.I),
    re.compile(r"\bshould (?:be|have been) (?:condemned|praised|punished|celebrated)\b", re.I),
]

# ── Compiled pattern lists for word-level checks ─────────────────

_LOADED_RE = [re.compile(p, re.I) for p in _LOADED_LANGUAGE]
_IDEOLOGICAL_RE = [re.compile(p, re.I) for p in _IDEOLOGICAL_FRAMING]


class PropagandaGuard:
    """Detects subtle propaganda or bias insertion in FilmSpec narrations."""

    def check(
        self,
        *,
        transcript: str,
        spec: dict[str, Any],
    ) -> dict[str, Any]:
        """Scan all scene narrations for inserted propaganda.

        Returns a dict with:
          - ``clean``           (bool): True if nothing suspicious found.
          - ``flags``           (list[dict]): one entry per detected issue.
          - ``scenes_checked``  (int)
          - ``integrity_score`` (float 0.0–1.0)
        """
        scenes = spec.get("scenes", [])
        if not scenes:
            return _clean_result(0)

        tx_lower = transcript.lower()
        tx_words = set(re.findall(r"[a-z]{3,}", tx_lower))
        flags: list[dict[str, Any]] = []

        for scene in scenes:
            idx = scene.get("index", 0)
            narration = scene.get("narration", "")
            if not narration.strip():
                continue

            self._check_loaded(narration, tx_lower, tx_words, idx, flags)
            self._check_ideological(narration, tx_lower, tx_words, idx, flags)
            self._check_qualifiers(narration, tx_lower, idx, flags)
            self._check_moral(narration, tx_lower, idx, flags)

        clean = len(flags) == 0
        total_scenes = len(scenes)
        flagged_scenes = len({f["scene_index"] for f in flags})
        integrity = round(
            max(0.0, 1.0 - flagged_scenes / max(total_scenes, 1)),
            3,
        )

        logger.info(
            "PropagandaGuard: %d scenes, %d flags, integrity=%.3f",
            total_scenes, len(flags), integrity,
        )

        return {
            "clean": clean,
            "flags": flags,
            "scenes_checked": total_scenes,
            "integrity_score": integrity,
        }

    # ── Category checkers ─────────────────────────────────────────

    @staticmethod
    def _check_loaded(
        narration: str,
        tx_lower: str,
        tx_words: set[str],
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        for pat in _LOADED_RE:
            for m in pat.finditer(narration):
                word = m.group(0).lower()
                if word not in tx_words and word not in tx_lower:
                    flags.append({
                        "scene_index": scene_idx,
                        "type": "loaded_language",
                        "value": m.group(0),
                        "context": _excerpt(narration, m.group(0)),
                        "severity": "high",
                    })

    @staticmethod
    def _check_ideological(
        narration: str,
        tx_lower: str,
        tx_words: set[str],
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        for pat in _IDEOLOGICAL_RE:
            for m in pat.finditer(narration):
                word = m.group(0).lower()
                if word not in tx_words and word not in tx_lower:
                    flags.append({
                        "scene_index": scene_idx,
                        "type": "ideological_framing",
                        "value": m.group(0),
                        "context": _excerpt(narration, m.group(0)),
                        "severity": "critical",
                    })

    @staticmethod
    def _check_qualifiers(
        narration: str,
        tx_lower: str,
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        for pat in _MANIPULATIVE_QUALIFIERS:
            for m in pat.finditer(narration):
                phrase = m.group(0).lower()
                if phrase not in tx_lower:
                    flags.append({
                        "scene_index": scene_idx,
                        "type": "manipulative_qualifier",
                        "value": m.group(0),
                        "context": _excerpt(narration, m.group(0)),
                        "severity": "medium",
                    })

    @staticmethod
    def _check_moral(
        narration: str,
        tx_lower: str,
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        for pat in _MORAL_JUDGMENTS:
            for m in pat.finditer(narration):
                phrase = m.group(0).lower()
                if phrase not in tx_lower:
                    flags.append({
                        "scene_index": scene_idx,
                        "type": "moral_judgment",
                        "value": m.group(0),
                        "context": _excerpt(narration, m.group(0)),
                        "severity": "high",
                    })


    # ── Visual prompt checking ──────────────────────────────────

    def check_visual_prompts(
        self,
        *,
        scenes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Check visual descriptions for loaded or exploitative imagery.

        Categories:
          - AESTHETICIZED_SUFFERING: making atrocity look beautiful
          - DEHUMANIZATION: reducing people to faceless masses
          - HEROIC_FRAMING: imposing narrative onto experience
          - GRATUITOUS_DETAIL: exploitative depiction
        """
        flags: list[dict[str, Any]] = []

        for scene in scenes:
            visual = scene.get("visual_prompt", "")
            if not visual:
                continue
            idx = scene.get("index", 0)
            visual_lower = visual.lower()

            self._check_aestheticized(visual, visual_lower, idx, flags)
            self._check_dehumanization(visual, visual_lower, idx, flags)
            self._check_heroic_framing(visual, visual_lower, idx, flags)
            self._check_gratuitous(visual, visual_lower, idx, flags)

        logger.info(
            "PropagandaGuard (visual): checked %d scenes, %d flags",
            len(scenes), len(flags),
        )
        return flags

    @staticmethod
    def _check_aestheticized(
        visual: str,
        visual_lower: str,
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        patterns = [
            (r"\bbeautiful\s+(?:sunset|sunrise|light|sky)\s+over\s+(?:the\s+)?camp\b", "beautiful sunset over camp"),
            (r"\bdramatic\s+light\s+(?:rays?|beams?)\s+through\s+(?:barbed\s+wire|fence)\b", "dramatic light through barbed wire"),
            (r"\bgolden\s+(?:hour|light)\s+(?:on|over|through)\b", "golden light aestheticization"),
            (r"\bcinematic\s+(?:shot|composition|framing)\s+of\s+(?:suffering|pain|death)\b", "cinematic suffering"),
            (r"\bstunning\s+(?:vista|view)\s+of\b", "aestheticized view"),
        ]
        for pattern, label in patterns:
            if re.search(pattern, visual_lower):
                flags.append({
                    "scene_index": scene_idx,
                    "type": "AESTHETICIZED_SUFFERING",
                    "value": label,
                    "context": visual[:100],
                    "severity": "critical",
                    "suggestion": "Use restrained, documentary-style visual description",
                })

    @staticmethod
    def _check_dehumanization(
        visual: str,
        visual_lower: str,
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        patterns = [
            (r"\bmasses?\s+of\s+faceless\b", "faceless masses"),
            (r"\bcrowd\s+of\s+identical\b", "identical crowd"),
            (r"\bsea\s+of\s+(?:bodies|faces|people)\b", "dehumanizing mass"),
            (r"\bnumbered?\s+(?:figures?|people|prisoners?)\b", "numbered figures"),
            (r"\bfaceless\s+(?:figures?|crowd|people|prisoners?)\b", "faceless figures"),
        ]
        for pattern, label in patterns:
            if re.search(pattern, visual_lower):
                flags.append({
                    "scene_index": scene_idx,
                    "type": "DEHUMANIZATION",
                    "value": label,
                    "context": visual[:100],
                    "severity": "critical",
                    "suggestion": "Show individuals with dignity — faces, expressions, personal details",
                })

    @staticmethod
    def _check_heroic_framing(
        visual: str,
        visual_lower: str,
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        patterns = [
            (r"\btriumphant\s+figure\s+standing\s+tall\b", "triumphant figure"),
            (r"\bfist\s+raised\s+(?:against|toward|to)\s+(?:the\s+)?sky\b", "raised fist"),
            (r"\bheroic\s+(?:pose|stance|silhouette)\b", "heroic posing"),
            (r"\bvictorious\s+(?:march|stride|walk)\b", "victorious framing"),
            (r"\bdefiant\s+(?:figure|stance|gaze)\b", "defiant framing"),
        ]
        for pattern, label in patterns:
            if re.search(pattern, visual_lower):
                flags.append({
                    "scene_index": scene_idx,
                    "type": "HEROIC_FRAMING",
                    "value": label,
                    "context": visual[:100],
                    "severity": "high",
                    "suggestion": "Let the testimony speak — avoid imposed narrative framing",
                })

    @staticmethod
    def _check_gratuitous(
        visual: str,
        visual_lower: str,
        scene_idx: int,
        flags: list[dict[str, Any]],
    ) -> None:
        patterns = [
            (r"\bdetailed\s+(?:view|depiction|rendering)\s+of\s+(?:suffering|torture|death)\b", "detailed suffering"),
            (r"\bgraphic\s+(?:depiction|portrayal|illustration)\s+of\b", "graphic depiction"),
            (r"\bclose-?up\s+(?:of|on)\s+(?:wounds?|blood|injuries|suffering|pain)\b", "close-up of suffering"),
            (r"\bexplicit\s+(?:violence|death|torture)\b", "explicit violence"),
        ]
        for pattern, label in patterns:
            if re.search(pattern, visual_lower):
                flags.append({
                    "scene_index": scene_idx,
                    "type": "GRATUITOUS_DETAIL",
                    "value": label,
                    "context": visual[:100],
                    "severity": "critical",
                    "suggestion": "The testimony is powerful enough without visual exploitation",
                })

    def check_all(
        self,
        *,
        transcript: str,
        spec: dict[str, Any],
    ) -> dict[str, Any]:
        """Run both narration and visual prompt checks."""
        narration_result = self.check(transcript=transcript, spec=spec)
        visual_flags = self.check_visual_prompts(scenes=spec.get("scenes", []))

        narration_result["visual_flags"] = visual_flags
        narration_result["flags"].extend(visual_flags)

        if visual_flags:
            narration_result["clean"] = False
            flagged = len({f["scene_index"] for f in narration_result["flags"]})
            total = len(spec.get("scenes", []))
            narration_result["integrity_score"] = round(
                max(0.0, 1.0 - flagged / max(total, 1)), 3,
            )

        return narration_result


# ── Helpers ───────────────────────────────────────────────────────

def _clean_result(scenes_checked: int) -> dict[str, Any]:
    return {
        "clean": True,
        "flags": [],
        "scenes_checked": scenes_checked,
        "integrity_score": 1.0,
    }


def _excerpt(text: str, value: str, window: int = 60) -> str:
    idx = text.lower().find(value.lower())
    if idx < 0:
        return text[:window] + "…" if len(text) > window else text
    start = max(0, idx - 25)
    end = min(len(text), idx + len(value) + 35)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"
