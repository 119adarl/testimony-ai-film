"""Contract wrapper for the Transcript Integrity Validator agent."""

from __future__ import annotations

from typing import Any

from app.agents.contract import AgentContract, ContractResult
from app.agents.transcript_integrity import TranscriptIntegrityValidator

_INPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["scenes", "transcript"],
    "properties": {
        "scenes": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["id", "narration"],
                "properties": {
                    "id": {"type": "string"},
                    "narration": {"type": "string"},
                },
            },
        },
        "transcript": {"type": "string", "minLength": 1},
        "tolerance": {
            "type": "string",
            "enum": ["strict", "normal", "relaxed"],
        },
    },
    "additionalProperties": False,
}

_OUTPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["integrity_score", "scenes_checked", "violations"],
    "properties": {
        "integrity_score": {
            "type": "number",
            "minimum": 0.0,
            "maximum": 1.0,
        },
        "scenes_checked": {"type": "integer", "minimum": 0},
        "scenes_passed": {"type": "integer", "minimum": 0},
        "scenes_failed": {"type": "integer", "minimum": 0},
        "violations": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["scene_id", "narration_fragment", "match_status"],
                "properties": {
                    "scene_id": {"type": "string"},
                    "narration_fragment": {"type": "string"},
                    "match_status": {
                        "type": "string",
                        "enum": ["exact", "missing", "modified"],
                    },
                    "diff_detail": {"type": "string"},
                },
            },
        },
        "total_words_in_narration": {"type": "integer"},
        "total_words_in_transcript": {"type": "integer"},
        "coverage_ratio": {"type": "number"},
        "verbatim_ratio": {"type": "number"},
    },
}


class TranscriptIntegrityContract(AgentContract):
    """Contract-enforced transcript integrity validation."""

    @property
    def name(self) -> str:
        return "TranscriptIntegrityValidator"

    @property
    def input_schema(self) -> dict[str, Any]:
        return _INPUT_SCHEMA

    @property
    def output_schema(self) -> dict[str, Any]:
        return _OUTPUT_SCHEMA

    def execute(self, validated_input: dict[str, Any]) -> ContractResult:
        validator = TranscriptIntegrityValidator()
        tolerance = validated_input.get("tolerance", "strict")

        result = validator.validate(
            scenes=validated_input["scenes"],
            transcript=validated_input["transcript"],
            tolerance=tolerance,
        )

        return ContractResult(
            output=result,
            confidence=result["integrity_score"],
            model_version="substring-v2",
        )
