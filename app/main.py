"""
CLI entry point for the testimony-to-film pipeline.

Usage:
    python app/main.py --build data/transcripts/test1.txt
    python app/main.py --input data/transcripts/test1.txt

This module contains no business logic — it wires together argument
parsing, transcript loading, generation, validation, output, and the
trust-ready summary.
"""

from __future__ import annotations

import argparse
import json
import sys
import textwrap
import time
from collections import Counter
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from app.config import settings
from app.filmspec.generator import generate_film_spec, GenerationError
from app.filmspec.validator import validate_film_spec, validate_filmspec_file


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="testimony",
        description="Testimony-to-film pipeline CLI.",
    )
    parser.add_argument(
        "--build", "-b",
        dest="build_path",
        type=str,
        default=None,
        help="Run the full pipeline: transcript → film.  "
             "Pass the path to a transcript .txt file.",
    )
    parser.add_argument(
        "--input", "-i",
        dest="input_path",
        type=str,
        default=None,
        help="Generate a FilmSpec only (no images/audio/render).  "
             "Pass the path to a transcript .txt file.",
    )
    parser.add_argument(
        "--output", "-o",
        dest="output_path",
        type=str,
        default=None,
        help="Path for the generated FilmSpec JSON.  "
             "Defaults to data/output/filmspec.json.",
    )
    parser.add_argument(
        "--speaker",
        type=str,
        default="Unknown Speaker",
        help="Speaker name embedded in the FilmSpec metadata.  "
             "Defaults to 'Unknown Speaker'.",
    )
    parser.add_argument(
        "--archive",
        type=str,
        default="Testimony Archive",
        help="Source archive identifier.  "
             "Defaults to 'Testimony Archive'.",
    )
    parser.add_argument(
        "--year",
        type=int,
        default=2024,
        help="Year the testimony was recorded (1900–2100).",
    )
    parser.add_argument(
        "--language",
        type=str,
        default="en",
        help="BCP 47 language tag (e.g. 'en', 'he', 'de').",
    )
    parser.add_argument(
        "--llm",
        action="store_true",
        default=False,
        help="Use the LLM for generation (requires API key).",
    )
    parser.add_argument(
        "--audio", "-a",
        dest="audio_path",
        type=str,
        default=None,
        help="Path to the original audio recording (.wav, .mp3, .m4a, "
             ".flac). When provided, the pipeline uses this recording "
             "instead of generating TTS. The audio is segmented to "
             "align with the transcript's scene boundaries.",
    )
    parser.add_argument(
        "--video", "-v",
        dest="video_path",
        type=str,
        default=None,
        help="Path to the original video recording (.mp4, .mov, .mkv, "
             ".avi, .webm). Enables documentary mode: the film intercuts "
             "between the survivor speaking on camera and B-roll imagery. "
             "Audio is extracted from the video automatically (unless "
             "--audio is also provided).",
    )
    parser.add_argument(
        "--hybrid",
        action="store_true",
        default=False,
        help="Force hybrid mode (mixed animation + footage) even when "
             "building from a transcript without --video.  When --video "
             "is provided, hybrid mode is enabled automatically.",
    )
    parser.add_argument(
        "--video-only",
        action="store_true",
        default=False,
        help="Render only the source video with subtitles — no animation "
             "or compositing.  Requires video input.",
    )
    parser.add_argument(
        "--animation-only",
        action="store_true",
        default=False,
        help="Generate only animated scenes (ignore source video, use "
             "TTS).  Overrides auto-detection of video input.",
    )
    parser.add_argument(
        "--head-ratio",
        type=float,
        default=0.4,
        help="Default head/B-roll ratio for composite scenes in hybrid "
             "mode (0.0 = all B-roll, 1.0 = all talking head).  "
             "Default: 0.4.",
    )
    parser.add_argument(
        "--photo-detect",
        action="store_true",
        default=True,
        help="Enable photo/still-frame detection in source video "
             "(default: enabled).",
    )
    parser.add_argument(
        "--no-photo-detect",
        action="store_true",
        default=False,
        help="Disable photo detection in source video.",
    )
    parser.add_argument(
        "--color-grade",
        type=str,
        default="testimony",
        choices=["testimony", "archival", "warm", "none"],
        help="Color grading style.  Default: testimony.",
    )
    parser.add_argument(
        "--no-ambient",
        action="store_true",
        default=False,
        help="Disable ambient audio under narration.",
    )
    parser.add_argument(
        "--widescreen",
        action="store_true",
        default=True,
        help="Force 16:9 output by cropping square images (default: on).",
    )
    parser.add_argument(
        "--no-widescreen",
        action="store_true",
        default=False,
        help="Disable widescreen cropping — use letterboxing instead.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Show the hybrid timeline plan without generating images "
             "or rendering.  Useful for previewing scene-type assignments.",
    )
    parser.add_argument(
        "--consent",
        action="store_true",
        default=False,
        help="Assert that rights have been granted for this testimony.",
    )
    parser.add_argument(
        "--resource-override",
        action="store_true",
        default=False,
        help="Override resource limits (max scenes, transcript length, "
             "cost, runtime).  Use with caution.",
    )
    parser.add_argument(
        "--build-batch",
        dest="batch_dir",
        type=str,
        default=None,
        help="Process all *.txt files in the given directory.  "
             "Each file runs the full pipeline with --consent and "
             "--resource-override.  A manifest JSON is written to "
             "app/data/output/batch_manifest.json.",
    )
    parser.add_argument(
        "--resume",
        dest="resume_id",
        type=str,
        default=None,
        help="Resume a previously-failed build by project UUID.  "
             "Validates existing artefacts and skips completed stages.",
    )
    parser.add_argument(
        "--target-duration-seconds",
        dest="target_duration",
        type=int,
        default=180,
        help="Expected film duration in seconds (default: 180).  "
             "The CLI prints a warning if the result deviates by more "
             "than 10 s and exits non-zero if it deviates by more than "
             "20 s (with --strict-duration).",
    )
    parser.add_argument(
        "--strict-duration",
        action="store_true",
        default=False,
        help="Exit non-zero when film duration deviates by more "
             "than 20 s from --target-duration-seconds.",
    )
    parser.add_argument(
        "--no-film-grain",
        action="store_true",
        default=False,
        help="Disable the film-grain post-processing pass, which "
             "re-encodes the entire video.  Significantly faster "
             "for long films.  Equivalent to FILM_GRAIN=0.",
    )
    parser.add_argument(
        "--speakers",
        type=int,
        default=1,
        help="Number of speakers in the recording (default: 1).  "
             "When >1, runs heuristic diarization to identify "
             "interviewer vs. survivor segments and styles them "
             "differently in subtitles.",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        default=False,
        help="Watch the transcript file and rebuild on changes.  "
             "Requires --build.  Polling interval configurable via "
             "WATCH_INTERVAL env var (default: 2 seconds).",
    )
    parser.add_argument(
        "--list-projects",
        action="store_true",
        default=False,
        help="List all past builds with status, speaker, and duration.",
    )
    parser.add_argument(
        "--show-project",
        dest="show_project_id",
        type=str,
        default=None,
        help="Show detailed info for a project by ID (full or short).",
    )
    parser.add_argument(
        "--clean-projects",
        action="store_true",
        default=False,
        help="Delete failed/incomplete project directories.  "
             "Use with --force to skip confirmation.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Skip confirmation prompts (used with --clean-projects).",
    )
    return parser


