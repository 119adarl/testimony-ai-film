"""
filmspec_models.py

This module defines archival‑grade Pydantic models for the FilmSpec
format used by the testimony‑to‑film platform. These models are
versioned and include rich metadata for provenance, legal tracking
and quality assurance. Each model mirrors the JSON schema defined
in ``schema/filmspec_schema.json``.
"""

from __future__ import annotations

from datetime import datetime, date
from pydantic import BaseModel, Field, validator
from typing import List, Optional


class Consent(BaseModel):
    """Represents consent and licensing information for a testimony."""

    rights_granted: bool = Field(..., description="Whether the archive has granted the rights to use this testimony.")
    license: Optional[str] = Field(
        None, description="Short identifier for the license (e.g. 'CC BY‑NC')."
    )
    expiry: Optional[date] = Field(
        None, description="Date when the consent expires. None indicates no expiry."
    )


class EthicalFlag(BaseModel):
    """Records an ethical issue associated with a scene."""

    scene_index: int = Field(..., ge=0, description="Index of the scene where the issue occurs.")
    flag: str = Field(..., description="Short code describing the ethical concern.")
    severity: str = Field(
        ..., regex="^(minor|major)$", description="Severity of the ethical issue."
    )


class RegenerationRecord(BaseModel):
    """Tracks when a FilmSpec was regenerated and why."""

    version: str = Field(..., description="Version identifier of a prior FilmSpec.")
    reason: str = Field(
        ..., description="Reason for regeneration (e.g. 'qa_fail', 'user_edit')."
    )
    timestamp: datetime = Field(..., description="Timestamp of regeneration.")


class Scene(BaseModel):
    """Represents a single scene in the film."""

    index: int = Field(..., ge=0, description="Order of the scene in the film.")
    narration: str = Field(..., description="Narration text for this scene.")
    visual_prompt: str = Field(..., description="Prompt describing the desired visual content.")
    tone: str = Field(..., description="Emotional tone associated with this scene.")
    duration: int = Field(
        ..., ge=1, description="Duration of the scene in seconds."
    )
    confidence: float = Field(
        ..., ge=0.0, le=1.0, description="Model‑estimated confidence in fidelity to the transcript."
    )
    image_uri: str = Field(..., description="URI to the generated image for this scene.")
    audio_uri: str = Field(..., description="URI to the generated audio for this scene.")
    qa_status: str = Field(
        default="pending",
        regex="^(pending|passed|failed)$",
        description="Quality assurance status for this scene."
    )


class FilmSpec(BaseModel):
    """Top‑level data structure describing a testimony‑to‑film project version."""

    version: str = Field(..., description="Version identifier (e.g. 'v1').")
    created_at: datetime = Field(..., description="When this version was created.")
    updated_at: Optional[datetime] = Field(
        None, description="When this version was last updated, if ever."
    )
    source_archive: str = Field(..., description="Archive source for the testimony.")
    speaker_name: str = Field(..., description="Name of the testimony speaker.")
    year_recorded: int = Field(
        ..., ge=1900, le=2100, description="Year the testimony was recorded."
    )
    style_profile_id: Optional[str] = Field(
        None, description="ID of the style profile used for visual generation."
    )
    consent: Consent = Field(..., description="Rights and licensing information.")
    ethical_flags: List[EthicalFlag] = Field(
        default_factory=list, description="List of ethical issues detected."
    )
    qa_status: str = Field(
        ..., regex="^(draft|under_review|approved|revisions_required|rejected)$",
        description="Overall QA status of the film specification."
    )
    scenes: List[Scene] = Field(
        ..., min_items=1, description="Ordered list of scenes composing the film."
    )
    regeneration_history: List[RegenerationRecord] = Field(
        default_factory=list, description="History of prior versions and reasons for regeneration."
    )

    @validator("year_recorded")
    def validate_year(cls, v):  # pragma: no cover
        if v < 1900 or v > 2100:
            raise ValueError("year_recorded must be between 1900 and 2100")
        return v
