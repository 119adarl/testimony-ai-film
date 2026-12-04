"""
FilmSpec generator agent — wraps the generator with contract enforcement.

Guarantees that every generated FilmSpec passes both the JSON Schema
and the contract's confidence / metadata requirements.
"""

from __future__ import annotations

from typing import Any

from app.agents.contract import AgentContract, ContractResult
from app.config import settings


_INPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["transcript"],
    "properties": {
        "transcript": {"type": "string", "minLength": 1},
        "speaker_name": {"type": "string"},
        "source_archive": {"type": "string"},
        "year_recorded": {"type": "integer", "minimum": 1900, "maximum": 2100},
        "language": {"type": "string", "pattern": "^[a-z]{2}(-[A-Z]{2})?$"},
    },
    "additionalProperties": False,
}


class FilmSpecAgent(AgentContract):
    """Contract-enforced FilmSpec generation."""

    def __init__(self, llm_client: Any | None = None) -> None:
        self._llm_client = llm_client
        self._output_schema: dict[str, Any] | None = None

    @property
    def name(self) -> str:
        return "FilmSpecGenerator"

    @property
    def input_schema(self) -> dict[str, Any]:
        return _INPUT_SCHEMA

    @property
    def output_schema(self) -> dict[str, Any]:
        if self._output_schema is None:
            self._output_schema = self.load_schema(settings.schema_path)
        return self._output_schema

    def execute(self, validated_input: dict[str, Any]) -> ContractResult:
        from app.filmspec.generator import generate_film_spec

        spec = generate_film_spec(
            validated_input["transcript"],
            speaker_name=validated_input.get("speaker_name", "Unknown Speaker"),
            source_archive=validated_input.get("source_archive", "unknown"),
            year_recorded=validated_input.get("year_recorded", 2024),
            language=validated_input.get("language", "en"),
            llm_client=self._llm_client,
        )

        scene_confidences = [s.get("confidence", 0.0) for s in spec.get("scenes", [])]
        avg_confidence = (
            sum(scene_confidences) / len(scene_confidences) if scene_confidences else 0.0
        )

        model = "mock"
        if self._llm_client is not None:
            model = getattr(self._llm_client, "model", "unknown")

        spec_clean = {k: v for k, v in spec.items() if not k.startswith("_")}

        return ContractResult(
            output=spec_clean,
            confidence=avg_confidence,
            model_version=model,
            prompt_hash=spec.get("prompt_hash"),
        )