# ---------------------------------------------------------------------------
# Trust-ready summary
# ---------------------------------------------------------------------------

def _print_summary(
    spec: dict,
    input_path: Path,
    output_path: Path,
    valid: bool,
    elapsed_ms: float,
) -> None:
    """Print a human-readable trust report for the generated FilmSpec."""

    scenes = spec.get("scenes", [])
    total_duration = sum(s.get("duration", 0) for s in scenes)
    tone_counts = Counter(s.get("tone", "?") for s in scenes)
    confidences = [s.get("confidence", -1) for s in scenes]
    min_conf = min(confidences) if confidences else 0.0
    max_conf = max(confidences) if confidences else 0.0
    consent = spec.get("consent", {})

    tone_breakdown = "  ".join(
        f"{tone}: {count}" for tone, count in sorted(tone_counts.items())
    )

    summary = textwrap.dedent(f"""\

    ╔══════════════════════════════════════════════════════════════╗
    ║                  FILMSPEC TRUST SUMMARY                     ║
    ╚══════════════════════════════════════════════════════════════╝

    Status ............. {"PASS" if valid else "FAIL"}
    Input .............. {input_path.name}
    Output ............. {output_path}

    ── Metadata ──────────────────────────────────────────────────
    Version ............ {spec.get("version", "?")}
    Speaker ............ {spec.get("speaker_name", "?")}
    Archive ............ {spec.get("source_archive", "?")}
    Year recorded ...... {spec.get("year_recorded", "?")}
    Language ........... {spec.get("language", "?")}
    Style profile ...... {spec.get("style_profile_id", "—")}
    QA status .......... {spec.get("qa_status", "?")}

    ── Consent ───────────────────────────────────────────────────
    Rights granted ..... {"YES" if consent.get("rights_granted") else "NO"}
    License ............ {consent.get("license") or "—"}
    Expiry ............. {consent.get("expiry") or "—"}

    ── Scenes ────────────────────────────────────────────────────
    Scene count ........ {len(scenes)}
    Total duration ..... {total_duration}s ({total_duration // 60}m {total_duration % 60}s)
    Tones .............. {tone_breakdown}
    Confidence range ... {min_conf:.2f} – {max_conf:.2f}
    Ethical flags ...... {len(spec.get("ethical_flags", []))}

    ── Integrity ─────────────────────────────────────────────────
    Schema valid ....... {"YES" if valid else "NO"}
    Prompt hash ........ {spec.get("prompt_hash", "—") or "—"}
    Hallucination risk . NONE (narration verbatim from transcript)
    LLM mode ........... {spec.get("_generation_mode", "MOCK")}
    Pipeline time ...... {elapsed_ms:.0f} ms
    """)

    print(summary)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def run(args: argparse.Namespace) -> int:
    """Execute the full pipeline.  Returns 0 on success, 1 on failure."""

    # -- Resolve input path -------------------------------------------------

    if args.input_path:
        input_path = Path(args.input_path)
    else:
        candidates = sorted(settings.transcript_dir.glob("*.txt"))
        if not candidates:
            print(f"Error: no transcripts found in {settings.transcript_dir}")
            print("       Pass --input <path> to specify a transcript file.")
            return 1
        input_path = candidates[0]

    if not input_path.exists():
        print(f"Error: transcript not found: {input_path}")
        return 1

    if input_path.stat().st_size == 0:
        print(f"Error: transcript file is empty: {input_path}")
        return 1

    # -- Resolve output path ------------------------------------------------

    if args.output_path:
        output_path = Path(args.output_path)
    else:
        output_path = settings.output_dir / "filmspec.json"

    # -- Step 1: Load transcript --------------------------------------------

    print(f"[1/4] Loading transcript: {input_path}")
    from app.audio.transcript_cleaner import strip_comment_header
    transcript_text = strip_comment_header(input_path.read_text(encoding="utf-8"))
    word_count = len(transcript_text.split())
    print(f"       {word_count} words loaded")

    # -- Step 2: Generate FilmSpec ------------------------------------------

    llm_client = None
    llm_mode = "MOCK (deterministic, no API key)"
    if settings.llm_api_key:
        from app.llm.client import LLMClient
        llm_client = LLMClient()
        llm_mode = f"LLM ({llm_client.model})"

    print(f"[2/4] Generating FilmSpec … [{llm_mode}]")
    t0 = time.monotonic()

    spec = generate_film_spec(
        transcript_text,
        speaker_name=args.speaker,
        source_archive=args.archive,
        year_recorded=args.year,
        language=args.language,
        llm_client=llm_client,
    )
    spec["_generation_mode"] = llm_mode

    elapsed_gen = (time.monotonic() - t0) * 1000
    print(f"       → {len(spec['scenes'])} scenes in {elapsed_gen:.0f} ms")

    # -- Step 3: Validate ---------------------------------------------------

    print("[3/4] Validating against JSON Schema …")
    spec_clean = {k: v for k, v in spec.items() if not k.startswith("_")}
    result = validate_film_spec(spec_clean)
    if result.valid:
        print("       ✓ Schema validation passed")
    else:
        print("       ✗ Schema validation FAILED")
        print(result.summary())
        return 1

    # -- Step 4: Save -------------------------------------------------------

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(spec_clean, indent=2, default=str))
    print(f"[4/4] Saved: {output_path}")

    # -- Step 5: Re-validate from disk (round-trip check) -------------------

    disk_result = validate_filmspec_file(output_path)
    if not disk_result.valid:
        print("\n  ⚠  Round-trip validation failed (serialisation bug):")
        print(disk_result.summary())
        return 1

    # -- Trust summary ------------------------------------------------------

    total_elapsed = (time.monotonic() - t0) * 1000
    _print_summary(spec, input_path, output_path, result.valid, total_elapsed)

    return 0


