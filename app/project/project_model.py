"""
Pydantic model for a testimony-to-film project.

Persists to ``data/projects/{project_id}/project.json`` as plain JSON.
No database required — each project is a self-contained directory.

Usage::

    from app.project.project_model import Project

    p = Project(transcript_path="data/transcripts/test1.txt")
    p.save_to_disk()

    loaded = Project.load_from_disk(p.project_id)
    assert loaded.project_id == p.project_id
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

_logger = logging.getLogger(__name__)

_PROJECTS_ROOT = Path(__file__).resolve().parent.parent / "data" / "projects"


class ProjectStatus(str, Enum):
    CREATED = "CREATED"
    INGESTED = "INGESTED"
    TRANSCRIBING = "TRANSCRIBING"
    TRANSCRIBED = "TRANSCRIBED"
    SCENE_STRUCTURING = "SCENE_STRUCTURING"
    HYBRID_PLANNING = "HYBRID_PLANNING"
    PHOTO_DETECTING = "PHOTO_DETECTING"
    PLANNED = "PLANNED"
    GENERATING_IMAGES = "GENERATING_IMAGES"
    IMAGES_GENERATED = "IMAGES_GENERATED"
    SEGMENTING_VIDEO = "SEGMENTING_VIDEO"
    GENERATING_AUDIO = "GENERATING_AUDIO"
    AUDIO_GENERATED = "AUDIO_GENERATED"
    RENDERING = "RENDERING"
    COLOR_GRADING = "COLOR_GRADING"
    RENDERED = "RENDERED"
    REVIEWING = "REVIEWING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


class Project(BaseModel):
    """Represents a single testimony-to-film project."""

    project_id: UUID = Field(default_factory=uuid4)
    transcript_path: str
    status: ProjectStatus = ProjectStatus.INGESTED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    filmspec_path: Optional[str] = None
    source_audio_path: Optional[str] = None
    image_paths: list[str] = Field(default_factory=list)
    image_seeds: list[int] = Field(default_factory=list)
    audio_paths: list[str] = Field(default_factory=list)
    audio_durations: list[float] = Field(default_factory=list)
    audio_voices: list[str] = Field(default_factory=list)
    final_video_path: Optional[str] = None
    render_duration_s: Optional[float] = None
    scene_timings: list[dict] = Field(default_factory=list)
    total_film_duration_s: Optional[float] = None

    # Scene failures
    failed_scenes: list[dict] = Field(default_factory=list)

    # Resume support — records which stage the project failed at so
    # resume_project can skip completed stages.
    failed_at_stage: Optional[str] = None

    # Scene structuring (pre-planning segmentation)
    scene_structure: Optional[dict] = None

    # Emotional arc
    arc_metadata: Optional[dict] = None

    # Hallucination guard
    hallucination_metadata: Optional[dict] = None

    # Resource estimate (pre-build)
    resource_estimate: Optional[dict] = None

    # Visual Style Profile
    style_profile: Optional[dict] = None

    # Visual narrative plan
    visual_plan: Optional[dict] = None

    # Visual consistency scoring
    visual_consistency: Optional[dict] = None

    # Narration scripts (strict mode)
    narration_scripts: Optional[dict] = None

    # Duration plan (pacing planner)
    duration_plan: Optional[dict] = None

    # Original audio recording (when provided instead of TTS)
    source_audio_path: Optional[str] = None
    source_audio_duration: Optional[float] = None

    # Original video recording (talking-head footage for documentary mode)
    source_video_path: Optional[str] = None
    source_video_duration: Optional[float] = None
    video_clip_paths: list[str] = Field(default_factory=list)

    # Hybrid film metadata
    hybrid_mode: bool = False
    hybrid_profile: str = "balanced"
    hybrid_timeline: Optional[list[dict]] = None
    hybrid_plan: Optional[dict] = None
    scene_types: Optional[list[str]] = None
    animation_ratio: Optional[float] = None
    original_footage_ratio: Optional[float] = None
    color_grade_applied: Optional[str] = None
    whisper_segments: Optional[list[dict]] = None

    # Visual content timeline (frame-by-frame classification)
    visual_timeline: Optional[list[dict]] = None
    photo_regions: Optional[list[dict]] = None
    camera_cuts: Optional[list[float]] = None

    # Whisper-timed subtitle blocks (precise speech alignment)
    subtitle_blocks: Optional[list[dict]] = None
    subtitle_srt_path: Optional[str] = None
    subtitle_vtt_path: Optional[str] = None
    subtitle_validation: Optional[dict] = None
    report_html_path: Optional[str] = None

    # Target duration control
    target_duration_seconds: Optional[int] = None
    achieved_duration_seconds: Optional[float] = None
    feasible_duration_min_seconds: Optional[float] = None
    feasible_duration_max_seconds: Optional[float] = None

    # Character descriptors (stabilizer)
    character_descriptors: Optional[dict] = None

    # Character lock (visual entity consistency)
    character_lock: Optional[dict] = None

    # Thematic analysis
    thematic_analysis: Optional[dict] = None

    # Symbolic restraint review
    symbolic_restraint: Optional[dict] = None

    # Temporal markers (anchor extractor)
    temporal_markers: Optional[dict] = None

    # Location markers (geographic extractor)
    location_markers: Optional[dict] = None

    # Transcript integrity check (source fidelity)
    integrity_check: Optional[dict] = None

    # Redundancy check (cross-scene duplication)
    redundancy_check: Optional[dict] = None

    # Scene transition check (narrative flow)
    transition_check: Optional[dict] = None

    # Fidelity scorecard (composite audit)
    fidelity_scorecard: Optional[dict] = None

    # FilmSpec composition status
    filmspec_composed: Optional[bool] = None

    # Structural critique
    structural_critique: Optional[dict] = None

    # Propaganda check
    propaganda_check: Optional[dict] = None

    # Legal compliance review
    legal_review: Optional[dict] = None

    # MetaAgent review
    meta_review: Optional[dict] = None

    warnings: list[str] = Field(default_factory=list)

    # Trust & compliance
    trust_index: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    trust_tier: Optional[str] = None
    trust_breakdown: Optional[dict] = None
    consent_granted: Optional[bool] = None
    ethical_flags: list[str] = Field(default_factory=list)
    watermark: Optional[str] = None

    def _project_dir(self, root: Path | None = None) -> Path:
        return (root or _PROJECTS_ROOT) / str(self.project_id)

    def _project_file(self, root: Path | None = None) -> Path:
        return self._project_dir(root) / "project.json"

    def save_to_disk(self, root: Path | None = None) -> Path:
        """Serialize the project to ``project.json`` inside its directory.

        Returns the path to the written file.
        """
        self.updated_at = datetime.now(timezone.utc)
        dest = self._project_file(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            self.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return dest

    @classmethod
    def load_from_disk(
        cls,
        project_id: str | UUID,
        root: Path | None = None,
    ) -> "Project":
        """Deserialize a project from its on-disk JSON file.

        Raises ``FileNotFoundError`` if the project directory or
        ``project.json`` does not exist.
        """
        base = (root or _PROJECTS_ROOT) / str(project_id)
        path = base / "project.json"
        if not path.exists():
            raise FileNotFoundError(
                f"Project not found: {path}"
            )
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def advance(self, new_status: ProjectStatus) -> None:
        """Transition the project to a new status and touch ``updated_at``."""
        old = self.status
        self.status = new_status
        self.updated_at = datetime.now(timezone.utc)
        _logger.info(
            "[%s] %s → %s", str(self.project_id)[:8], old.value, new_status.value,
        )

    def hybrid_summary(self) -> dict:
        """Return a summary of the hybrid build composition."""
        if not self.scene_types:
            return {"mode": "animation_only"}
        from collections import Counter
        type_counts = Counter(self.scene_types)
        total = len(self.scene_types)
        return {
            "mode": "hybrid",
            "scene_count": total,
            "talking_head": type_counts.get("talking_head", 0),
            "animated": type_counts.get("animated", 0),
            "composite": type_counts.get("composite", 0),
            "photo": type_counts.get("photo", 0),
            "animation_ratio": self.animation_ratio,
            "original_footage_ratio": self.original_footage_ratio,
        }

    def validate_hybrid(self) -> list[str]:
        """Check hybrid configuration for consistency. Returns issues."""
        issues: list[str] = []
        if self.hybrid_mode and not self.source_video_path:
            issues.append("Hybrid mode requires a source video")
        if self.scene_types:
            from collections import Counter
            types = Counter(self.scene_types)
            if len(types) == 1:
                issues.append(
                    f"Hybrid film has only one scene type: {list(types)[0]}"
                )
            invalid = {t for t in types if t not in {
                "talking_head", "animated", "composite", "photo",
            }}
            if invalid:
                issues.append(f"Invalid scene type(s): {sorted(invalid)}")
        if self.animation_ratio is not None and not 0.0 <= self.animation_ratio <= 1.0:
            issues.append(
                f"animation_ratio {self.animation_ratio} out of range [0, 1]"
            )
        if self.original_footage_ratio is not None and not 0.0 <= self.original_footage_ratio <= 1.0:
            issues.append(
                f"original_footage_ratio {self.original_footage_ratio} out of range [0, 1]"
            )
        return issues
