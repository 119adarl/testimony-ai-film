"""Definitions for agent contracts.

This module provides a dataclass to represent an agent contract and helper
functions for validating agent inputs and outputs against the declared
schemas.  The intent is for orchestrators to load contracts (e.g. from
JSON files embedded with each agent) and enforce consistency across all
agents.

Note: Full JSON Schema validation is delegated to an external library
(e.g. `jsonschema`).  This module defines the structure and basic checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union
import hashlib


@dataclass
class AgentContract:
    """Data structure describing the contract an agent must adhere to."""

    agent_name: str
    input_schema: Dict[str, Any]
    output_schema: Dict[str, Any]
    confidence_required: float
    allowed_failures: List[str]
    max_retries: int
    escalation_triggers: Dict[str, Union[float, int, bool]]
    logging_rules: Dict[str, bool]
    version_logging: bool
    model_version_recording: bool
    deterministic_output: bool
    contract_version: str = "1.0"

    def hash_prompt(self, prompt: str) -> str:
        """Return a SHA‑256 hash of the given prompt.  Used when logging.

        Args:
            prompt: The full prompt text sent to the LLM or service.

        Returns:
            A hexadecimal string representation of the SHA‑256 hash.
        """
        return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def load_contract(contract_dict: Dict[str, Any]) -> AgentContract:
    """Construct an AgentContract from a dictionary.

    Raises:
        ValueError: If required fields are missing or types are incorrect.
    """
    required_fields = [
        "agent_name",
        "input_schema",
        "output_schema",
        "confidence_required",
        "allowed_failures",
        "max_retries",
        "escalation_triggers",
        "logging",
        "version_logging",
        "model_version_recording",
        "deterministic_output",
    ]
    missing = [f for f in required_fields if f not in contract_dict]
    if missing:
        raise ValueError(f"Missing required contract fields: {missing}")

    return AgentContract(
        agent_name=contract_dict["agent_name"],
        input_schema=contract_dict["input_schema"],
        output_schema=contract_dict["output_schema"],
        confidence_required=float(contract_dict["confidence_required"]),
        allowed_failures=list(contract_dict["allowed_failures"]),
        max_retries=int(contract_dict["max_retries"]),
        escalation_triggers=dict(contract_dict["escalation_triggers"]),
        logging_rules=dict(contract_dict["logging"]),
        version_logging=bool(contract_dict["version_logging"]),
        model_version_recording=bool(contract_dict["model_version_recording"]),
        deterministic_output=bool(contract_dict["deterministic_output"]),
        contract_version=contract_dict.get("contract_version", "1.0"),
    )


def should_escalate(contract: AgentContract, confidence: float, failure_count: int, fatal_error: bool) -> bool:
    """Determine whether the agent’s response triggers escalation.

    Escalation occurs if any of the following conditions are met:
    - The confidence score is below the `confidence_below` trigger.
    - The failure count meets or exceeds the `failure_count` trigger.
    - The `fatal_error` flag is True and the contract’s escalation settings include `fatal_error`.

    Args:
        contract: The agent contract.
        confidence: The confidence score returned by the agent.
        failure_count: How many times the agent has failed consecutively.
        fatal_error: Whether the agent signalled a fatal error (e.g. unhandled exception).

    Returns:
        True if escalation is required, False otherwise.
    """
    triggers = contract.escalation_triggers
    # Check confidence threshold
    if "confidence_below" in triggers and confidence < float(triggers["confidence_below"]):
        return True
    # Check failure count
    if "failure_count" in triggers and failure_count >= int(triggers["failure_count"]):
        return True
    # Check fatal error flag
    if fatal_error and triggers.get("fatal_error", False):
        return True
    return False


__all__ = [
    "AgentContract",
    "load_contract",
    "should_escalate",
]