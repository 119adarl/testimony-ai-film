# Agent Contracts

Contracts enforce structured input/output validation for every pipeline agent. Each contract extends `AgentContract` (defined in `app/agents/contract.py`), declares a JSON Schema for inputs and outputs, and returns a `ContractResult` with a confidence score and model version.

## Implemented Contracts

| Agent | Contract File | Input | Output |
|-------|--------------|-------|--------|
| Emotional Classifier | `emotional_classifier_contract.py` | `scenes` (list of `{id, narration}`) | `classifications` with tones, confidence, secondary tone |
| Transcript Integrity | `transcript_integrity_contract.py` | `scenes` + `transcript` + optional `tolerance` | `integrity_score`, `violations`, word statistics |
| Dialogue Extractor | `dialogue_extractor_contract.py` | `scenes` + `transcript` | `scene_quotes`, `speaker_map`, `dialogue_ratio` |
| Symbolic Restraint | `symbolic_restraint_contract.py` | `visual_plan` + `scenes` + `transcript` | `decisions`, `symbol_budget`, `symbol_distribution` |

## Input / Output Schemas

### Emotional Classifier

**Input:**
```json
{
  "type": "object",
  "required": ["scenes"],
  "properties": {
    "scenes": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["id", "narration"],
        "properties": {
          "id":        { "type": "string" },
          "narration": { "type": "string" }
        }
      }
    }
  }
}
```

**Output:** Object with `classifications` array. Each entry has `scene_id`, `dominant_tone` (one of the 11-tone enum), `tone_confidence_score`, `secondary_tone`, `mixed_tone`.

### Transcript Integrity

**Input:**
```json
{
  "type": "object",
  "required": ["scenes", "transcript"],
  "properties": {
    "scenes":     { "type": "array" },
    "transcript": { "type": "string" },
    "tolerance":  { "type": "string", "enum": ["strict", "normal", "relaxed"] }
  }
}
```

**Output:** Object with `integrity_score` (0.0–1.0), `violations` array, `total_words_in_narration`, `total_words_in_transcript`, `coverage_ratio`, `verbatim_ratio`.

### Dialogue Extractor

**Input:** `scenes` array + `transcript` string.

**Output:** `scene_quotes` (per-scene quotes with `in_transcript` flag), `speaker_map`, `dialogue_ratio`.

### Symbolic Restraint

**Input:** `visual_plan` dict + `scenes` array + `transcript` string.

**Output:** `decisions` (per-scene approved/rejected symbols with justification), `symbol_budget`, `symbol_distribution`.

## Agent Registry

All contracts are registered in `app/agents/registry.py`:

```python
from app.agents.registry import list_agents, run_agent, validate_agent_input

list_agents()
# ['dialogue_extractor', 'emotional_classifier', 'symbolic_restraint', 'transcript_integrity']

result = run_agent("emotional_classifier", {"scenes": [...]})
# result.output, result.confidence, result.model_version

errors = validate_agent_input("emotional_classifier", {"bad": "input"})
# ['<root>: ...required...']
```

## Adding a New Contract

1. Create `app/agents/my_agent_contract.py`:

```python
from app.agents.contract import AgentContract, ContractResult

class MyAgentContract(AgentContract):
    @property
    def name(self) -> str:
        return "MyAgent"

    @property
    def input_schema(self) -> dict:
        return {
            "type": "object",
            "required": ["text"],
            "properties": {"text": {"type": "string"}},
        }

    @property
    def output_schema(self) -> dict:
        return {
            "type": "object",
            "required": ["result"],
            "properties": {"result": {"type": "string"}},
        }

    def execute(self, validated_input: dict) -> ContractResult:
        output = {"result": validated_input["text"].upper()}
        return ContractResult(output=output, confidence=1.0, model_version="v1")
```

2. Register in `app/agents/registry.py`:

```python
from app.agents.my_agent_contract import MyAgentContract
AGENT_REGISTRY["my_agent"] = MyAgentContract
```

3. Test via the registry:

```python
result = run_agent("my_agent", {"text": "hello"})
assert result.output == {"result": "HELLO"}
```

## Contract Enforcement

The base `AgentContract.run()` method:

1. Validates input against `input_schema` (raises `ContractViolation` on failure).
2. Calls `execute()` with the validated input.
3. Validates the output against `output_schema`.
4. Checks that `confidence` is in [0, 1] and `model_version` is non-empty.
5. Returns the `ContractResult`.
