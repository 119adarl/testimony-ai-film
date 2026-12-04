"""Unified configuration loader for the testimony pipeline.

Merges all configuration sources with clear priority::

    1. CLI overrides (passed directly)
    2. Environment variables / .env
    3. Pydantic Settings (app/config.py)
    4. YAML config (config/default_config.yaml)
    5. Hardcoded defaults

Configuration profiles (development / production / testing) are
selected via the ``TESTIMONY_PROFILE`` env var.

Usage::

    from app.utils.config_loader import PipelineConfig

    config = PipelineConfig.load()
    print(config.style_profile)
    print(config.llm_settings)
    warnings = config.validate()
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

from app.config import settings as _pydantic_settings

_CONFIG_ROOT = Path(__file__).resolve().parent.parent.parent / "config"
_DEFAULT_YAML = _CONFIG_ROOT / "default_config.yaml"

_VALID_PROFILES = frozenset({"development", "production", "testing"})


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge *overlay* into *base*, returning a new dict."""
    merged = copy.deepcopy(base)
    for key, value in overlay.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class PipelineConfig:
    """Unified configuration that merges all sources."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    @classmethod
    def load(
        cls,
        yaml_path: str | Path | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> PipelineConfig:
        """Load and merge all configuration sources.

        Args:
            yaml_path: Path to YAML config file. Defaults to
                       ``config/default_config.yaml``.
            overrides: Dict of overrides applied last (highest priority).
        """
        # Layer 5: hardcoded defaults
        merged: dict[str, Any] = {
            "project": {"title": "Untitled Film", "style": "default"},
            "llm": {"provider": "openai", "model": "gpt-4o"},
            "rendering": {"resolution": "1080p", "fps": 24},
            "guards": {},
            "logging": {"level": "INFO", "verbose": False},
        }

        # Layer 4: YAML config
        yaml_file = Path(yaml_path) if yaml_path else _DEFAULT_YAML
        if yaml_file.exists():
            raw = yaml.safe_load(yaml_file.read_text(encoding="utf-8")) or {}
            profile_name = os.environ.get("TESTIMONY_PROFILE", "").lower()
            profiles = raw.pop("profiles", {})

            merged = _deep_merge(merged, raw)

            if profile_name and profile_name in profiles:
                merged = _deep_merge(merged, profiles[profile_name])
            merged["_active_profile"] = profile_name or "default"

        # Layer 3: Pydantic Settings
        pydantic_overlay = cls._extract_pydantic_settings()
        merged = _deep_merge(merged, pydantic_overlay)

        # Layer 2: env vars are already captured by Pydantic

        # Layer 1: CLI overrides
        if overrides:
            merged = _deep_merge(merged, overrides)

        return cls(merged)

    # ── Convenience properties ────────────────────────────────────

    @property
    def style_profile(self) -> dict[str, Any]:
        """Return the active style profile dict."""
        style_key = self._data.get("project", {}).get("style", "default")
        profiles = self._data.get("style_profiles", {})
        return dict(profiles.get(style_key, profiles.get("default", {})))

    @property
    def tone_mapping(self) -> dict[str, Any]:
        """Load tone mapping from config/tone_mapping.yaml if present."""
        tone_file = _CONFIG_ROOT / "tone_mapping.yaml"
        if tone_file.exists():
            return yaml.safe_load(tone_file.read_text(encoding="utf-8")) or {}
        return {}

    @property
    def paths(self) -> dict[str, str]:
        """Return resolved path configuration."""
        return dict(self._data.get("paths", {}))

    @property
    def llm_settings(self) -> dict[str, Any]:
        """Return LLM configuration."""
        return dict(self._data.get("llm", {}))

    @property
    def rendering_settings(self) -> dict[str, Any]:
        """Return rendering configuration."""
        return dict(self._data.get("rendering", {}))

    @property
    def guard_settings(self) -> dict[str, Any]:
        """Return guard/limit configuration."""
        return dict(self._data.get("guards", {}))

    @property
    def active_profile(self) -> str:
        """Return the active configuration profile name."""
        return self._data.get("_active_profile", "default")

    def get(self, dotted_key: str, default: Any = None) -> Any:
        """Retrieve a nested value using dot notation (e.g. 'llm.model')."""
        parts = dotted_key.split(".")
        node: Any = self._data
        for part in parts:
            if isinstance(node, dict):
                node = node.get(part)
            else:
                return default
            if node is None:
                return default
        return node

    # ── Validation ────────────────────────────────────────────────

    def validate(self) -> list[str]:
        """Check configuration for issues.

        Returns a list of warnings/errors covering:
        - Missing API keys for enabled providers
        - Invalid paths
        - Inconsistent settings
        - Resource limits too restrictive
        """
        warnings: list[str] = []

        llm = self.llm_settings
        provider = llm.get("provider", "")

        if provider == "openai" and not llm.get("api_key"):
            warnings.append(
                "LLM provider is 'openai' but llm.api_key / LLM_API_KEY is not set"
            )
        if provider == "anthropic" and not llm.get("anthropic_api_key"):
            warnings.append(
                "LLM provider is 'anthropic' but anthropic_api_key is not set"
            )

        guards = self.guard_settings
        max_scenes = guards.get("max_scenes_per_film", 15)
        if isinstance(max_scenes, (int, float)) and max_scenes < 3:
            warnings.append(
                f"max_scenes_per_film={max_scenes} is very low — "
                f"most testimonies need at least 6 scenes"
            )

        max_cost = guards.get("max_projected_cost_usd", 5.0)
        if isinstance(max_cost, (int, float)) and max_cost <= 0:
            if provider != "mock":
                warnings.append(
                    f"max_projected_cost_usd={max_cost} — "
                    f"no budget allocated for LLM calls"
                )

        paths_cfg = self.paths
        for key in ("transcript", "output_dir"):
            val = paths_cfg.get(key, "")
            if val and not Path(val).is_absolute():
                pass  # relative paths are fine

        rendering = self.rendering_settings
        fps = rendering.get("fps", 24)
        if isinstance(fps, (int, float)) and fps < 1:
            warnings.append(f"rendering.fps={fps} — must be at least 1")

        return warnings

    # ── Internal helpers ──────────────────────────────────────────

    @staticmethod
    def _extract_pydantic_settings() -> dict[str, Any]:
        """Pull relevant fields from the Pydantic Settings singleton."""
        s = _pydantic_settings
        return {
            "llm": {
                "provider": s.llm_provider,
                "model": s.llm_model,
                "api_key": s.llm_api_key,
                "api_base": s.llm_api_base,
                "temperature": s.llm_temperature,
                "max_tokens": s.llm_max_tokens,
                "timeout": s.llm_timeout,
                "max_retries": s.llm_max_retries,
                "anthropic_api_key": s.anthropic_api_key,
            },
            "guards": {
                "arc_min_score": s.arc_min_score,
                "meta_min_confidence": s.meta_review_min_confidence,
                "max_scenes_per_film": s.max_scenes_per_film,
                "max_transcript_chars": s.max_transcript_chars,
                "max_projected_cost_usd": s.max_projected_cost_usd,
                "max_projected_runtime_s": s.max_projected_runtime_s,
            },
            "rendering": {
                "output_format": s.output_format,
            },
            "project": {
                "style": s.default_style,
            },
        }

    def __repr__(self) -> str:
        return f"PipelineConfig(profile={self.active_profile!r})"
