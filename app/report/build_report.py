"""
Post-build report generator for the testimony-to-film pipeline.

Collects every metric produced during a pipeline run — scene counts,
generation timings, model versions, trust scores, retries, ethical
flags — and persists them as ``build_report.json`` (machine-readable)
and optionally ``build_report.txt`` (human-readable).

Usage::

    from app.report.build_report import generate_build_report

    report = generate_build_report(
        project=project,
        spec=spec,
        image_results=img_results,
        tts_results=tts_results,
        pipeline_elapsed_ms=elapsed,
    )
    # report dict is returned AND saved to project dir automatically
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def generate_build_report(
    project: Any,
    spec: dict[str, Any],
    *,
    image_results: list[Any] | None = None,
    tts_results: list[Any] | None = None,
    pipeline_elapsed_ms: float | None = None,
    save_dir: str | Path | None = None,
    save_text: bool = True,
) -> dict[str, Any]:
    """Build a comprehensive report dict and persist it to disk.

    Args:
        project:             The ``Project`` model (after pipeline completion).
        spec:                The final FilmSpec dict.
        image_results:       Per-scene ``ImageResult`` list (``None`` entries
                             for failed scenes).  Supplies per-scene timing
                             and seed data.
        tts_results:         Per-scene ``TTSResult`` list (``None`` entries
                             for failed scenes).  Supplies per-scene duration
                             and voice data.
        pipeline_elapsed_ms: Wall-clock time for the entire pipeline run.
        save_dir:            Directory to write the report files into.
                             Defaults to the project's own directory.
        save_text:           If ``True`` (default), also write a
                             ``build_report.txt`` alongside the JSON.

    Returns:
        The report as a plain dict (same structure as the saved JSON).
    """
    from app.config import settings

    pid = str(project.project_id)

    # ── Scenes ──────────────────────────────────────────────────────
    scenes = spec.get("scenes", [])
    total_scenes = len(scenes)
    failed_scenes = project.failed_scenes or []
    failed_indices = sorted({f["index"] for f in failed_scenes})
    succeeded = total_scenes - len(failed_indices)

    # ── Duration ────────────────────────────────────────────────────
    total_audio_s = sum(project.audio_durations) if project.audio_durations else 0.0
    total_film_s = project.total_film_duration_s or 0.0
    render_probed_s = project.render_duration_s or 0.0

    # ── Image generation ────────────────────────────────────────────
    img_times: list[float | None] = []
    img_seeds: list[int | None] = []
    img_model: str | None = None

    if image_results:
        for r in image_results:
            if r is not None:
                img_times.append(round(r.generation_time_ms, 1))
                img_seeds.append(r.seed)
                if img_model is None:
                    img_model = r.model
            else:
                img_times.append(None)
                img_seeds.append(None)
    else:
        img_seeds = [s if s != -1 else None for s in (project.image_seeds or [])]

    img_total_ms = sum(t for t in img_times if t is not None)

    # ── Audio generation ────────────────────────────────────────────
    audio_durations: list[float | None] = []
    audio_voices: list[str | None] = []
    tts_model: str | None = None

    if tts_results:
        for r in tts_results:
            if r is not None:
                audio_durations.append(round(r.duration_s, 2))
                audio_voices.append(r.voice_profile)
                if tts_model is None:
                    tts_model = r.model
            else:
                audio_durations.append(None)
                audio_voices.append(None)
    else:
        audio_durations = list(project.audio_durations) if project.audio_durations else []
        audio_voices = list(project.audio_voices) if project.audio_voices else []

    # ── Models ──────────────────────────────────────────────────────
    llm_model = settings.llm_model
    if not img_model:
        img_model = "stabilityai/stable-diffusion-xl-base-1.0"
    if not tts_model:
        tts_model = "tts-1-hd"

    # ── Retries ─────────────────────────────────────────────────────
    retry_records = []
    for f in failed_scenes:
        retry_records.append({
            "scene_index": f.get("index"),
            "stage": f.get("stage", "unknown"),
            "attempts": f.get("attempts", 0),
            "error": f.get("error", "")[:300],
        })

    # ── Trust ───────────────────────────────────────────────────────
    breakdown = project.trust_breakdown or {}

    # ── Ethical flags ───────────────────────────────────────────────
    ethical_flags = list(project.ethical_flags) if project.ethical_flags else []
    spec_flags = spec.get("ethical_flags", [])
    if spec_flags and not ethical_flags:
        ethical_flags = [
            f.get("label", str(f)) if isinstance(f, dict) else str(f)
            for f in spec_flags
        ]

    # ── Hybrid metrics ──────────────────────────────────────────────
    hybrid_timeline = getattr(project, "hybrid_timeline", None) or []
    photo_regions = getattr(project, "photo_regions", None) or []
    source_vid_dur = getattr(project, "source_video_duration", None) or 0.0

    type_counts: dict[str, int] = {}
    type_durations: dict[str, float] = {}
    scene_timings_list = project.scene_timings or []
    for idx, ht_entry in enumerate(hybrid_timeline):
        stype = ht_entry.get("scene_type", "unknown")
        type_counts[stype] = type_counts.get(stype, 0) + 1
        if idx < len(scene_timings_list):
            dur = scene_timings_list[idx].get("duration", 0.0)
        elif idx < len(scenes):
            dur = (project.audio_durations[idx]
                   if project.audio_durations and idx < len(project.audio_durations)
                   else 0.0)
        else:
            dur = 0.0
        type_durations[stype] = type_durations.get(stype, 0.0) + dur

    total_typed_dur = sum(type_durations.values()) or 1.0
    type_pcts = {k: round(v / total_typed_dur * 100, 1) for k, v in type_durations.items()}

    footage_dur = type_durations.get("talking_head", 0.0) + type_durations.get("composite", 0.0)
    footage_pct = round(footage_dur / total_typed_dur * 100, 1) if total_typed_dur else 0.0
    unused_footage = max(0.0, source_vid_dur - footage_dur)

    hybrid_section: dict[str, Any] = {
        "is_hybrid": bool(hybrid_timeline),
        "scene_type_counts": type_counts,
        "scene_type_durations": {k: round(v, 2) for k, v in type_durations.items()},
        "scene_type_percentages": type_pcts,
        "original_footage": {
            "source_video_duration_s": round(source_vid_dur, 2),
            "used_in_film_s": round(footage_dur, 2),
            "used_pct": footage_pct,
            "unused_s": round(unused_footage, 2),
        },
        "animation": {
            "images_generated": len([p for p in (project.image_paths or []) if p]),
            "total_generation_ms": round(img_total_ms, 1),
        },
        "photo_regions": {
            "detected": len(photo_regions),
            "used_in_film": type_counts.get("photo", 0),
        },
    }

    # ── Assemble ────────────────────────────────────────────────────
    report: dict[str, Any] = {
        "project_id": pid,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": project.status.value,
        "deterministic_mode": settings.deterministic_mode,

        "scenes": {
            "total": total_scenes,
            "succeeded": succeeded,
            "failed": len(failed_indices),
            "failed_indices": failed_indices,
        },

        "duration": {
            "total_film_s": round(total_film_s, 2),
            "total_audio_s": round(total_audio_s, 2),
            "render_probed_s": round(render_probed_s, 2),
            "scene_timings": project.scene_timings or [],
        },

        "image_generation": {
            "model": img_model,
            "per_scene_ms": img_times,
            "total_ms": round(img_total_ms, 1),
            "seeds": img_seeds,
        },

        "audio_generation": {
            "model": tts_model,
            "per_scene_duration_s": audio_durations,
            "total_duration_s": round(total_audio_s, 2),
            "voices": audio_voices,
        },

        "render": {
            "probed_duration_s": round(render_probed_s, 2),
            "computed_duration_s": round(total_film_s, 2),
            "output_path": project.final_video_path or "",
        },

        "prompt_hash": spec.get("prompt_hash") or "",

        "models": {
            "llm": llm_model,
            "image": img_model,
            "tts": tts_model,
        },

        "trust": {
            "index": project.trust_index,
            "tier": project.trust_tier or "",
            "breakdown": breakdown,
            "consent_granted": project.consent_granted,
            "watermark": project.watermark or "",
        },

        "retries": {
            "total_failures": len(failed_scenes),
            "scenes": retry_records,
        },

        "ethical_flags": ethical_flags,

        "hybrid": hybrid_section,

        "pipeline_elapsed_ms": round(pipeline_elapsed_ms, 1) if pipeline_elapsed_ms else None,
    }

    # ── Persist ─────────────────────────────────────────────────────
    out_dir = Path(save_dir) if save_dir else project._project_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "build_report.json"
    json_path.write_text(
        json.dumps(report, indent=2, default=str),
        encoding="utf-8",
    )
    logger.info("[%s] Build report saved: %s", pid[:8], json_path)

    if save_text:
        txt_path = out_dir / "build_report.txt"
        txt_path.write_text(render_text_report(report), encoding="utf-8")
        logger.info("[%s] Text report saved: %s", pid[:8], txt_path)

    return report


# ── Human-readable text rendering ──────────────────────────────────


def render_text_report(report: dict[str, Any]) -> str:
    """Render a report dict as a printable, fixed-width text document."""

    scenes = report.get("scenes", {})
    dur = report.get("duration", {})
    img = report.get("image_generation", {})
    aud = report.get("audio_generation", {})
    ren = report.get("render", {})
    trust = report.get("trust", {})
    retries = report.get("retries", {})
    models = report.get("models", {})

    lines: list[str] = []

    def section(title: str) -> None:
        lines.append("")
        lines.append(f"── {title} " + "─" * max(0, 56 - len(title)))

    def kv(key: str, value: Any, indent: int = 4) -> None:
        pad = " " * indent
        label = f"{key} ".ljust(24, ".")
        lines.append(f"{pad}{label} {value}")

    lines.append("╔══════════════════════════════════════════════════════════════╗")
    lines.append("║                      BUILD REPORT                           ║")
    lines.append("╚══════════════════════════════════════════════════════════════╝")

    kv("Project ID", report.get("project_id", "—"))
    kv("Generated at", report.get("generated_at", "—"))
    kv("Status", report.get("status", "—"))
    kv("Deterministic mode", report.get("deterministic_mode", "—"))

    # Scenes
    section("Scenes")
    kv("Total scenes", scenes.get("total", 0))
    kv("Succeeded", scenes.get("succeeded", 0))
    kv("Failed", scenes.get("failed", 0))
    if scenes.get("failed_indices"):
        kv("Failed indices", ", ".join(str(i) for i in scenes["failed_indices"]))

    # Duration
    section("Duration")
    film_s = dur.get("total_film_s", 0)
    audio_s = dur.get("total_audio_s", 0)
    kv("Total film", f"{film_s:.2f}s ({film_s / 60:.1f}m)")
    kv("Total audio", f"{audio_s:.2f}s ({audio_s / 60:.1f}m)")
    kv("Render (probed)", f"{dur.get('render_probed_s', 0):.2f}s")

    timings = dur.get("scene_timings", [])
    if timings:
        lines.append("")
        for t in timings:
            idx = t.get("index", "?")
            st = t.get("start_time", 0)
            et = t.get("end_time", 0)
            d = t.get("duration", 0)
            lines.append(
                f"      Scene {idx:>2}:  {st:7.2f}s – {et:7.2f}s  ({d:.2f}s)"
            )

    # Image generation
    section("Image Generation")
    kv("Model", img.get("model", "—"))
    per_scene_ms = img.get("per_scene_ms", [])
    if per_scene_ms:
        for i, t in enumerate(per_scene_ms):
            label = f"Scene {i}"
            val = f"{t:.0f} ms" if t is not None else "FAILED"
            kv(label, val, indent=6)
    kv("Total", f"{img.get('total_ms', 0):.0f} ms")

    seeds = img.get("seeds", [])
    if seeds:
        seed_strs = [str(s) if s is not None else "—" for s in seeds]
        kv("Seeds", ", ".join(seed_strs))

    # Audio generation
    section("Audio Generation")
    kv("Model", aud.get("model", "—"))
    per_scene_dur = aud.get("per_scene_duration_s", [])
    if per_scene_dur:
        for i, d in enumerate(per_scene_dur):
            label = f"Scene {i}"
            val = f"{d:.2f}s" if d is not None else "FAILED"
            kv(label, val, indent=6)
    kv("Total duration", f"{aud.get('total_duration_s', 0):.2f}s")

    voices = aud.get("voices", [])
    if voices:
        voice_strs = [v if v else "—" for v in voices]
        kv("Voices", ", ".join(voice_strs))

    # Render
    section("Render")
    kv("Probed duration", f"{ren.get('probed_duration_s', 0):.2f}s")
    kv("Computed duration", f"{ren.get('computed_duration_s', 0):.2f}s")
    kv("Output path", ren.get("output_path", "—"))

    # Prompt hash
    section("Integrity")
    kv("Prompt hash", report.get("prompt_hash") or "—")

    # Models
    section("Models")
    kv("LLM", models.get("llm", "—"))
    kv("Image", models.get("image", "—"))
    kv("TTS", models.get("tts", "—"))

    # Trust
    section("Trust")
    kv("Trust Index", f"{trust.get('index', 0):.3f}" if trust.get("index") is not None else "—")
    kv("Tier", trust.get("tier", "—"))
    bd = trust.get("breakdown", {})
    if bd:
        kv("Fidelity", bd.get("fidelity", "—"), indent=6)
        kv("Ethics", bd.get("ethics_score", "—"), indent=6)
        kv("Meta confidence", bd.get("meta_confidence", "—"), indent=6)
        kv("Consent score", bd.get("consent_score", "—"), indent=6)
    kv("Consent granted", trust.get("consent_granted", "—"))
    kv("Watermark", trust.get("watermark", "—"))

    # Retries
    section("Retries")
    kv("Total failures", retries.get("total_failures", 0))
    retry_scenes = retries.get("scenes", [])
    if retry_scenes:
        for r in retry_scenes:
            lines.append(
                f"      Scene {r.get('scene_index', '?')} [{r.get('stage', '?')}] "
                f"— {r.get('attempts', 0)} attempts — {r.get('error', '')[:120]}"
            )
    else:
        lines.append("      (none)")

    # Hybrid Film
    hybrid = report.get("hybrid", {})
    if hybrid.get("is_hybrid"):
        section("Hybrid Film")
        tc = hybrid.get("scene_type_counts", {})
        tp = hybrid.get("scene_type_percentages", {})
        parts = []
        for stype in ("talking_head", "animated", "composite", "photo"):
            c = tc.get(stype, 0)
            if c:
                parts.append(f"{c} {stype.replace('_', ' ')} ({tp.get(stype, 0):.0f}%)")
        kv("Scene types", ", ".join(parts) if parts else "—")

        orig = hybrid.get("original_footage", {})
        if orig.get("source_video_duration_s", 0) > 0:
            kv("Source video", f"{orig['source_video_duration_s']:.1f}s")
            kv("Used in film", f"{orig['used_in_film_s']:.1f}s ({orig['used_pct']:.0f}%)")
            kv("Unused footage", f"{orig['unused_s']:.1f}s")

        anim = hybrid.get("animation", {})
        kv("Images generated", anim.get("images_generated", 0))
        if anim.get("total_generation_ms", 0) > 0:
            kv("Image gen time", f"{anim['total_generation_ms']:.0f} ms")

        pr = hybrid.get("photo_regions", {})
        if pr.get("detected", 0) > 0:
            kv("Photos detected", pr["detected"])
            kv("Photos in film", pr.get("used_in_film", 0))

    # Ethical flags
    section("Ethical Flags")
    flags = report.get("ethical_flags", [])
    if flags:
        for f in flags:
            lines.append(f"      • {f}")
    else:
        lines.append("      (none)")

    # Pipeline time
    elapsed = report.get("pipeline_elapsed_ms")
    if elapsed is not None:
        section("Pipeline")
        kv("Total elapsed", f"{elapsed:.0f} ms ({elapsed / 1000:.1f}s)")

    lines.append("")
    return "\n".join(lines)


# ── HTML report ────────────────────────────────────────────────────


_TONE_COLORS: dict[str, str] = {
    "somber": "#4a4a4a",
    "reflective": "#6b7db3",
    "hopeful": "#e6b84d",
    "defiant": "#c94040",
    "tender": "#d4829c",
    "neutral": "#888888",
    "traumatic": "#2d2d2d",
    "resilient": "#5a9e6f",
    "nostalgic": "#a3865a",
    "angry": "#b83030",
    "joyful": "#e0a020",
    "mournful": "#5c5c8a",
}

_TRUST_TIER_COLORS: dict[str, str] = {
    "GOLD": "#c4a35a",
    "SILVER": "#a0a0a0",
    "BRONZE": "#b87333",
    "REVIEW": "#c94040",
}


def _html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _format_duration(s: float) -> str:
    m, sec = divmod(int(s), 60)
    return f"{m}m {sec}s" if m else f"{sec}s"


_SCENE_TYPE_COLORS: dict[str, str] = {
    "talking_head": "#5b8dd9",
    "animated": "#e8943a",
    "composite": "#5a9e6f",
    "photo": "#e0c040",
    "silence": "#3a3a3a",
    "unknown": "#888888",
}

_SCENE_TYPE_EMOJI: dict[str, str] = {
    "talking_head": "&#x1F7E6;",
    "animated": "&#x1F7E7;",
    "composite": "&#x1F7E9;",
    "photo": "&#x1F7E8;",
}


def _image_thumbnail_css(idx: int, image_paths: list[str]) -> str:
    """Return inline CSS for a scene thumbnail.

    If an image exists on disk, it is base64-encoded and inlined.
    Otherwise a tone-coloured gradient placeholder is used.
    """
    import base64

    if idx < len(image_paths):
        p = Path(image_paths[idx])
        if p.exists() and p.stat().st_size > 0:
            try:
                data = p.read_bytes()
                ext = p.suffix.lstrip(".").lower()
                mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}.get(ext, "image/png")
                b64 = base64.b64encode(data).decode()
                if len(b64) < 500_000:
                    return f"background-image:url('data:{mime};base64,{b64}');background-size:cover;background-position:center;"
            except Exception:
                pass
    return ""


def generate_html_report(
    project: Any,
    spec: dict[str, Any],
    output_dir: str | Path,
) -> str:
    """Generate a self-contained HTML report for a pipeline build.

    The report uses inline CSS with the testimony warm-neutral palette
    and includes a scene timeline, trust breakdown, and links to all
    output artefacts.

    Returns the path to the generated HTML file.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    html_path = out / "report.html"

    scenes = spec.get("scenes", [])
    title = spec.get("title", "Testimony")
    speaker = spec.get("speaker_name", "Unknown")
    archive = spec.get("source_archive", "")
    year = spec.get("year_recorded", "")
    trust_index = project.trust_index if project.trust_index is not None else 0.0
    trust_tier = project.trust_tier or "—"
    tier_color = _TRUST_TIER_COLORS.get(trust_tier, "#888888")
    breakdown = project.trust_breakdown or {}
    watermark = project.watermark or "—"
    film_dur = project.total_film_duration_s or project.render_duration_s or 0.0
    total_audio = sum(project.audio_durations) if project.audio_durations else 0.0
    word_count = sum(len((s.get("narration") or "").split()) for s in scenes)
    image_paths = list(project.image_paths) if project.image_paths else []
    scene_timings = project.scene_timings or []
    flags = project.ethical_flags or []

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # ── Hybrid data ──────────────────────────────────────────────
    hybrid_timeline = getattr(project, "hybrid_timeline", None) or []
    photo_regions = getattr(project, "photo_regions", None) or []
    source_vid_dur = getattr(project, "source_video_duration", None) or 0.0
    is_hybrid = bool(hybrid_timeline)

    ht_type_counts: dict[str, int] = {}
    ht_type_durations: dict[str, float] = {}
    for idx, ht in enumerate(hybrid_timeline):
        stype = ht.get("scene_type", "unknown")
        ht_type_counts[stype] = ht_type_counts.get(stype, 0) + 1
        dur = 0.0
        if idx < len(scene_timings):
            dur = scene_timings[idx].get("duration", 0.0)
        elif project.audio_durations and idx < len(project.audio_durations):
            dur = project.audio_durations[idx]
        ht_type_durations[stype] = ht_type_durations.get(stype, 0.0) + dur

    ht_total_dur = sum(ht_type_durations.values()) or 1.0
    ht_footage_dur = ht_type_durations.get("talking_head", 0.0) + ht_type_durations.get("composite", 0.0)

    # Hybrid type timeline bar
    hybrid_timeline_html = ""
    hybrid_stats_html = ""
    hybrid_duration_bars_html = ""
    if is_hybrid:
        for idx, ht in enumerate(hybrid_timeline):
            stype = ht.get("scene_type", "unknown")
            color = _SCENE_TYPE_COLORS.get(stype, "#888")
            dur = 0.0
            if idx < len(scene_timings):
                dur = scene_timings[idx].get("duration", 0.0)
            pct = max(1, (dur / ht_total_dur) * 100) if ht_total_dur else 10
            tooltip = _html_escape(f"Scene {idx+1}: {stype} ({dur:.1f}s)")
            hybrid_timeline_html += (
                f'<div style="width:{pct:.1f}%;background:{color};height:100%;'
                f'display:inline-block;border-right:1px solid #2C1810;" '
                f'title="{tooltip}"></div>'
            )

        for stype in ("talking_head", "animated", "composite", "photo"):
            c = ht_type_counts.get(stype, 0)
            if c == 0:
                continue
            dur_s = ht_type_durations.get(stype, 0.0)
            pct = round(dur_s / ht_total_dur * 100, 1)
            color = _SCENE_TYPE_COLORS.get(stype, "#888")
            emoji = _SCENE_TYPE_EMOJI.get(stype, "")
            label = stype.replace("_", " ").title()
            hybrid_stats_html += f"""
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">
              <span style="font-size:1.1em;">{emoji}</span>
              <span style="color:#d4c4b0;font-size:0.85em;flex:1;">{label}</span>
              <span style="color:#C4A35A;font-size:0.85em;">{c} scenes</span>
              <span style="color:#a08060;font-size:0.8em;">({pct:.0f}%)</span>
            </div>
            <div style="background:#1a0e08;border-radius:3px;height:5px;margin-bottom:10px;">
              <div style="background:{color};height:100%;border-radius:3px;width:{pct:.0f}%;"></div>
            </div>"""

        for idx, ht in enumerate(hybrid_timeline):
            stype = ht.get("scene_type", "unknown")
            color = _SCENE_TYPE_COLORS.get(stype, "#888")
            dur = 0.0
            if idx < len(scene_timings):
                dur = scene_timings[idx].get("duration", 0.0)
            max_bar = max(
                (scene_timings[j].get("duration", 0.0) for j in range(len(hybrid_timeline)) if j < len(scene_timings)),
                default=10.0,
            )
            bar_pct = min(100, (dur / max(0.1, max_bar)) * 100)
            hybrid_duration_bars_html += f"""
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:3px;">
              <span style="color:#a08060;font-size:0.75em;min-width:50px;">S{idx+1}</span>
              <div style="flex:1;background:#1a0e08;border-radius:3px;height:8px;">
                <div style="background:{color};height:100%;border-radius:3px;width:{bar_pct:.0f}%;"></div>
              </div>
              <span style="color:#d4c4b0;font-size:0.75em;min-width:40px;text-align:right;">{dur:.1f}s</span>
            </div>"""

    # Timeline bar segments
    timeline_html = ""
    total_dur_for_bar = film_dur if film_dur > 0 else 1
    for i, sc in enumerate(scenes):
        tone = sc.get("tone", "neutral")
        color = _TONE_COLORS.get(tone, "#888")
        t = scene_timings[i] if i < len(scene_timings) else {}
        dur = t.get("duration", 0)
        pct = max(1, (dur / total_dur_for_bar) * 100) if total_dur_for_bar else 10
        tooltip = _html_escape(f"Scene {i+1}: {tone} ({dur:.1f}s)")
        timeline_html += (
            f'<div style="width:{pct:.1f}%;background:{color};height:100%;'
            f'display:inline-block;border-right:1px solid #2C1810;" '
            f'title="{tooltip}"></div>'
        )

    # Scene cards
    scene_cards = ""
    for i, sc in enumerate(scenes):
        narration = (sc.get("narration") or "").strip()
        excerpt = narration[:120] + ("\u2026" if len(narration) > 120 else "")
        tone = sc.get("tone", "neutral")
        color = _TONE_COLORS.get(tone, "#888")
        t = scene_timings[i] if i < len(scene_timings) else {}
        dur = t.get("duration", 0)
        start = t.get("start_time", 0)

        thumb_style = _image_thumbnail_css(i, image_paths)
        if not thumb_style:
            thumb_style = f"background:linear-gradient(135deg, {color}, #2C1810);"

        scene_cards += f"""
        <div style="display:flex;gap:14px;padding:14px;margin-bottom:10px;
                    background:#3a2218;border-radius:8px;border-left:4px solid {color};">
          <div style="min-width:80px;height:60px;border-radius:6px;{thumb_style}"></div>
          <div style="flex:1;min-width:0;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
              <span style="font-weight:600;color:#F5E6D3;">Scene {i+1}</span>
              <span style="font-size:0.8em;color:#C4A35A;background:#2C1810;padding:2px 8px;
                           border-radius:10px;">{_html_escape(tone)}</span>
            </div>
            <div style="font-size:0.85em;color:#d4c4b0;line-height:1.4;">{_html_escape(excerpt)}</div>
            <div style="font-size:0.75em;color:#a08060;margin-top:6px;">
              {_format_duration(dur)} &middot; starts at {_format_duration(start)}
            </div>
          </div>
        </div>"""

    # Trust breakdown rows
    trust_rows = ""
    for key, label in [("fidelity", "Fidelity"), ("ethics_score", "Ethics"),
                       ("meta_confidence", "Meta Confidence"), ("consent_score", "Consent")]:
        val = breakdown.get(key, "—")
        if isinstance(val, (int, float)):
            val_str = f"{val:.3f}" if isinstance(val, float) else str(val)
            pct = min(100, val * 100) if isinstance(val, float) and val <= 1 else min(100, val)
        else:
            val_str = str(val)
            pct = 0
        trust_rows += f"""
        <div style="margin-bottom:8px;">
          <div style="display:flex;justify-content:space-between;font-size:0.85em;color:#d4c4b0;">
            <span>{label}</span><span>{val_str}</span>
          </div>
          <div style="background:#2C1810;border-radius:4px;height:6px;margin-top:3px;">
            <div style="background:#C4A35A;height:100%;border-radius:4px;width:{pct:.0f}%;"></div>
          </div>
        </div>"""

    # Ethical flags list
    flags_html = ""
    if flags:
        for f in flags:
            flags_html += f'<div style="padding:4px 10px;margin:3px 0;background:#4a2020;border-radius:4px;font-size:0.85em;color:#e0a0a0;">{_html_escape(f)}</div>'
    else:
        flags_html = '<div style="color:#a08060;font-size:0.85em;">None</div>'

    # Output files
    files_html = ""
    file_entries = [
        ("Final Video", project.final_video_path),
        ("FilmSpec", project.filmspec_path),
        ("Subtitles (SRT)", project.subtitle_srt_path),
        ("Subtitles (VTT)", project.subtitle_vtt_path),
    ]
    for label, fpath in file_entries:
        if fpath:
            display = Path(fpath).name
            files_html += f"""
            <div style="display:flex;justify-content:space-between;padding:6px 0;
                        border-bottom:1px solid #3a2218;font-size:0.85em;">
              <span style="color:#d4c4b0;">{label}</span>
              <span style="color:#C4A35A;font-family:monospace;">{_html_escape(display)}</span>
            </div>"""

    # Build hybrid film block outside the template to avoid nested f-string issues
    if is_hybrid:
        ht_legend_spans = "".join(
            f'<span style="font-size:0.75em;color:#a08060;">'
            f'<span style="display:inline-block;width:10px;height:10px;border-radius:2px;'
            f'background:{_SCENE_TYPE_COLORS.get(t, "#888")};margin-right:3px;'
            f'vertical-align:middle;"></span>{_html_escape(t.replace("_", " "))}</span>'
            for t in ("talking_head", "animated", "composite", "photo")
            if ht_type_counts.get(t, 0)
        )
        ht_footage_pct = f"{ht_footage_dur / ht_total_dur * 100:.0f}"
        hybrid_film_block = (
            '<!-- Hybrid Film -->\n'
            '  <div style="padding:16px 0;">\n'
            '    <h2 style="font-size:1em;color:#C4A35A;margin:0 0 8px;'
            'font-weight:400;letter-spacing:1px;">HYBRID FILM</h2>\n'
            '    <div style="height:28px;border-radius:6px;overflow:hidden;'
            'background:#2C1810;white-space:nowrap;font-size:0;margin-bottom:8px;">\n'
            f'      {hybrid_timeline_html}\n'
            '    </div>\n'
            '    <div style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px;">\n'
            f'      {ht_legend_spans}\n'
            '    </div>\n'
            '    <div style="background:#2C1810;border-radius:8px;padding:16px;margin-bottom:14px;">\n'
            f'      {hybrid_stats_html}\n'
            '      <div style="margin-top:10px;padding-top:10px;border-top:1px solid #3a2218;">\n'
            '        <div style="display:flex;justify-content:space-between;'
            'font-size:0.85em;color:#d4c4b0;margin-bottom:4px;">\n'
            '          <span>Original footage in film</span>\n'
            f'          <span style="color:#C4A35A;">{ht_footage_dur:.1f}s ({ht_footage_pct}%)</span>\n'
            '        </div>\n'
            '      </div>\n'
            '    </div>\n'
            '    <div style="background:#2C1810;border-radius:8px;padding:14px;">\n'
            '      <div style="font-size:0.85em;color:#a08060;margin-bottom:8px;">Duration per scene</div>\n'
            f'      {hybrid_duration_bars_html}\n'
            '    </div>\n'
            '  </div>'
        )
    else:
        hybrid_film_block = ""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_html_escape(title)} — Build Report</title>
