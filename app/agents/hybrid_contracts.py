"""
Hybrid-pipeline contracts — validate scene-type assignments, visual
prompts, and overall hybrid filmspec integrity.

These are ``PostConditionContract`` implementations: they check data
that has already been produced rather than wrapping agent execution.
Violations are logged as warnings and never crash the pipeline.

Usage::

    from app.agents.hybrid_contracts import (
        HybridPipelineContract,
        SceneTypeContract,
        VisualPromptContract,
        register_hybrid_contracts,
    )
    from app.agents.contract import ContractRegistry

    registry = ContractRegistry()
    register_hybrid_contracts(registry)

    issues = registry.validate("HybridPipelineContract", spec)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.agents.contract import PostConditionContract, ContractRegistry

VALID_SCENE_TYPES = frozenset({
    "animated", "talking_head", "composite", "photo",
})

_MAX_CONSECUTIVE_SAME_TYPE = 3

_FACE_PATTERNS = re.compile(
    r"\b(?:face|facial|portrait|eyes|nose|mouth|lips|forehead|"
    r"cheeks|chin|eyebrow|eyelash|wrinkle|complexion|skin\s+tone)\b",
    re.IGNORECASE,
)

_ANACHRONISM_PATTERNS = re.compile(
    r"\b(?:smartphone|cellphone|laptop|computer|internet|wifi|"
    r"television|TV\b|selfie|drone|satellite|LED|neon|plastic\s+bag|"
    r"sneakers|jeans|t-shirt|hoodie|headphones|earbuds)\b",
    re.IGNORECASE,
)


class HybridPipelineContract(PostConditionContract):
    """Validates the overall hybrid filmspec.

    Post-conditions:
      - Every scene has a valid ``scene_type``.
      - First scene shows the speaker (``talking_head`` or ``composite``).
      - Last scene shows the speaker (``talking_head`` or ``composite``).
      - At least two different scene types are present.
      - FilmSpec has required top-level fields.
    """

    @property
    def name(self) -> str:
        return "HybridPipelineContract"

    def validate(self, data: dict[str, Any]) -> list[str]:
        issues: list[str] = []
        scenes = data.get("scenes", [])

        if not scenes:
            issues.append("NO_SCENES: filmspec has no scenes")
            return issues

        if not data.get("speaker_name"):
            issues.append("NO_SPEAKER: filmspec missing speaker_name")

        scene_types_present: set[str] = set()

        for i, scene in enumerate(scenes):
            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i}"))
            st = scene.get("scene_type")

            if st is None:
                issues.append(
                    f"MISSING_TYPE: {scene_id} has no scene_type"
                )
            elif st not in VALID_SCENE_TYPES:
                issues.append(
                    f"INVALID_TYPE: {scene_id} has scene_type "
                    f"'{st}' (valid: {sorted(VALID_SCENE_TYPES)})"
                )
            else:
                scene_types_present.add(st)

        speaker_types = {"talking_head", "composite"}

        if scenes:
            first_type = scenes[0].get("scene_type")
            if first_type not in speaker_types:
                issues.append(
                    f"FIRST_SCENE: first scene should show the speaker "
                    f"(talking_head/composite), got '{first_type}'"
                )

            last_type = scenes[-1].get("scene_type")
            if last_type not in speaker_types:
                issues.append(
                    f"LAST_SCENE: last scene should show the speaker "
                    f"(talking_head/composite), got '{last_type}'"
                )

        if len(scene_types_present) < 2:
            issues.append(
                f"NOT_HYBRID: only {len(scene_types_present)} scene "
                f"type(s) used — a hybrid film needs at least 2"
            )

        return issues


class SceneTypeContract(PostConditionContract):
    """Validates scene_type assignments for variety and consistency.

    Post-conditions:
      - Every scene has ``scene_type`` in ``VALID_SCENE_TYPES``.
      - At least 2 different scene types (it's a HYBRID).
      - No more than 3 consecutive same-type scenes.
    """

    @property
    def name(self) -> str:
        return "SceneTypeContract"

    def validate(self, data: dict[str, Any]) -> list[str]:
        issues: list[str] = []
        scenes = data.get("scenes", [])

        if not scenes:
            return issues

        types_used: set[str] = set()
        consecutive_count = 1
        prev_type: str | None = None

        for i, scene in enumerate(scenes):
            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i}"))
            st = scene.get("scene_type")

            if st is None:
                issues.append(
                    f"MISSING_TYPE: {scene_id} has no scene_type"
                )
                prev_type = None
                consecutive_count = 1
                continue

            if st not in VALID_SCENE_TYPES:
                issues.append(
                    f"INVALID_TYPE: {scene_id} has scene_type '{st}'"
                )

            types_used.add(st)

            if st == prev_type:
                consecutive_count += 1
                if consecutive_count > _MAX_CONSECUTIVE_SAME_TYPE:
                    issues.append(
                        f"CONSECUTIVE: {consecutive_count} consecutive "
                        f"'{st}' scenes ending at {scene_id} "
                        f"(max {_MAX_CONSECUTIVE_SAME_TYPE})"
                    )
            else:
                consecutive_count = 1
            prev_type = st

        if len(types_used) < 2 and len(scenes) >= 2:
            issues.append(
                f"NOT_HYBRID: only {len(types_used)} scene type(s) "
                f"used — need at least 2 for a hybrid film"
            )

        return issues


class VisualPromptContract(PostConditionContract):
    """Validates that visual prompts are grounded and appropriate.

    Post-conditions (per animated/composite scene):
      - Prompt length 20–500 characters.
      - No faces described (animated scenes don't depict real people).
      - No modern anachronisms.
      - At least one key noun from the narration is present.
    """

    @property
    def name(self) -> str:
        return "VisualPromptContract"

    def validate(self, data: dict[str, Any]) -> list[str]:
        issues: list[str] = []
        scenes = data.get("scenes", [])

        for i, scene in enumerate(scenes):
            scene_id = scene.get("scene_id", scene.get("id", f"scene_{i}"))
            scene_type = scene.get("scene_type", "animated")

            if scene_type in ("talking_head", "photo"):
                continue

            prompt = scene.get("image_prompt", "")
            if not prompt:
                continue

            if len(prompt) < 20:
                issues.append(
                    f"PROMPT_SHORT: {scene_id} prompt is only "
                    f"{len(prompt)} chars (min 20)"
                )
            elif len(prompt) > 500:
                issues.append(
                    f"PROMPT_LONG: {scene_id} prompt is "
                    f"{len(prompt)} chars (max 500)"
                )

            if _FACE_PATTERNS.search(prompt):
                match = _FACE_PATTERNS.search(prompt)
                issues.append(
                    f"FACE_DESCRIBED: {scene_id} prompt describes "
                    f"a face ('{match.group(0) if match else '?'}') — "
                    f"animated scenes should not depict real faces"
                )

            if _ANACHRONISM_PATTERNS.search(prompt):
                match = _ANACHRONISM_PATTERNS.search(prompt)
                issues.append(
                    f"ANACHRONISM: {scene_id} prompt contains "
                    f"modern object ('{match.group(0) if match else '?'}')"
                )

            narration = (
                scene.get("narration", "")
                or scene.get("scene_summary", "")
                or ""
            )
            if narration and prompt:
                narr_nouns = self._extract_key_nouns(narration)
                prompt_lower = prompt.lower()
                if narr_nouns and not any(n in prompt_lower for n in narr_nouns):
                    issues.append(
                        f"UNGROUNDED: {scene_id} prompt shares no "
                        f"key nouns with narration "
                        f"(narration nouns: {narr_nouns[:5]})"
                    )

        return issues

    @staticmethod
    def _extract_key_nouns(text: str) -> list[str]:
        """Extract content words (>= 4 chars, not stop words)."""
        _STOP = frozenset({
            "the", "a", "an", "and", "or", "but", "in", "on", "at",
            "to", "for", "of", "with", "by", "from", "is", "was",
            "were", "are", "be", "been", "being", "have", "has",
            "had", "do", "does", "did", "will", "would", "could",
            "should", "may", "might", "shall", "can", "not", "this",
            "that", "it", "its", "they", "them", "their", "there",
            "then", "than", "what", "when", "where", "which", "who",
            "whom", "whose", "how", "about", "into", "over", "after",
            "before", "between", "through", "during", "because",
            "very", "just", "also", "some", "more", "most", "other",
            "only", "still", "even", "back", "well", "much", "many",
        })
        words = re.findall(r"[a-z]{4,}", text.lower())
        return [w for w in words if w not in _STOP][:10]


def register_hybrid_contracts(registry: ContractRegistry) -> None:
    """Register all hybrid-pipeline contracts with the registry."""
    registry.register(HybridPipelineContract())
    registry.register(SceneTypeContract())
    registry.register(VisualPromptContract())
