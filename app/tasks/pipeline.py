"""Celery tasks for each stage of the testimony-to-film pipeline.

Each task:
  - Logs start and end
  - Checks the global *and* per-project halt flag before proceeding
  - Reports status via Celery's ``update_state``
  - Returns a structured result dict
  - Retries with exponential backoff on transient errors
  - Saves error details to project metadata on final failure

Start a worker to process these::

    celery -A app.tasks.celery_app worker --loglevel=info
"""

from __future__ import annotations

import logging
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from celery import chain, chord, group
from celery.result import AsyncResult

from app.tasks.celery_app import celery_app
from app.tasks.halt import check_halt, check_project_halt, halt_reason, project_halt_reason

logger = logging.getLogger(__name__)

_PROJECTS_ROOT = Path(__file__).resolve().parent.parent / "data" / "projects"

_MAX_RETRIES = 3
_RETRY_BACKOFF = 30


class PipelineHalted(Exception):
    """Raised when a task discovers a halt flag (global or per-project)."""


def _check_or_raise(project_id: str | None = None) -> None:
    """Raise PipelineHalted if the global or project-specific halt flag is set."""
    if check_halt():
        raise PipelineHalted(f"Pipeline halted: {halt_reason()}")
    if project_id and check_project_halt(project_id):
        raise PipelineHalted(
            f"Project {project_id} halted: {project_halt_reason(project_id)}"
        )


def _save_failure(project_id: str, stage: str, error: str) -> None:
    """Best-effort: update project.json with failure details."""
    try:
        import json
        pf = _PROJECTS_ROOT / project_id / "project.json"
        if not pf.exists():
            return
        data = json.loads(pf.read_text(encoding="utf-8"))
        data["status"] = "FAILED"
        data["failed_at_stage"] = stage
        data.setdefault("warnings", []).append(f"[{stage}] {error}")
        pf.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        logger.debug("Could not persist failure for %s", project_id, exc_info=True)


# ── Task: generate_filmspec ───────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.generate_filmspec",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def generate_filmspec(
    self: Any,
    transcript_path: str,
    speaker_name: str = "Unknown Speaker",
    source_archive: str = "unknown",
    year_recorded: int = 2024,
    language: str = "en",
    use_llm: bool = False,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Generate a FilmSpec from a transcript file."""
    _check_or_raise(project_id)
    self.update_state(state="STARTED", meta={"stage": "filmspec", "project_id": project_id})
    logger.info("Task generate_filmspec: started (%s)", transcript_path)
    t0 = time.perf_counter()

    try:
        from app.filmspec.generator import generate_filmspec as _generate

        llm_client = None
        if use_llm:
            from app.llm.client import LLMClient
            llm_client = LLMClient()

        spec = _generate(
            transcript_path,
            speaker_name=speaker_name,
            source_archive=source_archive,
            year_recorded=year_recorded,
            language=language,
            llm_client=llm_client,
        )

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info("Task generate_filmspec: done (%.0f ms)", elapsed)
        _check_or_raise(project_id)

        return {
            "status": "complete",
            "project_id": project_id,
            "scene_count": len(spec.get("scenes", [])),
            "prompt_hash": spec.get("prompt_hash"),
            "duration_ms": round(elapsed, 1),
            "spec": spec,
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error("generate_filmspec failed: %s\n%s", exc, tb)
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=_RETRY_BACKOFF * (2 ** self.request.retries))
        if project_id:
            _save_failure(project_id, "generate_filmspec", str(exc))
        raise


# ── Task: generate_images ─────────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.generate_images",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def generate_images(
    self: Any,
    scenes: list[dict[str, Any]],
    output_dir: str,
    seed: int | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Generate images for all scenes in a FilmSpec."""
    _check_or_raise(project_id)
    self.update_state(
        state="STARTED",
        meta={"stage": "images", "total": len(scenes), "project_id": project_id},
    )
    logger.info("Task generate_images: started (%d scenes)", len(scenes))
    t0 = time.perf_counter()

    try:
        from app.image.generator import ImageGenerator

        gen = ImageGenerator()
        results: list[dict[str, Any]] = []

        for i, scene in enumerate(scenes):
            _check_or_raise(project_id)
            self.update_state(
                state="PROGRESS",
                meta={"stage": "images", "current": i + 1, "total": len(scenes)},
            )

            scene_seed = (seed + i) if seed is not None else None
            img_result = gen.generate(
                prompt=scene.get("visual_prompt", ""),
                output_dir=output_dir,
                scene_index=scene.get("index", i),
                seed=scene_seed,
            )
            results.append({
                "scene_index": scene.get("index", i),
                "image_path": img_result.image_path,
                "seed": img_result.seed,
                "generation_time_ms": img_result.generation_time_ms,
            })

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info("Task generate_images: done (%d images, %.0f ms)", len(results), elapsed)

        return {
            "status": "complete",
            "project_id": project_id,
            "image_count": len(results),
            "duration_ms": round(elapsed, 1),
            "images": results,
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error("generate_images failed: %s\n%s", exc, tb)
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=_RETRY_BACKOFF * (2 ** self.request.retries))
        if project_id:
            _save_failure(project_id, "generate_images", str(exc))
        raise


