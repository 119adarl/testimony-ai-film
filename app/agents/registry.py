"""Agent contract registry — central access point for all pipeline agents.

Usage::

    from app.agents.registry import list_agents, run_agent, validate_agent_input

    print(list_agents())
    result = run_agent("emotional_classifier", {"scenes": [...]})
    errors = validate_agent_input("emotional_classifier", {"scenes": []})
"""

from __future__ import annotations

from typing import Any

from app.agents.contract import AgentContract, ContractResult, ContractViolation
from app.agents.dialogue_extractor_contract import DialogueExtractorContract
from app.agents.emotional_classifier_contract import EmotionalClassifierContract
from app.agents.symbolic_restraint_contract import SymbolicRestraintContract
from app.agents.transcript_integrity_contract import TranscriptIntegrityContract

AGENT_REGISTRY: dict[str, type[AgentContract]] = {
    "emotional_classifier": EmotionalClassifierContract,
    "transcript_integrity": TranscriptIntegrityContract,
    "dialogue_extractor": DialogueExtractorContract,
    "symbolic_restraint": SymbolicRestraintContract,
}

try:
    from app.agents.filmspec_agent import FilmSpecAgent
    AGENT_REGISTRY["filmspec_generator"] = FilmSpecAgent
except ImportError:
    pass


def run_agent(name: str, input_data: dict[str, Any]) -> ContractResult:
    """Run a named agent with full contract validation.

    Raises ``KeyError`` if the agent is not registered,
    ``ContractViolation`` on validation failure.
    """
    cls = AGENT_REGISTRY.get(name)
    if cls is None:
        raise KeyError(
            f"Unknown agent '{name}'. Registered: {list(AGENT_REGISTRY)}"
        )
    agent = cls()
    return agent.run(input_data)


def list_agents() -> list[str]:
    """Return names of all registered agents."""
    return sorted(AGENT_REGISTRY.keys())


def validate_agent_input(name: str, input_data: dict[str, Any]) -> list[str]:
    """Validate input without running the agent. Returns list of errors."""
    cls = AGENT_REGISTRY.get(name)
    if cls is None:
        return [f"Unknown agent '{name}'"]
    agent = cls()
    try:
        agent._validate_input(input_data)
        return []
    except ContractViolation as e:
        return e.violations
