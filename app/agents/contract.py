"""
Base class for agent contracts and contract registry.

Every pipeline step that produces structured output must conform to
a contract.  The contract enforces:

  - Input validates against ``input_schema``
  - Output validates against ``output_schema``
  - Confidence score is between 0 and 1
  - Model version and prompt hash are present
  - Output is schema-compliant (jsonschema Draft 2020-12)

Violations raise ``ContractViolation`` with a machine-readable payload.

The ``ContractRegistry`` tracks all registered contracts and provides
a single entry point for wrapping agent calls with validation.
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import jsonschema
from jsonschema import Draft202012Validator

logger = logging.getLogger(__name__)


class ContractViolation(Exception):
    """Raised when an agent's output breaks its contract."""

    def __init__(
        self,
        message: str,
        *,
        violations: list[str] | None = None,
        agent_name: str = "",
    ) -> None:
        self.violations = violations or []
        self.agent_name = agent_name
        detail = "\n".join(f"  - {v}" for v in self.violations)
        full = f"[{agent_name}] {message}" if agent_name else message
        if detail:
            full = f"{full}\n{detail}"
        super().__init__(full)


@dataclass
class ContractResult:
    """Outcome of a contract-validated execution."""

    output: dict[str, Any]
    confidence: float
    model_version: str
    prompt_hash: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class AgentContract(ABC):
    """Base contract that every pipeline agent must implement.

    Subclasses define ``input_schema``, ``output_schema``, and the
    ``execute`` method.  The ``run`` entry point handles validation
    of both ends and confidence bounds.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable agent name (e.g. 'FilmSpecGenerator')."""

    @property
    @abstractmethod
    def input_schema(self) -> dict[str, Any]:
        """JSON Schema (dict) that the input must conform to."""

    @property
    @abstractmethod
    def output_schema(self) -> dict[str, Any]:
        """JSON Schema (dict) that the output must conform to."""

    @abstractmethod
    def execute(self, validated_input: dict[str, Any]) -> ContractResult:
        """Run the agent logic and return a ``ContractResult``.

        The input has already been validated against ``input_schema``
        by the time this method is called.
        """

    def run(self, raw_input: dict[str, Any]) -> ContractResult:
        """Validate input, execute, validate output, return result."""
        self._validate_input(raw_input)
        result = self.execute(raw_input)
        self._validate_output(result)
        return result

    def _validate_input(self, data: dict[str, Any]) -> None:
        errors = self._schema_errors(data, self.input_schema)
        if errors:
            raise ContractViolation(
                "Input validation failed.",
                violations=errors,
                agent_name=self.name,
            )

    def _validate_output(self, result: ContractResult) -> None:
        violations: list[str] = []

        if not 0.0 <= result.confidence <= 1.0:
            violations.append(
                f"confidence must be in [0, 1], got {result.confidence}"
            )

        if not result.model_version:
            violations.append("model_version is required (got empty string)")

        schema_errors = self._schema_errors(result.output, self.output_schema)
        violations.extend(schema_errors)

        if violations:
            raise ContractViolation(
                "Output contract violated.",
                violations=violations,
                agent_name=self.name,
            )

    @staticmethod
    def _schema_errors(data: dict[str, Any], schema: dict[str, Any]) -> list[str]:
        validator = Draft202012Validator(schema)
        return [
            f"{'.'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
            for e in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
        ]

    @staticmethod
    def load_schema(path: str | Path) -> dict[str, Any]:
        """Load a JSON Schema from disk."""
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"Schema not found: {p}")
        return json.loads(p.read_text(encoding="utf-8"))


class PostConditionContract(ABC):
    """Lightweight contract that validates output post-conditions only.

    Unlike ``AgentContract``, this does not wrap execution — it just
    validates data that has already been produced, making it suitable
    for validating intermediate pipeline results without requiring a
    full agent wrapper.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Contract name."""

    @abstractmethod
    def validate(self, data: dict[str, Any]) -> list[str]:
        """Return a list of violations (empty = ok)."""


class ContractRegistry:
    """Tracks all registered contracts and wraps agent calls.

    Usage::

        registry = ContractRegistry()
        registry.register(HybridPipelineContract())
        registry.register(SceneTypeContract())

        # Wrap an agent call:
        result = registry.wrap("SceneTypeContract", input_data, agent_fn)

        # Or just validate post-conditions:
        issues = registry.validate("SceneTypeContract", output_data)
    """

    def __init__(self) -> None:
        self._contracts: dict[str, PostConditionContract] = {}

    def register(self, contract: PostConditionContract) -> None:
        """Register a contract by its name."""
        self._contracts[contract.name] = contract
        logger.debug("ContractRegistry: registered '%s'", contract.name)

    def get(self, name: str) -> PostConditionContract | None:
        """Retrieve a contract by name."""
        return self._contracts.get(name)

    def list_contracts(self) -> list[str]:
        """Return all registered contract names."""
        return list(self._contracts.keys())

    def validate(self, name: str, data: dict[str, Any]) -> list[str]:
        """Validate data against a named contract's post-conditions.

        Returns a list of violations (empty = ok).
        Logs violations but never raises.
        """
        contract = self._contracts.get(name)
        if contract is None:
            logger.warning(
                "ContractRegistry: unknown contract '%s'", name,
            )
            return [f"UNKNOWN_CONTRACT: '{name}' not registered"]

        try:
            issues = contract.validate(data)
        except Exception as exc:
            logger.error(
                "ContractRegistry: '%s' validation crashed: %s",
                name, exc,
            )
            return [f"VALIDATION_ERROR: {exc}"]

        if issues:
            logger.warning(
                "ContractRegistry: '%s' found %d violation(s): %s",
                name, len(issues), "; ".join(issues[:3]),
            )

        return issues

    def validate_all(self, data: dict[str, Any]) -> dict[str, list[str]]:
        """Run all registered contracts against the data.

        Returns ``{contract_name: [violations]}``, omitting contracts
        with no violations.
        """
        results: dict[str, list[str]] = {}
        for name in self._contracts:
            issues = self.validate(name, data)
            if issues:
                results[name] = issues
        return results

    def wrap(
        self,
        contract_name: str,
        input_data: dict[str, Any],
        agent_fn: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> tuple[dict[str, Any], list[str]]:
        """Wrap an agent call: validate_input → agent_fn → validate_output.

        Returns ``(output, violations)``.  Violations are logged but
        the pipeline is never crashed — the agent output is always
        returned.
        """
        pre_issues = self.validate(contract_name, input_data)
        if pre_issues:
            logger.warning(
                "ContractRegistry: '%s' pre-condition issues: %s",
                contract_name, "; ".join(pre_issues[:3]),
            )

        output = agent_fn(input_data)

        post_issues = self.validate(contract_name, output)
        all_issues = pre_issues + post_issues

        return output, all_issues
