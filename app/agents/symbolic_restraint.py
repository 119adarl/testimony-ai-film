"""
Symbolic Restraint Planner — enforces minimal, transcript-grounded
symbolism in visual plans with arc-aware budgeting.

Hard constraints:
  - **Symbol budget** — max 5 symbolic elements across the entire film.
  - **Position-aware** — first 20 % of scenes get no symbols (let the
    testimony speak), middle 60 % get most, last 20 % gets at most 1.
  - **Max 1 symbol per scene** — symbols are earned, not distributed.
  - **Symbol must map to an explicit transcript object**.
  - **No metaphorical abstractions** or dramatic reinterpretation.
  - **Cross-scene dedup** — recurring objects get one symbol in the
    most impactful scene only.

Hybrid film rules:
  - **animated** — may include objects/environments from transcript,
    subtle atmospheric symbolism only.
  - **talking_head** — no symbolism (real footage of the speaker).
  - **photo** — no added symbolism (use photo as-is).
  - **composite** — symbolism only in the animated B-roll portion.
  - Heavy religious/political symbols rejected unless the survivor
    mentioned them explicitly.

Symbol proposal format::

    {
        "symbol": "empty chair at a table",
        "scene_index": 4,
        "transcript_grounding": "My mother's chair was always empty",
        "approved": True,
    }

Symbol weight scoring::

    weight = 0.4 * transcript_frequency
           + 0.3 * emotional_resonance
           + 0.3 * uniqueness

Usage::

    from app.agents.symbolic_restraint import SymbolicRestraintPlanner

    planner = SymbolicRestraintPlanner()
    result = planner.review(
        visual_plan=spec["visual_plan"],
        scenes=spec["scenes"],
        transcript=transcript,
    )
    for r in result["decisions"]:
        print(r["scene_id"], r["approved_symbol"], r["justification_narrative"])

    # Propose a new symbol:
    proposal = planner.propose_symbol(
        symbol="empty chair at a table",
        scene_index=4,
        scenes=spec["scenes"],
        transcript=transcript,
    )
    print(proposal["approved"], proposal["transcript_grounding"])
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Abstract / metaphorical patterns to reject ───────────────────

_ABSTRACT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bhope\b",
        r"\bfreedom\b",
        r"\bjustice\b",
        r"\bpeace\b",
        r"\binnocen(?:t|ce)\b",
        r"\btruth\b",
        r"\bbeauty\b",
        r"\beternity\b",
        r"\bimmortality\b",
        r"\bdestiny\b",
        r"\bfate\b",
        r"\bredemption\b",
        r"\bsalvation\b",
        r"\bsacrifice\b",
        r"\btriump(?:h|hant)\b",
        r"\bsuffering\s+(?:of|as)\b",
        r"\bmetaphor\b",
        r"\bsymbol(?:ism|ic|ize|izing)\b",
        r"\brepresent(?:s|ing|ation)?\b",
        r"\bembodi(?:es|ment|ed)\b",
        r"\ballegor(?:y|ical)\b",
    ]
]

# ── Dramatic reinterpretation patterns ───────────────────────────

_DRAMATIC_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bdramatic(?:ally)?\b",
        r"\bcinematic\b",
        r"\btheatrical\b",
        r"\bspotlight(?:ed)?\b",
        r"\bglowing\b",
        r"\bshimmering\b",
        r"\bradiating\b",
        r"\billuminat(?:ed|ing)\b",
        r"\bfloating\b",
        r"\bhovering\b",
        r"\bsurreal\b",
        r"\bmystical\b",
        r"\bethereal\b",
        r"\bsupernatural\b",
        r"\bexplosion\s+of\s+(?:light|color)\b",
    ]
]

# ── Heavy religious / political symbols (rejected unless in transcript) ──

_RELIGIOUS_POLITICAL_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\bcross(?:es)?\b",
        r"\bcrucifix\b",
        r"\bstar\s+of\s+david\b",
        r"\bmenorah\b",
        r"\brosary\b",
        r"\bprayer\s+shawl\b",
        r"\btallit\b",
        r"\bchurch\s+(?:bell|tower|spire)\b",
        r"\bangel(?:s|ic)?\b",
        r"\bhalo\b",
        r"\bdove(?:s)?\s+(?:in\s+flight|flying|soaring)\b",
        r"\bflag\b",
        r"\bnational\s+(?:symbol|emblem)\b",
        r"\bswastika\b",
        r"\bhammer\s+and\s+sickle\b",
        r"\bbarbed\s+wire\b",
        r"\byellow\s+star\b",
        r"\bstar\s+badge\b",
    ]
]

_SCENE_TYPES_NO_SYMBOLS = frozenset({"talking_head", "photo"})
_SCENE_TYPES_SYMBOL_OK = frozenset({"animated", "composite"})

_MAX_SYMBOL_BUDGET = 5

# ── Emotional keywords for resonance scoring ─────────────────────

_EMOTIONAL_KEYWORDS = frozenset({
    "death", "died", "killed", "fear", "afraid", "terrified",
    "love", "hope", "survived", "escape", "hell", "horror",
    "remember", "mother", "father", "child", "cried", "tears",
    "brave", "lost", "gone", "never", "burning", "pain",
    "hunger", "starving", "grave", "war", "camp",
})

# ── Concrete object extraction from symbol text ──────────────────

_ARTICLE_PREFIX = re.compile(
    r"^(?:a|an|the|one|single|pair\s+of|piece\s+of)\s+", re.IGNORECASE,
)
_ADJECTIVES = re.compile(
    r"\b(?:worn|old|faded|broken|empty|bare|still|quiet|small|simple|"
    r"dim|dark|distant|folded|plain|single|silent|stopped|untouched|"
    r"half-tended|low|parallel)\b",
    re.IGNORECASE,
)


def _extract_core_nouns(symbol_text: str) -> list[str]:
    """Pull the concrete noun(s) from a symbol description."""
    text = _ARTICLE_PREFIX.sub("", symbol_text.strip())
    text = _ADJECTIVES.sub("", text)
    text = re.sub(r",.*$", "", text)
    text = re.sub(r"\s+", " ", text).strip()

    words = [w.lower() for w in text.split() if len(w) >= 3]
    return words


class SymbolicRestraintPlanner:
    """Reviews and trims symbolic elements with arc-aware budgeting."""

    def review(
        self,
        *,
        visual_plan: dict[str, Any],
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, Any]:
        """Review each scene's symbols with budget and position awareness.

        Returns::

            {
                "decisions": [...],
                "total_scenes": 12,
                "scenes_with_symbol": 3,
                "scenes_cleared": 9,
                "total_rejected": 30,
                "symbol_budget": {"total": 4, "used": 3},
                "symbol_distribution": {
                    "suitcase": {"scene_id": "scene_05", "weight": 0.82},
                    ...
                }
            }
        """
        plans = visual_plan.get("visual_plans", [])
        n_scenes = len(plans)
        lower_transcript = transcript.lower()
        scene_text_map = self._build_scene_text_map(scenes, transcript)

        scene_indices: dict[str, int] = {
            p.get("scene_id", f"unknown_{i}"): i
            for i, p in enumerate(plans)
        }

        budget_total = self._compute_budget(n_scenes)

        scene_type_map: dict[str, str] = {}
        for s in scenes:
            sid = s.get("scene_id", s.get("id", "unknown"))
            scene_type_map[sid] = s.get("scene_type", "animated")

        # Phase 1: evaluate every symbol — reject bad ones, score good ones
        candidates: list[dict[str, Any]] = []
        rejected_log: dict[str, list[tuple[str, str]]] = {}

        for plan in plans:
            scene_id = plan.get("scene_id", "unknown")
            symbols = plan.get("symbolic_elements", [])
            scene_text = scene_text_map.get(scene_id, "").lower()
            scene_type = scene_type_map.get(scene_id, "animated")

            for sym in symbols:
                rejection = self._check_rejection(
                    sym, scene_text, lower_transcript,
                    scene_type=scene_type,
                )
                if rejection:
                    rejected_log.setdefault(scene_id, []).append(
                        (sym, self._rejection_narrative(sym, rejection))
                    )
                else:
                    weight = self._score_symbol(
                        sym, scene_text, lower_transcript, scenes,
                    )
                    candidates.append({
                        "scene_id": scene_id,
                        "symbol": sym,
                        "weight": weight,
                        "scene_index": scene_indices.get(scene_id, 0),
                        "core_nouns": _extract_core_nouns(sym),
                    })

        # Phase 2: group by core noun for recurrence handling
        noun_groups = self._group_by_object(candidates)

        # Phase 3: allocate within budget and position constraints
        approved_list = self._allocate_symbols(
            noun_groups, n_scenes, budget_total, rejected_log,
        )

        approved_map: dict[str, dict[str, Any]] = {
            a["scene_id"]: a for a in approved_list
        }

        # Phase 4: build decisions
        decisions: list[dict[str, Any]] = []
        total_rejected = 0
        symbol_distribution: dict[str, dict[str, Any]] = {}

        for plan in plans:
            scene_id = plan.get("scene_id", "unknown")
            symbols = plan.get("symbolic_elements", [])
            scene_text = scene_text_map.get(scene_id, "").lower()

            approved_entry = approved_map.get(scene_id)
            approved_sym = approved_entry["symbol"] if approved_entry else None

            justification_ref = None
            justification_nar = None
            if approved_sym:
                justification_ref = self._find_justification(
                    approved_sym, scene_text, lower_transcript,
                )
                justification_nar = self._approved_narrative(
                    approved_sym, justification_ref,
                )
                core = _extract_core_nouns(approved_sym)
                dist_key = core[0] if core else approved_sym.lower()
                symbol_distribution[dist_key] = {
                    "scene_id": scene_id,
                    "weight": approved_entry["weight"],
                }

            rej_syms: list[str] = []
            rej_reasons: list[str] = []

            for sym in symbols:
                if sym == approved_sym:
                    continue
                reason = self._find_rejection_reason(
                    scene_id, sym, rejected_log,
                )
                rej_syms.append(sym)
                rej_reasons.append(reason)

            total_rejected += len(rej_syms)

            decisions.append({
                "scene_id": scene_id,
                "approved_symbol": approved_sym,
                "justification_reference": justification_ref,
                "justification_narrative": justification_nar,
                "rejected_symbols": rej_syms,
                "rejection_reasons": rej_reasons,
            })

        scenes_with = sum(1 for d in decisions if d["approved_symbol"])
        scenes_cleared = len(decisions) - scenes_with

        proposals: list[dict[str, Any]] = []
        for d in decisions:
            if d["approved_symbol"]:
                proposals.append({
                    "symbol": d["approved_symbol"],
                    "scene_index": scene_indices.get(d["scene_id"], 0),
                    "transcript_grounding": d["justification_reference"],
                    "approved": True,
                })
            for sym, reason in zip(
                d.get("rejected_symbols", []),
                d.get("rejection_reasons", []),
            ):
                proposals.append({
                    "symbol": sym,
                    "scene_index": scene_indices.get(d["scene_id"], 0),
                    "transcript_grounding": None,
                    "approved": False,
                })

        logger.info(
            "SymbolicRestraint: %d scenes, %d with symbol, %d cleared, "
            "%d rejected, budget %d/%d",
            len(decisions), scenes_with, scenes_cleared, total_rejected,
            len(approved_list), budget_total,
        )

        return {
            "decisions": decisions,
            "total_scenes": len(decisions),
            "scenes_with_symbol": scenes_with,
            "scenes_cleared": scenes_cleared,
            "total_rejected": total_rejected,
            "symbol_budget": {
                "total": budget_total,
                "used": len(approved_list),
            },
            "symbol_distribution": symbol_distribution,
            "proposals": proposals,
        }

    def review_and_apply(
        self,
        *,
        spec: dict[str, Any],
        transcript: str,
    ) -> dict[str, Any]:
        """Review symbols and update the spec's visual plan in place."""
        visual_plan = spec.get("visual_plan") or {"visual_plans": []}
        scenes = spec.get("scenes", [])

        result = self.review(
            visual_plan=visual_plan,
            scenes=scenes,
            transcript=transcript,
        )

        by_id = {d["scene_id"]: d for d in result["decisions"]}
        for plan in visual_plan.get("visual_plans", []):
            sid = plan.get("scene_id", "unknown")
            decision = by_id.get(sid)
            if decision:
                approved = decision["approved_symbol"]
                plan["symbolic_elements"] = [approved] if approved else []

        spec["symbolic_restraint"] = result
        return spec

    # ── Symbol proposal ────────────────────────────────────────────

    def propose_symbol(
        self,
        *,
        symbol: str,
        scene_index: int,
        scenes: list[dict[str, Any]],
        transcript: str,
        current_budget_used: int = 0,
    ) -> dict[str, Any]:
        """Evaluate a single symbol proposal and return a verdict.

        Returns::

            {
                "symbol": "empty chair at a table",
                "scene_index": 4,
                "transcript_grounding": "My mother's chair was always empty",
                "approved": True,
                "reason": "...",
                "budget_remaining": 3,
            }
        """
        lower_transcript = transcript.lower()

        scene = scenes[scene_index] if scene_index < len(scenes) else {}
        scene_id = scene.get("scene_id", scene.get("id", f"scene_{scene_index}"))
        scene_type = scene.get("scene_type", "animated")
        scene_text = (
            scene.get("narration", "")
            or scene.get("scene_summary", "")
            or ""
        )

        budget_total = self._compute_budget(len(scenes))
        budget_remaining = budget_total - current_budget_used

        if budget_remaining <= 0:
            return {
                "symbol": symbol,
                "scene_index": scene_index,
                "transcript_grounding": None,
                "approved": False,
                "reason": (
                    f"Symbol budget exhausted ({current_budget_used}/"
                    f"{budget_total} used)"
                ),
                "budget_remaining": 0,
            }

        rejection = self._check_rejection(
            symbol, scene_text.lower(), lower_transcript,
            scene_type=scene_type,
        )

        if rejection:
            return {
                "symbol": symbol,
                "scene_index": scene_index,
                "transcript_grounding": None,
                "approved": False,
                "reason": self._rejection_narrative(symbol, rejection),
                "budget_remaining": budget_remaining,
            }

        grounding = self._find_justification(
            symbol, scene_text, transcript,
        )

        return {
            "symbol": symbol,
            "scene_index": scene_index,
            "transcript_grounding": grounding,
            "approved": True,
            "reason": self._approved_narrative(symbol, grounding),
            "budget_remaining": budget_remaining - 1,
        }

    # ── Budget computation ────────────────────────────────────────

    @staticmethod
    def _compute_budget(n_scenes: int) -> int:
        if n_scenes <= 6:
            return 2
        if n_scenes <= 10:
            return 3
        if n_scenes <= 15:
            return 4
        return min(5, _MAX_SYMBOL_BUDGET)

    # ── Symbol weight scoring ─────────────────────────────────────

    @staticmethod
    def _score_symbol(
        symbol: str,
        scene_text: str,
        full_transcript: str,
        scenes: list[dict[str, Any]],
    ) -> float:
        """Score a symbol candidate: 0.4*frequency + 0.3*resonance + 0.3*uniqueness."""
        core_nouns = _extract_core_nouns(symbol)

        # Frequency: how often the object appears in the full transcript
        freq = 0
        for noun in core_nouns:
            pat = re.compile(r"\b" + re.escape(noun) + r"\b", re.IGNORECASE)
            freq += len(pat.findall(full_transcript))

        if freq >= 3:
            freq_score = 1.0
        elif freq == 2:
            freq_score = 0.66
        elif freq == 1:
            freq_score = 0.33
        else:
            freq_score = 0.0

        # Resonance: does the object appear near emotional keywords?
        resonance = 0.0
        for noun in core_nouns:
            pat = re.compile(
                r"[^.!?]*\b" + re.escape(noun) + r"\b[^.!?]*",
                re.IGNORECASE,
            )
            for m in pat.finditer(full_transcript):
                sentence = m.group(0).lower()
                count = sum(1 for ek in _EMOTIONAL_KEYWORDS if ek in sentence)
                resonance = max(resonance, min(1.0, count / 3))

        # Uniqueness: how many scenes mention this object?
        mention_count = 0
        for scene in scenes:
            narration = (
                scene.get("narration", "")
                or scene.get("scene_summary", "")
                or ""
            ).lower()
            for noun in core_nouns:
                if re.search(r"\b" + re.escape(noun) + r"\b", narration):
                    mention_count += 1
                    break

        if mention_count <= 1:
            uniq_score = 1.0
        elif mention_count == 2:
            uniq_score = 0.5
        else:
            uniq_score = max(0.1, 1.0 - mention_count * 0.15)

        return round(0.4 * freq_score + 0.3 * resonance + 0.3 * uniq_score, 3)

    # ── Recurrence grouping ───────────────────────────────────────

    @staticmethod
    def _group_by_object(
        candidates: list[dict[str, Any]],
    ) -> dict[tuple[str, ...], list[dict[str, Any]]]:
        """Group candidates by their core noun(s) for dedup."""
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        for c in candidates:
            key = tuple(sorted(c["core_nouns"][:2]))
            if not key:
                key = (c["symbol"].lower(),)
            groups.setdefault(key, []).append(c)
        return groups

    # ── Position-aware allocation ─────────────────────────────────

    @staticmethod
    def _allocate_symbols(
        noun_groups: dict[tuple[str, ...], list[dict[str, Any]]],
        n_scenes: int,
        budget_total: int,
        rejected_log: dict[str, list[tuple[str, str]]],
    ) -> list[dict[str, Any]]:
        """Select which symbols to approve within budget and position rules.

        Handles cross-scene dedup: each object type gets at most one
        scene, chosen by weight then position preference.
        """
        first_end = max(1, int(n_scenes * 0.2))
        last_start = max(first_end + 1, int(n_scenes * 0.8))

        def _position_key(c: dict[str, Any]) -> tuple[float, int, int]:
            idx = c["scene_index"]
            in_middle = first_end <= idx < last_start
            return (-c["weight"], 0 if in_middle else 1, idx)

        # Rank object groups by their best candidate's weight
        ranked: list[tuple[float, tuple[str, ...], list[dict[str, Any]]]] = []
        for key, group in noun_groups.items():
            best_weight = max(c["weight"] for c in group)
            ranked.append((best_weight, key, group))
        ranked.sort(key=lambda r: -r[0])

        approved: list[dict[str, Any]] = []
        remaining = budget_total
        scenes_used: set[str] = set()
        last_zone_count = 0

        for _, _, group in ranked:
            if remaining <= 0:
                for c in group:
                    rejected_log.setdefault(c["scene_id"], []).append((
                        c["symbol"],
                        f"Rejected: '{c['symbol']}' — symbol budget of "
                        f"{budget_total} is exhausted",
                    ))
                continue

            group.sort(key=_position_key)

            placed = False
            placed_candidate = None

            for c in group:
                idx = c["scene_index"]

                if c["scene_id"] in scenes_used:
                    continue
                if idx < first_end:
                    continue
                if idx >= last_start and last_zone_count >= 1:
                    continue

                approved.append(c)
                scenes_used.add(c["scene_id"])
                remaining -= 1
                if idx >= last_start:
                    last_zone_count += 1
                placed = True
                placed_candidate = c
                break

            # Reject all other candidates in this group
            for c in group:
                if c is placed_candidate:
                    continue
                idx = c["scene_index"]
                if placed_candidate:
                    reason = (
                        f"Rejected: '{c['symbol']}' — same object in "
                        f"multiple scenes, kept in "
                        f"{placed_candidate['scene_id']}"
                    )
                elif idx < first_end:
                    reason = (
                        f"Rejected: '{c['symbol']}' — scene is in the "
                        f"opening 20% (position {idx + 1}/{n_scenes}), "
                        f"no symbols allowed"
                    )
                else:
                    reason = (
                        f"Rejected: '{c['symbol']}' — no valid position "
                        f"available within budget"
                    )
                rejected_log.setdefault(c["scene_id"], []).append(
                    (c["symbol"], reason)
                )

        return approved

    # ── Scene text map ────────────────────────────────────────────

    @staticmethod
    def _build_scene_text_map(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, str]:
        """Build a mapping of scene_id -> scene narration/summary text."""
        text_map: dict[str, str] = {}
        for scene in scenes:
            sid = scene.get("scene_id", scene.get("id", "unknown"))

            ref_start = scene.get("transcript_reference_start")
            ref_end = scene.get("transcript_reference_end")
            if (
                isinstance(ref_start, int) and isinstance(ref_end, int)
                and 0 <= ref_start < ref_end <= len(transcript)
            ):
                text_map[sid] = transcript[ref_start:ref_end]
                continue

            narration = scene.get("narration", "")
            if narration:
                text_map[sid] = narration
                continue

            text_map[sid] = scene.get("scene_summary", "")

        return text_map

    # ── Rejection checks ──────────────────────────────────────────

    def _check_rejection(
        self,
        symbol: str,
        scene_text: str,
        full_transcript: str,
        *,
        scene_type: str | None = None,
    ) -> str | None:
        """Check if a symbol should be rejected. Returns reason or None.

        Args:
            symbol: The proposed symbol description.
            scene_text: The narration text for this scene.
            full_transcript: The full transcript.
            scene_type: The scene type (animated/talking_head/photo/composite).
        """
        if scene_type and scene_type in _SCENE_TYPES_NO_SYMBOLS:
            return (
                f"SCENE_TYPE: '{symbol}' — {scene_type} scenes do not "
                f"use symbolic elements"
            )

        for pat in _ABSTRACT_PATTERNS:
            if pat.search(symbol):
                return f"ABSTRACT: '{symbol}' contains metaphorical abstraction"

        for pat in _DRAMATIC_PATTERNS:
            if pat.search(symbol):
                return f"DRAMATIC: '{symbol}' uses theatrical staging"

        for pat in _RELIGIOUS_POLITICAL_PATTERNS:
            if pat.search(symbol):
                core_nouns = _extract_core_nouns(symbol)
                if not self._is_grounded(core_nouns, scene_text, full_transcript):
                    return (
                        f"RELIGIOUS_POLITICAL: '{symbol}' — heavy religious "
                        f"or political symbol not mentioned by the survivor"
                    )

        core_nouns = _extract_core_nouns(symbol)
        if not core_nouns:
            return f"NO_OBJECT: '{symbol}' has no identifiable concrete object"

        grounded = self._is_grounded(core_nouns, scene_text, full_transcript)
        if not grounded:
            return (
                f"UNGROUNDED: '{symbol}' — core nouns {core_nouns} "
                f"not found in transcript"
            )

        return None

    @staticmethod
    def _is_grounded(
        core_nouns: list[str],
        scene_text: str,
        full_transcript: str,
    ) -> bool:
        """Check if any core noun appears in the scene or full transcript."""
        for noun in core_nouns:
            pattern = re.compile(r"\b" + re.escape(noun) + r"\b", re.IGNORECASE)
            if pattern.search(scene_text):
                return True
            if pattern.search(full_transcript):
                return True
        return False

    # ── Justification reference ───────────────────────────────────

    @staticmethod
    def _find_justification(
        symbol: str,
        scene_text: str,
        full_transcript: str,
    ) -> str | None:
        """Find the transcript substring that justifies this symbol."""
        core_nouns = _extract_core_nouns(symbol)
        for noun in core_nouns:
            pattern = re.compile(
                r"[^.!?]*\b" + re.escape(noun) + r"\b[^.!?]*[.!?]?",
                re.IGNORECASE,
            )
            m = pattern.search(scene_text)
            if m:
                ref = m.group(0).strip()
                if len(ref) > 120:
                    ref = ref[:117] + "..."
                return ref

            m = pattern.search(full_transcript)
            if m:
                ref = m.group(0).strip()
                if len(ref) > 120:
                    ref = ref[:117] + "..."
                return ref

        return None

    # ── Narrative generation ──────────────────────────────────────

    @staticmethod
    def _approved_narrative(
        symbol: str,
        justification_ref: str | None,
    ) -> str:
        """Generate a 1-sentence justification for an approved symbol."""
        core = _extract_core_nouns(symbol)
        noun = core[0] if core else symbol.lower()
        if justification_ref:
            return (
                f"The {noun} appears because the speaker describes: "
                f"\"{justification_ref}\" — the {noun} IS the testimony."
            )
        return f"The {noun} is grounded in the transcript."

    @staticmethod
    def _rejection_narrative(symbol: str, technical_reason: str) -> str:
        """Convert a technical rejection code to a human-readable narrative."""
        if "SCENE_TYPE" in technical_reason:
            return (
                f"Rejected: '{symbol}' — this scene type uses real "
                f"footage/photos, no symbolic elements needed"
            )
        if "ABSTRACT" in technical_reason:
            return (
                f"Rejected: '{symbol}' — metaphorical abstraction, "
                f"not a concrete object from the testimony"
            )
        if "DRAMATIC" in technical_reason:
            return (
                f"Rejected: '{symbol}' — theatrical staging, "
                f"not a plain object from the testimony"
            )
        if "RELIGIOUS_POLITICAL" in technical_reason:
            return (
                f"Rejected: '{symbol}' — heavy religious or political "
                f"symbol not mentioned by the survivor"
            )
        if "UNGROUNDED" in technical_reason:
            return (
                f"Rejected: '{symbol}' — not mentioned in the "
                f"transcript, cannot be grounded in testimony"
            )
        if "NO_OBJECT" in technical_reason:
            return (
                f"Rejected: '{symbol}' — no concrete object identified"
            )
        return f"Rejected: '{symbol}' — {technical_reason}"

    @staticmethod
    def _find_rejection_reason(
        scene_id: str,
        symbol: str,
        rejected_log: dict[str, list[tuple[str, str]]],
    ) -> str:
        """Look up the rejection reason for a symbol in a scene."""
        for sym, reason in rejected_log.get(scene_id, []):
            if sym == symbol:
                return reason
        return f"Rejected: '{symbol}' — not selected within the symbol budget"

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(result: dict[str, Any]) -> list[str]:
        """Validate symbolic restraint output. Returns issues (empty = ok)."""
        issues: list[str] = []
        decisions = result.get("decisions", [])

        if not decisions:
            issues.append("NO_DECISIONS: planner produced zero decisions")
            return issues

        for d in decisions:
            sid = d.get("scene_id", "unknown")

            approved = d.get("approved_symbol")
            justification = d.get("justification_reference")

            if approved and not justification:
                issues.append(
                    f"UNJUSTIFIED: {sid} approved '{approved}' "
                    f"but has no justification reference"
                )

            rejected = d.get("rejected_symbols", [])
            reasons = d.get("rejection_reasons", [])
            if len(rejected) != len(reasons):
                issues.append(
                    f"REASON_MISMATCH: {sid} has {len(rejected)} rejected "
                    f"but {len(reasons)} reasons"
                )

        budget = result.get("symbol_budget", {})
        used = budget.get("used", 0)
        total = budget.get("total", 0)
        if used > total:
            issues.append(
                f"BUDGET_EXCEEDED: used {used} symbols but budget is {total}"
            )

        multi = [
            d["scene_id"] for d in decisions
            if d.get("approved_symbol") is not None
            and isinstance(d.get("approved_symbol"), list)
            and len(d["approved_symbol"]) > 1
        ]
        if multi:
            issues.append(
                f"MULTI_SYMBOL: scenes {multi} have more than 1 approved symbol"
            )

        return issues