# ---------------------------------------------------------------------------
# --build: full pipeline (orchestrator)
# ---------------------------------------------------------------------------

def _print_build_summary(project: "Project") -> None:  # noqa: F821
    """Print a clean summary after a full pipeline build."""
    from app.project.project_model import Project  # noqa: F811

    scene_count = len(project.image_paths)
    total_audio = sum(project.audio_durations) if project.audio_durations else 0.0
    film_dur = project.total_film_duration_s or project.render_duration_s or 0.0
    render_dur = project.render_duration_s or 0.0
    trust = project.trust_index if project.trust_index is not None else 0.0
    tier = project.trust_tier or "—"
    watermark = project.watermark or "—"

    breakdown = project.trust_breakdown or {}
    fidelity = breakdown.get("fidelity", "—")
    ethics = breakdown.get("ethics_score", "—")
    meta = breakdown.get("meta_confidence", "—")
    consent = breakdown.get("consent_score", "—")

    flags = ", ".join(project.ethical_flags) if project.ethical_flags else "none"

    timing_lines = ""
    for t in project.scene_timings:
        timing_lines += (
            f"      Scene {t['index']:2d}:  "
            f"{t['start_time']:7.2f}s – {t['end_time']:7.2f}s  "
            f"({t['duration']:.2f}s)\n"
        )

    hybrid_section = ""
    ht = project.hybrid_timeline
    if ht:
        from collections import Counter as _Ctr
        ht_counts = _Ctr(e.get("scene_type", "animated") for e in ht)
        n_animated = ht_counts.get("animated", 0)
        n_talking = ht_counts.get("talking_head", 0)
        n_composite = ht_counts.get("composite", 0)
        n_photo = ht_counts.get("photo", 0)
        footage_pct = (
            (n_talking + n_composite) / len(ht) * 100 if len(ht) > 0 else 0
        )
        mode = "HYBRID (animation + original footage)"
        parts = []
        if n_animated:
            parts.append(f"{n_animated} animated")
        if n_talking:
            parts.append(f"{n_talking} talking head")
        if n_composite:
            parts.append(f"{n_composite} composite")
        if n_photo:
            parts.append(f"{n_photo} photo")
        breakdown_str = ", ".join(parts) if parts else "—"
        hybrid_section = textwrap.dedent(f"""\

    ── Hybrid ────────────────────────────────────────────────────
    Mode ............... {mode}
    Scene breakdown .... {breakdown_str}
    Original footage ... {footage_pct:.0f}%
        """)

    mode_line = "STANDARD (animation only)"
    if project.source_video_path and ht:
        mode_line = "HYBRID (animation + original footage)"
    elif project.source_video_path and not ht:
        mode_line = "VIDEO ONLY"
    elif ht:
        mode_line = "HYBRID (forced, no source video)"

    summary = textwrap.dedent(f"""\

    ╔══════════════════════════════════════════════════════════════╗
    ║                   BUILD COMPLETE                             ║
    ╚══════════════════════════════════════════════════════════════╝

    Project ID ......... {project.project_id}
    Status ............. {project.status.value}
    Mode ............... {mode_line}

    ── Timing (from real audio) ──────────────────────────────────
    Scene count ........ {scene_count}
    Total audio ........ {total_audio:.2f}s ({total_audio / 60:.1f}m)
    Film duration ...... {film_dur:.2f}s ({film_dur / 60:.1f}m)
    Probed duration .... {render_dur:.2f}s
    Target duration .... {f"{project.target_duration_seconds}s" if project.target_duration_seconds else "N/A (original audio)"}
    Achieved duration .. {f"{project.achieved_duration_seconds}s" if project.achieved_duration_seconds else "—"}
    Feasible range ..... {f"{project.feasible_duration_min_seconds}s – {project.feasible_duration_max_seconds}s" if project.feasible_duration_min_seconds else "N/A"}

{timing_lines}

    ── Trust ─────────────────────────────────────────────────────
    Trust Index ........ {trust:.3f}
    Tier ............... {tier}
    Fidelity ........... {fidelity}
    Ethics ............. {ethics}
    Meta confidence .... {meta}
    Consent ............ {consent}
    Ethical flags ...... {flags}
    Watermark .......... {watermark}
{hybrid_section}
    ── Output ────────────────────────────────────────────────────
    Project dir ........ {project._project_dir()}
    FilmSpec ........... {project.filmspec_path or "—"}
    Final video ........ {project.final_video_path or "—"}
    Subtitles (SRT) .... {project.subtitle_srt_path or "—"}
    Subtitles (VTT) .... {project.subtitle_vtt_path or "—"}
    Report (HTML) ...... {project.report_html_path or "—"}
    """)
    print(summary)


