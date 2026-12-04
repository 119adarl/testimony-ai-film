"""
Central configuration for the testimony-to-film pipeline.

All tunables live here so that main.py and every sub-module import
a single ``Settings`` instance instead of scattering env-var reads.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


_ROOT = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    project_name: str = "Testimony Film Pipeline"

    transcript_dir: Path = _ROOT / "data" / "transcripts"
    output_dir: Path = _ROOT / "data" / "output"
    schema_path: Path = _ROOT / "filmspec" / "schema.json"

    # LLM settings
    llm_provider: str = "openai"
    llm_model: str = "gpt-4o"
    llm_api_key: str = ""
    llm_api_base: str = "https://api.openai.com/v1"
    llm_temperature: float = 0.7
    llm_max_tokens: int = 4096
    llm_timeout: int = 30
    llm_max_retries: int = 3
    llm_retry_backoff_base: float = 2.0

    # Anthropic (alternative LLM provider)
    anthropic_api_key: str = ""

    default_scene_duration: int = 5
    default_style: str = "charcoal_memoir"

    # Video output format: "auto", "1080p", "720p", "square", "vertical", "4k"
    output_format: str = "auto"

    planning_prompt_path: Path = _ROOT / "filmspec" / "prompts" / "planning.txt"

    # Emotional arc — minimum acceptable coherence score (0.0–1.0).
    # Below this the orchestrator retries planning once; if still low
    # a WARNING is attached but the build continues.
    arc_min_score: float = 0.6

    # Reproducibility — when True every source of randomness is locked:
    #   LLM temperature → 0
    #   Diffusion seed  → hash(scene_id + transcript_hash)
    #   TTS speed       → 1.0 (fixed, no tone-based variation)
    # Two builds from the same transcript must produce identical outputs.
    deterministic_mode: bool = True

    # MetaAgent review — minimum confidence for auto-publish.
    # Below this the project status is set to REVIEW_REQUIRED.
    meta_review_min_confidence: float = 0.5

    # Resource guard — hard limits to prevent system overload.
    max_scenes_per_film: int = 15
    max_transcript_chars: int = 50_000
    max_projected_cost_usd: float = 5.0
    max_projected_runtime_s: float = 600.0

    # Hybrid film settings — env var overrides use HYBRID_ prefix
    hybrid_mode: bool = True
    hybrid_target_animation_ratio: float = 0.50
    hybrid_min_animation_ratio: float = 0.25
    hybrid_max_animation_ratio: float = 0.75
    hybrid_default_head_ratio: float = 0.40
    hybrid_photo_detection: bool = True
    hybrid_color_grade: str = "testimony"
    hybrid_transition_duration_s: float = 1.0
    hybrid_illustration_hold_s: float = 2.0
    hybrid_max_consecutive_same_type: int = 3


# Pre-defined hybrid profiles that override specific settings.
HYBRID_PROFILES: dict[str, dict[str, float]] = {
    "documentary": {
        "hybrid_target_animation_ratio": 0.30,
        "hybrid_default_head_ratio": 0.60,
    },
    "artistic": {
        "hybrid_target_animation_ratio": 0.70,
        "hybrid_default_head_ratio": 0.25,
    },
    "balanced": {
        "hybrid_target_animation_ratio": 0.50,
        "hybrid_default_head_ratio": 0.40,
    },
}


def apply_hybrid_profile(s: Settings, profile_name: str) -> Settings:
    """Apply a named hybrid profile to the settings, returning the same instance."""
    profile = HYBRID_PROFILES.get(profile_name)
    if profile is None:
        raise ValueError(
            f"Unknown hybrid profile '{profile_name}'. "
            f"Available: {sorted(HYBRID_PROFILES)}"
        )
    for key, value in profile.items():
        setattr(s, key, value)
    return s


def validate_hybrid_config(s: Settings) -> list[str]:
    """Check hybrid settings for internal consistency. Returns a list of issues."""
    issues: list[str] = []
    if s.hybrid_min_animation_ratio > s.hybrid_max_animation_ratio:
        issues.append(
            f"min_animation_ratio ({s.hybrid_min_animation_ratio}) "
            f"> max_animation_ratio ({s.hybrid_max_animation_ratio})"
        )
    if not (s.hybrid_min_animation_ratio
            <= s.hybrid_target_animation_ratio
            <= s.hybrid_max_animation_ratio):
        issues.append(
            f"target_animation_ratio ({s.hybrid_target_animation_ratio}) "
            f"is outside [{s.hybrid_min_animation_ratio}, "
            f"{s.hybrid_max_animation_ratio}]"
        )
    if not 0.0 <= s.hybrid_default_head_ratio <= 1.0:
        issues.append("head_ratio must be 0.0-1.0")
    if s.hybrid_transition_duration_s < 0:
        issues.append("transition_duration_s must be >= 0")
    if s.hybrid_illustration_hold_s < 0:
        issues.append("illustration_hold_s must be >= 0")
    if s.hybrid_max_consecutive_same_type < 1:
        issues.append("max_consecutive_same_type must be >= 1")
    return issues


settings = Settings()