</head>
<body style="margin:0;padding:0;background:#1a0e08;color:#F5E6D3;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;line-height:1.6;">

<div style="max-width:820px;margin:0 auto;padding:30px 20px;">

  <!-- Header -->
  <div style="text-align:center;padding:30px 0 20px;border-bottom:2px solid #3a2218;">
    <h1 style="margin:0 0 8px;font-size:1.6em;color:#F5E6D3;font-weight:300;letter-spacing:1px;">
      {_html_escape(title)}
    </h1>
    <div style="font-size:1.1em;color:#C4A35A;margin-bottom:4px;">{_html_escape(speaker)}</div>
    <div style="font-size:0.85em;color:#a08060;">
      {_html_escape(str(archive))}{(' &middot; ' + _html_escape(str(year))) if year else ''}
    </div>
    <div style="margin-top:14px;">
      <span style="display:inline-block;padding:4px 16px;border-radius:12px;font-size:0.85em;
                   font-weight:600;color:#1a0e08;background:{tier_color};">
        {_html_escape(trust_tier)} &middot; {trust_index:.3f}
      </span>
    </div>
  </div>

  <!-- Stats -->
  <div style="display:flex;gap:12px;padding:20px 0;flex-wrap:wrap;">
    <div style="flex:1;min-width:120px;background:#2C1810;border-radius:8px;padding:14px;text-align:center;">
      <div style="font-size:1.8em;font-weight:600;color:#C4A35A;">{len(scenes)}</div>
      <div style="font-size:0.8em;color:#a08060;">Scenes</div>
    </div>
    <div style="flex:1;min-width:120px;background:#2C1810;border-radius:8px;padding:14px;text-align:center;">
      <div style="font-size:1.8em;font-weight:600;color:#C4A35A;">{word_count:,}</div>
      <div style="font-size:0.8em;color:#a08060;">Words</div>
    </div>
    <div style="flex:1;min-width:120px;background:#2C1810;border-radius:8px;padding:14px;text-align:center;">
      <div style="font-size:1.8em;font-weight:600;color:#C4A35A;">{_format_duration(film_dur)}</div>
      <div style="font-size:0.8em;color:#a08060;">Duration</div>
    </div>
    <div style="flex:1;min-width:120px;background:#2C1810;border-radius:8px;padding:14px;text-align:center;">
      <div style="font-size:1.8em;font-weight:600;color:#C4A35A;">{_format_duration(total_audio)}</div>
      <div style="font-size:0.8em;color:#a08060;">Audio</div>
    </div>
  </div>

  {hybrid_film_block}

  <!-- Timeline -->
  <div style="padding:16px 0;">
    <h2 style="font-size:1em;color:#C4A35A;margin:0 0 8px;font-weight:400;letter-spacing:1px;">TIMELINE</h2>
    <div style="height:28px;border-radius:6px;overflow:hidden;background:#2C1810;white-space:nowrap;font-size:0;">
      {timeline_html}
    </div>
    <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;">
      {''.join(f'<span style="font-size:0.75em;color:#a08060;"><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:{_TONE_COLORS.get(t, "#888")};margin-right:3px;vertical-align:middle;"></span>{_html_escape(t)}</span>' for t in sorted(set(s.get("tone", "neutral") for s in scenes)))}
    </div>
  </div>

  <!-- Scene Cards -->
  <div style="padding:16px 0;">
    <h2 style="font-size:1em;color:#C4A35A;margin:0 0 12px;font-weight:400;letter-spacing:1px;">SCENES</h2>
    {scene_cards}
  </div>

  <!-- Trust -->
  <div style="padding:16px 0;">
    <h2 style="font-size:1em;color:#C4A35A;margin:0 0 12px;font-weight:400;letter-spacing:1px;">TRUST &amp; COMPLIANCE</h2>
    <div style="background:#2C1810;border-radius:8px;padding:18px;">
      {trust_rows}
    </div>
  </div>

  <!-- Ethical Flags -->
  <div style="padding:16px 0;">
    <h2 style="font-size:1em;color:#C4A35A;margin:0 0 8px;font-weight:400;letter-spacing:1px;">ETHICAL FLAGS</h2>
    {flags_html}
  </div>

  <!-- Output Files -->
  <div style="padding:16px 0;">
    <h2 style="font-size:1em;color:#C4A35A;margin:0 0 8px;font-weight:400;letter-spacing:1px;">OUTPUT FILES</h2>
    <div style="background:#2C1810;border-radius:8px;padding:14px;">
      {files_html}
    </div>
  </div>

  <!-- Footer -->
  <div style="text-align:center;padding:24px 0 10px;border-top:1px solid #3a2218;margin-top:20px;">
    <div style="font-size:0.75em;color:#a08060;">
      Project {_html_escape(str(project.project_id))} &middot; {now}
    </div>
    <div style="font-size:0.7em;color:#6a5040;margin-top:4px;font-family:monospace;">
      Watermark: {_html_escape(watermark)}
    </div>
  </div>

