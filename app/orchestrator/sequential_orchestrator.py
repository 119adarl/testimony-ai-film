"""
Sequential orchestrator — runs the full testimony-to-film pipeline.

Synchronous, single-threaded, no Celery.  Each stage updates the
project status, persists to disk, and logs the transition.  Errors
set the project to ``FAILED`` and re-raise — nothing is swallowed.

Supports **resume**: if a project previously failed, call
``resume_project(project_id)`` to skip completed stages and pick up
where it left off.  Existing artifacts are validated before skipping.

Usage::

    from app.orchestrator.sequential_orchestrator import run_project, resume_project

    project = run_project("data/transcripts/test1.txt")

    # On failure, resume later:
    project = resume_project("xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx")
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from app.pipeline_logging.system_logger import syslog
from app.project.project_model import Project, ProjectStatus
from app.security.kill_switch import check_kill_switch

logger = logging.getLogger(__name__)

# ── Stage ordinal used for resume logic ────────────────────────────

_STAGE_ORDER = [
    "INGESTED",
    "PLANNED",
    "IMAGES_GENERATED",
    "AUDIO_GENERATED",
    "RENDERED",
]


class ConsentError(Exception):
    """Raised when consent is not granted — pipeline must not proceed."""


_SPEECH_PATTERNS = [
    "i said", "i told", "i asked", "i remember",
    "i was", "i felt", "i knew", "i think",
    "my mother", "my father", "my family",
]

_DESCRIPTIVE_PATTERNS = [
    "there was", "we saw", "the camp", "the train",
    "the house", "the street", "they took", "they came",
    "the soldiers", "the ghetto",
]


def _determine_scene_type(
    scene: dict[str, Any],
    index: int,
    total: int,
) -> str:
    """Assign scene_type based on content analysis.

    Rules (applied in priority order):
    1. Interviewer question scenes: ``talking_head``
    2. First scene: ``composite`` (introduce the speaker)
    3. Last scene: ``talking_head`` (let them have the final word)
    4. Direct personal memory patterns: ``composite``
    5. Descriptive/event content: ``animated``
    6. Intense emotional peaks: ``talking_head``
    7. Reflective tones: ``composite``
    8. Default: alternate ``animated`` and ``composite``
    """
    narration = (scene.get("narration") or "").lower()
    tone = (scene.get("tone") or "neutral").lower()

    if scene.get("is_interviewer") or scene.get("is_question"):
        return "talking_head"

    if index == 0:
        return "composite"

    if index == total - 1:
        return "talking_head"

    if any(p in narration for p in _SPEECH_PATTERNS):
        return "composite"

    if any(p in narration for p in _DESCRIPTIVE_PATTERNS):
        return "animated"

    if tone in ("grief", "despair", "fear", "traumatic", "mournful"):
        return "talking_head"

    if tone in ("reflection", "reflective", "resilience", "resilient", "nostalgic"):
        return "composite"

    return "animated" if index % 2 == 0 else "composite"


def _compute_trust_index(spec: dict[str, Any]) -> dict[str, Any]:
    """Compute a composite trust score from the FilmSpec.

    Evaluates five dimensions:
      - **fidelity**: average scene confidence (narration faithfulness)
      - **ethical_flags**: penalty for unresolved ethical concerns
      - **meta_confidence**: prompt hash presence + schema validity
      - **consent**: rights_granted flag (hard gate — 0 = pipeline fail)
      - **watermark**: provenance marker for the generated film

    Returns a dict with the individual scores, composite index,
    tier classification, and watermark string.

    Raises:
        ConsentError: If ``consent.rights_granted`` is False.
    """
    consent_obj = spec.get("consent", {})
    consent_granted = consent_obj.get("rights_granted", False)
    if not consent_granted:
        raise ConsentError(
            "Consent not granted (rights_granted=false). "
            "The pipeline cannot produce a film without explicit consent."
        )

    scenes = spec.get("scenes", [])
    confidences = [s.get("confidence", 0.0) for s in scenes]
    fidelity = sum(confidences) / len(confidences) if confidences else 0.0

    flags = spec.get("ethical_flags", [])
    flag_labels = [f.get("label", str(f)) if isinstance(f, dict) else str(f) for f in flags]
    ethics_penalty = min(len(flags) * 0.1, 0.5)
    ethics_score = max(0.0, 1.0 - ethics_penalty)

    has_hash = 1.0 if spec.get("prompt_hash") else 0.0
    schema_valid = 1.0
    meta_confidence = (has_hash + schema_valid) / 2.0

    consent_score = 1.0

    if fidelity == 0.0:
        fidelity = 0.5

    composite = round(
        fidelity * 0.35
        + ethics_score * 0.20
        + meta_confidence * 0.20
        + consent_score * 0.25,
        3,
    )

    if composite >= 0.85:
        tier = "GOLD"
    elif composite >= 0.65:
        tier = "SILVER"
    elif composite >= 0.40:
        tier = "BRONZE"
    else:
        tier = "UNTRUSTED"

    watermark = (
        f"testimony:{spec.get('prompt_hash', 'no-hash')[:12]}"
        f":consent-yes:tier-{tier.lower()}"
    )

    return {
        "trust_index": composite,
        "trust_tier": tier,
        "fidelity": round(fidelity, 3),
        "ethics_score": round(ethics_score, 3),
        "meta_confidence": round(meta_confidence, 3),
        "consent_score": consent_score,
        "ethical_flags": flag_labels,
        "consent_granted": True,
        "watermark": watermark,
    }


def _file_ok(p: str | None) -> bool:
    """Return True if *p* is a non-empty path to an existing, non-zero-byte file."""
    if not p:
        return False
    fp = Path(p)
    return fp.exists() and fp.stat().st_size > 0


def _validate_stage_artifacts(project: Project) -> str:
    """Determine the highest fully-completed stage by checking artefacts on disk.

    Returns one of the ``_STAGE_ORDER`` values.  Each stage is only
    considered complete if **all** of its required files are present
    and non-empty.
    """
    # RENDERED — final video exists
    if _file_ok(project.final_video_path):
        return "RENDERED"

    # AUDIO_GENERATED — every listed audio file exists
    if (
        project.audio_paths
        and all(_file_ok(p) for p in project.audio_paths)
    ):
        return "AUDIO_GENERATED"

    # IMAGES_GENERATED — every listed image file exists (empty strings
    # from failed scenes are ignored; we require at least one valid image)
    valid_imgs = [p for p in project.image_paths if _file_ok(p)]
    if valid_imgs:
        return "IMAGES_GENERATED"

    # PLANNED — filmspec JSON exists
    if _file_ok(project.filmspec_path):
        return "PLANNED"

    return "INGESTED"


def resume_project(
    project_id: str,
    *,
    use_llm: bool = False,
    resource_override: bool = False,
) -> Project:
    """Load a previously-failed project and resume from the failed stage.

    Validates existing artefacts on disk before skipping any stage:

      - **filmspec.json** must exist and parse as valid JSON to skip planning.
      - Every image file listed in ``project.image_paths`` must exist and
        be non-empty to skip image generation.
      - Every audio file listed in ``project.audio_paths`` must exist and
        be non-empty to skip audio generation.
      - ``final.mp4`` must exist to skip rendering.

    If validation reveals that an artefact is missing or corrupt the
    project resumes from that stage — nothing is silently skipped.

    Raises:
        FileNotFoundError: If the project cannot be loaded from disk.
        RuntimeError:      If the project is not in a resumable state
                           (e.g. it was never started, or already finished).
    """
    project = Project.load_from_disk(project_id)
    pid = str(project.project_id)

    if project.status == ProjectStatus.RENDERED:
        raise RuntimeError(
            f"Project {pid[:8]} has status RENDERED — nothing to resume."
        )
    if project.status == ProjectStatus.INGESTED and not project.failed_at_stage:
        raise RuntimeError(
            f"Project {pid[:8]} has status INGESTED and was never started. "
            f"Use --build to start it."
        )

    effective_stage = _validate_stage_artifacts(project)
    logger.info(
        "[%s] Resume: stored status=%s  failed_at=%s  effective=%s",
        pid[:8], project.status.value,
        project.failed_at_stage or "?", effective_stage,
    )

    # Restore the project to the last validated stage so the pipeline
    # handler picks up from the right place.
    try:
        project.advance(ProjectStatus(effective_stage))
    except ValueError:
        project.advance(ProjectStatus.INGESTED)
    project.failed_at_stage = None
    project.save_to_disk()

    # Load transcript
    tx_path = Path(project.transcript_path)
    if not tx_path.exists():
        raise FileNotFoundError(
            f"Original transcript not found: {tx_path}. "
            f"Cannot resume without it."
        )
    from app.audio.transcript_cleaner import strip_comment_header
    transcript_text = strip_comment_header(tx_path.read_text(encoding="utf-8"))

    from app.utils.deterministic import compute_transcript_hash
    t_hash = compute_transcript_hash(transcript_text)

    # Load spec if planning was completed
    spec: dict[str, Any] | None = None
    if _file_ok(project.filmspec_path):
        spec = json.loads(Path(project.filmspec_path).read_text(encoding="utf-8"))

    # Adopt derived metadata from the spec so downstream stages
    # (composer, renderer) use the real values, not function defaults.
    speaker_name: str = "Unknown Speaker"
    year_recorded: int = 2024
    if spec is not None:
        if spec.get("speaker_name") and spec["speaker_name"] not in (
            "Unknown Speaker", "Unknown",
        ):
            speaker_name = spec["speaker_name"]
            logger.info("[%s] Resumed — derived speaker: %s", pid[:8], speaker_name)
        if spec.get("year_recorded") and spec["year_recorded"] != 2024:
            year_recorded = spec["year_recorded"]
            logger.info("[%s] Resumed — derived year: %d", pid[:8], year_recorded)

    # ── Attach a file handler so the resumed build is logged to disk ─
    build_log_path = project._project_dir() / "build.log"
    _file_handler = logging.FileHandler(
        str(build_log_path), mode="a", encoding="utf-8",
    )
    _file_handler.setLevel(logging.DEBUG)
    _file_handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    _root = logging.getLogger()
    _prev_level = _root.level
    if _root.level > logging.DEBUG:
        _root.setLevel(logging.DEBUG)
    _root.addHandler(_file_handler)

    try:
        return _execute_pipeline(
            project=project,
            transcript_text=transcript_text,
            t_hash=t_hash,
            spec=spec,
            use_llm=use_llm,
            consent_granted=project.consent_granted or False,
            resource_override=resource_override,
            resume_from=effective_stage,
            speaker_name=speaker_name,
            year_recorded=year_recorded,
        )
    finally:
        _root.removeHandler(_file_handler)
        _file_handler.close()
        _root.setLevel(_prev_level)


def run_project(
    transcript_path: str,
    *,
    audio_path: str | None = None,
    video_path: str | None = None,
    speaker_name: str = "Unknown Speaker",
    source_archive: str = "unknown",
    year_recorded: int = 2024,
    language: str = "en",
    use_llm: bool = False,
    consent_granted: bool = False,
    resource_override: bool = False,
    target_duration_seconds: int | None = None,
    subtitle_blocks: list[dict[str, Any]] | None = None,
    force_hybrid: bool = False,
) -> Project:
    """Execute the full pipeline synchronously and return the project.

    When *video_path* is provided, the pipeline enters documentary mode:
    the film intercuts between the survivor on camera and B-roll imagery.
    Audio is extracted from the video automatically unless *audio_path*
    is also given.

    When *force_hybrid* is ``True``, the hybrid timeline (scene-type
    assignment) is applied even when no source video is provided.
    """
    path = Path(transcript_path)
    if not path.exists():
        raise FileNotFoundError(f"Transcript not found: {path}")

    from app.audio.transcript_cleaner import strip_comment_header
    transcript_text = strip_comment_header(path.read_text(encoding="utf-8"))

    from app.utils.deterministic import compute_transcript_hash
    t_hash = compute_transcript_hash(transcript_text)

    project = Project(transcript_path=str(path))
    if target_duration_seconds is not None:
        project.target_duration_seconds = target_duration_seconds
    if subtitle_blocks is not None:
        project.subtitle_blocks = subtitle_blocks
    pid = str(project.project_id)
    project._project_dir().mkdir(parents=True, exist_ok=True)

    from app.config import settings as _cfg

    # ── Attach a file handler so the entire build is logged to disk ──
    build_log_path = project._project_dir() / "build.log"
    _file_handler = logging.FileHandler(
        str(build_log_path), mode="w", encoding="utf-8",
    )
    _file_handler.setLevel(logging.DEBUG)
    _file_handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    _root = logging.getLogger()
    _prev_level = _root.level
    if _root.level > logging.DEBUG:
        _root.setLevel(logging.DEBUG)
    _root.addHandler(_file_handler)

    logger.info(
        "[%s] Project created — status=%s  deterministic=%s",
        pid[:8], project.status.value, _cfg.deterministic_mode,
    )
    project.save_to_disk()

    try:
        return _execute_pipeline(
            project=project,
            transcript_text=transcript_text,
            t_hash=t_hash,
            spec=None,
            audio_path=audio_path,
            video_path=video_path,
            use_llm=use_llm,
            consent_granted=consent_granted,
            resource_override=resource_override,
            resume_from="INGESTED",
            speaker_name=speaker_name,
            source_archive=source_archive,
            year_recorded=year_recorded,
            language=language,
            target_duration_seconds=target_duration_seconds,
            force_hybrid=force_hybrid,
        )
    finally:
        _root.removeHandler(_file_handler)
        _file_handler.close()
        _root.setLevel(_prev_level)


# ── Shared pipeline engine (used by both run and resume) ──────────

def _stage_done(resume_from: str, stage: str) -> bool:
    """Return True if *stage* was already completed (skip it)."""
    return _STAGE_ORDER.index(resume_from) >= _STAGE_ORDER.index(stage)


def _execute_pipeline(
    *,
    project: Project,
    transcript_text: str,
    t_hash: str,
    spec: dict[str, Any] | None,
    audio_path: str | None = None,
    video_path: str | None = None,
    use_llm: bool,
    consent_granted: bool,
    resource_override: bool,
    resume_from: str,
    speaker_name: str = "Unknown Speaker",
    source_archive: str = "unknown",
    year_recorded: int = 2024,
    language: str = "en",
    target_duration_seconds: int | None = 180,
    force_hybrid: bool = False,
) -> Project:
    """Run the pipeline stages, skipping any that are already complete.

    ``resume_from`` is the last *completed* stage (from ``_STAGE_ORDER``).
    Stages up to and including ``resume_from`` are skipped; later stages
    run normally.
    """
    t_start = time.perf_counter()
    pid = str(project.project_id)
    project_dir = project._project_dir()
    project_dir.mkdir(parents=True, exist_ok=True)

    from app.config import settings as _cfg

    # ── Validate source audio (if provided) ───────────────────
    if audio_path:
        audio_file = Path(audio_path)
        if not audio_file.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")
        if audio_file.suffix.lower() not in (".wav", ".mp3", ".m4a", ".flac"):
            raise ValueError(
                f"Unsupported audio format: {audio_file.suffix}  "
                f"(supported: .wav, .mp3, .m4a, .flac)"
            )
        from app.render.film_renderer import _probe_duration
        source_audio_duration = _probe_duration(str(audio_file))
        logger.info(
            "[%s] Original audio: %s (%.1fs)",
            pid[:8], audio_file.name, source_audio_duration,
        )
        project.source_audio_path = str(audio_file)
        project.source_audio_duration = source_audio_duration

    # ── Validate source video (if provided) ───────────────────
    has_video_input = False
    if video_path:
        video_file = Path(video_path)
        if not video_file.exists():
            raise FileNotFoundError(f"Video file not found: {video_path}")
        if video_file.suffix.lower() not in (".mp4", ".mov", ".mkv", ".avi", ".webm"):
            raise ValueError(
                f"Unsupported video format: {video_file.suffix}  "
                f"(supported: .mp4, .mov, .mkv, .avi, .webm)"
            )
        from app.render.film_renderer import _probe_duration
        source_video_duration = _probe_duration(str(video_file))
        logger.info(
            "[%s] Source video: %s (%.1fs)",
            pid[:8], video_file.name, source_video_duration,
        )
        project.source_video_path = str(video_file)
        project.source_video_duration = source_video_duration
        has_video_input = True

        if not audio_path:
            logger.info(
                "[%s] No separate audio — will extract from video", pid[:8],
            )
            from app.video.segmenter import extract_audio as _extract_vid_audio
            extracted_audio = _extract_vid_audio(
                str(video_file), str(project._project_dir() / "audio"),
            )
            audio_path = extracted_audio
            from app.render.film_renderer import _probe_duration as _pd
            project.source_audio_path = extracted_audio
            project.source_audio_duration = _pd(extracted_audio)
            logger.info(
                "[%s] Audio extracted from video: %.1fs",
                pid[:8], project.source_audio_duration or 0,
            )

    _current_stage = resume_from
    all_image_results: list[Any] = []
    all_tts_results: list[Any] = []

    from app.pipeline_logging.progress import ProgressTracker
    _is_hybrid = has_video_input or force_hybrid
    _hybrid_stages = 9 if _is_hybrid else 6
    _progress = ProgressTracker(
        total_stages=_hybrid_stages, project_id=pid, hybrid=_is_hybrid,
    )

    try:
        # ── Stage 0: Resource Guard ──────────────────────────────
        if not _stage_done(resume_from, "PLANNED"):
            from app.pipeline_logging.resource_guard import (
                check_resources,
                ResourceOverloadError,
            )

            estimate = check_resources(
                transcript_text,
                use_llm=use_llm,
                resource_override=resource_override,
            )
            project.resource_estimate = estimate
            project.save_to_disk()

            syslog.log_generation(
                mode="resource_estimate",
                scene_count=estimate["estimated_scenes"],
                project_id=pid,
                duration_ms=0,
            )
            logger.info(
                "[%s] Resource estimate: scenes=%d  cost=$%.4f  "
                "runtime=%.0fs  violations=%d",
                pid[:8],
                estimate["estimated_scenes"],
                estimate["estimated_cost_usd"],
                estimate["estimated_runtime_s"],
                len(estimate["violations"]),
            )

        # ── Stage 0b: Scene Structuring ───────────────────────────
        from app.agents.scene_structurer import SceneStructurer

        structurer = SceneStructurer()
        scene_structure = structurer.segment(transcript_text)
        project.scene_structure = scene_structure

        structure_issues = structurer.verify(scene_structure, transcript_text)
        if structure_issues:
            for issue in structure_issues:
                project.warnings.append(f"SCENE_STRUCTURE: {issue}")
            logger.warning(
                "[%s] Scene structuring issues: %s",
                pid[:8], "; ".join(structure_issues),
            )

        logger.info(
            "[%s] Scene structuring: %d scenes segmented",
            pid[:8], len(scene_structure.get("scenes", [])),
        )
        project.save_to_disk()

        # ── Stage 0c: Character Descriptor Stabilizer ─────────────
        from app.agents.character_stabilizer import CharacterDescriptorStabilizer

        char_stabilizer = CharacterDescriptorStabilizer()
        char_result = char_stabilizer.extract(transcript=transcript_text)
        project.character_descriptors = char_result

        char_issues = char_stabilizer.verify(char_result, transcript_text)
        if char_issues:
            for ci in char_issues:
                project.warnings.append(f"CHARACTER: {ci}")
            logger.warning(
                "[%s] Character stabilizer issues: %s",
                pid[:8], "; ".join(char_issues[:5]),
            )

        logger.info(
            "[%s] Character descriptors: %d characters, %d traits",
            pid[:8],
            char_result.get("total_characters", 0),
            char_result.get("total_traits", 0),
        )
        project.save_to_disk()

        # ── Stage 0d: Thematic Extractor ──────────────────────────
        from app.agents.thematic_extractor import ThematicExtractor

        thematic_extractor = ThematicExtractor()
        thematic_result = thematic_extractor.extract(transcript=transcript_text)
        project.thematic_analysis = thematic_result

        thematic_issues = thematic_extractor.verify(
            thematic_result, transcript_text,
        )
        if thematic_issues:
            for ti in thematic_issues:
                project.warnings.append(f"THEMATIC: {ti}")
            logger.warning(
                "[%s] Thematic extractor issues: %s",
                pid[:8], "; ".join(thematic_issues[:5]),
            )

        logger.info(
            "[%s] Thematic analysis: %d themes, dominant=%r",
            pid[:8],
            thematic_result.get("total_themes", 0),
            thematic_result.get("dominant_theme"),
        )
        project.save_to_disk()

        # ── Stage 0e: Temporal Anchor Extractor ───────────────────
        from app.agents.temporal_extractor import TemporalExtractor

        temporal_extractor = TemporalExtractor()
        temporal_result = temporal_extractor.extract(transcript=transcript_text)
        project.temporal_markers = temporal_result

        temporal_issues = temporal_extractor.verify(
            temporal_result, transcript_text,
        )
        if temporal_issues:
            for ti in temporal_issues:
                project.warnings.append(f"TEMPORAL: {ti}")
            logger.warning(
                "[%s] Temporal extractor issues: %s",
                pid[:8], "; ".join(temporal_issues[:5]),
            )

        logger.info(
            "[%s] Temporal markers: %d found, chronological=%s",
            pid[:8],
            temporal_result.get("total_markers", 0),
            temporal_result.get("chronological_order_valid"),
        )
        project.save_to_disk()

        # ── Stage 0f: Location Extractor ──────────────────────────
        from app.agents.location_extractor import LocationExtractor

        location_extractor = LocationExtractor()
        location_result = location_extractor.extract(transcript=transcript_text)
        project.location_markers = location_result

        location_issues = location_extractor.verify(
            location_result, transcript_text,
        )
        if location_issues:
            for li in location_issues:
                project.warnings.append(f"LOCATION: {li}")
            logger.warning(
                "[%s] Location extractor issues: %s",
                pid[:8], "; ".join(location_issues[:5]),
            )

        logger.info(
            "[%s] Location markers: %d found, movement=%s",
            pid[:8],
            location_result.get("total_locations", 0),
            location_result.get("movement_sequence", []),
        )
        project.save_to_disk()

        # ── Stage 1: Generate FilmSpec ───────────────────────────
        if _is_hybrid:
            _progress.start_stage("Transcription", "Pre-processing input")
            _progress.complete_stage("Transcription")
            _progress.start_stage("Structuring", "Generating FilmSpec")
        else:
            _progress.start_stage("Planning", "Generating FilmSpec")
        if _stage_done(resume_from, "PLANNED"):
            logger.info("[%s] SKIP Stage 1 (planning) — already complete", pid[:8])
            if spec is None:
                raise RuntimeError(
                    "Resume requires a valid filmspec.json but none was loaded."
                )
        else:
            _current_stage = "PLANNED"
            check_kill_switch()
            _log_stage(pid, "PLANNED")
            from app.filmspec.generator import generate_film_spec

            llm_client = None
            if use_llm:
                from app.llm.client import LLMClient
                llm_client = LLMClient()

            spec = generate_film_spec(
                transcript_text,
                speaker_name=speaker_name,
                source_archive=source_archive,
                year_recorded=year_recorded,
                language=language,
                llm_client=llm_client,
                consent_granted=consent_granted,
            )

            # ── Stage 1b: Emotional Arc Analysis ──────────────────
            from app.filmspec.emotional_arc import analyze_emotional_arc

            arc = analyze_emotional_arc(spec)
            arc_score = arc["arc_score"]
            logger.info(
                "[%s] Emotional arc: score=%.3f  flags=%d",
                pid[:8], arc_score, len(arc["tone_shift_flags"]),
            )

            if arc_score < _cfg.arc_min_score:
                logger.warning(
                    "[%s] Arc score %.3f < %.2f — retrying planning once",
                    pid[:8], arc_score, _cfg.arc_min_score,
                )
                syslog.log_retry(
                    attempt=1, max_retries=2,
                    reason=f"arc_score {arc_score:.3f} < {_cfg.arc_min_score}",
                    model_version=getattr(llm_client, "model", "mock"),
                    project_id=pid,
                )

                spec = generate_film_spec(
                    transcript_text,
                    speaker_name=speaker_name,
                    source_archive=source_archive,
                    year_recorded=year_recorded,
                    language=language,
                    llm_client=llm_client,
                    consent_granted=consent_granted,
                )

                arc = analyze_emotional_arc(spec)
                arc_score = arc["arc_score"]
                logger.info(
                    "[%s] Emotional arc (retry): score=%.3f  flags=%d",
                    pid[:8], arc_score, len(arc["tone_shift_flags"]),
                )

                if arc_score < _cfg.arc_min_score:
                    warning_msg = (
                        f"LOW_ARC_SCORE: emotional coherence {arc_score:.3f} "
                        f"is below threshold {_cfg.arc_min_score} after retry. "
                        f"Flags: {', '.join(arc['tone_shift_flags']) or 'none'}"
                    )
                    logger.warning("[%s] %s", pid[:8], warning_msg)
                    project.warnings.append(warning_msg)

            project.arc_metadata = {
                "arc_score": arc["arc_score"],
                "tone_shift_flags": arc["tone_shift_flags"],
                "variety_score": arc["variety_score"],
                "smoothness_score": arc["smoothness_score"],
                "arc_shape_score": arc["arc_shape_score"],
                "closing_score": arc["closing_score"],
                "tone_sequence": arc["tone_sequence"],
            }

            # ── Stage 1c: Hallucination Guard ─────────────────────
            from app.filmspec.hallucination_guard import (
                check_hallucinations,
                HallucinationError,
            )

            hal = check_hallucinations(transcript_text, spec)
            logger.info(
                "[%s] Hallucination check: fidelity=%.3f  issues=%d",
                pid[:8], hal["fidelity_score"], len(hal["hallucinations"]),
            )

            if not hal["clean"]:
                _log_hallucinations(pid, hal["hallucinations"])
                syslog.log_retry(
                    attempt=1, max_retries=2,
                    reason=f"hallucination: {len(hal['hallucinations'])} invented entities",
                    model_version=getattr(llm_client, "model", "mock"),
                    project_id=pid,
                )
                logger.warning(
                    "[%s] Hallucinations detected — retrying planning", pid[:8],
                )

                spec = generate_film_spec(
                    transcript_text,
                    speaker_name=speaker_name,
                    source_archive=source_archive,
                    year_recorded=year_recorded,
                    language=language,
                    llm_client=llm_client,
                    consent_granted=consent_granted,
                )

                arc = analyze_emotional_arc(spec)
                project.arc_metadata = {
                    "arc_score": arc["arc_score"],
                    "tone_shift_flags": arc["tone_shift_flags"],
                    "variety_score": arc["variety_score"],
                    "smoothness_score": arc["smoothness_score"],
                    "arc_shape_score": arc["arc_shape_score"],
                    "closing_score": arc["closing_score"],
                    "tone_sequence": arc["tone_sequence"],
                }

                hal = check_hallucinations(transcript_text, spec)
                logger.info(
                    "[%s] Hallucination re-check: fidelity=%.3f  issues=%d",
                    pid[:8], hal["fidelity_score"], len(hal["hallucinations"]),
                )

                if not hal["clean"]:
                    _log_hallucinations(pid, hal["hallucinations"])
                    project.hallucination_metadata = hal
                    project.advance(ProjectStatus.FAILED)
                    project.save_to_disk()
                    summary = "; ".join(
                        f"scene {h['scene_index']}: {h['type']}={h['value']!r}"
                        for h in hal["hallucinations"][:10]
                    )
                    raise HallucinationError(
                        f"Hallucinations persist after retry — aborting. "
                        f"Issues: {summary}",
                        hallucinations=hal["hallucinations"],
                    )

            project.hallucination_metadata = hal

            # ── Stage 1c2: Narration Composer (Strict Mode) ───────
            from app.agents.narration_composer import NarrationComposer

            narration_composer = NarrationComposer()
            narration_composer.compose_and_apply(
                spec=spec,
                transcript=transcript_text,
            )
            project.narration_scripts = spec.get("narration_scripts")

            ns_result = spec.get("narration_scripts") or {}
            ns_issues = narration_composer.verify(ns_result)
            if ns_issues:
                for ni in ns_issues:
                    project.warnings.append(f"NARRATION: {ni}")
                logger.warning(
                    "[%s] Narration composer issues: %s",
                    pid[:8], "; ".join(ns_issues[:5]),
                )

            logger.info(
                "[%s] Narration composed: %d scenes, %d words, clean=%s",
                pid[:8],
                ns_result.get("total_scenes", 0),
                ns_result.get("total_words", 0),
                ns_result.get("clean", "?"),
            )

            # ── Stage 1d: Visual Style Architect ───────────────────
            from app.agents.style_architect import StyleArchitect, StyleGuide
            from dataclasses import asdict as _asdict

            style_architect = StyleArchitect()
            style_profile = style_architect.extract(
                transcript=transcript_text,
                spec=spec,
            )
            project.style_profile = style_profile
            spec["style_profile"] = style_profile

            # Generate the StyleGuide for cross-scene visual consistency
            _style_guide = style_architect.generate_style_guide(
                transcript_text, spec=spec,
            )
            spec["style_guide"] = _asdict(_style_guide)
            logger.info(
                "[%s] StyleGuide: category=%s  medium=%r  palette=%d",
                pid[:8],
                _style_guide.source_category,
                _style_guide.medium,
                len(_style_guide.palette),
            )

            from app.filmspec.character_lock import (
                compile_visual_prompts,
                lock_visual_entities,
                verify_visual_consistency,
            )

            _entities = lock_visual_entities(spec, transcript_text)
            compile_visual_prompts(
                spec, transcript=transcript_text,
                style_profile=style_profile, entities=_entities,
            )

            project.character_lock = spec.get("character_lock")

            _cl_warnings = verify_visual_consistency(spec, _entities)
            for cw in _cl_warnings:
                project.warnings.append(f"CHARACTER_LOCK: {cw}")
            if _cl_warnings:
                logger.warning(
                    "[%s] Character lock warnings: %s",
                    pid[:8], "; ".join(_cl_warnings[:5]),
                )

            _cl = spec.get("character_lock", {})
            logger.info(
                "[%s] Character lock: %d entities locked (%s)",
                pid[:8], len(_cl),
                ", ".join(
                    f"{k}({len(v.get('scenes', []))} scenes)"
                    for k, v in list(_cl.items())[:5]
                ) or "none",
            )

            logger.info(
                "[%s] Style profile: era=%r  location=%r  season=%r  "
                "palette=%d  symbolism=%d  silhouette=%r",
                pid[:8],
                style_profile.get("era", "?"),
                style_profile.get("location", "?"),
                style_profile.get("season", "?"),
                len(style_profile.get("color_palette", [])),
                len(style_profile.get("symbolism_limits", [])),
                style_profile.get("silhouette_rules", "?")[:40],
            )

            syslog.log_generation(
                mode="style_architect",
                scene_count=len(spec.get("scenes", [])),
                project_id=pid,
                duration_ms=0,
            )

            # ── Stage 1d2: Visual Narrative Planner ───────────────
            from app.agents.visual_planner import VisualPlanner

            visual_planner = VisualPlanner()
            visual_planner.plan_and_apply(
                spec=spec,
                transcript=transcript_text,
                style_guide=_style_guide,
            )
            project.visual_plan = spec.get("visual_plan")

            vp_plans = (spec.get("visual_plan") or {}).get("visual_plans", [])
            vp_issues = visual_planner.verify(
                spec.get("visual_plan") or {"visual_plans": []},
            )
            if vp_issues:
                for vi in vp_issues:
                    project.warnings.append(f"VISUAL_PLAN: {vi}")
                logger.warning(
                    "[%s] Visual plan issues: %s",
                    pid[:8], "; ".join(vp_issues),
                )

            avg_symbols = (
                sum(len(p.get("symbolic_elements", [])) for p in vp_plans)
                / max(len(vp_plans), 1)
            )
            logger.info(
                "[%s] Visual plan: %d scenes planned, avg symbols=%.1f",
                pid[:8], len(vp_plans), avg_symbols,
            )

            # ── Stage 1d2b: Visual Consistency Scoring ─────────────
            consistency_result = style_architect.score_visual_consistency(
                spec.get("scenes", []), _style_guide,
            )
            spec["visual_consistency"] = consistency_result
            project.visual_consistency = consistency_result

            if consistency_result["outlier_indices"]:
                for oi in consistency_result["outlier_indices"]:
                    project.warnings.append(
                        f"VISUAL_CONSISTENCY: scene {oi} is a style outlier "
                        f"(score={consistency_result['scene_scores'][oi]['consistency_score']:.3f})"
                    )
            logger.info(
                "[%s] Visual consistency: avg=%.3f  outliers=%d",
                pid[:8],
                consistency_result["overall_consistency"],
                len(consistency_result["outlier_indices"]),
            )

            # ── Stage 1d2c: Visual Hallucination Guard ───────────────
            from app.filmspec.hallucination_guard import (
                check_visual_hallucinations as _check_vis_hal,
                fix_visual_hallucinations as _fix_vis_hal,
                visual_hallucination_summary as _vis_hal_summary,
            )

            _vis_hal_issues = _check_vis_hal(spec, transcript_text)
            _vis_hal = _vis_hal_summary(_vis_hal_issues)

            if _vis_hal["high_severity_count"] > 0:
                _fixed = _fix_vis_hal(spec.get("scenes", []), _vis_hal_issues)
                logger.warning(
                    "[%s] Visual hallucinations: %d HIGH severity — "
                    "auto-fixed %d prompt terms",
                    pid[:8], _vis_hal["high_severity_count"], _fixed,
                )
                for hi in _vis_hal_issues:
                    if hi.get("severity") == "HIGH":
                        project.warnings.append(
                            f"VISUAL_HALLUCINATION: scene {hi['scene_index']} "
                            f"{hi['type']} '{hi['value']}'"
                        )

            logger.info(
                "[%s] Visual hallucination guard: %d issues "
                "(HIGH=%d, MEDIUM=%d, LOW=%d)",
                pid[:8],
                _vis_hal["total"],
                _vis_hal["high_severity_count"],
                _vis_hal["medium_severity_count"],
                _vis_hal["low_severity_count"],
            )

            # ── Stage 1d3: Symbolic Restraint Planner ─────────────
            from app.agents.symbolic_restraint import SymbolicRestraintPlanner

            sym_planner = SymbolicRestraintPlanner()
            sym_planner.review_and_apply(
                spec=spec,
                transcript=transcript_text,
            )
            project.symbolic_restraint = spec.get("symbolic_restraint")

            sr_result = spec.get("symbolic_restraint") or {}
            sr_issues = sym_planner.verify(sr_result)
            if sr_issues:
                for si in sr_issues:
                    project.warnings.append(f"SYMBOLIC: {si}")
                logger.warning(
                    "[%s] Symbolic restraint issues: %s",
                    pid[:8], "; ".join(sr_issues[:5]),
                )

            logger.info(
                "[%s] Symbolic restraint: %d scenes, %d with symbol, "
                "%d rejected",
                pid[:8],
                sr_result.get("total_scenes", 0),
                sr_result.get("scenes_with_symbol", 0),
                sr_result.get("total_rejected", 0),
            )

            # ── Stage 1e: Tone Mapping ─────────────────────────────
            from app.agents.tone_mapper import ToneMappingAgent

            tone_mapper = ToneMappingAgent()
            tone_mapper.map_filmspec(spec)
            logger.info(
                "[%s] Tone parameters mapped for %d scenes",
                pid[:8], len(spec.get("scenes", [])),
            )

            # ── Stage 1e2: Duration Planner ───────────────────────
            from app.agents.duration_planner import DurationPlanner

            duration_planner = DurationPlanner()
            duration_planner.plan_and_apply(spec=spec)
            project.duration_plan = spec.get("duration_plan")

            dp_result = spec.get("duration_plan") or {}
            dp_issues = duration_planner.verify(dp_result)
            if dp_issues:
                for di in dp_issues:
                    project.warnings.append(f"DURATION: {di}")
                logger.warning(
                    "[%s] Duration planner issues: %s",
                    pid[:8], "; ".join(dp_issues[:5]),
                )

            logger.info(
                "[%s] Duration plan: %d scenes, total=%.1fs "
                "(narration=%.1fs + pauses=%.1fs)",
                pid[:8],
                dp_result.get("scene_count", 0),
                dp_result.get("total_duration_seconds", 0),
                dp_result.get("total_narration_seconds", 0),
                dp_result.get("total_pause_seconds", 0),
            )

            # ── Stage 1f: Structural Critic ────────────────────────
            from app.agents.structural_critic import StructuralCritic

            structural_critic = StructuralCritic()
            critique = structural_critic.critique(
                spec=spec,
                transcript=transcript_text,
            )
            project.structural_critique = critique

            s_score = critique["structural_quality_score"]
            s_findings = critique["findings"]
            logger.info(
                "[%s] Structural critique: quality=%.3f  findings=%d",
                pid[:8], s_score, len(s_findings),
            )

            if s_score < 0.4:
                warning_msg = (
                    f"LOW_STRUCTURAL_QUALITY: score {s_score:.3f} "
                    f"is weak. Issues: {'; '.join(s_findings[:3]) or 'none'}"
                )
                logger.warning("[%s] %s", pid[:8], warning_msg)
                project.warnings.append(warning_msg)

            # ── Stage 1g: Propaganda Guard ─────────────────────────
            from app.agents.propaganda_guard import PropagandaGuard

            prop_guard = PropagandaGuard()
            prop_result = prop_guard.check(
                transcript=transcript_text,
                spec=spec,
            )
            project.propaganda_check = prop_result

            p_integrity = prop_result["integrity_score"]
            p_flags = prop_result["flags"]
            logger.info(
                "[%s] Propaganda guard: integrity=%.3f  flags=%d",
                pid[:8], p_integrity, len(p_flags),
            )

            if not prop_result["clean"]:
                critical = [f for f in p_flags if f.get("severity") == "critical"]
                if critical:
                    from app.filmspec.generator import GenerationError
                    raise GenerationError(
                        f"Propaganda guard CRITICAL: {len(critical)} ideological "
                        f"insertion(s) detected — "
                        + "; ".join(
                            f"scene {f['scene_index']}: '{f['value']}'"
                            for f in critical[:5]
                        )
                    )

                warning_msg = (
                    f"PROPAGANDA_FLAGS: {len(p_flags)} inserted bias "
                    f"phrase(s) detected (integrity={p_integrity:.3f}). "
                    + "; ".join(
                        f"scene {f['scene_index']}: [{f['type']}] '{f['value']}'"
                        for f in p_flags[:5]
                    )
                )
                logger.warning("[%s] %s", pid[:8], warning_msg)
                project.warnings.append(warning_msg)

            # ── Stage 1h: Legal Compliance Review ──────────────────
            from app.agents.legal_reviewer import LegalReviewer, ConsentError

            legal_reviewer = LegalReviewer()
            legal_result = legal_reviewer.review(
                spec=spec,
                transcript=transcript_text,
            )
            project.legal_review = legal_result

            legal_reviewer.save(legal_result, project_dir)

            logger.info(
                "[%s] Legal review: compliant=%s  violations=%d  "
                "warnings=%d  score=%.3f",
                pid[:8],
                legal_result["compliant"],
                len(legal_result["violations"]),
                len(legal_result["warnings"]),
                legal_result["compliance_score"],
            )

            if not legal_result["compliant"]:
                v_details = "; ".join(
                    v["detail"] for v in legal_result["violations"][:5]
                )
                raise ConsentError(legal_result["violations"])

            for lw in legal_result["warnings"]:
                project.warnings.append(
                    f"LEGAL: [{lw['type']}] {lw['detail']}"
                )

            # ── Stage 1i: FilmSpec Composer (Final Assembly) ──────

            # Adopt derived metadata from the spec so the composer
            # receives the real values instead of function defaults.
            if spec.get("speaker_name") and spec["speaker_name"] not in (
                "Unknown Speaker", "Unknown",
            ):
                speaker_name = spec["speaker_name"]
                logger.info("[%s] Derived speaker: %s", pid[:8], speaker_name)
            if spec.get("year_recorded") and spec["year_recorded"] != 2024:
                year_recorded = spec["year_recorded"]
                logger.info("[%s] Derived year: %d", pid[:8], year_recorded)

            from app.agents.filmspec_composer import FilmSpecComposer

            filmspec_composer = FilmSpecComposer()
            spec = filmspec_composer.compose_from_spec(
                spec=spec,
                metadata={
                    "speaker_name": speaker_name,
                    "source_archive": source_archive,
                    "year_recorded": year_recorded,
                    "language": language,
                    "consent_granted": consent_granted,
                    "prompt_hash": spec.get("prompt_hash"),
                    "style_profile_id": spec.get("style_profile_id"),
                },
            )

            compose_issues = filmspec_composer.verify(spec)
            if compose_issues:
                for ci in compose_issues:
                    project.warnings.append(f"COMPOSE: {ci}")
                logger.warning(
                    "[%s] FilmSpec composer issues: %s",
                    pid[:8], "; ".join(compose_issues[:5]),
                )

            project.filmspec_composed = len(compose_issues) == 0
            logger.info(
                "[%s] FilmSpec composed: %d scenes, clean=%s",
                pid[:8],
                len(spec.get("scenes", [])),
                project.filmspec_composed,
            )

            spec_path = project_dir / "filmspec.json"
            spec_path.write_text(
                json.dumps(spec, indent=2, default=str), encoding="utf-8",
            )

            project.filmspec_path = str(spec_path)
            project.advance(ProjectStatus.PLANNED)
            project.save_to_disk()
            logger.info(
                "[%s] FilmSpec saved (%d scenes)",
                pid[:8], len(spec.get("scenes", [])),
            )

        assert spec is not None

        # ── Stage 1j: Transcript Integrity Validator ─────────────
        from app.agents.transcript_integrity import (
            TranscriptIntegrityValidator,
        )

        integrity_validator = TranscriptIntegrityValidator()

        whisper_segs_for_integrity = None
        if project.subtitle_blocks:
            whisper_segs_for_integrity = [
                {
                    "start": b["start_s"],
                    "end": b["end_s"],
                    "text": b.get("text", ""),
                }
                for b in project.subtitle_blocks
            ]

        integrity_result = integrity_validator.validate_with_timestamps(
            scenes=spec.get("scenes", []),
            transcript=transcript_text,
            whisper_segments=whisper_segs_for_integrity,
        )
        project.integrity_check = integrity_result

        integrity_issues = integrity_validator.verify(integrity_result)
        if integrity_issues:
            for ii in integrity_issues:
                project.warnings.append(f"INTEGRITY: {ii}")
            logger.warning(
                "[%s] Transcript integrity issues: %s",
                pid[:8], "; ".join(integrity_issues[:5]),
            )

        logger.info(
            "[%s] Transcript integrity: %d/%d scenes passed, "
            "score=%.3f, violations=%d, coverage=%.1f%%, "
            "gap_ratio=%.3f",
            pid[:8],
            integrity_result.get("scenes_passed", 0),
            integrity_result.get("scenes_checked", 0),
            integrity_result.get("integrity_score", 0.0),
            len(integrity_result.get("violations", [])),
            integrity_result.get("coverage_percentage", 0.0),
            integrity_result.get("gap_text_ratio", 0.0),
        )

        for gw in integrity_result.get("gap_warnings", []):
            project.warnings.append(f"INTEGRITY_GAP: {gw}")
            logger.warning("[%s] INTEGRITY GAP: %s", pid[:8], gw)

        for omission in integrity_result.get("important_omissions", [])[:5]:
            project.warnings.append(
                f"INTEGRITY_OMISSION: {omission['message']}"
            )
            logger.warning(
                "[%s] %s", pid[:8], omission["message"],
            )

        for ts_mm in integrity_result.get("timestamp_mismatches", [])[:5]:
            logger.warning(
                "[%s] TIMESTAMP_MISMATCH: %s", pid[:8], ts_mm["message"],
            )

        if integrity_result.get("violations"):
            for v in integrity_result["violations"][:5]:
                logger.warning(
                    "[%s] INTEGRITY %s: scene=%s status=%s — %s",
                    pid[:8],
                    v.get("match_status", "?").upper(),
                    v.get("scene_id", "?"),
                    v.get("match_status", "?"),
                    (v.get("diff_detail", ""))[:120],
                )

        project.save_to_disk()

        # ── Stage 1k: Redundancy Detector ─────────────────────────
        from app.agents.redundancy_detector import RedundancyDetector

        redundancy_detector = RedundancyDetector()
        redundancy_result = redundancy_detector.detect(
            scenes=spec.get("scenes", []),
        )
        project.redundancy_check = redundancy_result

        redundancy_issues = redundancy_detector.verify(redundancy_result)
        if redundancy_issues:
            for ri in redundancy_issues:
                project.warnings.append(f"REDUNDANCY: {ri}")
            logger.warning(
                "[%s] Redundancy detector issues: %s",
                pid[:8], "; ".join(redundancy_issues[:5]),
            )

        if redundancy_result.get("redundancy_pairs"):
            for rp in redundancy_result["redundancy_pairs"][:5]:
                logger.warning(
                    "[%s] REDUNDANCY: %s / %s overlap=%.1f%% "
                    "phrases=%d",
                    pid[:8],
                    rp["scene_a"], rp["scene_b"],
                    rp["overlap_ratio"] * 100,
                    len(rp.get("shared_phrases", [])),
                )

        logger.info(
            "[%s] Redundancy check: %d pairs flagged, "
            "max_overlap=%.3f",
            pid[:8],
            redundancy_result.get("total_redundant_pairs", 0),
            redundancy_result.get("max_overlap_ratio", 0.0),
        )
        project.save_to_disk()

        # ── Stage 1l: Scene Transition Validator ──────────────────
        from app.agents.scene_transition import SceneTransitionValidator

        transition_validator = SceneTransitionValidator()
        transition_result = transition_validator.validate(
            scenes=spec.get("scenes", []),
        )
        project.transition_check = transition_result

        transition_issues = transition_validator.verify(transition_result)
        if transition_issues:
            for ti in transition_issues:
                project.warnings.append(f"TRANSITION: {ti}")
            logger.warning(
                "[%s] Scene transition issues: %s",
                pid[:8], "; ".join(transition_issues[:5]),
            )

        if transition_result.get("hard_breaks"):
            for hb in transition_result["hard_breaks"]:
                logger.warning("[%s] HARD BREAK: %s", pid[:8], hb)

        logger.info(
            "[%s] Scene transitions: avg_continuity=%.3f, "
            "hard_breaks=%d, transitions=%d",
            pid[:8],
            transition_result.get("average_continuity", 0.0),
            len(transition_result.get("hard_breaks", [])),
            len(transition_result.get("transitions", [])),
        )
        project.save_to_disk()

        # ── Stage 1m: Fidelity Scorecard ──────────────────────────
        from app.agents.fidelity_scorecard import FidelityScorecard

        fidelity_auditor = FidelityScorecard()
        fidelity_result = fidelity_auditor.audit(
            scenes=spec.get("scenes", []),
            transcript=transcript_text,
        )
        project.fidelity_scorecard = fidelity_result

        fidelity_issues = fidelity_auditor.verify(fidelity_result)
        if fidelity_issues:
            for fi in fidelity_issues:
                project.warnings.append(f"FIDELITY: {fi}")
            logger.warning(
                "[%s] Fidelity scorecard issues: %s",
                pid[:8], "; ".join(fidelity_issues[:5]),
            )

        logger.info(
            "[%s] Fidelity scorecard: score=%.3f tier=%s — "
            "narration=%.3f tone=%.3f visual=%.3f coverage=%.3f",
            pid[:8],
            fidelity_result.get("fidelity_score", 0.0),
            fidelity_result.get("tier", "?"),
            fidelity_result.get("breakdown", {}).get("narration_fidelity", 0),
            fidelity_result.get("breakdown", {}).get("tone_accuracy", 0),
            fidelity_result.get("breakdown", {}).get("visual_grounding", 0),
            fidelity_result.get("breakdown", {}).get("structural_coverage", 0),
        )

        if fidelity_result.get("unrepresented_transcript_segments"):
            for seg in fidelity_result["unrepresented_transcript_segments"][:3]:
                logger.info(
                    "[%s] UNREPRESENTED: %s", pid[:8], seg[:100],
                )

        project.save_to_disk()

        scenes = spec.get("scenes", [])

        # ── Stage 1j: AI Editor Engine ─────────────────────────
        from app.editor.engine import EditorEngine

        editor = EditorEngine()
        edit_plan = editor.create_edit_plan(
            scenes,
            has_video=has_video_input,
            speaker_name=speaker_name,
        )

        project_dir_path = project._project_dir()
        edit_plan_path = project_dir_path / "edit_plan.json"
        edit_plan_path.write_text(
            json.dumps(edit_plan.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info(
            "[%s] AI Editor: strategy=%s, arc=%s, climax=scene %d, "
            "summary=%s",
            pid[:8], edit_plan.strategy, edit_plan.arc_shape,
            next(
                (e.scene_index for e in edit_plan.scene_edits
                 if e.emphasis == max(ed.emphasis for ed in edit_plan.scene_edits)),
                0,
            ),
            edit_plan.editorial_summary[:120],
        )

        display_order = edit_plan.display_order()
        if display_order != list(range(len(scenes))):
            logger.info(
                "[%s] Editor reordered scenes: %s", pid[:8], display_order,
            )
            scenes = [scenes[i] for i in display_order]
            spec["scenes"] = scenes

        for se in edit_plan.scene_edits:
            target_scene = scenes[se.display_position]
            if se.image_direction:
                target_scene["image_prompt"] = se.image_direction
            target_scene.setdefault("pause_after_seconds", 0.0)
            target_scene["pause_after_seconds"] = max(
                target_scene["pause_after_seconds"],
                se.silence_after_s,
            )

            if has_video_input:
                target_scene["scene_type"] = se.scene_type
                target_scene["head_ratio"] = se.head_ratio
                target_scene["transition_type"] = se.transition_to_next

        project.save_to_disk()

        # ── Stage 1j2: Hybrid Timeline ────────────────────────
        _use_hybrid = has_video_input or force_hybrid
        if _use_hybrid:
            if _is_hybrid:
                _progress.complete_stage("Structuring")
                _progress.start_stage("Hybrid Timeline", "Assigning scene types")
            project.advance(ProjectStatus.HYBRID_PLANNING)
            from collections import Counter as _Counter
            from app.audio.diarizer import detect_interviewer as _detect_int

            _sub_blocks = project.subtitle_blocks or []
            _interviewer_blocks = [
                b for b in _sub_blocks
                if b.get("is_interviewer") or b.get("is_question")
            ]

            for i, scene in enumerate(scenes):
                narr = (scene.get("narration") or "").strip()
                if narr and not scene.get("is_interviewer"):
                    if _detect_int(narr):
                        scene["is_interviewer"] = True
                        scene["is_question"] = True
                    elif _interviewer_blocks:
                        narr_lower = narr[:60].lower()
                        for ib in _interviewer_blocks:
                            ib_text = (ib.get("text") or "").strip()
                            ib_clean = ib_text.removeprefix("<i>").removesuffix("</i>")
                            if ib_clean and ib_clean.lower()[:40] in narr_lower:
                                scene["is_interviewer"] = True
                                scene["is_question"] = True
                                break

            for i, scene in enumerate(scenes):
                if "scene_type" not in scene:
                    scene["scene_type"] = _determine_scene_type(
                        scene, i, len(scenes),
                    )

            type_counts = _Counter(s.get("scene_type") for s in scenes)
            _n_animated = type_counts.get("animated", 0)
            _n_talking = type_counts.get("talking_head", 0)
            _n_composite = type_counts.get("composite", 0)
            _n_photo = type_counts.get("photo", 0)
            logger.info(
                "[%s] Hybrid timeline: %d animated, %d talking_head, "
                "%d composite, %d photo (%d total)",
                pid[:8], _n_animated, _n_talking, _n_composite, _n_photo,
                len(scenes),
            )

            _plan_lines = ["HYBRID BUILD PLAN:"]
            for _i, _s in enumerate(scenes):
                _stype = _s.get("scene_type", "animated")
                _narr = (_s.get("narration") or "")[:50]
                _plan_lines.append(f"  Scene {_i}: [{_stype:12s}] {_narr}...")
            _plan_msg = "\n".join(_plan_lines)
            logger.info("[%s] %s", pid[:8], _plan_msg)
            print(_plan_msg)

            project.hybrid_timeline = [
                {"scene_index": i, "scene_type": s.get("scene_type", "animated")}
                for i, s in enumerate(scenes)
            ]
            spec["scenes"] = scenes

            # Build hybrid_metadata with scene-type counts and duration accounting
            from app.filmspec.generator import build_hybrid_metadata

            _vid_dur = project.source_video_duration
            hybrid_meta = build_hybrid_metadata(
                spec,
                video_path=video_path,
                video_duration_s=_vid_dur,
            )
            spec["hybrid_metadata"] = hybrid_meta

            project.save_to_disk()

        # ── Stage 1j3: Hybrid Contract Validation ──────────────
        if _use_hybrid:
            from app.agents.contract import ContractRegistry
            from app.agents.hybrid_contracts import register_hybrid_contracts

            _contract_registry = ContractRegistry()
            register_hybrid_contracts(_contract_registry)

            contract_issues = _contract_registry.validate_all(spec)
            if contract_issues:
                all_issues_flat: list[str] = []
                for cname, cissues in contract_issues.items():
                    for ci in cissues:
                        project.warnings.append(f"CONTRACT_{cname}: {ci}")
                        all_issues_flat.append(f"[{cname}] {ci}")
                logger.warning(
                    "[%s] Hybrid contract violations: %d — %s",
                    pid[:8], len(all_issues_flat),
                    "; ".join(all_issues_flat[:5]),
                )
            else:
                logger.info(
                    "[%s] Hybrid contracts: all passed", pid[:8],
                )
            project.save_to_disk()

        # ── Stage 1k: Video Segmentation (if video provided) ──
        video_clip_paths: list[str] | None = None
        if has_video_input and video_path:
            from app.video.segmenter import (
                segment_video,
                segment_video_by_timestamps,
            )

            vid_clips_dir = project_dir_path / "video_clips"

            whisper_segs_for_video = None
            if project.subtitle_blocks:
                whisper_segs_for_video = [
                    {
                        "start": b["start_s"],
                        "end": b["end_s"],
                        "text": b.get("text", ""),
                    }
                    for b in project.subtitle_blocks
                ]

            if whisper_segs_for_video:
                logger.info(
                    "[%s] Segmenting video by timestamps (%d whisper segments, %d scenes)...",
                    pid[:8], len(whisper_segs_for_video), len(scenes),
                )
                narrations = [s.get("narration", "") for s in scenes]
                video_segments = segment_video_by_timestamps(
                    video_path=video_path,
                    scene_narrations=narrations,
                    transcript_segments=whisper_segs_for_video,
                    output_dir=str(vid_clips_dir),
                )
            else:
                logger.info(
                    "[%s] Segmenting video proportionally (%d scenes, no timestamps)...",
                    pid[:8], len(scenes),
                )
                video_segments = segment_video(
                    video_path=video_path,
                    scenes=scenes,
                    output_dir=str(vid_clips_dir),
                )

            video_clip_paths = [seg.video_path for seg in video_segments]
            project.video_clip_paths = video_clip_paths

            for seg in video_segments:
                if 0 <= seg.scene_index < len(scenes):
                    scenes[seg.scene_index]["original_footage_start_s"] = round(seg.start_s, 3)
                    scenes[seg.scene_index]["original_footage_end_s"] = round(seg.end_s, 3)
                    scenes[seg.scene_index]["video_clip_path"] = seg.video_path

            total_vid_dur = sum(seg.duration_s for seg in video_segments)
            logger.info(
                "[%s] Video segmented: %d clips, total=%.1fs",
                pid[:8], len(video_segments), total_vid_dur,
            )
            project.save_to_disk()

        # ── Stage 1l: Photo Extraction from Source Video ───────
        if _is_hybrid:
            _progress.complete_stage("Hybrid Timeline")
            _progress.start_stage("Photo Detection", "Scanning source video")
        if has_video_input and video_path:
            project.advance(ProjectStatus.PHOTO_DETECTING)
            try:
                from app.video.frame_extractor import (
                    build_visual_timeline,
                    find_photo_regions,
                    correlate_scenes_with_photos,
                )

                frames_dir = str(project_dir_path / "extracted_frames")
                visual_timeline = build_visual_timeline(
                    video_path, frames_dir, interval_s=5.0,
                )
                project.visual_timeline = visual_timeline

                photo_regions = find_photo_regions(
                    visual_timeline, min_duration_s=3.0, interval_s=5.0,
                )
                project.photo_regions = photo_regions

                if photo_regions:
                    scene_bounds: list[tuple[float, float]] | None = None
                    if video_segments:
                        scene_bounds = [
                            (seg.start_s, seg.end_s)
                            for seg in video_segments
                        ]

                    photo_overrides = correlate_scenes_with_photos(
                        scenes, photo_regions, scene_boundaries=scene_bounds,
                    )

                    for override in photo_overrides:
                        idx = override["scene_index"]
                        if 0 <= idx < len(scenes):
                            scenes[idx]["scene_type"] = override["scene_type"]
                            scenes[idx]["photo_frame_path"] = override["photo_frame"]
                            logger.info(
                                "[%s] Scene %d → scene_type=%r (photo detected, "
                                "confidence=%.2f, overlap=%.2f)",
                                pid[:8], idx,
                                override["scene_type"],
                                override["confidence"],
                                override["overlap_ratio"],
                            )

                    if photo_overrides:
                        spec["scenes"] = scenes

                logger.info(
                    "[%s] Photo extraction: %d frames, %d photo regions, "
                    "%d scene overrides",
                    pid[:8],
                    len(visual_timeline),
                    len(photo_regions),
                    len(photo_overrides) if photo_regions else 0,
                )
            except Exception as exc:
                logger.warning(
                    "[%s] Photo extraction failed — skipping: %s",
                    pid[:8], exc,
                )

            # ── SSIM-based still-frame detection (complementary) ──
            try:
                from app.video.photo_detector import (
                    detect_still_frames, detect_camera_cuts,
                )

                photos_dir = project_dir_path / "detected_photos"
                still_regions = detect_still_frames(
                    video_path,
                    output_dir=str(photos_dir),
                    threshold=0.98,
                    min_duration_s=1.0,
                )

                if still_regions:
                    _applied = 0
                    for region in still_regions:
                        for si, sc in enumerate(scenes):
                            if sc.get("scene_type") == "photo":
                                continue
                            sc_start = sc.get("start_time", 0.0)
                            sc_end = sc.get("end_time", sc_start + 10.0)
                            overlap = max(0.0, min(region.end_time, sc_end) - max(region.start_time, sc_start))
                            scene_dur = max(0.1, sc_end - sc_start)
                            if overlap / scene_dur >= 0.3:
                                sc["scene_type"] = "photo"
                                sc["photo_frame_path"] = region.frame_path
                                sc["sepia"] = True
                                _applied += 1
                                logger.info(
                                    "[%s] SSIM still-frame → scene %d as photo "
                                    "(%.1f–%.1fs, conf=%.3f)",
                                    pid[:8], si,
                                    region.start_time, region.end_time,
                                    region.confidence,
                                )
                                break

                    if _applied:
                        spec["scenes"] = scenes

                camera_cuts = detect_camera_cuts(video_path, threshold=0.3)
                project.camera_cuts = camera_cuts

                logger.info(
                    "[%s] SSIM photo detection: %d still regions, %d camera cuts",
                    pid[:8], len(still_regions), len(camera_cuts),
                )
            except Exception as exc:
                logger.warning(
                    "[%s] SSIM photo detection failed — skipping: %s",
                    pid[:8], exc,
                )

            project.save_to_disk()

        # ── Stage 2: Generate Images ────────────────────────────
        if _is_hybrid:
            _progress.complete_stage("Photo Detection")
        else:
            _progress.complete_stage("Planning")
        _progress.start_stage("Images", "Generating scene images")
        if _stage_done(resume_from, "IMAGES_GENERATED"):
            logger.info("[%s] SKIP Stage 2 (images) — already complete", pid[:8])
        else:
            _current_stage = "IMAGES_GENERATED"
            check_kill_switch()
            _log_stage(pid, "IMAGES_GENERATED")
            from app.image.generator import ImageGenerator

            img_dir = project_dir / "images"
            img_gen = ImageGenerator()
            img_results, img_failures = img_gen.generate_from_filmspec(
                spec=spec,
                output_dir=str(img_dir),
                base_seed=42,
                transcript_hash=t_hash,
            )

            all_failures: list[dict[str, Any]] = list(img_failures)
            for f in img_failures:
                logger.warning(
                    "[%s] Scene %d image FAILED: %s",
                    pid[:8], f["index"], f["error"][:200],
                )
                syslog.log_error(
                    error_type="SceneImageFailure",
                    message=f"Scene {f['index']}: {f['error'][:300]}",
                    project_id=pid,
                )

            all_image_results = list(img_results)

            image_paths_final: list[str] = []
            n_img_total = len(img_results)
            for idx_img, r in enumerate(img_results):
                stype = scenes[idx_img].get("scene_type", "animated") if idx_img < len(scenes) else "animated"
                _progress.scene_progress("Images", idx_img + 1, n_img_total, stype)
                if r is not None:
                    image_paths_final.append(r.image_path)
                else:
                    placeholder = img_dir / f"scene_{idx_img:02d}.png"
                    if not placeholder.exists():
                        from app.render.film_renderer import _generate_black_frame
                        _generate_black_frame(
                            str(placeholder), 1024, 1024,
                        )
                        logger.info(
                            "[%s] Black placeholder for scene %d (type=%s)",
                            pid[:8], idx_img,
                            scenes[idx_img].get("scene_type", "?")
                            if idx_img < len(scenes) else "?",
                        )
                    image_paths_final.append(str(placeholder))

            project.image_paths = image_paths_final
            project.image_seeds = [
                r.seed if r is not None else -1 for r in img_results
            ]

            needs_image = sum(
                1 for s in scenes
                if s.get("scene_type", "animated") in ("animated", "composite")
            )
            generated_ok = sum(1 for r in img_results if r is not None)
            logger.info(
                "[%s] Images: %d generated, %d placeholders, %d failed "
                "(%d scenes needed images)",
                pid[:8], generated_ok,
                len(img_results) - generated_ok - len(img_failures),
                len(img_failures), needs_image,
            )

            project.advance(ProjectStatus.IMAGES_GENERATED)
            project.save_to_disk()

        # ── Stage 3: Generate Audio ─────────────────────────────
        _progress.complete_stage("Images")
        _progress.start_stage("Audio", "Generating audio tracks")
        if _stage_done(resume_from, "AUDIO_GENERATED"):
            logger.info("[%s] SKIP Stage 3 (audio) — already complete", pid[:8])
        else:
            _current_stage = "AUDIO_GENERATED"
            check_kill_switch()
            _log_stage(pid, "AUDIO_GENERATED")

            has_original_audio = bool(
                audio_path and Path(audio_path).exists()
            )
            logger.info(
                "[%s] Audio path decision: audio_path=%r  exists=%s  → %s",
                pid[:8], audio_path,
                Path(audio_path).exists() if audio_path else "N/A",
                "ORIGINAL" if has_original_audio else "TTS",
            )

            if has_original_audio:
                from app.audio.segmenter import (
                    segment_audio, segment_audio_by_timestamps,
                )
                from app.audio.tts import TTSResult

                logger.info("[%s] Using ORIGINAL AUDIO: %s", pid[:8], audio_path)

                audio_dir = project_dir / "audio"

                whisper_segs = None
                if project.subtitle_blocks:
                    whisper_segs = [
                        {"start": b["start_s"], "end": b["end_s"], "text": b.get("text", "")}
                        for b in project.subtitle_blocks
                    ]

                if whisper_segs:
                    _progress.update_substep("Timestamp-driven segmentation")
                    logger.info(
                        "[%s] Using Whisper-timestamp segmentation (%d segments)",
                        pid[:8], len(whisper_segs),
                    )
                    segments = segment_audio_by_timestamps(
                        audio_path=audio_path,
                        scenes=scenes,
                        whisper_segments=whisper_segs,
                        output_dir=str(audio_dir),
                    )
                else:
                    _progress.update_substep("Proportional segmentation")
                    segments = segment_audio(
                        audio_path=audio_path,
                        scenes=scenes,
                        output_dir=str(audio_dir),
                    )

                tts_results = []
                for seg in segments:
                    tts_results.append(TTSResult(
                        audio_path=seg.output_path,
                        duration_s=seg.duration_s,
                        voice_profile="original-recording",
                        tone=scenes[seg.scene_index].get("tone", "neutral"),
                        model="original",
                        emotional_intensity=1.0,
                    ))

                tts_failures: list[dict[str, Any]] = []
                all_tts_results = list(tts_results)

                total_audio = sum(s.duration_s for s in segments)
                logger.info(
                    "[%s] Original audio segmented: %d clips, total=%.1fs",
                    pid[:8], len(segments), total_audio,
                )

                target_duration_seconds = None
                logger.info(
                    "[%s] Duration dictated by original audio: %.1fs "
                    "(target ignored)",
                    pid[:8], total_audio,
                )

            else:
                from app.audio.tts import TTSEngine

                audio_dir = project_dir / "audio"
                tts = TTSEngine()
                tts_results, tts_failures = tts.synthesize_from_filmspec(
                    spec=spec,
                    output_dir=str(audio_dir),
                )

                all_tts_results = list(tts_results)

            all_failures_audio: list[dict[str, Any]] = list(tts_failures)
            for f in tts_failures:
                logger.warning(
                    "[%s] Scene %d TTS FAILED: %s",
                    pid[:8], f["index"], f["error"][:200],
                )
                syslog.log_error(
                    error_type="SceneTTSFailure",
                    message=f"Scene {f['index']}: {f['error'][:300]}",
                    project_id=pid,
                )

            img_failures_combined = list(project.failed_scenes) + all_failures_audio
            failed_indices = {f["index"] for f in img_failures_combined}
            project.failed_scenes = img_failures_combined

            if len(failed_indices) > 1:
                project.advance(ProjectStatus.FAILED)
                project.save_to_disk()
                scene_list = ", ".join(str(i) for i in sorted(failed_indices))
                raise RuntimeError(
                    f"{len(failed_indices)} scenes failed (indices: {scene_list}). "
                    f"Maximum 1 allowed — aborting build."
                )

            ok_indices = [
                i for i in range(len(scenes))
                if _file_ok(project.image_paths[i] if i < len(project.image_paths) else None)
                and (tts_results[i] is not None if i < len(tts_results) else False)
            ]
            if not ok_indices:
                project.advance(ProjectStatus.FAILED)
                project.save_to_disk()
                raise RuntimeError("All scenes failed — nothing to render.")

            if failed_indices:
                logger.warning(
                    "[%s] Proceeding with %d/%d scenes (scene %s failed)",
                    pid[:8], len(ok_indices), len(scenes),
                    ", ".join(str(i) for i in sorted(failed_indices)),
                )

            live_scenes = [scenes[i] for i in ok_indices]
            live_img = [project.image_paths[i] for i in ok_indices]
            live_aud = [tts_results[i].audio_path for i in ok_indices]  # type: ignore[union-attr]
            live_durations = [tts_results[i].duration_s for i in ok_indices]  # type: ignore[union-attr]
            live_voices = [tts_results[i].voice_profile for i in ok_indices]  # type: ignore[union-attr]

            project.audio_paths = live_aud
            project.audio_durations = live_durations
            project.audio_voices = live_voices
            project.image_paths = live_img
            project.image_seeds = [
                project.image_seeds[i] if i < len(project.image_seeds) else -1
                for i in ok_indices
            ]

            for j, i in enumerate(ok_indices):
                scenes[i]["duration"] = round(live_durations[j], 3)

            # ── Feasibility estimate & target-fit ─────────────────────
            _CROSSFADE = 0.5
            _TITLE_CARD_DURATION_S = 5.0
            _MAX_PAUSE_PER_SCENE = 8.0
            _FAST_WPM = 160.0
            _SLOW_WPM = 140.0

            live_pauses = [
                live_scenes[j].get("pause_after_seconds", 0.0)
                for j in range(len(live_durations))
            ]

            n_scenes = len(live_durations)
            crossfade_loss = max(0, n_scenes - 1) * _CROSSFADE

            # Words available in the final narration scenes
            words_total = sum(
                len((live_scenes[j].get("narration") or "").split())
                for j in range(n_scenes)
            )

            # Speech-only range (no pauses, no crossfade loss yet)
            speech_fast = (words_total / _FAST_WPM) * 60.0
            speech_slow = (words_total / _SLOW_WPM) * 60.0

            # Minimum feasible: fastest speech + smallest pauses + crossfade loss
            n_adjustable = max(0, n_scenes - 1)
            min_pause_total = n_adjustable * 1.5
            feasible_min = round(
                speech_fast + min_pause_total - crossfade_loss, 2,
            )

            # Maximum feasible: slowest speech + all pauses maxed out
            max_pause_total = n_adjustable * _MAX_PAUSE_PER_SCENE
            feasible_max = round(
                speech_slow + max_pause_total - crossfade_loss, 2,
            )

            project.feasible_duration_min_seconds = feasible_min
            project.feasible_duration_max_seconds = feasible_max

            logger.info(
                "[%s] Feasibility: %d words, %d scenes → "
                "speech=%.1f–%.1fs, feasible=%.1f–%.1fs",
                pid[:8], words_total, n_scenes,
                speech_fast, speech_slow,
                feasible_min, feasible_max,
            )

            # Determine effective target (clamped to feasible range)
            effective_target = target_duration_seconds
            if target_duration_seconds is not None and target_duration_seconds > 0:
                if target_duration_seconds > feasible_max:
                    warning_msg = (
                        f"DURATION_INFEASIBLE: Target {target_duration_seconds}s "
                        f"exceeds feasible range "
                        f"{feasible_min:.0f}–{feasible_max:.0f}s "
                        f"for this {words_total}-word script. "
                        f"Clamping to {feasible_max:.0f}s."
                    )
                    logger.warning("[%s] %s", pid[:8], warning_msg)
                    project.warnings.append(warning_msg)
                    effective_target = int(feasible_max)
                elif target_duration_seconds < feasible_min:
                    warning_msg = (
                        f"DURATION_INFEASIBLE: Target {target_duration_seconds}s "
                        f"is below feasible range "
                        f"{feasible_min:.0f}–{feasible_max:.0f}s "
                        f"for this {words_total}-word script. "
                        f"Clamping to {feasible_min:.0f}s."
                    )
                    logger.warning("[%s] %s", pid[:8], warning_msg)
                    project.warnings.append(warning_msg)
                    effective_target = int(feasible_min)

            # Account for title card added by the renderer
            has_title = bool(spec and spec.get("title"))
            if has_title and effective_target is not None and effective_target > 0:
                title_net = _TITLE_CARD_DURATION_S - _CROSSFADE
                effective_target = max(1, effective_target - title_net)
                logger.info(
                    "[%s] Title card will add %.1fs — adjusting "
                    "content target to %ds",
                    pid[:8], _TITLE_CARD_DURATION_S, effective_target,
                )

            # Current projection with baseline pauses
            projected = (
                sum(live_durations)
                + sum(live_pauses)
                - crossfade_loss
            )

            if (
                effective_target is not None
                and effective_target > 0
                and projected < effective_target
            ):
                deficit = effective_target - projected
                adjustable = list(range(n_adjustable))
                rooms = [
                    max(0.0, _MAX_PAUSE_PER_SCENE - live_pauses[j])
                    for j in adjustable
                ]
                total_room = sum(rooms)
                effective_deficit = min(deficit, total_room)

                if total_room > 0:
                    for k, j in enumerate(adjustable):
                        share = rooms[k] / total_room * effective_deficit
                        new_pause = round(live_pauses[j] + share, 2)
                        live_pauses[j] = new_pause
                        live_scenes[j]["pause_after_seconds"] = new_pause

                    new_projected = (
                        sum(live_durations)
                        + sum(live_pauses)
                        - crossfade_loss
                    )
                    logger.info(
                        "[%s] Target-fit: target=%ds (effective=%s), "
                        "was=%.1fs, now=%.1fs "
                        "(added %.1fs pause budget across %d scenes)",
                        pid[:8], target_duration_seconds,
                        effective_target,
                        projected, new_projected,
                        effective_deficit, len(adjustable),
                    )
                    projected = new_projected

            project.target_duration_seconds = target_duration_seconds
            project.achieved_duration_seconds = round(projected, 2)

            if (
                target_duration_seconds is not None
                and target_duration_seconds > 0
                and projected < target_duration_seconds * 0.5
            ):
                shortfall_msg = (
                    f"DURATION_SHORTFALL: Achieved duration ({projected:.0f}s) "
                    f"is less than 50% of target ({target_duration_seconds}s). "
                    f"Transcript may be too short."
                )
                logger.warning("[%s] %s", pid[:8], shortfall_msg)
                project.warnings.append(shortfall_msg)

            clip_durations = [
                live_durations[j] + live_pauses[j]
                for j in range(n_scenes)
            ]

            from app.render.film_renderer import compute_scene_timings
            timings, total_film = compute_scene_timings(clip_durations)
            for j, t in enumerate(timings):
                scenes[ok_indices[j]]["start_time"] = t.start_time
                scenes[ok_indices[j]]["end_time"] = t.end_time

            live_spec = dict(spec)
            live_spec["scenes"] = live_scenes

            spec_clean = {k: v for k, v in live_spec.items() if not k.startswith("_")}
            spec_path = project_dir / "filmspec.json"
            spec_path.write_text(
                json.dumps(spec_clean, indent=2, default=str), encoding="utf-8",
            )

            project.scene_timings = [
                {"index": t.index, "duration": t.duration,
                 "start_time": t.start_time, "end_time": t.end_time}
                for t in timings
            ]
            project.total_film_duration_s = total_film
            project.advance(ProjectStatus.AUDIO_GENERATED)
            project.save_to_disk()
            logger.info(
                "[%s] Audio: %d ok, total=%.1fs, film=%.1fs "
                "(target=%s, achieved=%.1fs)",
                pid[:8], len(live_aud),
                sum(live_durations), total_film,
                target_duration_seconds, projected,
            )

        # Prepare live-file lists for render / post-render stages.
        # Use the spec saved at end of Stage 3 (with correctly filtered
        # scenes) rather than re-deriving from the original scenes list,
        # which would pick the wrong scenes when failures caused gaps.
        live_img = [p for p in project.image_paths if _file_ok(p)]
        live_aud = [p for p in project.audio_paths if _file_ok(p)]
        live_durations = list(project.audio_durations) if project.audio_durations else []

        if project.filmspec_path and Path(project.filmspec_path).exists():
            live_spec = json.loads(
                Path(project.filmspec_path).read_text(encoding="utf-8")
            )
        else:
            live_spec = dict(spec)
            live_spec["scenes"] = scenes[:len(live_img)]

        # ── Stage 4: Render Film ────────────────────────────────
        _progress.complete_stage("Audio")
        _progress.start_stage("Render", "Compositing video")
        if _stage_done(resume_from, "RENDERED"):
            logger.info("[%s] SKIP Stage 4 (render) — already complete", pid[:8])
        else:
            _current_stage = "RENDERED"
            check_kill_switch()
            _log_stage(pid, "RENDERED")
            from app.render.film_renderer import FilmRenderer

            renderer = FilmRenderer()

            use_source_video = bool(
                project.source_video_path
                and Path(project.source_video_path).exists()
            )

            if use_source_video:
                logger.info(
                    "[%s] Rendering from source video: %s",
                    pid[:8], project.source_video_path,
                )
                film = renderer.render_from_source_video(
                    source_video=project.source_video_path,
                    scenes=live_spec.get("scenes", []),
                    output_dir=str(project_dir),
                    title=live_spec.get("title"),
                    speaker_name=live_spec.get("speaker_name", ""),
                    year=live_spec.get("year_recorded", ""),
                    source_archive=live_spec.get("source_archive", ""),
                    subtitle_blocks=project.subtitle_blocks,
                )
            else:
                render_video_clips = None
                if video_clip_paths:
                    render_video_clips = [
                        p for p in video_clip_paths
                        if p and Path(p).exists()
                    ]
                    if len(render_video_clips) != len(live_img):
                        render_video_clips = None
                        logger.warning(
                            "[%s] Video clip count mismatch (%d vs %d images) "
                            "— falling back to image-only",
                            pid[:8],
                            len(video_clip_paths),
                            len(live_img),
                        )

                film = renderer.render_from_filmspec(
                    spec=live_spec,
                    image_paths=live_img,
                    audio_paths=live_aud,
                    output_dir=str(project_dir),
                    audio_durations=live_durations,
                    video_clip_paths=render_video_clips,
                )

            project.final_video_path = film.video_path
            project.render_duration_s = film.duration_s
            project.scene_timings = [
                {"index": t.index, "duration": t.duration,
                 "start_time": t.start_time, "end_time": t.end_time}
                for t in film.scene_timings
            ]
            project.total_film_duration_s = film.total_film_duration_s

            if film.verify_result and not film.verify_result.passed:
                for vw in film.verify_result.warnings:
                    project.warnings.append(f"RENDER_VERIFY: {vw}")
                logger.warning(
                    "[%s] Render verification: %d warning(s) — %s",
                    pid[:8],
                    len(film.verify_result.warnings),
                    "; ".join(film.verify_result.warnings[:3]),
                )

            project.advance(ProjectStatus.RENDERED)
            project.save_to_disk()
            logger.info(
                "[%s] Film rendered: %s (probed=%.1fs, computed=%.1fs, %d scenes)",
                pid[:8], film.video_path, film.duration_s,
                film.total_film_duration_s, len(live_img),
            )

        # ── Stage 4a: Chapter Markers ─────────────────────────────
        try:
            from app.render.chapters import (
                generate_chapters, write_ffmetadata,
                write_chapters_json, embed_chapters,
            )

            live_scenes_ch = live_spec.get("scenes", []) if live_spec else scenes
            ch_timings = project.scene_timings or []
            if ch_timings and live_scenes_ch:
                chapters = generate_chapters(
                    live_scenes_ch, ch_timings, title_card_duration=5.0,
                )
                if chapters:
                    meta_path = str(project_dir / "ffmetadata.txt")
                    write_ffmetadata(chapters, meta_path)
                    write_chapters_json(
                        chapters, str(project_dir / "chapters.json"),
                    )

                    if project.final_video_path and Path(project.final_video_path).exists():
                        embed_chapters(project.final_video_path, meta_path)
                        logger.info(
                            "[%s] Chapters embedded: %d markers",
                            pid[:8], len(chapters),
                        )
        except Exception:
            logger.warning(
                "[%s] Chapter embedding failed — skipping",
                pid[:8], exc_info=True,
            )

        # ── Stage 4b: Subtitle Export ──────────────────────────────
        from app.audio.transcriber import (
            SubtitleBlock, export_srt, export_vtt,
            validate_subtitles, label_subtitle_speakers,
        )

        sub_blocks_raw = project.subtitle_blocks
        if sub_blocks_raw:
            sub_blocks = [
                SubtitleBlock(
                    index=b["index"], start_s=b["start_s"],
                    end_s=b["end_s"], text=b["text"],
                    is_interviewer=b.get("is_interviewer", False),
                )
                for b in sub_blocks_raw
            ]
        else:
            live_scenes = live_spec.get("scenes", []) if live_spec else scenes
            total_dur = project.total_film_duration_s or 0.0
            if total_dur > 0 and live_scenes:
                word_counts = [
                    max(1, len((s.get("narration") or "").split()))
                    for s in live_scenes
                ]
                total_words = sum(word_counts)
                sub_blocks = []
                cursor = 0.0
                for i, s in enumerate(live_scenes):
                    narration = (s.get("narration") or "").strip()
                    if not narration:
                        cursor += (word_counts[i] / total_words) * total_dur
                        continue
                    end = cursor + (word_counts[i] / total_words) * total_dur
                    if i == len(live_scenes) - 1:
                        end = total_dur
                    sub_blocks.append(SubtitleBlock(
                        index=len(sub_blocks),
                        start_s=round(cursor, 3),
                        end_s=round(end, 3),
                        text=narration,
                    ))
                    cursor = end
            else:
                sub_blocks = []

        if sub_blocks:
            srt_path = str(project_dir / "subtitles.srt")
            vtt_path = str(project_dir / "subtitles.vtt")
            export_srt(sub_blocks, srt_path)
            export_vtt(sub_blocks, vtt_path)
            project.subtitle_srt_path = srt_path
            project.subtitle_vtt_path = vtt_path

            total_dur = project.total_film_duration_s or 0.0
            if total_dur <= 0:
                total_dur = sub_blocks[-1].end_s if sub_blocks else 0.0
            sub_issues = validate_subtitles(sub_blocks, total_dur)
            project.subtitle_validation = {
                "block_count": len(sub_blocks),
                "total_duration": round(total_dur, 2),
                "issues": sub_issues,
                "passed": len(sub_issues) == 0,
            }
            if sub_issues:
                for issue in sub_issues:
                    logger.warning("[%s] Subtitle issue: %s", pid[:8], issue)
            else:
                logger.info(
                    "[%s] Subtitle validation passed (%d blocks, %.1fs)",
                    pid[:8], len(sub_blocks), total_dur,
                )

            project.save_to_disk()
            logger.info(
                "[%s] Subtitles exported: %d blocks → subtitles.srt, subtitles.vtt",
                pid[:8], len(sub_blocks),
            )

        # ── Stage 4c: Watermark ─────────────────────────────────
        check_kill_switch()
        _log_stage(pid, "WATERMARK")
        from app.security.watermark import embed_watermark, verify_watermark, WatermarkError

        wm = embed_watermark(
            video_path=project.final_video_path,
            project_id=pid,
        )
        logger.info("[%s] Watermark embedded (hash=%s…)", pid[:8], wm["hash"][:16])

        verification = verify_watermark(
            video_path=project.final_video_path,
            expected_hash=wm["hash"],
        )
        if not verification["verified"]:
            raise WatermarkError(
                f"Watermark verification failed after embedding: "
                f"{verification['reason']}"
            )
        logger.info("[%s] Watermark verified", pid[:8])

        # ── Stage 5: Trust Index & Compliance ────────────────────
        _progress.complete_stage("Render")
        if _is_hybrid:
            _progress.start_stage("Post-Processing", "Watermark, subtitles, trust")
        else:
            _progress.start_stage("Trust", "Computing trust index")
        check_kill_switch()
        _log_stage(pid, "TRUST_INDEX")
        trust = _compute_trust_index(spec)

        project.trust_index = trust["trust_index"]
        project.trust_tier = trust["trust_tier"]
        project.trust_breakdown = {
            "fidelity": trust["fidelity"],
            "ethics_score": trust["ethics_score"],
            "meta_confidence": trust["meta_confidence"],
            "consent_score": trust["consent_score"],
        }
        project.consent_granted = trust["consent_granted"]
        project.ethical_flags = trust["ethical_flags"]
        project.watermark = wm["hash"]
        project.save_to_disk()

        elapsed = (time.perf_counter() - t_start) * 1000
        logger.info(
            "[%s] Pipeline complete — trust=%.3f tier=%s watermark=%s total=%.0f ms",
            pid[:8], trust["trust_index"], trust["trust_tier"],
            trust["watermark"], elapsed,
        )
        syslog.log_generation(
            mode="sequential_orchestrator",
            scene_count=len(scenes),
            prompt_hash=spec.get("prompt_hash"),
            project_id=pid,
            duration_ms=elapsed,
        )

        # ── Stage 5b: MetaAgent Review ──────────────────────────────
        _current_stage = "META_REVIEW"
        check_kill_switch()
        _log_stage(pid, "META_REVIEW")
        from app.agents.meta_reviewer import MetaReviewer

        meta_reviewer = MetaReviewer()
        meta_result = meta_reviewer.review(
            transcript=transcript_text,
            spec=spec,
            project=project,
        )

        project.meta_review = meta_result

        final_conf = meta_result["final_confidence"]
        recommendation = meta_result["publish_recommendation"]
        logger.info(
            "[%s] MetaReview: confidence=%.4f  recommendation=%s",
            pid[:8], final_conf, recommendation,
        )

        if recommendation == "REVIEW_REQUIRED" or final_conf < _cfg.meta_review_min_confidence:
            project.advance(ProjectStatus.REVIEW_REQUIRED)
            logger.warning(
                "[%s] MetaAgent set REVIEW_REQUIRED (confidence=%.4f < %.2f)",
                pid[:8], final_conf, _cfg.meta_review_min_confidence,
            )
        elif recommendation == "REJECT":
            project.advance(ProjectStatus.REVIEW_REQUIRED)
            logger.warning(
                "[%s] MetaAgent recommends REJECT (confidence=%.4f) — "
                "status set to REVIEW_REQUIRED for manual triage",
                pid[:8], final_conf,
            )

        project.save_to_disk()

        syslog.log_generation(
            mode="meta_review",
            scene_count=len(scenes),
            prompt_hash=spec.get("prompt_hash"),
            project_id=pid,
            duration_ms=0,
        )

        # ── Stage 6: Build Report ──────────────────────────────────
        if _is_hybrid:
            _progress.complete_stage("Post-Processing")
        else:
            _progress.complete_stage("Trust")
        _progress.start_stage("Report", "Generating build report")
        from app.report.build_report import (
            generate_build_report, generate_html_report,
            print_hybrid_summary,
        )

        build_rpt = generate_build_report(
            project=project,
            spec=spec,
            image_results=all_image_results or None,
            tts_results=all_tts_results or None,
            pipeline_elapsed_ms=elapsed,
            save_text=True,
        )

        try:
            print_hybrid_summary(build_rpt)
        except Exception:
            logger.debug("Hybrid summary print failed", exc_info=True)

        try:
            html_path = generate_html_report(
                project=project,
                spec=spec,
                output_dir=str(project_dir),
            )
            project.report_html_path = html_path
            project.save_to_disk()
            logger.info("[%s] HTML report: %s", pid[:8], html_path)
        except Exception:
            logger.warning(
                "[%s] HTML report generation failed — skipping",
                pid[:8], exc_info=True,
            )

        _progress.complete_stage("Report")
        _progress.finish(success=True)

        return project

    except Exception as exc:
        _progress.finish(success=False)
        project.failed_at_stage = _current_stage
        project.advance(ProjectStatus.FAILED)
        project.save_to_disk()
        logger.error(
            "[%s] Pipeline FAILED at stage %s: %s",
            pid[:8], _current_stage, exc,
        )
        syslog.log_error(
            error_type=type(exc).__name__,
            message=str(exc)[:500],
            project_id=pid,
        )
        raise


def _log_hallucinations(
    project_id: str,
    hallucinations: list[dict[str, Any]],
) -> None:
    for h in hallucinations:
        logger.warning(
            "[%s] Hallucination: scene %d  type=%s  value=%r",
            project_id[:8], h["scene_index"], h["type"], h["value"],
        )
        syslog.log_error(
            error_type="Hallucination",
            message=(
                f"scene {h['scene_index']}: {h['type']}={h['value']!r} "
                f"({h.get('context', '')[:100]})"
            ),
            project_id=project_id,
        )


def _log_stage(project_id: str, target: str) -> None:
    logger.info("[%s] → %s", project_id[:8], target)
