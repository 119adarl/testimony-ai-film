"""Testimony Film Service — FastAPI application.

Provides REST endpoints for creating, building, and managing
testimony-to-film projects.  All project state lives on disk under
``app/data/projects/{project_id}/``.
"""

from __future__ import annotations

import json
import platform
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from api.models import (
    BuildProgress,
    BuildRequest,
    BuildResponse,
    BuildStatusResponse,
    DeleteResponse,
    ErrorResponse,
    HealthResponse,
    HybridBuildRequest,
    HybridBuildResponse,
    HybridPlanSummary,
    ProjectCreatedResponse,
    ProjectCreateRequest,
    ProjectDetail,
    ProjectSummary,
    TimelineResponse,
    TimelineScene,
)

app = FastAPI(
    title="Testimony Film Service",
    version="1.0.0",
    description="REST API for the testimony-to-film pipeline.",
)

_PROJECTS_ROOT = (
    Path(__file__).resolve().parent.parent / "app" / "data" / "projects"
)


# ── helpers ───────────────────────────────────────────────────────


def _load_project_json(project_id: str) -> dict[str, Any]:
    """Load and return the raw project.json dict, or raise 404."""
    project_dir = _PROJECTS_ROOT / project_id
    project_file = project_dir / "project.json"
    if not project_file.exists():
        raise HTTPException(status_code=404, detail=f"Project {project_id} not found")
    return json.loads(project_file.read_text(encoding="utf-8"))


def _load_filmspec(project_id: str) -> dict[str, Any]:
    """Load and return the filmspec.json for a project, or raise 404."""
    filmspec_path = _PROJECTS_ROOT / project_id / "filmspec.json"
    if not filmspec_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"FilmSpec not found for project {project_id}",
        )
    return json.loads(filmspec_path.read_text(encoding="utf-8"))


def _extract_speaker_name(data: dict[str, Any]) -> str | None:
    """Best-effort extraction of speaker_name from project or filmspec."""
    if "speaker_name" in data:
        return data["speaker_name"]
    filmspec_path = data.get("filmspec_path")
    if filmspec_path and Path(filmspec_path).exists():
        try:
            spec = json.loads(Path(filmspec_path).read_text(encoding="utf-8"))
            return spec.get("speaker_name")
        except (json.JSONDecodeError, OSError):
            pass
    return None


# ── POST /api/projects ────────────────────────────────────────────


@app.post(
    "/api/projects",
    status_code=201,
    response_model=ProjectCreatedResponse,
)
async def create_project_json(body: ProjectCreateRequest) -> ProjectCreatedResponse:
    """Create a project from a JSON body containing transcript text."""
    project_id = str(uuid.uuid4())
    project_dir = _PROJECTS_ROOT / project_id
    project_dir.mkdir(parents=True, exist_ok=True)

    transcript_rel = f"app/data/projects/{project_id}/transcript.txt"
    transcript_path = project_dir / "transcript.txt"
    transcript_path.write_text(body.transcript_text, encoding="utf-8")

    from app.project.project_model import Project, ProjectStatus

    project = Project(
        project_id=uuid.UUID(project_id),
        transcript_path=transcript_rel,
        status=ProjectStatus.INGESTED,
    )
    project.save_to_disk()

    return ProjectCreatedResponse(project_id=project_id, status="INGESTED")


@app.post(
    "/api/projects/upload",
    status_code=201,
    response_model=ProjectCreatedResponse,
)
async def create_project_upload(
    transcript: UploadFile = File(...),
    speaker_name: str = Form("Unknown"),
    year_recorded: int | None = Form(None),
) -> ProjectCreatedResponse:
    """Create a project from a file upload."""
    project_id = str(uuid.uuid4())
    project_dir = _PROJECTS_ROOT / project_id
    project_dir.mkdir(parents=True, exist_ok=True)

    content = await transcript.read()
    transcript_rel = f"app/data/projects/{project_id}/transcript.txt"
    (project_dir / "transcript.txt").write_text(
        content.decode("utf-8", errors="replace"), encoding="utf-8",
    )

    from app.project.project_model import Project, ProjectStatus

    project = Project(
        project_id=uuid.UUID(project_id),
        transcript_path=transcript_rel,
        status=ProjectStatus.INGESTED,
    )
    project.save_to_disk()

    return ProjectCreatedResponse(project_id=project_id, status="INGESTED")