# ── Task: generate_audio ──────────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.generate_audio",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def generate_audio(
    self: Any,
    scenes: list[dict[str, Any]],
    output_dir: str,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Generate TTS audio for all scenes in a FilmSpec."""
    _check_or_raise(project_id)
    self.update_state(
        state="STARTED",
        meta={"stage": "audio", "total": len(scenes), "project_id": project_id},
    )
    logger.info("Task generate_audio: started (%d scenes)", len(scenes))
    t0 = time.perf_counter()

    try:
        from app.audio.tts import TTSEngine

        engine = TTSEngine()
        results: list[dict[str, Any]] = []

        for i, scene in enumerate(scenes):
            _check_or_raise(project_id)
            self.update_state(
                state="PROGRESS",
                meta={"stage": "audio", "current": i + 1, "total": len(scenes)},
            )

            tts_result = engine.synthesize(
                text=scene.get("narration", ""),
                tone=scene.get("tone", "neutral"),
                output_dir=output_dir,
                scene_index=scene.get("index", i),
            )
            results.append({
                "scene_index": scene.get("index", i),
                "audio_path": tts_result.audio_path,
                "duration_s": tts_result.duration_s,
                "voice_profile": tts_result.voice_profile,
            })

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info("Task generate_audio: done (%d clips, %.0f ms)", len(results), elapsed)

        return {
            "status": "complete",
            "project_id": project_id,
            "audio_count": len(results),
            "duration_ms": round(elapsed, 1),
            "audio": results,
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error("generate_audio failed: %s\n%s", exc, tb)
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=_RETRY_BACKOFF * (2 ** self.request.retries))
        if project_id:
            _save_failure(project_id, "generate_audio", str(exc))
        raise


# ── Task: render_film ─────────────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.render_film",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def render_film(
    self: Any,
    scenes: list[dict[str, Any]],
    output_dir: str,
    output_filename: str = "final.mp4",
    project_id: str | None = None,
) -> dict[str, Any]:
    """Render the final multi-scene film."""
    _check_or_raise(project_id)
    self.update_state(
        state="STARTED",
        meta={"stage": "render", "total": len(scenes), "project_id": project_id},
    )
    logger.info("Task render_film: started (%d scenes)", len(scenes))
    t0 = time.perf_counter()

    try:
        from app.render.film_renderer import FilmRenderer

        renderer = FilmRenderer()
        result = renderer.render_film(
            scenes=scenes,
            output_dir=output_dir,
            output_filename=output_filename,
        )

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info("Task render_film: done (%.1fs film, %.0f ms)", result.duration_s, elapsed)
        _check_or_raise(project_id)

        return {
            "status": "complete",
            "project_id": project_id,
            "video_path": result.video_path,
            "duration_s": result.duration_s,
            "scene_count": result.scene_count,
            "duration_ms": round(elapsed, 1),
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error("render_film failed: %s\n%s", exc, tb)
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=_RETRY_BACKOFF * (2 ** self.request.retries))
        if project_id:
            _save_failure(project_id, "render_film", str(exc))
        raise


# ── Task: check_progress ──────────────────────────────────────────


@celery_app.task(name="testimony.check_progress")
def check_progress(project_id: str) -> dict[str, Any]:
    """Return current build progress for a project.

    Inspects active tasks to find one matching *project_id* and returns
    its progress metadata.  Falls back to on-disk project status.
    """
    inspect = celery_app.control.inspect()
    try:
        active = inspect.active() or {}
    except Exception:
        active = {}

    for _worker, tasks in active.items():
        for task in tasks:
            meta = task.get("kwargs", {})
            if meta.get("project_id") == project_id:
                info = task.get("info", {})
                return {
                    "project_id": project_id,
                    "stage": info.get("stage", "unknown"),
                    "current": info.get("current", 0),
                    "total": info.get("total", 0),
                    "elapsed_s": 0,
                    "source": "celery_active",
                }

    import json
    pf = _PROJECTS_ROOT / project_id / "project.json"
    if pf.exists():
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
            return {
                "project_id": project_id,
                "stage": data.get("status", "unknown"),
                "current": 0,
                "total": 0,
                "elapsed_s": 0,
                "source": "disk",
            }
        except (json.JSONDecodeError, OSError):
            pass

    return {
        "project_id": project_id,
        "stage": "unknown",
        "current": 0,
        "total": 0,
        "elapsed_s": 0,
        "source": "not_found",
    }


# ── Task chaining ─────────────────────────────────────────────────


def build_project_async(
    project_id: str,
    transcript_path: str,
    speaker_name: str = "Unknown",
    target_duration_seconds: int = 180,
    use_llm: bool = False,
) -> AsyncResult:
    """Chain all pipeline tasks for a full build.

    Returns a Celery ``AsyncResult`` that can be polled for progress.
    The chain is: generate_filmspec → generate_images → generate_audio → render_film.
    """
    output_dir = str(_PROJECTS_ROOT / project_id)

    pipeline = chain(
        generate_filmspec.s(
            transcript_path,
            speaker_name=speaker_name,
            use_llm=use_llm,
            project_id=project_id,
        ),
        generate_images.s(
            output_dir=output_dir,
            project_id=project_id,
        ),
        generate_audio.s(
            output_dir=output_dir,
            project_id=project_id,
        ),
        render_film.s(
            output_dir=output_dir,
            project_id=project_id,
        ),
    )

    return pipeline.apply_async()


# ═══════════════════════════════════════════════════════════════════
# Hybrid pipeline tasks
# ═══════════════════════════════════════════════════════════════════


def _update_project_status(project_id: str, status: str) -> None:
    """Best-effort: set project status on disk."""
    try:
        import json as _json
        pf = _PROJECTS_ROOT / project_id / "project.json"
        if not pf.exists():
            return
        data = _json.loads(pf.read_text(encoding="utf-8"))
        data["status"] = status
        pf.write_text(_json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        logger.debug("Could not update status for %s", project_id, exc_info=True)


def _emit_progress(project_id: str, stage: str, current: int, total: int) -> None:
    """Best-effort: write progress.json for the API to serve."""
    try:
        import json as _json
        progress_path = _PROJECTS_ROOT / project_id / "progress.json"
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        progress_path.write_text(_json.dumps({
            "project_id": project_id,
            "stage": stage,
            "current": current,
            "total": total,
            "timestamp": time.time(),
        }, indent=2), encoding="utf-8")
    except Exception:
        logger.debug("Could not emit progress for %s", project_id, exc_info=True)


# ── Task: transcribe ──────────────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.transcribe",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def task_transcribe(
    self: Any,
    video_path: str,
    language: str = "en",
    project_id: str | None = None,
) -> dict[str, Any]:
    """Transcribe video audio and return Whisper segments."""
    _check_or_raise(project_id)
    self.update_state(
        state="STARTED",
        meta={"stage": "transcribe", "project_id": project_id},
    )
    logger.info("Task transcribe: started (%s)", video_path)
    if project_id:
        _update_project_status(project_id, "TRANSCRIBING")
    t0 = time.perf_counter()

    try:
        from app.audio.transcriber import transcribe_media

        result = transcribe_media(video_path, language=language)
        transcript_text = result.get("text", "")
        segments = result.get("segments", [])

        if project_id:
            out_dir = _PROJECTS_ROOT / project_id
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "transcript.txt").write_text(
                transcript_text, encoding="utf-8",
            )
            _update_project_status(project_id, "TRANSCRIBED")

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info(
            "Task transcribe: done (%d segments, %.0f ms)",
            len(segments), elapsed,
        )

        return {
            "status": "complete",
            "project_id": project_id,
            "transcript_text": transcript_text,
            "segment_count": len(segments),
            "segments": segments,
            "duration_ms": round(elapsed, 1),
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        logger.error("transcribe failed: %s", exc, exc_info=True)
        if self.request.retries < self.max_retries:
            raise self.retry(
                exc=exc,
                countdown=_RETRY_BACKOFF * (2 ** self.request.retries),
            )
        if project_id:
            _save_failure(project_id, "transcribe", str(exc))
        raise


# ── Task: hybrid_plan ─────────────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.hybrid_plan",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def task_hybrid_plan(
    self: Any,
    project_id: str,
    transcribe_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assign scene types based on content analysis.

    Reads the filmspec from disk (or uses ``transcribe_result`` to
    trigger planning), then classifies each scene as talking_head,
    animated, composite, or photo.
    """
    _check_or_raise(project_id)
    self.update_state(
        state="STARTED",
        meta={"stage": "hybrid_plan", "project_id": project_id},
    )
    logger.info("Task hybrid_plan: started (%s)", project_id)
    if project_id:
        _update_project_status(project_id, "HYBRID_PLANNING")
    t0 = time.perf_counter()

    try:
        import json as _json

        filmspec_path = _PROJECTS_ROOT / project_id / "filmspec.json"
        if not filmspec_path.exists():
            return {
                "status": "skipped",
                "project_id": project_id,
                "reason": "filmspec not found",
            }

        spec = _json.loads(filmspec_path.read_text(encoding="utf-8"))
        scenes = spec.get("scenes", [])

        from collections import Counter

        animated_indices: list[int] = []
        talking_head_indices: list[int] = []
        composite_indices: list[int] = []
        photo_indices: list[int] = []

        for i, scene in enumerate(scenes):
            scene_type = scene.get("scene_type", "animated")
            if scene_type == "animated":
                animated_indices.append(i)
            elif scene_type == "talking_head":
                talking_head_indices.append(i)
            elif scene_type == "composite":
                composite_indices.append(i)
            elif scene_type == "photo":
                photo_indices.append(i)

        _update_project_status(project_id, "PLANNED")

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info(
            "Task hybrid_plan: done (%d scenes classified, %.0f ms)",
            len(scenes), elapsed,
        )

        return {
            "status": "complete",
            "project_id": project_id,
            "scene_count": len(scenes),
            "animated_indices": animated_indices,
            "talking_head_indices": talking_head_indices,
            "composite_indices": composite_indices,
            "photo_indices": photo_indices,
            "duration_ms": round(elapsed, 1),
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        logger.error("hybrid_plan failed: %s", exc, exc_info=True)
        if self.request.retries < self.max_retries:
            raise self.retry(
                exc=exc,
                countdown=_RETRY_BACKOFF * (2 ** self.request.retries),
            )
        _save_failure(project_id, "hybrid_plan", str(exc))
        raise


# ── Task: generate_scene_image ────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.generate_scene_image",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def task_generate_scene_image(
    self: Any,
    project_id: str,
    scene_index: int,
) -> dict[str, Any]:
    """Generate one scene image. Runs in parallel with other scenes."""
    _check_or_raise(project_id)
    self.update_state(
        state="STARTED",
        meta={
            "stage": "scene_image",
            "scene_index": scene_index,
            "project_id": project_id,
        },
    )
    logger.info("Task generate_scene_image: scene %d (%s)", scene_index, project_id)
    t0 = time.perf_counter()

    try:
        import json as _json

        filmspec_path = _PROJECTS_ROOT / project_id / "filmspec.json"
        if not filmspec_path.exists():
            return {
                "status": "skipped",
                "project_id": project_id,
                "scene_index": scene_index,
                "reason": "filmspec not found",
            }

        spec = _json.loads(filmspec_path.read_text(encoding="utf-8"))
        scenes = spec.get("scenes", [])
        if scene_index >= len(scenes):
            return {
                "status": "skipped",
                "project_id": project_id,
                "scene_index": scene_index,
                "reason": f"scene_index {scene_index} out of range",
            }

        scene = scenes[scene_index]
        output_dir = str(_PROJECTS_ROOT / project_id)

        from app.image.generator import ImageGenerator

        gen = ImageGenerator()
        img_result = gen.generate(
            prompt=scene.get("visual_prompt", ""),
            output_dir=output_dir,
            scene_index=scene_index,
        )

        _emit_progress(project_id, "generating_images", scene_index + 1, len(scenes))

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info(
            "Task generate_scene_image: scene %d done (%.0f ms)",
            scene_index, elapsed,
        )

        return {
            "status": "complete",
            "project_id": project_id,
            "scene_index": scene_index,
            "image_path": img_result.image_path,
            "seed": img_result.seed,
            "duration_ms": round(elapsed, 1),
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        logger.error(
            "generate_scene_image failed (scene %d): %s",
            scene_index, exc, exc_info=True,
        )
        if self.request.retries < self.max_retries:
            raise self.retry(
                exc=exc,
                countdown=_RETRY_BACKOFF * (2 ** self.request.retries),
            )
        _save_failure(project_id, f"generate_scene_image[{scene_index}]", str(exc))
        return {
            "status": "failed",
            "project_id": project_id,
            "scene_index": scene_index,
            "error": str(exc),
        }


# ── Task: segment_video_scene ─────────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.segment_video_scene",
    max_retries=_MAX_RETRIES,
    default_retry_delay=_RETRY_BACKOFF,
    acks_late=True,
)
def task_segment_video_scene(
    self: Any,
    project_id: str,
    scene_index: int,
) -> dict[str, Any]:
    """Cut one video clip for a talking_head/composite scene. Runs in parallel."""
    _check_or_raise(project_id)
    self.update_state(
        state="STARTED",
        meta={
            "stage": "segment_video",
            "scene_index": scene_index,
            "project_id": project_id,
        },
    )
    logger.info("Task segment_video_scene: scene %d (%s)", scene_index, project_id)
    t0 = time.perf_counter()

    try:
        import json as _json

        project_dir = _PROJECTS_ROOT / project_id
        project_json = project_dir / "project.json"
        if not project_json.exists():
            return {
                "status": "skipped",
                "project_id": project_id,
                "scene_index": scene_index,
                "reason": "project not found",
            }

        proj_data = _json.loads(project_json.read_text(encoding="utf-8"))
        video_path = proj_data.get("source_video_path")
        if not video_path:
            return {
                "status": "skipped",
                "project_id": project_id,
                "scene_index": scene_index,
                "reason": "no source video",
            }

        filmspec_path = project_dir / "filmspec.json"
        if not filmspec_path.exists():
            return {
                "status": "skipped",
                "project_id": project_id,
                "scene_index": scene_index,
                "reason": "filmspec not found",
            }

        spec = _json.loads(filmspec_path.read_text(encoding="utf-8"))
        scenes = spec.get("scenes", [])
        if scene_index >= len(scenes):
            return {
                "status": "skipped",
                "project_id": project_id,
                "scene_index": scene_index,
                "reason": f"scene_index {scene_index} out of range",
            }

        scene = scenes[scene_index]
        start_s = scene.get("start_time", 0.0)
        end_s = scene.get("end_time", start_s + scene.get("duration", 10.0))

        clips_dir = project_dir / "video_clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        clip_path = clips_dir / f"scene_{scene_index:02d}.mp4"

        from app.video.segmenter import extract_clip

        extract_clip(video_path, str(clip_path), start_s, end_s)

        _emit_progress(
            project_id, "segmenting_video", scene_index + 1, len(scenes),
        )

        elapsed = (time.perf_counter() - t0) * 1000
        logger.info(
            "Task segment_video_scene: scene %d done (%.0f ms)",
            scene_index, elapsed,
        )

        return {
            "status": "complete",
            "project_id": project_id,
            "scene_index": scene_index,
            "clip_path": str(clip_path),
            "start_s": start_s,
            "end_s": end_s,
            "duration_ms": round(elapsed, 1),
        }

    except PipelineHalted:
        raise
    except Exception as exc:
        logger.error(
            "segment_video_scene failed (scene %d): %s",
            scene_index, exc, exc_info=True,
        )
        if self.request.retries < self.max_retries:
            raise self.retry(
                exc=exc,
                countdown=_RETRY_BACKOFF * (2 ** self.request.retries),
            )
        _save_failure(project_id, f"segment_video_scene[{scene_index}]", str(exc))
        return {
            "status": "failed",
            "project_id": project_id,
            "scene_index": scene_index,
            "error": str(exc),
        }


