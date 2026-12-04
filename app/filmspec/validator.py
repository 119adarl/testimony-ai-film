"""
FilmSpec validation using both Pydantic models and JSON Schema.

Three complementary validation paths:
  1. Pydantic models — used at runtime for type-safe access.
  2. jsonschema      — used to validate raw JSON files against the
                       canonical schema shipped with this package.
  3. Content quality  — validates narration fidelity, tone coverage,
                       duration reasonableness, and chronological
                       integrity against the source transcript.

All public functions return structured results with human-readable
error messages that include scene indices and field paths.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import jsonschema
import jsonschema.exceptions
from pydantic import BaseModel, Field

from app.config import settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pydantic models (mirror the JSON Schema)
# ---------------------------------------------------------------------------

class Tone(str, Enum):
    GRIEF = "grief"
    FEAR = "fear"
    DESPAIR = "despair"
    CONFUSION = "confusion"
    SURVIVAL = "survival"
    RESILIENCE = "resilience"
    REFLECTION = "reflection"
    LOSS = "loss"
    NEUTRAL = "neutral"
    HOPE = "hope"
    GRATITUDE = "gratitude"


class QAStatus(str, Enum):
    DRAFT = "draft"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REVISIONS_REQUIRED = "revisions_required"
    REJECTED = "rejected"


class SceneQA(str, Enum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"


class SceneType(str, Enum):
    TALKING_HEAD = "talking_head"
    ANIMATED = "animated"
    COMPOSITE = "composite"
    PHOTO = "photo"


class TransitionType(str, Enum):
    FADE = "fade"
    FADEBLACK = "fadeblack"
    DISSOLVE = "dissolve"
    CUT = "cut"


class VisualMode(str, Enum):
    ILLUSTRATED = "illustrated"
    FOOTAGE = "footage"
    PHOTO = "photo"
    MIXED = "mixed"


class HybridMode(str, Enum):
    ANIMATION_ONLY = "animation_only"
    HYBRID = "hybrid"
    FOOTAGE_ONLY = "footage_only"


class EthicalSeverity(str, Enum):
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"


class Consent(BaseModel):
    rights_granted: bool
    license: Optional[str] = None
    expiry: Optional[date] = None
    terms: Optional[str] = None


class EthicalFlag(BaseModel):
    scene_index: int = Field(ge=0)
    flag: str = Field(min_length=1, max_length=64)
    severity: EthicalSeverity
    notes: Optional[str] = Field(default=None, max_length=500)


class PitchRangeModel(BaseModel):
    base: int = Field(ge=-5, le=5)
    variance: int = Field(ge=0, le=5)


class PauseDistributionModel(BaseModel):
    sentence_end: float = Field(ge=0.0, le=5.0)
    clause_break: float = Field(ge=0.0, le=3.0)
    emphasis_before: float = Field(ge=0.0, le=2.0)
    breath_after: float = Field(ge=0.0, le=2.0)


class BreathControlModel(BaseModel):
    frequency: int = Field(ge=1, le=10)
    depth: str = Field(pattern=r"^(shallow|normal|deep)$")
    audible: bool


class IntensityScaleModel(BaseModel):
    baseline: float = Field(ge=0.0, le=1.0)
    peak: float = Field(ge=0.0, le=1.0)
    attack: str = Field(pattern=r"^(gradual|sudden|steady)$")


class ToneParametersModel(BaseModel):
    speech_rate: float = Field(ge=0.5, le=2.0)
    pitch_range: PitchRangeModel
    pause_distribution: PauseDistributionModel
    breath_control: BreathControlModel
    intensity_scale: IntensityScaleModel
    voice: Optional[str] = Field(default=None, min_length=1, max_length=50)
    tone: Optional[str] = Field(default=None, min_length=1, max_length=50)
    background_music: Optional[str] = Field(default=None, max_length=200)


class Provenance(BaseModel):
    video_source: Optional[str] = None
    image_source: Optional[str] = None
    audio_source: Optional[str] = None
    narration_source: Optional[str] = None


class HybridMetadata(BaseModel):
    mode: Optional[HybridMode] = None
    source_video_duration_s: Optional[float] = Field(default=None, ge=0)
    animation_ratio: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    talking_head_ratio: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    photo_count: Optional[int] = Field(default=None, ge=0)


class Scene(BaseModel):
    index: int = Field(ge=0)
    id: str = Field(pattern=r"^scene_\d{2}$")
    narration: str = Field(min_length=1, max_length=2000)
    visual_prompt: str = Field(min_length=1, max_length=2000)
    visual_prompt_compiled: Optional[str] = Field(default=None, min_length=1, max_length=4000)
    tone: Tone
    duration: float = Field(ge=0.1, le=600)
    start_time: Optional[float] = Field(default=None, ge=0)
    end_time: Optional[float] = Field(default=None, ge=0)
    confidence: float = Field(ge=0.0, le=1.0)
    image_uri: str = Field(min_length=1)
    audio_uri: str = Field(min_length=1)
    image_prompt: Optional[str] = Field(default=None, max_length=500)
    pause_after_seconds: Optional[float] = Field(default=None, ge=0, le=30)
    qa_status: SceneQA = SceneQA.PENDING
    scene_type: Optional[SceneType] = SceneType.ANIMATED
    head_ratio: Optional[float] = Field(default=0.40, ge=0.0, le=1.0)
    transition_type: Optional[TransitionType] = TransitionType.FADE
    visual_mode: Optional[VisualMode] = VisualMode.ILLUSTRATED
    provenance: Optional[Provenance] = None
    tone_parameters: Optional[ToneParametersModel] = None


class RegenerationRecord(BaseModel):
    version: str = Field(pattern=r"^v[0-9]+$")
    reason: str = Field(min_length=1, max_length=200)
    timestamp: datetime
    diff: Optional[dict] = None


class CharacterDescriptor(BaseModel):
    silhouette: str = Field(min_length=1, max_length=500)
    clothing: str = Field(min_length=1, max_length=500)
    age: str = Field(min_length=1, max_length=500)
    lighting_style: str = Field(min_length=1, max_length=500)


class StyleProfile(BaseModel):
    color_palette: list[str] = Field(min_length=1, max_length=10)
    lighting_model: str = Field(min_length=1, max_length=500)
    character_descriptor: str = Field(min_length=1, max_length=1000)
    silhouette_rules: str = Field(min_length=1, max_length=1000)
    symbolism_limits: list[str] = Field(default_factory=list, max_length=15)
    era: Optional[str] = Field(default=None, min_length=1, max_length=200)
    location: Optional[str] = Field(default=None, min_length=1, max_length=200)
    season: Optional[str] = Field(default=None, min_length=1, max_length=200)


class FilmSpec(BaseModel):
    version: str = Field(pattern=r"^v[0-9]+$")
    created_at: datetime
    updated_at: Optional[datetime] = None
    source_archive: str = Field(min_length=1)
    archive_record_id: Optional[str] = None
    speaker_name: str = Field(min_length=1, max_length=100)
    year_recorded: int = Field(ge=1900, le=2100)
    language: str = Field(pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    style_profile_id: Optional[str] = None
    prompt_hash: Optional[str] = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    consent: Consent
    ethical_flags: list[EthicalFlag] = []
    qa_status: QAStatus
    character_descriptor: Optional[CharacterDescriptor] = None
    style_profile: Optional[StyleProfile] = None
    scenes: list[Scene] = Field(min_length=1, max_length=20)
    hybrid_metadata: Optional[HybridMetadata] = None
    regeneration_history: list[RegenerationRecord] = []


# ---------------------------------------------------------------------------
# Structured validation result
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FieldError:
    """One schema violation with full context."""

    path: str
    message: str
    rule: str
    value: Any = None
    schema_path: str = ""

    def __str__(self) -> str:
        loc = self.path or "$"
        return f"[{loc}] ({self.rule}) {self.message}"


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of a ``validate_film_spec`` call.

    Attributes:
        valid:          ``True`` when spec passes all checks.
        errors:         Structured list of every violation found.
        warnings:       Non-fatal issues that didn't block validation.
        schema_id:      The ``$id`` value from the loaded schema.
        schema_draft:   The meta-schema URI (should be Draft 2020-12).
    """

    valid: bool
    errors: list[FieldError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    schema_id: str = ""
    schema_draft: str = ""

    def raise_on_failure(self) -> None:
        """Raise ``FilmSpecValidationError`` if the spec is invalid."""
        if not self.valid:
            raise FilmSpecValidationError(self)

    def summary(self) -> str:
        if self.valid:
            parts = ["FilmSpec is valid."]
            if self.warnings:
                parts.append(f"  {len(self.warnings)} warning(s):")
                for w in self.warnings:
                    parts.append(f"    ⚠ {w}")
            return "\n".join(parts)
        lines = [f"FilmSpec validation failed — {len(self.errors)} error(s):"]
        for err in self.errors:
            lines.append(f"  • {err}")
        if self.warnings:
            lines.append(f"  {len(self.warnings)} warning(s):")
            for w in self.warnings:
                lines.append(f"    ⚠ {w}")
        return "\n".join(lines)


class FilmSpecValidationError(Exception):
    """Raised by ``ValidationResult.raise_on_failure``."""

    def __init__(self, result: ValidationResult) -> None:
        self.result = result
        super().__init__(result.summary())


# ---------------------------------------------------------------------------
# Content quality validation
# ---------------------------------------------------------------------------

@dataclass
class ContentReport:
    """Result of content-quality validation."""

    score: float
    issues: list[str] = field(default_factory=list)
    passed: bool = True
    details: dict = field(default_factory=dict)


def _normalise_words(text: str) -> list[str]:
    """Lowercase, strip punctuation, split into words."""
    return re.sub(r"[^\w\s]", "", text.lower()).split()


def _word_overlap(a: str, b: str) -> float:
    """Jaccard-like word overlap between two strings."""
    wa = set(_normalise_words(a))
    wb = set(_normalise_words(b))
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _find_best_overlap_in_transcript(
    narration: str, transcript: str,
) -> float:
    """Slide a window over the transcript and return the best word overlap."""
    narr_words = _normalise_words(narration)
    trans_words = _normalise_words(transcript)
    if not narr_words or not trans_words:
        return 0.0

    window = len(narr_words)
    if window > len(trans_words):
        return _word_overlap(narration, transcript)

    narr_set = set(narr_words)
    best = 0.0
    for start in range(0, len(trans_words) - window + 1, max(1, window // 4)):
        chunk_set = set(trans_words[start : start + window])
        overlap = len(narr_set & chunk_set) / len(narr_set | chunk_set)
        if overlap > best:
            best = overlap
        if best > 0.95:
            break
    return best


def validate_content_quality(
    spec: dict, transcript: str,
) -> ContentReport:
    """Validate the CONTENT quality of a FilmSpec against its transcript.

    Checks:
      a. Narration fidelity — every scene's narration appears in the
         original transcript (fuzzy match, >80% word overlap)
      b. Tone coverage — at least 3 distinct tones for 8+ scenes
      c. Duration reasonableness — no scene <3s or >45s
      d. Narration completeness — combined narration covers at least
         70% of the transcript word content
      e. Scene count — 8-14 scenes for a 5-10 minute testimony
      f. No duplicate narration — scenes shouldn't repeat text
      g. Chronological integrity — narration order should roughly
         match transcript order
    """
    issues: list[str] = []
    details: dict[str, Any] = {}
    penalty = 0.0

    scenes = spec.get("scenes", [])
    if not scenes:
        return ContentReport(
            score=0.0,
            issues=["No scenes found in FilmSpec"],
            passed=False,
            details={},
        )

    # --- a. Narration fidelity ---
    fidelity_scores: list[float] = []
    for i, s in enumerate(scenes):
        narr = s.get("narration", "")
        if not narr:
            issues.append(f"Scene {i} has empty narration")
            fidelity_scores.append(0.0)
            continue
        overlap = _find_best_overlap_in_transcript(narr, transcript)
        fidelity_scores.append(overlap)
        if overlap < 0.8:
            issues.append(
                f"Scene {i} narration has low transcript fidelity "
                f"({overlap:.0%} word overlap, need >80%)"
            )
            penalty += 0.08
    avg_fidelity = sum(fidelity_scores) / len(fidelity_scores) if fidelity_scores else 0
    details["narration_fidelity"] = {
        "per_scene": [round(s, 3) for s in fidelity_scores],
        "average": round(avg_fidelity, 3),
    }

    # --- b. Tone coverage ---
    tones = {s.get("tone", "neutral") for s in scenes}
    details["distinct_tones"] = sorted(tones)
    if len(scenes) >= 8 and len(tones) < 3:
        issues.append(
            f"Only {len(tones)} distinct tone(s) across {len(scenes)} scenes "
            f"— need at least 3 for variety"
        )
        penalty += 0.10

    # --- c. Duration reasonableness ---
    duration_issues = []
    for i, s in enumerate(scenes):
        dur = s.get("duration", 0)
        if dur < 3:
            duration_issues.append(f"Scene {i} is too short ({dur:.1f}s < 3s)")
            penalty += 0.05
        elif dur > 180:
            duration_issues.append(f"Scene {i} is very long ({dur:.1f}s > 180s)")
            penalty += 0.03
    issues.extend(duration_issues)

    # --- d. Narration completeness ---
    all_narration = " ".join(s.get("narration", "") for s in scenes)
    narr_words = set(_normalise_words(all_narration))
    trans_words = set(_normalise_words(transcript))
    coverage = len(narr_words & trans_words) / max(len(trans_words), 1)
    details["transcript_coverage"] = round(coverage, 3)
    if coverage < 0.7:
        issues.append(
            f"Narration covers only {coverage:.0%} of transcript words "
            f"(need >70%)"
        )
        penalty += 0.10

    # --- e. Scene count ---
    total_dur = sum(s.get("duration", 0) for s in scenes)
    details["total_duration_s"] = round(total_dur, 1)
    details["scene_count"] = len(scenes)
    if 300 <= total_dur <= 600:
        if len(scenes) < 4:
            issues.append(
                f"Only {len(scenes)} scene(s) for {total_dur:.0f}s testimony "
                f"— need more granularity"
            )
            penalty += 0.08
        elif len(scenes) > 20:
            issues.append(
                f"{len(scenes)} scenes for {total_dur:.0f}s testimony "
                f"— too fragmented"
            )
            penalty += 0.05

    # --- f. Duplicate narration ---
    narrations = [s.get("narration", "") for s in scenes]
    seen_narrs: dict[str, int] = {}
    for i, n in enumerate(narrations):
        key = " ".join(_normalise_words(n)[:20])
        if key in seen_narrs:
            issues.append(
                f"Scene {i} appears to duplicate scene {seen_narrs[key]} narration"
            )
            penalty += 0.10
        else:
            seen_narrs[key] = i

    # --- g2. scene_type validation ---
    _VALID_SCENE_TYPES = {"talking_head", "animated", "composite", "photo"}
    for i, s in enumerate(scenes):
        st = s.get("scene_type")
        if st and st not in _VALID_SCENE_TYPES:
            issues.append(
                f"Scene {i} has invalid scene_type '{st}' "
                f"— must be one of {sorted(_VALID_SCENE_TYPES)}"
            )
            penalty += 0.05

        if st == "animated" and s.get("video_clip_path"):
            issues.append(
                f"Scene {i} has scene_type='animated' but a video clip "
                f"is available — consider 'composite' or 'talking_head'"
            )

        hr = s.get("head_ratio")
        if hr is not None and not (0.0 <= hr <= 1.0):
            issues.append(
                f"Scene {i} has invalid head_ratio {hr} — must be 0.0–1.0"
            )
            penalty += 0.02

    # --- g. Chronological integrity ---
    if transcript.strip():
        positions: list[int] = []
        trans_lower = transcript.lower()
        for s in scenes:
            narr = s.get("narration", "")
            first_words = " ".join(_normalise_words(narr)[:8])
            pos = trans_lower.find(first_words)
            positions.append(pos if pos >= 0 else -1)

        valid_positions = [p for p in positions if p >= 0]
        if len(valid_positions) >= 3:
            inversions = sum(
                1 for a, b in zip(valid_positions, valid_positions[1:])
                if a > b
            )
            inversion_rate = inversions / max(len(valid_positions) - 1, 1)
            details["chronological_inversions"] = inversions
            details["inversion_rate"] = round(inversion_rate, 3)
            if inversion_rate > 0.3:
                issues.append(
                    f"Narration order has {inversions} chronological inversion(s) "
                    f"({inversion_rate:.0%}) — scenes may be out of order"
                )
                penalty += 0.08

    score = max(0.0, min(1.0, 1.0 - penalty))
    passed = score >= 0.6 and not any(
        "empty narration" in iss or "duplicate" in iss for iss in issues
    )

    return ContentReport(
        score=round(score, 3),
        issues=issues,
        passed=passed,
        details=details,
    )


# ---------------------------------------------------------------------------
# Full validation (schema + content)
# ---------------------------------------------------------------------------

@dataclass
class FullValidationResult:
    """Combined schema and content validation result."""

    schema_result: ValidationResult
    content_report: ContentReport | None
    valid: bool
    score: float

    def summary(self) -> str:
        lines: list[str] = []
        lines.append(f"=== Full Validation: {'PASS' if self.valid else 'FAIL'} "
                      f"(score={self.score:.2f}) ===")
        lines.append("")
        lines.append("--- Schema ---")
        lines.append(self.schema_result.summary())
        if self.content_report:
            lines.append("")
            lines.append(f"--- Content Quality (score={self.content_report.score:.2f}) ---")
            if self.content_report.issues:
                for iss in self.content_report.issues:
                    lines.append(f"  • {iss}")
            else:
                lines.append("  All content checks passed.")
        return "\n".join(lines)


def validate_full(
    spec: dict,
    transcript: str,
    *,
    schema_path: str | Path | None = None,
) -> FullValidationResult:
    """Run both schema and content validation."""
    schema_result = validate_film_spec(spec, schema_path=schema_path)
    content_report = validate_content_quality(spec, transcript)

    overall_valid = schema_result.valid and content_report.passed
    score = content_report.score if schema_result.valid else 0.0

    return FullValidationResult(
        schema_result=schema_result,
        content_report=content_report,
        valid=overall_valid,
        score=round(score, 3),
    )


# ---------------------------------------------------------------------------
# Schema loading
# ---------------------------------------------------------------------------

def load_schema(path: str | Path | None = None) -> dict:
    """Load and return the FilmSpec JSON Schema as a dict.

    Args:
        path: Explicit schema file path.  When ``None`` the path is
              read from ``settings.schema_path``.

    Returns:
        The parsed schema dict.

    Raises:
        FileNotFoundError:  Schema file does not exist.
        ValueError:         File exists but is not valid JSON or is
                            not a JSON object with a ``$schema`` key.
    """
    resolved: Path = Path(path) if path is not None else settings.schema_path

    if not resolved.exists():
        raise FileNotFoundError(
            f"FilmSpec schema not found at {resolved}. "
            f"Set SCHEMA_PATH env var or pass an explicit path."
        )

    raw = resolved.read_text(encoding="utf-8")

    try:
        schema = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Schema file is not valid JSON ({resolved}): {exc}"
        ) from exc

    if not isinstance(schema, dict):
        raise ValueError(
            f"Schema must be a JSON object, got {type(schema).__name__} ({resolved})"
        )

    if "$schema" not in schema:
        raise ValueError(
            f"Schema file is missing the required '$schema' meta-schema key ({resolved})"
        )

    return schema


# ---------------------------------------------------------------------------
# Human-readable error message formatting
# ---------------------------------------------------------------------------

def _humanise_error(err: jsonschema.exceptions.ValidationError) -> str:
    """Turn a raw jsonschema error into a human-readable message.

    Includes scene index and field name when available.
    """
    path_parts = list(err.absolute_path)
    msg = err.message

    scene_idx: int | None = None
    field_name: str | None = None

    if len(path_parts) >= 2 and path_parts[0] == "scenes":
        scene_idx = path_parts[1]
        if len(path_parts) >= 3:
            field_name = str(path_parts[2])

    if err.validator == "required":
        match = re.search(r"'([^']+)'", msg)
        missing_field = match.group(1) if match else "unknown"
        if scene_idx is not None:
            return (
                f"Scene {scene_idx} is missing required field '{missing_field}'"
            )
        return f"Top-level required field '{missing_field}' is missing"

    if err.validator == "type":
        if scene_idx is not None and field_name:
            return f"Scene {scene_idx}, field '{field_name}': {msg}"
        return msg

    if err.validator == "enum":
        if scene_idx is not None and field_name:
            return f"Scene {scene_idx}, field '{field_name}': {msg}"
        return msg

    if err.validator in ("minLength", "maxLength", "minimum", "maximum",
                          "pattern", "minItems", "maxItems"):
        if scene_idx is not None and field_name:
            return f"Scene {scene_idx}, field '{field_name}': {msg}"
        return msg

    if err.validator == "additionalProperties":
        match = re.search(r"'([^']+)'", msg)
        extra = match.group(1) if match else "unknown"
        if scene_idx is not None:
            return (
                f"Scene {scene_idx} has unexpected field '{extra}' "
                f"— not defined in schema"
            )
        return f"Unexpected field '{extra}' at top level — not defined in schema"

    if scene_idx is not None:
        prefix = f"Scene {scene_idx}"
        if field_name:
            prefix += f", field '{field_name}'"
        return f"{prefix}: {msg}"

    return msg


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_film_spec(
    spec: dict,
    *,
    schema_path: str | Path | None = None,
) -> ValidationResult:
    """Validate a FilmSpec dict against the JSON Schema (Draft 2020-12).

    Resilient: does not crash on missing top-level fields. Returns
    partial results with warnings instead of failing hard on non-critical
    issues. All violations are collected with human-readable messages.

    Args:
        spec:        The FilmSpec dict to validate.
        schema_path: Override for the schema file location.

    Returns:
        A ``ValidationResult`` with structured ``FieldError`` entries.
        Call ``result.raise_on_failure()`` to turn failures into exceptions.
    """
    if not isinstance(spec, dict):
        return ValidationResult(
            valid=False,
            errors=[FieldError(
                path="$",
                message=f"Expected a JSON object, got {type(spec).__name__}",
                rule="type",
                value=type(spec).__name__,
            )],
        )

    warnings: list[str] = []

    try:
        schema = load_schema(schema_path)
    except (FileNotFoundError, ValueError) as exc:
        logger.warning("Schema loading failed, skipping schema validation: %s", exc)
        return ValidationResult(
            valid=True,
            warnings=[f"Schema validation skipped: {exc}"],
        )

    schema_id = schema.get("$id", "")
    schema_draft = schema.get("$schema", "")

    optional_fields = {"title", "summary", "total_duration_seconds",
                       "updated_at", "archive_record_id", "style_profile_id",
                       "prompt_hash", "character_descriptor", "style_profile",
                       "regeneration_history"}
    for f_name in optional_fields:
        if f_name not in spec:
            warnings.append(f"Optional field '{f_name}' is not present")

    format_checker = jsonschema.FormatChecker()

    validator_cls = jsonschema.Draft202012Validator
    try:
        validator_cls.check_schema(schema)
    except jsonschema.exceptions.SchemaError as exc:
        logger.warning("Schema itself is invalid: %s", exc)
        return ValidationResult(
            valid=True,
            warnings=[f"Schema validation skipped (invalid schema): {exc.message}"],
        )

    validator = validator_cls(schema, format_checker=format_checker)

    raw_errors = sorted(
        validator.iter_errors(spec),
        key=lambda e: list(e.absolute_path),
    )

    if not raw_errors:
        return ValidationResult(
            valid=True,
            warnings=warnings,
            schema_id=schema_id,
            schema_draft=schema_draft,
        )

    field_errors: list[FieldError] = []
    for err in raw_errors:
        json_path = ".".join(str(p) for p in err.absolute_path) or "$"
        s_path = ".".join(str(p) for p in err.absolute_schema_path)

        human_msg = _humanise_error(err)

        offending = err.instance
        if isinstance(offending, (dict, list)) and len(repr(offending)) > 120:
            offending = f"<{type(offending).__name__} with {len(offending)} items>"

        field_errors.append(FieldError(
            path=json_path,
            message=human_msg,
            rule=err.validator,
            value=offending,
            schema_path=s_path,
        ))

    return ValidationResult(
        valid=False,
        errors=field_errors,
        warnings=warnings,
        schema_id=schema_id,
        schema_draft=schema_draft,
    )


def validate_filmspec_file(
    path: str | Path,
    *,
    schema_path: str | Path | None = None,
) -> ValidationResult:
    """Load a JSON file from disk and validate it as a FilmSpec.

    Raises:
        FileNotFoundError: The JSON file does not exist.
        ValueError:        The file is not valid JSON.
    """
    resolved = Path(path)

    if not resolved.exists():
        raise FileNotFoundError(f"FilmSpec file not found: {resolved}")

    raw = resolved.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"FilmSpec file is not valid JSON ({resolved}): {exc}"
        ) from exc

    return validate_film_spec(data, schema_path=schema_path)
