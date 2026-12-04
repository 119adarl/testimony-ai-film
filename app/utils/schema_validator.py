"""FilmSpec schema validation utilities.

Provides functions to validate filmspec dicts or files against the
canonical JSON Schema, and to report schema coverage.

Usage::

    from app.utils.schema_validator import validate_filmspec, schema_coverage_report

    valid, errors = validate_filmspec(spec)
    report = schema_coverage_report(spec)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

_SCHEMA_PATH = Path(__file__).resolve().parent.parent.parent / "schema" / "filmspec_schema.json"

_cached_schema: dict[str, Any] | None = None


def _load_schema() -> dict[str, Any]:
    global _cached_schema
    if _cached_schema is None:
        _cached_schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return _cached_schema


def validate_filmspec(spec: dict[str, Any]) -> tuple[bool, list[str]]:
    """Validate a filmspec dict against the canonical schema.

    Returns ``(is_valid, list_of_errors)``.
    """
    schema = _load_schema()
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(spec), key=lambda e: list(e.absolute_path))

    messages: list[str] = []
    for e in errors:
        path = ".".join(str(p) for p in e.absolute_path) or "<root>"
        messages.append(f"{path}: {e.message}")

    return (len(messages) == 0, messages)


def validate_filmspec_file(path: str | Path) -> tuple[bool, list[str]]:
    """Validate a filmspec JSON file against the canonical schema."""
    p = Path(path)
    if not p.exists():
        return (False, [f"File not found: {p}"])

    try:
        spec = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return (False, [f"Invalid JSON: {exc}"])

    return validate_filmspec(spec)


def schema_coverage_report(spec: dict[str, Any]) -> dict[str, Any]:
    """Report which schema fields are present vs missing in a filmspec.

    Returns::

        {
            "top_level": {
                "present": ["scenes", "speaker_name", ...],
                "missing": ["version", "consent", ...],
                "extra": ["custom_field", ...],
                "coverage": 0.75
            },
            "scene_fields": {
                "present": ["index", "id", "narration", ...],
                "missing": ["confidence", ...],
                "extra": ["custom_scene_field", ...],
                "coverage": 0.85
            }
        }
    """
    schema = _load_schema()

    top_schema_props = set(schema.get("properties", {}).keys())
    top_present = set(spec.keys()) & top_schema_props
    top_missing = top_schema_props - set(spec.keys())
    top_extra = set(spec.keys()) - top_schema_props

    top_coverage = (
        len(top_present) / len(top_schema_props)
        if top_schema_props else 1.0
    )

    scene_schema = schema.get("properties", {}).get("scenes", {})
    scene_item_props = set(
        scene_schema.get("items", {}).get("properties", {}).keys()
    )

    scene_present: set[str] = set()
    scene_extra: set[str] = set()
    for scene in spec.get("scenes", []):
        scene_keys = set(scene.keys())
        scene_present |= scene_keys & scene_item_props
        scene_extra |= scene_keys - scene_item_props

    scene_missing = scene_item_props - scene_present
    scene_coverage = (
        len(scene_present) / len(scene_item_props)
        if scene_item_props else 1.0
    )

    return {
        "top_level": {
            "present": sorted(top_present),
            "missing": sorted(top_missing),
            "extra": sorted(top_extra),
            "coverage": round(top_coverage, 3),
        },
        "scene_fields": {
            "present": sorted(scene_present),
            "missing": sorted(scene_missing),
            "extra": sorted(scene_extra),
            "coverage": round(scene_coverage, 3),
        },
    }
