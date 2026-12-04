"""Contract wrapper for the Emotional Classifier agent."""

from __future__ import annotations

from typing import Any

from app.agents.contract import AgentContract, ContractResult
from app.agents.emotional_classifier import EmotionalClassifier

_INPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["scenes"],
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
    },
    "additionalProperties": False,
}

_OUTPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["classifications"],
    "properties": {
        "classifications": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["scene_id", "dominant_tone", "tone_confidence_score"],
                "properties": {
                    "scene_id": {"type": "string"},
                    "dominant_tone": {"type": "string"},
                    "tone_confidence_score": {
                        "type": "number",
                        "minimum": 0.0,
                        "maximum": 1.0,
                    },
                    "secondary_tone": {"type": ["string", "null"]},
                    "secondary_tone_confidence": {"type": "number"},
                    "mixed_tone": {"type": "boolean"},
                },
            },
        },
    },
}


class EmotionalClassifierContract(AgentContract):
    """Contract-enforced emotional classification."""

    @property
    def name(self) -> str:
        return "EmotionalClassifier"

    @property
    def input_schema(self) -> dict[str, Any]:
        return _INPUT_SCHEMA

    @property
    def output_schema(self) -> dict[str, Any]:
        return _OUTPUT_SCHEMA

    def execute(self, validated_input: dict[str, Any]) -> ContractResult:
        classifier = EmotionalClassifier()
        result = classifier.classify(scenes=validated_input["scenes"])

        confidences = [
            c["tone_confidence_score"]
            for c in result.get("classifications", [])
        ]
        avg_confidence = (
            sum(confidences) / len(confidences) if confidences else 0.0
        )

        return ContractResult(
            output=result,
            confidence=avg_confidence,
            model_version="keyword-v2",
        )