# ── GET /api/projects ─────────────────────────────────────────────


@app.get("/api/projects", response_model=list[ProjectSummary])
async def list_projects() -> list[ProjectSummary]:
    """Return all projects with basic metadata."""
    results: list[ProjectSummary] = []
    if not _PROJECTS_ROOT.exists():
        return results

    for entry in sorted(_PROJECTS_ROOT.iterdir()):
        pf = entry / "project.json"
        if not pf.is_file():
            continue
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        results.append(
            ProjectSummary(
                project_id=data.get("project_id", entry.name),
                status=data.get("status", "unknown"),
                speaker_name=_extract_speaker_name(data),
                created_at=data.get("created_at"),
            )
        )
    return results


# ── GET /api/projects/{project_id} ────────────────────────────────


@app.get("/api/projects/{project_id}", response_model=ProjectDetail)
async def get_project(project_id: str) -> ProjectDetail:
    """Return full metadata for a single project."""
    data = _load_project_json(project_id)

    scene_count = 0
    filmspec_file = _PROJECTS_ROOT / project_id / "filmspec.json"
    if filmspec_file.exists():
        try:
            spec = json.loads(filmspec_file.read_text(encoding="utf-8"))
            scene_count = len(spec.get("scenes", []))
        except (json.JSONDecodeError, OSError):
            pass

    return ProjectDetail(
        project_id=data.get("project_id", project_id),
        status=data.get("status", "unknown"),
        speaker_name=_extract_speaker_name(data),
        created_at=data.get("created_at"),
        updated_at=data.get("updated_at"),
        transcript_path=data.get("transcript_path"),
        filmspec_path=data.get("filmspec_path"),
        final_video_path=data.get("final_video_path"),
        scene_count=scene_count,
        trust_index=data.get("trust_index"),
        trust_tier=data.get("trust_tier"),
        warnings=data.get("warnings", []),
    )


# ── POST /api/projects/{project_id}/build ─────────────────────────


@app.post("/api/projects/{project_id}/build", response_model=BuildResponse)
async def build_project(project_id: str, body: BuildRequest | None = None) -> BuildResponse:
    """Queue a pipeline build for the project.

    Currently returns a queued status.  Full async execution requires
    a task queue (Celery / ARQ).
    """
    _load_project_json(project_id)

    job_id = f"build-{project_id[:8]}-{uuid.uuid4().hex[:6]}"
    return BuildResponse(
        project_id=project_id,
        job_id=job_id,
        status="queued",
        message=(
            "Build queued. Async execution requires a Celery/ARQ worker. "
            "Use the sequential orchestrator directly for synchronous builds."
        ),
    )


# ── GET /api/projects/{project_id}/filmspec ───────────────────────


@app.get("/api/projects/{project_id}/filmspec")
async def get_filmspec(project_id: str) -> JSONResponse:
    """Return the FilmSpec JSON for a project."""
    spec = _load_filmspec(project_id)
    return JSONResponse(content=spec)


# ── GET /api/projects/{project_id}/video ──────────────────────────


@app.get("/api/projects/{project_id}/video")
async def get_video(project_id: str) -> FileResponse:
    """Stream the rendered video file."""
    video_path = _PROJECTS_ROOT / project_id / "final.mp4"
    if not video_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Video not found for project {project_id}",
        )
    return FileResponse(
        path=str(video_path),
        media_type="video/mp4",
        filename=f"{project_id}.mp4",
    )


# ── GET /api/projects/{project_id}/report ─────────────────────────


