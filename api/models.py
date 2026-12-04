"""Pydantic models for the Testimony API request and response payloads."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


# ── Request models ────────────────────────────────────────────────


class ProjectCreateRequest(BaseModel):
    """Body for POST /api/projects when sending JSON (no file upload)."""

    transcript_text: str = Field(..., min_length=1)
    speaker_name: str = Field(default="Unknown")
    year_recorded: Optional[int] = Field(default=None, ge=1900, le=2100)


class BuildRequest(BaseModel):
    """Body for POST /api/projects/{project_id}/build."""

    target_duration_seconds: Optional[int] = Field(default=None, ge=10)
    consent: bool = Field(default=True)
    use_llm: bool = Field(default=True)


# ── Response models ───────────────────────────────────────────────


class ProjectSummary(BaseModel):
    """Lightweight project listing entry."""

    project_id: str
    status: str
    speaker_name: Optional[str] = None
    created_at: Optional[datetime] = None


class ProjectDetail(BaseModel):
    """Full project metadata returned by GET /api/projects/{id}."""

    project_id: str
    status: str
    speaker_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    transcript_path: Optional[str] = None
    filmspec_path: Optional[str] = None
    final_video_path: Optional[str] = None
    scene_count: int = 0
    trust_index: Optional[float] = None
    trust_tier: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)


class ProjectCreatedResponse(BaseModel):
    """Response for POST /api/projects."""

    project_id: str
    status: str


class BuildResponse(BaseModel):
    """Response for POST /api/projects/{id}/build."""

    project_id: str
    job_id: str
    status: str
    message: str


class DeleteResponse(BaseModel):
    """Response for DELETE /api/projects/{id}."""

    project_id: str
    deleted: bool


class HealthResponse(BaseModel):
    """Response for GET /api/health."""

    python_version: str
    ffmpeg_available: bool
    disk_free_gb: float
    gpu_available: bool
    registered_agents: list[str] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    """Standard error envelope."""

    detail: str


# ── Hybrid build models ──────────────────────────────────────────


class HybridBuildOptions(BaseModel):
    """Tuning knobs for a hybrid build."""

    animation_ratio: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    head_ratio: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    color_grade: Optional[str] = Field(default=None, max_length=50)
    photo_detection: bool = True


class HybridBuildRequest(BaseModel):
    """Body for POST /api/builds/hybrid."""

    video_path: str = Field(..., min_length=1)
    speaker_name: str = Field(default="Unknown", max_length=100)
    year_recorded: Optional[int] = Field(default=None, ge=1900, le=2100)
    language: str = Field(default="en", pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    consent_granted: bool = True
    hybrid_profile: Optional[str] = Field(
        default=None,
        description="Named profile: documentary, artistic, balanced",
    )
    options: Optional[HybridBuildOptions] = None


class HybridBuildResponse(BaseModel):
    """Response for POST /api/builds/hybrid."""

    project_id: str
    status: str
    message: str


class HybridPlanSummary(BaseModel):
    """Counts of each scene type in the hybrid plan."""

    talking_head: int = 0
    animated: int = 0
    composite: int = 0
    photo: int = 0


class BuildProgress(BaseModel):
    """Progress information for a running build."""

    current_stage: str
    scenes_completed: int = 0
    scenes_total: int = 0
    eta_seconds: Optional[float] = None


class BuildStatusResponse(BaseModel):
    """Response for GET /api/builds/{project_id}/status."""

    project_id: str
    status: str
    progress: Optional[BuildProgress] = None
    hybrid_plan: Optional[HybridPlanSummary] = None


class TimelineScene(BaseModel):
    """One scene in the timeline view."""

    index: int
    type: str
    start_s: float
    end_s: float
    narration_preview: str = ""


class TimelineResponse(BaseModel):
    """Response for GET /api/builds/{project_id}/timeline."""

    scenes: list[TimelineScene] = Field(default_factory=list)
