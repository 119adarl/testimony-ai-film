"""Contract wrapper for the Dialogue Extractor agent."""

from __future__ import annotations

from typing import Any

from app.agents.contract import AgentContract, ContractResult
from app.agents.dialogue_extractor import DialogueExtractor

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
    },
    "additionalProperties": False,
}

_OUTPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["scene_quotes", "total_quotes"],
    "properties": {
        "scene_quotes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["scene_id", "direct_quotes"],
                "properties": {
                    "scene_id": {"type": "string"},
                    "direct_quotes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["text"],
                            "properties": {
                                "text": {"type": "string"},
                                "attribution": {"type": ["string", "null"]},
                                "transcript_offset": {"type": "integer"},
                                "quote_emotion": {"type": ["string", "null"]},
                            },
                        },
                    },
                },
            },
        },
        "total_quotes": {"type": "integer", "minimum": 0},
        "scenes_with_dialogue": {"type": "integer", "minimum": 0},
        "dialogue_ratio": {"type": "number"},
    },
}


class DialogueExtractorContract(AgentContract):
    """Contract-enforced dialogue extraction."""

    @property
    def name(self) -> str:
        return "DialogueExtractor"

    @property
    def input_schema(self) -> dict[str, Any]:
        return _INPUT_SCHEMA

    @property
    def output_schema(self) -> dict[str, Any]:
        return _OUTPUT_SCHEMA

    def execute(self, validated_input: dict[str, Any]) -> ContractResult:
        extractor = DialogueExtractor()
        result = extractor.extract(
            scenes=validated_input["scenes"],
            transcript=validated_input["transcript"],
        )

        return ContractResult(
            output=result,
            confidence=1.0,
            model_version="regex-v2",
        )