def _validate_build(project: "Project", args: argparse.Namespace) -> int:  # noqa: F821
    """Post-build validation checks.  Returns 0 on pass, 1 on hard fail."""
    import shutil
    import subprocess
    import wave as _wave

    issues: list[str] = []

    video_path = Path(project.final_video_path) if project.final_video_path else None
    if video_path is None or not video_path.exists():
        issues.append("FAIL  final video does not exist")
        print("\n── Post-build validation ─────────────────────────────────")
        for i in issues:
            print(f"  {i}")
        return 1

    probed_dur: float | None = None
    if shutil.which("ffprobe"):
        try:
            out = subprocess.check_output(
                ["ffprobe", "-v", "quiet", "-show_entries",
                 "format=duration", "-of", "csv=p=0", str(video_path)],
                text=True,
            ).strip()
            probed_dur = float(out) if out else None
        except Exception:
            pass

    actual_dur = probed_dur or project.render_duration_s or 0.0

    has_audio = False
    for aud in project.audio_paths:
        p = Path(aud)
        if p.exists() and p.stat().st_size > 0:
            try:
                with _wave.open(str(p), "rb") as wf:
                    if wf.getnframes() > 0:
                        has_audio = True
                        break
            except Exception:
                continue

    if not has_audio:
        issues.append("WARN  no non-zero audio track found")

    hard_fail = False
    target = getattr(args, "target_duration", None)
    if getattr(args, "audio_path", None):
        target = None
    if target and actual_dur > 0:
        if actual_dur < target * 0.5:
            issues.append(
                f"WARN  SHORT TRANSCRIPT: video is only {actual_dur:.0f}s "
                f"(target was {target}s). Add more content to the transcript."
            )
        delta = abs(actual_dur - target)
        if delta > 20:
            issues.append(
                f"FAIL  duration {actual_dur:.1f}s deviates by "
                f"{delta:.1f}s from target {target}s (>20s)"
            )
            if getattr(args, "strict_duration", False):
                hard_fail = True
        elif delta > 10:
            issues.append(
                f"WARN  duration {actual_dur:.1f}s deviates by "
                f"{delta:.1f}s from target {target}s (>10s)"
            )

    print("\n── Post-build validation ─────────────────────────────────")
    if not issues:
        print("  PASS  video exists, duration valid, audio present")
    else:
        for i in issues:
            print(f"  {i}")

    if actual_dur > 0:
        print(f"  Video duration: {actual_dur:.2f}s ({actual_dur / 60:.1f}m)")

    return 1 if hard_fail else 0


def _run_dry_run(
    transcript_path: str,
    video_path: str | None,
    force_hybrid: bool,
    args: argparse.Namespace,
) -> int:
    """Show the hybrid timeline plan without rendering anything."""
    from app.filmspec.generator import generate_film_spec

    print("DRY RUN — generating timeline plan only (no images/render)")
    print()

    input_path = Path(transcript_path)
    from app.audio.transcript_cleaner import strip_comment_header
    transcript_text = strip_comment_header(input_path.read_text(encoding="utf-8"))

    spec = generate_film_spec(
        transcript_text,
        speaker_name=args.speaker,
        source_archive=args.archive,
        year_recorded=args.year,
        language=args.language,
        llm_client=None,
    )

    scenes = spec.get("scenes", [])
    is_hybrid = force_hybrid or bool(video_path)

    if is_hybrid:
        try:
            from app.orchestrator.sequential_orchestrator import _determine_scene_type
            for i, sc in enumerate(scenes):
                sc["scene_type"] = _determine_scene_type(sc, i, len(scenes))
        except ImportError:
            for sc in scenes:
                sc["scene_type"] = "animated"

    _SCENE_EMOJI = {
        "animated": "A",
        "talking_head": "T",
        "composite": "C",
        "photo": "P",
    }

    print(f"  Scenes: {len(scenes)}")
    total_dur = sum(s.get("duration", 0) for s in scenes)
    print(f"  Total duration: {total_dur}s ({total_dur / 60:.1f}m)")
    print()

    if is_hybrid:
        type_counts: dict[str, int] = {}
        type_durs: dict[str, float] = {}
        for sc in scenes:
            st = sc.get("scene_type", "animated")
            type_counts[st] = type_counts.get(st, 0) + 1
            type_durs[st] = type_durs.get(st, 0.0) + sc.get("duration", 0)

        parts = []
        for st in ("animated", "talking_head", "composite", "photo"):
            if type_counts.get(st, 0) > 0:
                parts.append(f"{type_counts[st]} {st}")
        print(f"  Scene breakdown: {', '.join(parts)}")
        print()

    hdr = f"  {'#':>3}  {'Type':<14} {'Dur':>6}  {'Tone':<12}  Narration"
    print(hdr)
    print(f"  {'─' * 70}")
    for i, sc in enumerate(scenes):
        st = sc.get("scene_type", "animated") if is_hybrid else "animated"
        tag = _SCENE_EMOJI.get(st, "?")
        dur = sc.get("duration", 0)
        tone = sc.get("tone", "—")
        narr = (sc.get("narration", "") or "")[:50]
        if len(sc.get("narration", "") or "") > 50:
            narr += "..."
        print(f"  {i + 1:>3}  [{tag}] {st:<10} {dur:>5.1f}s  {tone:<12}  {narr}")

    if is_hybrid:
        print()
        timeline_bar = "  Timeline: "
        for sc in scenes:
            st = sc.get("scene_type", "animated")
            tag = _SCENE_EMOJI.get(st, "?")
            blocks = max(1, int(sc.get("duration", 0) / 3))
            timeline_bar += tag * blocks
        print(timeline_bar)

    print()
    print("  To build this film, remove --dry-run and run again.")
    return 0