# ── Task: collect_parallel_results ────────────────────────────────


@celery_app.task(
    bind=True,
    name="testimony.collect_parallel_results",
    acks_late=True,
)
def task_collect_results(
    self: Any,
    results: list[dict[str, Any]],
    project_id: str | None = None,
) -> dict[str, Any]:
    """Collect and summarise results from parallel image/video tasks.

    Separates successful from failed scenes so the renderer knows
    which scenes to skip.
    """
    succeeded = [r for r in results if r.get("status") == "complete"]
    failed = [r for r in results if r.get("status") == "failed"]
    skipped = [r for r in results if r.get("status") == "skipped"]

    if project_id:
        _update_project_status(project_id, "IMAGES_GENERATED")
        if failed:
            import json as _json
            pf = _PROJECTS_ROOT / project_id / "project.json"
            if pf.exists():
                try:
                    data = _json.loads(pf.read_text(encoding="utf-8"))
                    existing_failed = data.get("failed_scenes", [])
                    existing_failed.extend(failed)
                    data["failed_scenes"] = existing_failed
                    pf.write_text(
                        _json.dumps(data, indent=2), encoding="utf-8",
                    )
                except Exception:
                    pass

    logger.info(
        "Parallel results collected: %d succeeded, %d failed, %d skipped",
        len(succeeded), len(failed), len(skipped),
    )

    return {
        "status": "complete",
        "project_id": project_id,
        "succeeded": len(succeeded),
        "failed_count": len(failed),
        "skipped_count": len(skipped),
        "failed_scenes": [r.get("scene_index") for r in failed],
        "results": results,
    }


