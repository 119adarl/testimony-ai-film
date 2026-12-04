"""Contract wrapper for the Symbolic Restraint Planner agent."""

from __future__ import annotations

from typing import Any

from app.agents.contract import AgentContract, ContractResult
from app.agents.symbolic_restraint import SymbolicRestraintPlanner

_INPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["visual_plan", "scenes", "transcript"],
    "properties": {
        "visual_plan": {
            "type": "object",
            "required": ["visual_plans"],
            "properties": {
                "visual_plans": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["scene_id"],
                        "properties": {
                            "scene_id": {"type": "string"},
                            "symbolic_elements": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "narration": {"type": "string"},
                },
            },
        },
        "transcript": {"type": "string", "minLength": 1},
    },
    "additionalProperties": False,
}

_OUTPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["decisions", "total_scenes"],
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["scene_id", "approved_symbol"],
                "properties": {
                    "scene_id": {"type": "string"},
                    "approved_symbol": {"type": ["string", "null"]},
                    "justification_reference": {"type": ["string", "null"]},
                    "justification_narrative": {"type": ["string", "null"]},
                    "rejected_symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "rejection_reasons": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
            },
        },
        "total_scenes": {"type": "integer", "minimum": 0},
        "scenes_with_symbol": {"type": "integer", "minimum": 0},
        "scenes_cleared": {"type": "integer", "minimum": 0},
        "total_rejected": {"type": "integer", "minimum": 0},
    },
}


class SymbolicRestraintContract(AgentContract):
    """Contract-enforced symbolic restraint review."""

    @property
    def name(self) -> str:
        return "SymbolicRestraintPlanner"

    @property
    def input_schema(self) -> dict[str, Any]:
        return _INPUT_SCHEMA

    @property
    def output_schema(self) -> dict[str, Any]:
        return _OUTPUT_SCHEMA

    def execute(self, validated_input: dict[str, Any]) -> ContractResult:
        planner = SymbolicRestraintPlanner()
        result = planner.review(
            visual_plan=validated_input["visual_plan"],
            scenes=validated_input["scenes"],
            transcript=validated_input["transcript"],
        )

        return ContractResult(
            output=result,
            confidence=1.0,
            model_version="budget-v2",
        )