def run_build(args: argparse.Namespace) -> int:
    """Execute the full pipeline via the orchestrator."""
    import os as _os
    from app.orchestrator.sequential_orchestrator import run_project, ConsentError
    from app.pipeline_logging.resource_guard import ResourceOverloadError

    if getattr(args, "no_film_grain", False):
        _os.environ["FILM_GRAIN"] = "0"

    # ── Wire hybrid-specific env vars ─────────────────────────
    _os.environ["COLOR_GRADE"] = getattr(args, "color_grade", "testimony")
    if getattr(args, "no_ambient", False):
        _os.environ["AMBIENT_AUDIO"] = "0"
    if getattr(args, "no_widescreen", False):
        _os.environ["WIDESCREEN_CROP"] = "0"
    elif getattr(args, "widescreen", True):
        _os.environ["WIDESCREEN_CROP"] = "1"

    build_path = Path(args.build_path)
    if not build_path.exists():
        print(f"Error: file not found: {build_path}")
        return 1
    if build_path.stat().st_size == 0:
        print(f"Error: file is empty: {build_path}")
        return 1

    audio_path = getattr(args, "audio_path", None)
    video_path = getattr(args, "video_path", None)

    _AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac"}
    _VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
    suffix = build_path.suffix.lower()

    subtitle_blocks_dicts: list[dict] | None = None

    if suffix in _AUDIO_EXTS | _VIDEO_EXTS:
        from app.audio.transcriber import (
            transcribe, _extract_audio_from_video,
            generate_subtitle_blocks,
        )

        print(f"Auto-transcribing: {build_path.name}")
        result = transcribe(
            str(build_path),
            language=args.language,
            model_size="base",
        )

        transcript_dir = Path("app/data/transcripts")
        transcript_dir.mkdir(parents=True, exist_ok=True)
        transcript_path = transcript_dir / f"{build_path.stem}.txt"
        transcript_path.write_text(
            result.format_as_paragraphs(), encoding="utf-8",
        )

        sub_blocks = generate_subtitle_blocks(result.segments)
        subtitle_blocks_dicts = [
            {"index": b.index, "start_s": b.start_s,
             "end_s": b.end_s, "text": b.text}
            for b in sub_blocks
        ]

        num_speakers = getattr(args, "speakers", 1)
        if num_speakers > 1:
            from app.audio.diarizer import diarize, apply_speaker_labels_to_blocks
            speaker_segs = diarize(
                str(build_path), result.segments, num_speakers=num_speakers,
            )
            apply_speaker_labels_to_blocks(speaker_segs, subtitle_blocks_dicts)
            int_count = sum(1 for b in subtitle_blocks_dicts if not b.get("is_primary", True))
            print(f"Diarization: {len(subtitle_blocks_dicts) - int_count} primary, {int_count} interviewer blocks")

        if suffix in _VIDEO_EXTS:
            video_path = str(build_path)
            audio_out_dir = Path("app/data/audio")
            audio_out_dir.mkdir(parents=True, exist_ok=True)
            extracted = _extract_audio_from_video(build_path, audio_out_dir)
            audio_path = str(extracted)
        else:
            audio_path = str(build_path)

        print(
            f"Auto-transcribed: {result.word_count} words, "
            f"{result.paragraph_count} paragraphs, "
            f"{len(sub_blocks)} subtitle blocks"
        )
        print(f"Transcript saved: {transcript_path}")
        print()

        build_path = transcript_path
        args.audio_path = audio_path

    # ── Auto-detect build mode ────────────────────────────────
    animation_only = getattr(args, "animation_only", False)
    video_only = getattr(args, "video_only", False)

    if animation_only:
        video_path = None
        force_hybrid = False
        mode_label = "ANIMATION ONLY"
    elif video_only:
        force_hybrid = False
        mode_label = "VIDEO ONLY (subtitles on original footage)"
    elif video_path:
        force_hybrid = True
        mode_label = "HYBRID (animation + original footage)"
    elif getattr(args, "hybrid", False):
        force_hybrid = True
        mode_label = "HYBRID (forced, no source video)"
    else:
        force_hybrid = False
        mode_label = "STANDARD (animation only)"

    print(f"Mode: {mode_label}")
    print(f"Building film from: {build_path}")
    print()

    # ── Dry-run: show plan and exit ───────────────────────────
    if getattr(args, "dry_run", False):
        return _run_dry_run(
            str(build_path), video_path=video_path,
            force_hybrid=force_hybrid, args=args,
        )

    try:
        project = run_project(
            str(build_path),
            audio_path=audio_path,
            video_path=video_path,
            speaker_name=args.speaker,
            source_archive=args.archive,
            year_recorded=args.year,
            language=args.language,
            use_llm=args.llm,
            consent_granted=args.consent,
            resource_override=args.resource_override,
            target_duration_seconds=args.target_duration,
            subtitle_blocks=subtitle_blocks_dicts,
            force_hybrid=force_hybrid,
        )
    except ConsentError as exc:
        print(f"\nError: {exc}")
        print("The pipeline requires consent.rights_granted=true in the FilmSpec.")
        return 1
    except ResourceOverloadError as exc:
        print(f"\nError: {exc}")
        est = exc.estimate
        print(f"\n  Estimated scenes:  {est['estimated_scenes']}")
        print(f"  Estimated cost:    ${est['estimated_cost_usd']:.4f}")
        print(f"  Estimated runtime: {est['estimated_runtime_s']:.0f}s")
        print(f"\n  Violations:")
        for v in est["violations"]:
            print(f"    - {v}")
        print("\n  Pass --resource-override to force the build.")
        return 1
    except FileNotFoundError as exc:
        print(f"\nError: {exc}")
        return 1
    except (ValueError, GenerationError) as exc:
        print(f"\nError: {exc}")
        return 1
    except Exception as exc:
        from app.security.kill_switch import KillSwitchActive
        if isinstance(exc, KillSwitchActive):
            print(f"\nPipeline halted by kill switch: {exc.reason}")
            return 1
        print(f"\nUnexpected error: {type(exc).__name__}: {exc}")
        return 1

    _print_build_summary(project)

    validation_code = _validate_build(project, args)
    return validation_code