</div>
</body>
</html>"""

    html_path.write_text(html, encoding="utf-8")
    logger.info("HTML report generated: %s", html_path)
    return str(html_path)


# ── CLI hybrid summary ────────────────────────────────────────────


def print_hybrid_summary(report: dict[str, Any]) -> None:
    """Print a hybrid film summary to the terminal."""
    hybrid = report.get("hybrid", {})
    if not hybrid.get("is_hybrid"):
        return

    tc = hybrid.get("scene_type_counts", {})
    tp = hybrid.get("scene_type_percentages", {})
    orig = hybrid.get("original_footage", {})
    pr = hybrid.get("photo_regions", {})

    print()
    print("── Hybrid Film " + "─" * 44)

    parts = []
    for stype in ("talking_head", "animated", "composite", "photo"):
        c = tc.get(stype, 0)
        if c:
            parts.append(f"{c} {stype.replace('_', ' ')}")
    print(f"  Scene types ........ {', '.join(parts)}")

    footage_pct = orig.get("used_pct", 0.0)
    animated_pct = tp.get("animated", 0.0)
    composite_pct = tp.get("composite", 0.0)
    print(f"  Original footage ... {footage_pct:.0f}% of film duration")
    if animated_pct > 0:
        print(f"  Animation .......... {animated_pct:.0f}% of film duration")
    if composite_pct > 0:
        print(f"  Composite .......... {composite_pct:.0f}% of film duration")

    if pr.get("detected", 0) > 0:
        print(f"  Photos detected .... {pr['detected']} ({pr.get('used_in_film', 0)} in film)")