# ── Hybrid pipeline chaining ─────────────────────────────────────


def build_hybrid_async(
    project_id: str,
    video_path: str,
    language: str = "en",
    animated_scenes: list[int] | None = None,
    video_scenes: list[int] | None = None,
) -> AsyncResult:
    """Chain the full hybrid pipeline with parallel scene processing.

    Pipeline flow::

        transcribe → hybrid_plan → (
            group(generate_scene_image for each animated scene)
            |  (runs in parallel with)
            group(segment_video_scene for each video scene)
        ) → collect_results → render_film

    When ``animated_scenes`` and ``video_scenes`` are not provided,
    the pipeline runs transcribe → hybrid_plan first, and the caller
    must dispatch the parallel groups after inspecting the plan result.

    Returns a Celery ``AsyncResult`` for the entire chain.
    """
    output_dir = str(_PROJECTS_ROOT / project_id)

    if animated_scenes is not None and video_scenes is not None:
        image_group = group(
            task_generate_scene_image.s(project_id, i)
            for i in animated_scenes
        ) if animated_scenes else group()

        video_group = group(
            task_segment_video_scene.s(project_id, i)
            for i in video_scenes
        ) if video_scenes else group()

        if animated_scenes and video_scenes:
            parallel = group(image_group, video_group)
        elif animated_scenes:
            parallel = image_group
        elif video_scenes:
            parallel = video_group
        else:
            parallel = group()

        pipeline = chain(
            task_transcribe.s(video_path, language, project_id=project_id),
            task_hybrid_plan.s(project_id),
            chord(parallel, task_collect_results.s(project_id=project_id)),
            render_film.s(
                output_dir=output_dir,
                project_id=project_id,
            ),
        )
    else:
        pipeline = chain(
            task_transcribe.s(video_path, language, project_id=project_id),
            task_hybrid_plan.s(project_id),
        )

    return pipeline.apply_async()


def dispatch_parallel_scenes(
    project_id: str,
    plan_result: dict[str, Any],
) -> AsyncResult:
    """Dispatch parallel image + video tasks from a hybrid plan result.

    Call this after ``task_hybrid_plan`` completes to fan out the
    scene-level work.
    """
    animated = plan_result.get("animated_indices", [])
    video = (
        plan_result.get("talking_head_indices", [])
        + plan_result.get("composite_indices", [])
    )

    tasks: list[Any] = []

    if animated:
        tasks.extend(
            task_generate_scene_image.s(project_id, i) for i in animated
        )
    if video:
        tasks.extend(
            task_segment_video_scene.s(project_id, i) for i in video
        )

    if not tasks:
        return task_collect_results.apply_async(
            args=[[], project_id],
        )

    return chord(
        group(tasks),
        task_collect_results.s(project_id=project_id),
    ).apply_async()