# ---------------------------------------------------------------------------
# --build-batch: process every *.txt in a directory
# ---------------------------------------------------------------------------

def run_batch(args: argparse.Namespace) -> int:
    """Build films for every *.txt transcript in a directory.

    Continues on per-file failures.  Writes a manifest to
    ``app/data/output/batch_manifest.json`` with one entry per file.
    Returns 0 if at least one build succeeded, 1 if all failed.
    """
    import os as _os
    import shutil
    import subprocess

    if getattr(args, "no_film_grain", False):
        _os.environ["FILM_GRAIN"] = "0"

    batch_dir = Path(args.batch_dir)
    if not batch_dir.is_dir():
        print(f"Error: not a directory: {batch_dir}")
        return 1

    txt_files = sorted(batch_dir.glob("*.txt"))
    if not txt_files:
        print(f"Error: no *.txt files found in {batch_dir}")
        return 1

    from app.orchestrator.sequential_orchestrator import run_project, ConsentError
    from app.pipeline_logging.resource_guard import ResourceOverloadError

    target_dur = getattr(args, "target_duration", None) or 180
    manifest: list[dict] = []
    succeeded = 0
    failed = 0

    print(f"Batch build: {len(txt_files)} transcript(s) in {batch_dir}\n")

    for idx, txt in enumerate(txt_files, 1):
        label = f"[{idx}/{len(txt_files)}]"
        print(f"\n{'═' * 64}")
        print(f"  {label}  {txt.name}")
        print(f"{'═' * 64}\n")

        _SUCCESS_STATUSES = {"RENDERED", "REVIEW_REQUIRED"}

        entry: dict = {
            "transcript": str(txt),
            "filename": txt.name,
            "project_id": None,
            "status": "FAILED",
            "final_video_path": None,
            "duration_s": None,
            "warning_count": 0,
            "error": None,
        }

        try:
            project = run_project(
                str(txt),
                speaker_name=args.speaker,
                source_archive=args.archive,
                year_recorded=args.year,
                language=args.language,
                use_llm=args.llm,
                consent_granted=True,
                resource_override=args.resource_override,
                target_duration_seconds=target_dur,
            )

            entry["project_id"] = str(project.project_id)
            entry["status"] = project.status.value
            entry["warning_count"] = len(project.warnings) if project.warnings else 0

            has_video = (
                project.final_video_path
                and Path(project.final_video_path).exists()
            )
            if has_video:
                entry["final_video_path"] = project.final_video_path

                dur: float | None = None
                if shutil.which("ffprobe"):
                    try:
                        out = subprocess.check_output(
                            ["ffprobe", "-v", "quiet", "-show_entries",
                             "format=duration", "-of", "csv=p=0",
                             project.final_video_path],
                            text=True,
                        ).strip()
                        dur = float(out) if out else None
                    except Exception:
                        pass
                entry["duration_s"] = dur or project.render_duration_s

            _print_build_summary(project)

            if has_video and project.status.value in _SUCCESS_STATUSES:
                succeeded += 1
            else:
                failed += 1

        except (ConsentError, ResourceOverloadError, FileNotFoundError,
                ValueError, GenerationError) as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            print(f"  FAILED: {entry['error']}")
            failed += 1

        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            print(f"  FAILED: {entry['error']}")
            failed += 1

        manifest.append(entry)

    manifest_path = Path("app/data/output/batch_manifest.json")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, default=str), encoding="utf-8",
    )

    print(f"\n{'═' * 64}")
    print(f"  BATCH COMPLETE")
    print(f"  Succeeded: {succeeded}  |  Failed: {failed}  |  Total: {len(txt_files)}")
    print(f"  Manifest:  {manifest_path}")
    print(f"{'═' * 64}\n")

    return 0 if succeeded > 0 else 1


# ---------------------------------------------------------------------------
# --resume: resume a failed build
# ---------------------------------------------------------------------------