@app.get("/api/projects/{project_id}/report")
async def get_report(project_id: str) -> JSONResponse:
    """Return the build report (meta review, trust score, etc.)."""
    data = _load_project_json(project_id)

    report: dict[str, Any] = {
        "project_id": project_id,
        "status": data.get("status"),
        "trust_index": data.get("trust_index"),
        "trust_tier": data.get("trust_tier"),
        "trust_breakdown": data.get("trust_breakdown"),
        "meta_review": data.get("meta_review"),
        "warnings": data.get("warnings", []),
    }

    report_file = _PROJECTS_ROOT / project_id / "build_report.json"
    if report_file.exists():
        try:
            report["build_report"] = json.loads(
                report_file.read_text(encoding="utf-8")
            )
        except (json.JSONDecodeError, OSError):
            pass

    return JSONResponse(content=report)


# ── DELETE /api/projects/{project_id} ─────────────────────────────


@app.delete("/api/projects/{project_id}", response_model=DeleteResponse)
async def delete_project(project_id: str) -> DeleteResponse:
    """Delete a project and all its artifacts from disk."""
    project_dir = _PROJECTS_ROOT / project_id
    if not project_dir.exists():
        raise HTTPException(status_code=404, detail=f"Project {project_id} not found")

    shutil.rmtree(project_dir, ignore_errors=True)
    return DeleteResponse(project_id=project_id, deleted=True)


# ── POST /api/builds/hybrid ────────────────────────────────────────


@app.post(
    "/api/builds/hybrid",
    status_code=201,
    response_model=HybridBuildResponse,
)
async def create_hybrid_build(body: HybridBuildRequest) -> HybridBuildResponse:
    """Start a hybrid film build from a video file.

    Creates a new project, applies optional profile/options overrides,
    and queues the hybrid pipeline.  Full async execution requires a
    task queue; this endpoint returns immediately with the project ID.
    """
    project_id = str(uuid.uuid4())
    project_dir = _PROJECTS_ROOT / project_id
    project_dir.mkdir(parents=True, exist_ok=True)

    from app.project.project_model import Project, ProjectStatus

    project = Project(
        project_id=uuid.UUID(project_id),
        transcript_path="",
        status=ProjectStatus.CREATED,
        source_video_path=body.video_path,
        consent_granted=body.consent_granted,
    )

    build_config: dict[str, Any] = {
        "speaker_name": body.speaker_name,
        "year_recorded": body.year_recorded,
        "language": body.language,
        "consent_granted": body.consent_granted,
        "hybrid_profile": body.hybrid_profile,
    }
    if body.options:
        build_config["options"] = body.options.model_dump(exclude_none=True)

    config_path = project_dir / "build_config.json"
    config_path.write_text(
        json.dumps(build_config, indent=2), encoding="utf-8",
    )

    if body.hybrid_profile:
        try:
            from app.config import Settings, apply_hybrid_profile
            s = Settings()
            apply_hybrid_profile(s, body.hybrid_profile)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown hybrid profile: {body.hybrid_profile}",
            )

    project.save_to_disk()

    return HybridBuildResponse(
        project_id=project_id,
        status="created",
        message="Hybrid build started",
    )


# ── GET /api/builds/{project_id}/status ───────────────────────────


_STAGE_LABELS: dict[str, str] = {
    "CREATED": "Initializing",
    "INGESTED": "Ingested",
    "TRANSCRIBING": "Transcribing Audio",
    "TRANSCRIBED": "Transcription Complete",
    "SCENE_STRUCTURING": "Scene Structuring",
    "HYBRID_PLANNING": "Hybrid Planning",
    "PHOTO_DETECTING": "Photo Detection",
    "PLANNED": "Planning Complete",
    "GENERATING_IMAGES": "Image Generation",
    "IMAGES_GENERATED": "Images Complete",
    "SEGMENTING_VIDEO": "Video Segmentation",
    "GENERATING_AUDIO": "Audio Generation",
    "AUDIO_GENERATED": "Audio Complete",
    "RENDERING": "Rendering",
    "COLOR_GRADING": "Color Grading",
    "RENDERED": "Render Complete",
    "REVIEWING": "Under Review",
    "REVIEW_REQUIRED": "Review Required",
    "PUBLISHED": "Published",
    "FAILED": "Failed",
}