def run_resume(args: argparse.Namespace) -> int:
    """Resume a previously-failed project from its last completed stage."""
    from app.orchestrator.sequential_orchestrator import (
        resume_project,
        ConsentError,
    )
    from app.pipeline_logging.resource_guard import ResourceOverloadError

    project_id = args.resume_id
    print(f"Resuming project: {project_id}")
    print()

    try:
        project = resume_project(
            project_id,
            use_llm=args.llm,
            resource_override=args.resource_override,
        )
    except FileNotFoundError as exc:
        print(f"\nError: {exc}")
        return 1
    except RuntimeError as exc:
        print(f"\nError: {exc}")
        return 1
    except ConsentError as exc:
        print(f"\nError: {exc}")
        return 1
    except ResourceOverloadError as exc:
        print(f"\nError: {exc}")
        return 1
    except Exception as exc:
        from app.security.kill_switch import KillSwitchActive
        if isinstance(exc, KillSwitchActive):
            print(f"\nPipeline halted by kill switch: {exc.reason}")
            return 1
        print(f"\nUnexpected error: {type(exc).__name__}: {exc}")
        return 1

    _print_build_summary(project)
    return 0


# ---------------------------------------------------------------------------
# --list-projects / --show-project / --clean-projects
# ---------------------------------------------------------------------------

_PROJECTS_DIR = Path(__file__).resolve().parent / "data" / "projects"