@app.get(
    "/api/builds/{project_id}/status",
    response_model=BuildStatusResponse,
)
async def get_build_status(project_id: str) -> BuildStatusResponse:
    """Return current build status, progress, and hybrid plan summary."""
    data = _load_project_json(project_id)
    status = data.get("status", "unknown")

    scene_count = 0
    scenes_completed = 0
    hybrid_plan: HybridPlanSummary | None = None

    filmspec_file = _PROJECTS_ROOT / project_id / "filmspec.json"
    if filmspec_file.exists():
        try:
            spec = json.loads(filmspec_file.read_text(encoding="utf-8"))
            spec_scenes = spec.get("scenes", [])
            scene_count = len(spec_scenes)

            scenes_completed = sum(
                1 for s in spec_scenes
                if s.get("image_uri") or s.get("audio_uri")
            )

            from collections import Counter
            type_counts = Counter(
                s.get("scene_type", "animated") for s in spec_scenes
            )
            hybrid_plan = HybridPlanSummary(
                talking_head=type_counts.get("talking_head", 0),
                animated=type_counts.get("animated", 0),
                composite=type_counts.get("composite", 0),
                photo=type_counts.get("photo", 0),
            )
        except (json.JSONDecodeError, OSError):
            pass

    progress = BuildProgress(
        current_stage=_STAGE_LABELS.get(status, status),
        scenes_completed=scenes_completed,
        scenes_total=scene_count,
    )

    return BuildStatusResponse(
        project_id=project_id,
        status=status,
        progress=progress,
        hybrid_plan=hybrid_plan,
    )


# ── GET /api/builds/{project_id}/preview ──────────────────────────


@app.get("/api/builds/{project_id}/preview")
async def get_build_preview(project_id: str) -> FileResponse:
    """Return the rendered video file for preview.

    Looks for final.mp4 in the project directory.
    """
    _load_project_json(project_id)

    video_path = _PROJECTS_ROOT / project_id / "final.mp4"
    if not video_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Preview not available — video not yet rendered for {project_id}",
        )
    return FileResponse(
        path=str(video_path),
        media_type="video/mp4",
        filename=f"preview_{project_id[:8]}.mp4",
    )


# ── GET /api/builds/{project_id}/timeline ─────────────────────────


@app.get(
    "/api/builds/{project_id}/timeline",
    response_model=TimelineResponse,
)
async def get_build_timeline(project_id: str) -> TimelineResponse:
    """Return the scene timeline for a build."""
    _load_project_json(project_id)

    filmspec_file = _PROJECTS_ROOT / project_id / "filmspec.json"
    if not filmspec_file.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Timeline not available — filmspec not yet generated for {project_id}",
        )

    try:
        spec = json.loads(filmspec_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise HTTPException(status_code=500, detail=f"Cannot read filmspec: {exc}")

    timeline_scenes: list[TimelineScene] = []
    cursor = 0.0
    for scene in spec.get("scenes", []):
        duration = scene.get("duration", 0.0)
        narration = scene.get("narration", "")
        preview = narration[:80] + "..." if len(narration) > 80 else narration

        timeline_scenes.append(TimelineScene(
            index=scene.get("index", len(timeline_scenes)),
            type=scene.get("scene_type", "animated"),
            start_s=scene.get("start_time", cursor),
            end_s=scene.get("end_time", cursor + duration),
            narration_preview=preview,
        ))
        cursor += duration

    return TimelineResponse(scenes=timeline_scenes)


# ── GET /api/health ───────────────────────────────────────────────


@app.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """System health check."""
    ffmpeg_available = shutil.which("ffmpeg") is not None

    disk_free_gb = 0.0
    try:
        usage = shutil.disk_usage(_PROJECTS_ROOT)
        disk_free_gb = round(usage.free / (1024 ** 3), 2)
    except OSError:
        pass

    gpu_available = False
    try:
        import torch  # type: ignore[import-untyped]
        gpu_available = torch.cuda.is_available()
    except ImportError:
        pass

    registered_agents: list[str] = []
    try:
        from app.agents.registry import list_agents
        registered_agents = list_agents()
    except ImportError:
        pass

    return HealthResponse(
        python_version=platform.python_version(),
        ffmpeg_available=ffmpeg_available,
        disk_free_gb=disk_free_gb,
        gpu_available=gpu_available,
        registered_agents=registered_agents,
    )