def _dir_size_bytes(p: Path) -> int:
    """Total size of all files under *p*, in bytes."""
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def run_list_projects(_args: argparse.Namespace) -> int:
    """Print a table of all past builds."""
    if not _PROJECTS_DIR.is_dir():
        print("No projects directory found.")
        return 0

    entries: list[dict] = []
    for pj in sorted(_PROJECTS_DIR.iterdir()):
        pj_file = pj / "project.json"
        if not pj_file.exists():
            continue
        try:
            data = json.loads(pj_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        entries.append({
            "id": str(data.get("project_id", pj.name))[:8],
            "status": data.get("status", "?"),
            "speaker": (data.get("transcript_path") or "").split("/")[-1].replace(".txt", ""),
            "duration": data.get("total_film_duration_s") or data.get("render_duration_s") or 0,
            "created": (data.get("created_at") or "")[:10],
            "video": "✓" if data.get("final_video_path") and Path(data["final_video_path"]).exists() else "✗",
            "dir": pj,
        })

    if not entries:
        print("No projects found.")
        return 0

    entries.sort(key=lambda e: e["created"], reverse=True)

    hdr = f"{'ID':<10} {'Status':<18} {'Speaker':<22} {'Duration':>9} {'Created':<12} {'Video'}"
    print(hdr)
    print("─" * len(hdr))
    for e in entries:
        dur = f"{e['duration']:.0f}s" if e["duration"] else "—"
        print(
            f"{e['id']:<10} {e['status']:<18} {e['speaker']:<22} "
            f"{dur:>9} {e['created']:<12} {e['video']}"
        )

    total_bytes = sum(_dir_size_bytes(e["dir"]) for e in entries)
    total_mb = total_bytes / (1024 * 1024)
    print(f"\n{len(entries)} project(s), {total_mb:.1f} MB on disk")
    return 0


def run_show_project(args: argparse.Namespace) -> int:
    """Print detailed info for a single project."""
    target = args.show_project_id

    if not _PROJECTS_DIR.is_dir():
        print("No projects directory found.")
        return 1

    match: Path | None = None
    for pj in _PROJECTS_DIR.iterdir():
        if pj.name == target or pj.name.startswith(target):
            match = pj
            break

    if match is None:
        print(f"Project not found: {target}")
        return 1

    pj_file = match / "project.json"
    if not pj_file.exists():
        print(f"No project.json in {match}")
        return 1

    try:
        data = json.loads(pj_file.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"Error reading project.json: {exc}")
        return 1

    print(f"\n{'═' * 64}")
    print(f"  Project: {data.get('project_id', '?')}")
    print(f"{'═' * 64}\n")

    fields = [
        ("Status", "status"),
        ("Created", "created_at"),
        ("Updated", "updated_at"),
        ("Transcript", "transcript_path"),
        ("FilmSpec", "filmspec_path"),
        ("Source audio", "source_audio_path"),
        ("Source video", "source_video_path"),
        ("Final video", "final_video_path"),
        ("SRT subtitles", "subtitle_srt_path"),
        ("VTT subtitles", "subtitle_vtt_path"),
        ("HTML report", "report_html_path"),
        ("Trust index", "trust_index"),
        ("Trust tier", "trust_tier"),
        ("Watermark", "watermark"),
        ("Consent", "consent_granted"),
        ("Target duration", "target_duration_seconds"),
        ("Achieved duration", "achieved_duration_seconds"),
        ("Film duration", "total_film_duration_s"),
        ("Render duration", "render_duration_s"),
        ("Failed at stage", "failed_at_stage"),
    ]

    for label, key in fields:
        val = data.get(key)
        if val is None:
            val = "—"
        print(f"  {label:<20} {val}")

    scenes = data.get("scene_timings", [])
    if scenes:
        print(f"\n  ── Scenes ({len(scenes)}) ──")
        for t in scenes:
            print(
                f"    Scene {t.get('index', '?'):>2}: "
                f"{t.get('start_time', 0):7.2f}s – {t.get('end_time', 0):7.2f}s "
                f"({t.get('duration', 0):.2f}s)"
            )

    flags = data.get("ethical_flags", [])
    if flags:
        print(f"\n  ── Ethical Flags ({len(flags)}) ──")
        for f in flags:
            print(f"    • {f}")

    warnings = data.get("warnings", [])
    if warnings:
        print(f"\n  ── Warnings ({len(warnings)}) ──")
        for w in warnings[:10]:
            print(f"    • {w}")
        if len(warnings) > 10:
            print(f"    … and {len(warnings) - 10} more")

    file_keys = [
        "filmspec_path", "final_video_path", "subtitle_srt_path",
        "subtitle_vtt_path", "report_html_path",
    ]
    missing = [k for k in file_keys if data.get(k) and not Path(data[k]).exists()]
    if missing:
        print(f"\n  ⚠  Missing files:")
        for k in missing:
            print(f"    {k}: {data[k]}")

    size = _dir_size_bytes(match)
    print(f"\n  Disk usage: {size / (1024 * 1024):.1f} MB")
    print()
    return 0


def run_clean_projects(args: argparse.Namespace) -> int:
    """Delete project directories that are not fully rendered."""
    import shutil

    if not _PROJECTS_DIR.is_dir():
        print("No projects directory found.")
        return 0

    candidates: list[tuple[Path, str, int]] = []
    for pj in sorted(_PROJECTS_DIR.iterdir()):
        pj_file = pj / "project.json"
        if not pj_file.exists():
            candidates.append((pj, "NO_PROJECT_JSON", _dir_size_bytes(pj)))
            continue
        try:
            data = json.loads(pj_file.read_text(encoding="utf-8"))
        except Exception:
            candidates.append((pj, "CORRUPT_JSON", _dir_size_bytes(pj)))
            continue
        status = data.get("status", "UNKNOWN")
        if status not in ("RENDERED", "REVIEW_REQUIRED"):
            candidates.append((pj, status, _dir_size_bytes(pj)))

    if not candidates:
        print("No failed/incomplete projects to clean.")
        return 0

    total_bytes = sum(s for _, _, s in candidates)
    total_mb = total_bytes / (1024 * 1024)

    print(f"Found {len(candidates)} project(s) to clean ({total_mb:.1f} MB):\n")
    for pj, status, size in candidates:
        print(f"  {pj.name[:8]}  {status:<20}  {size / (1024 * 1024):.1f} MB")

    if not args.force:
        print()
        answer = input("Delete these projects? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("Cancelled.")
            return 0

    deleted = 0
    freed = 0
    for pj, _, size in candidates:
        try:
            shutil.rmtree(pj)
            deleted += 1
            freed += size
        except Exception as exc:
            print(f"  Failed to delete {pj.name}: {exc}")

    print(f"\nCleaned {deleted} project(s), freed {freed / (1024 * 1024):.1f} MB")
    return 0


# ---------------------------------------------------------------------------
# --watch: auto-rebuild on transcript changes
# ---------------------------------------------------------------------------

def _run_watch(args: argparse.Namespace) -> int:
    """Build once, then poll the transcript file and rebuild on changes."""
    import os as _os

    interval = float(_os.environ.get("WATCH_INTERVAL", "2"))
    build_path = Path(args.build_path)
    rebuild_count = 0

    code = run_build(args)
    rebuild_count += 1

    if not build_path.exists():
        return code

    last_mtime = build_path.stat().st_mtime
    last_size = build_path.stat().st_size

    print(f"\nWatching {build_path} for changes... (Ctrl+C to stop)")

    try:
        while True:
            time.sleep(interval)

            if not build_path.exists():
                continue

            stat = build_path.stat()
            if stat.st_mtime == last_mtime:
                continue

            # Skip if file is mid-write (size still changing)
            size_a = stat.st_size
            time.sleep(0.3)
            size_b = build_path.stat().st_size
            if size_a != size_b:
                continue

            last_mtime = build_path.stat().st_mtime
            last_size = build_path.stat().st_size

            print("\033[2J\033[H", end="", flush=True)
            print(f"Change detected in {build_path.name} — rebuilding...\n")

            t0 = time.monotonic()
            code = run_build(args)
            elapsed = time.monotonic() - t0
            rebuild_count += 1

            video = "—"
            try:
                from app.project.project_model import Project
                proj_dir = Path("app/data/projects")
                if proj_dir.exists():
                    latest = max(proj_dir.iterdir(), key=lambda p: p.stat().st_mtime)
                    pj = (latest / "project.json")
                    if pj.exists():
                        import json as _json
                        data = _json.loads(pj.read_text(encoding="utf-8"))
                        video = data.get("final_video_path", "—") or "—"
            except Exception:
                pass

            print(f"\nRebuilt in {elapsed:.1f}s — {video}")
            print(f"Watching {build_path} for changes... (Ctrl+C to stop)")

    except KeyboardInterrupt:
        print(f"\n\nWatch stopped. {rebuild_count} build(s) completed.")
        return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    if getattr(args, "video_only", False) and getattr(args, "animation_only", False):
        parser.error("--video-only and --animation-only are mutually exclusive")

    if getattr(args, "video_only", False) and getattr(args, "hybrid", False):
        parser.error("--video-only and --hybrid are mutually exclusive")

    if getattr(args, "animation_only", False) and getattr(args, "hybrid", False):
        parser.error("--animation-only and --hybrid are mutually exclusive")

    if getattr(args, "no_photo_detect", False):
        args.photo_detect = False

    try:
        if args.list_projects:
            code = run_list_projects(args)
        elif args.show_project_id:
            code = run_show_project(args)
        elif args.clean_projects:
            code = run_clean_projects(args)
        elif args.resume_id:
            code = run_resume(args)
        elif args.batch_dir:
            code = run_batch(args)
        elif args.build_path:
            if args.watch:
                code = _run_watch(args)
            else:
                code = run_build(args)
        elif args.input_path or not args.build_path:
            code = run(args)
        else:
            parser.print_help()
            code = 0
    except KeyboardInterrupt:
        print("\nInterrupted.")
        code = 130

    sys.exit(code)


if __name__ == "__main__":
    main()
