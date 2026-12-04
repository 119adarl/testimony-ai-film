"""
MetaAgent — post-render quality gate.

Re-reads the transcript, filmspec, emotional arc, and trust metrics
to produce a holistic quality assessment:

  - ``final_confidence`` (0.0–1.0)
  - ``publish_recommendation`` ("PUBLISH" | "REVIEW_REQUIRED" | "REJECT")
  - ``summary_reasoning`` (human-readable, actionable rationale)

Eight quality dimensions (6 original + 2 output-level):
  1. Trust index       (0.20)
  2. Emotional arc     (0.20)
  3. Narration fidelity(0.20)
  4. Hallucination     (0.15)
  5. Completeness      (0.05)
  6. Ethics            (0.10)
  7. Video quality     (0.05) — final.mp4 existence, duration, streams
  8. Narration coverage(0.05) — transcript representation in narration

If ``final_confidence`` falls below the configured threshold
(``settings.meta_review_min_confidence``, default 0.5), the
orchestrator sets the project status to ``REVIEW_REQUIRED``.

Supports re-review of existing projects and batch review with
trend tracking against previous ``meta_review.json`` files.

Usage::

    from app.agents.meta_reviewer import MetaReviewer

    reviewer = MetaReviewer()
    result = reviewer.review(
        transcript=transcript_text,
        spec=spec,
        project=project,
    )

    # Re-review an existing project
    result = reviewer.re_review("project-uuid")

    # Batch review
    results = reviewer.review_batch(["uuid-1", "uuid-2"])
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

_PROJECTS_ROOT = Path(__file__).resolve().parent.parent / "data" / "projects"

# ── Dimension weights (adjusted for output-level checks) ─────────

_W_TRUST = 0.20
_W_ARC = 0.20
_W_FIDELITY = 0.20
_W_HALLUCINATION = 0.15
_W_COMPLETENESS = 0.05
_W_ETHICS = 0.10
_W_VIDEO_QUALITY = 0.05
_W_NARRATION_COVERAGE = 0.05


class MetaReviewer:
    """Post-render reviewer that synthesises all quality signals."""

    def review(
        self,
        *,
        transcript: str,
        spec: dict[str, Any],
        project: Any,
    ) -> dict[str, Any]:
        """Run the full meta-review and return the result dict.

        The result is also saved to ``meta_review.json`` in the
        project directory.
        """
        dimensions: dict[str, dict[str, Any]] = {}
        reasons: list[str] = []
        action_items: list[str] = []

        # 1. Trust index
        trust_score = self._score_trust(project, dimensions, reasons)

        # 2. Emotional arc
        arc_score = self._score_arc(project, dimensions, reasons)

        # 3. Narration fidelity (scene confidence avg)
        fidelity_score = self._score_fidelity(spec, dimensions, reasons)

        # 4. Hallucination cleanliness
        hal_score = self._score_hallucination(project, dimensions, reasons)

        # 5. Scene completeness (all expected artifacts present)
        comp_score = self._score_completeness(project, spec, dimensions, reasons)

        # 6. Ethical flags
        ethics_score = self._score_ethics(project, spec, dimensions, reasons)

        # 7. Video quality (output-level)
        video_score = self._score_video_quality(
            project, spec, dimensions, reasons, action_items,
        )

        # 8. Narration coverage (output-level)
        coverage_score = self._score_narration_coverage(
            transcript, spec, dimensions, reasons, action_items,
        )

        final_confidence = round(
            trust_score * _W_TRUST
            + arc_score * _W_ARC
            + fidelity_score * _W_FIDELITY
            + hal_score * _W_HALLUCINATION
            + comp_score * _W_COMPLETENESS
            + ethics_score * _W_ETHICS
            + video_score * _W_VIDEO_QUALITY
            + coverage_score * _W_NARRATION_COVERAGE,
            4,
        )

        recommendation = self._recommend(final_confidence, reasons)

        trend = self._check_trend(project)

        summary = self._build_summary(
            final_confidence, recommendation, dimensions,
            reasons, action_items, fidelity_score, hal_score,
            project, trend,
        )

        result: dict[str, Any] = {
            "final_confidence": final_confidence,
            "publish_recommendation": recommendation,
            "summary_reasoning": summary,
            "dimensions": dimensions,
            "reasons": reasons,
            "action_items": action_items,
            "trend": trend,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "threshold": settings.meta_review_min_confidence,
        }

        self._save(result, project)

        logger.info(
            "MetaReview: confidence=%.4f  recommendation=%s  reasons=%d",
            final_confidence, recommendation, len(reasons),
        )

        return result

    def re_review(self, project_id: str) -> dict[str, Any]:
        """Re-run the meta review on an existing project.

        Loads the project from disk, re-scores, and updates
        meta_review.json.
        """
        from app.project.project_model import Project

        project = Project.load_from_disk(project_id)

        spec: dict[str, Any] = {}
        spec_path = project._project_dir() / "filmspec.json"
        if spec_path.exists():
            spec = json.loads(spec_path.read_text(encoding="utf-8"))

        transcript = ""
        if project.transcript_path:
            tx_path = Path(project.transcript_path)
            if tx_path.exists():
                transcript = tx_path.read_text(encoding="utf-8")

        return self.review(transcript=transcript, spec=spec, project=project)

    def review_batch(self, project_ids: list[str]) -> list[dict[str, Any]]:
        """Review multiple projects and return a summary table."""
        results: list[dict[str, Any]] = []
        for pid in project_ids:
            try:
                result = self.re_review(pid)
                results.append({
                    "project_id": pid,
                    "confidence": result["final_confidence"],
                    "recommendation": result["publish_recommendation"],
                    "reasons_count": len(result["reasons"]),
                    "trend": result.get("trend"),
                })
            except Exception as exc:
                logger.warning("Batch review failed for %s: %s", pid, exc)
                results.append({
                    "project_id": pid,
                    "confidence": 0.0,
                    "recommendation": "ERROR",
                    "error": str(exc),
                })
        return results

    # ── Dimension scorers ─────────────────────────────────────────

    @staticmethod
    def _score_trust(
        project: Any,
        dims: dict[str, Any],
        reasons: list[str],
    ) -> float:
        raw = project.trust_index if project.trust_index is not None else 0.0
        dims["trust"] = {
            "score": raw,
            "weight": _W_TRUST,
            "tier": project.trust_tier or "UNKNOWN",
        }
        if raw < 0.4:
            reasons.append(
                f"Trust index critically low ({raw:.3f}, tier {project.trust_tier})."
            )
        elif raw < 0.65:
            reasons.append(
                f"Trust index below silver threshold ({raw:.3f})."
            )
        return raw

    @staticmethod
    def _score_arc(
        project: Any,
        dims: dict[str, Any],
        reasons: list[str],
    ) -> float:
        meta = project.arc_metadata or {}
        raw = meta.get("arc_score", 0.0)
        flags = meta.get("tone_shift_flags", [])
        dims["emotional_arc"] = {
            "score": raw,
            "weight": _W_ARC,
            "flags": flags,
        }
        if raw < 0.4:
            reasons.append(
                f"Emotional arc is poor ({raw:.3f}). "
                f"Flags: {', '.join(flags[:3]) or 'none'}."
            )
        elif raw < settings.arc_min_score:
            reasons.append(
                f"Emotional arc below threshold "
                f"({raw:.3f} < {settings.arc_min_score})."
            )
        return raw

    @staticmethod
    def _score_fidelity(
        spec: dict[str, Any],
        dims: dict[str, Any],
        reasons: list[str],
    ) -> float:
        scenes = spec.get("scenes", [])
        if not scenes:
            dims["fidelity"] = {"score": 0.0, "weight": _W_FIDELITY}
            reasons.append("No scenes in filmspec — fidelity cannot be assessed.")
            return 0.0

        confidences = [s.get("confidence", 0.0) for s in scenes]
        avg = sum(confidences) / len(confidences)
        low_scenes = [
            i for i, c in enumerate(confidences) if c < 0.5
        ]
        dims["fidelity"] = {
            "score": round(avg, 4),
            "weight": _W_FIDELITY,
            "scene_count": len(scenes),
            "low_confidence_scenes": low_scenes,
        }
        if avg < 0.5:
            reasons.append(
                f"Average scene confidence is low ({avg:.3f}). "
                f"{len(low_scenes)} scene(s) below 0.5."
            )
        return round(avg, 4)

    @staticmethod
    def _score_hallucination(
        project: Any,
        dims: dict[str, Any],
        reasons: list[str],
    ) -> float:
        meta = project.hallucination_metadata or {}
        clean = meta.get("clean", True)
        fidelity = meta.get("fidelity_score", 1.0)
        issues = meta.get("hallucinations", [])
        dims["hallucination"] = {
            "score": fidelity,
            "weight": _W_HALLUCINATION,
            "clean": clean,
            "issue_count": len(issues),
        }
        if not clean:
            reasons.append(
                f"Hallucinations detected: {len(issues)} invented entities "
                f"(fidelity {fidelity:.3f})."
            )
        return fidelity

    @staticmethod
    def _score_completeness(
        project: Any,
        spec: dict[str, Any],
        dims: dict[str, Any],
        reasons: list[str],
    ) -> float:
        expected_scenes = len(spec.get("scenes", []))
        actual_images = sum(1 for p in (project.image_paths or []) if p)
        actual_audios = sum(1 for p in (project.audio_paths or []) if p)
        has_video = bool(project.final_video_path)

        if expected_scenes == 0:
            score = 0.0
        else:
            img_ratio = actual_images / expected_scenes
            aud_ratio = actual_audios / expected_scenes
            vid_ratio = 1.0 if has_video else 0.0
            score = round(
                img_ratio * 0.35 + aud_ratio * 0.35 + vid_ratio * 0.30,
                4,
            )

        dims["completeness"] = {
            "score": score,
            "weight": _W_COMPLETENESS,
            "expected_scenes": expected_scenes,
            "images": actual_images,
            "audios": actual_audios,
            "has_video": has_video,
        }

        failed = project.failed_scenes or []
        if failed:
            reasons.append(
                f"{len(failed)} scene(s) failed during generation."
            )
        if score < 1.0:
            reasons.append(
                f"Artifact completeness is {score:.0%} "
                f"(images={actual_images}/{expected_scenes}, "
                f"audios={actual_audios}/{expected_scenes}, "
                f"video={'yes' if has_video else 'no'})."
            )
        return score

    @staticmethod
    def _score_ethics(
        project: Any,
        spec: dict[str, Any],
        dims: dict[str, Any],
        reasons: list[str],
    ) -> float:
        flags = spec.get("ethical_flags", [])
        project_flags = project.ethical_flags or []
        all_flags = list(set(
            [f.get("label", str(f)) if isinstance(f, dict) else str(f) for f in flags]
            + [str(f) for f in project_flags]
        ))
        penalty = min(len(all_flags) * 0.15, 0.6)
        score = round(max(0.0, 1.0 - penalty), 4)
        dims["ethics"] = {
            "score": score,
            "weight": _W_ETHICS,
            "flags": all_flags,
        }
        if all_flags:
            reasons.append(
                f"{len(all_flags)} ethical flag(s): "
                f"{', '.join(all_flags[:5])}."
            )
        return score

    # ── 7. Video Quality (output-level) ─────────────────────────

    @staticmethod
    def _score_video_quality(
        project: Any,
        spec: dict[str, Any],
        dims: dict[str, Any],
        reasons: list[str],
        action_items: list[str],
    ) -> float:
        score = 0.0
        has_file = False
        duration_ok = False
        has_audio_stream = False
        has_video_stream = False

        video_path = None
        if project.final_video_path:
            vp = Path(project.final_video_path)
            if not vp.is_absolute():
                vp = project._project_dir() / vp
            if vp.exists():
                video_path = vp
                has_file = True
                score += 0.30

        if has_file and video_path:
            try:
                probe = subprocess.run(
                    ["ffprobe", "-v", "quiet", "-print_format", "json",
                     "-show_format", "-show_streams", str(video_path)],
                    capture_output=True, text=True, timeout=10,
                )
                if probe.returncode == 0:
                    info = json.loads(probe.stdout)
                    streams = info.get("streams", [])
                    for s in streams:
                        if s.get("codec_type") == "video":
                            has_video_stream = True
                        if s.get("codec_type") == "audio":
                            has_audio_stream = True

                    fmt = info.get("format", {})
                    actual_duration = float(fmt.get("duration", 0))

                    target = project.total_film_duration_s or project.achieved_duration_seconds
                    if target and target > 0:
                        deviation = abs(actual_duration - target) / target
                        if deviation <= 0.15:
                            duration_ok = True
                            score += 0.30
                        else:
                            reasons.append(
                                f"Video duration ({actual_duration:.1f}s) deviates "
                                f"{deviation:.0%} from target ({target:.1f}s)."
                            )
                            action_items.append(
                                "Re-render video — duration mismatch exceeds 15%."
                            )
                    else:
                        duration_ok = True
                        score += 0.20

                    if has_video_stream:
                        score += 0.20
                    else:
                        reasons.append("Video file has no video stream.")
                        action_items.append("Re-render — video stream missing.")

                    if has_audio_stream:
                        score += 0.20
                    else:
                        reasons.append("Video file has no audio stream.")
                        action_items.append("Re-render — audio stream missing.")
            except (subprocess.TimeoutExpired, FileNotFoundError, json.JSONDecodeError):
                score += 0.20
        else:
            reasons.append("Final video file (final.mp4) not found.")
            action_items.append("Run the render stage to produce final.mp4.")

        score = round(min(1.0, score), 4)
        dims["video_quality"] = {
            "score": score,
            "weight": _W_VIDEO_QUALITY,
            "has_file": has_file,
            "duration_ok": duration_ok,
            "has_video_stream": has_video_stream,
            "has_audio_stream": has_audio_stream,
        }
        return score

    # ── 8. Narration Coverage (output-level) ─────────────────────

    @staticmethod
    def _score_narration_coverage(
        transcript: str,
        spec: dict[str, Any],
        dims: dict[str, Any],
        reasons: list[str],
        action_items: list[str],
    ) -> float:
        scenes = spec.get("scenes", [])
        if not transcript or not scenes:
            dims["narration_coverage"] = {
                "score": 0.0, "weight": _W_NARRATION_COVERAGE,
                "coverage_ratio": 0.0, "tone_count": 0,
            }
            return 0.0

        tx_words = set(
            w.lower() for w in re.findall(r"[a-zA-Z]{3,}", transcript)
        )
        nar_words: set[str] = set()
        for s in scenes:
            nar = s.get("narration", "")
            nar_words.update(
                w.lower() for w in re.findall(r"[a-zA-Z]{3,}", nar)
            )

        coverage = len(nar_words & tx_words) / len(tx_words) if tx_words else 0.0

        score = 0.0
        if coverage >= 0.70:
            score += 0.60
        elif coverage >= 0.50:
            score += 0.30
        else:
            reasons.append(
                f"Low narration coverage: only {coverage:.0%} of transcript "
                f"vocabulary appears in scene narrations."
            )
            action_items.append(
                f"Increase transcript coverage — currently {coverage:.0%}, "
                f"target is >70%."
            )

        tones = set(s.get("tone", "neutral") for s in scenes)
        tone_count = len(tones)
        if tone_count >= 3:
            score += 0.40
        elif tone_count >= 2:
            score += 0.20
            reasons.append(
                f"Limited tone diversity: only {tone_count} distinct tone(s)."
            )
        else:
            reasons.append(
                "Monotone film: all scenes share the same tone."
            )
            action_items.append(
                "Add tone variety — monotone films feel flat."
            )

        score = round(min(1.0, score), 4)
        dims["narration_coverage"] = {
            "score": score,
            "weight": _W_NARRATION_COVERAGE,
            "coverage_ratio": round(coverage, 3),
            "tone_count": tone_count,
        }
        return score

    # ── Hybrid film quality assessment ────────────────────────────

    def review_hybrid(
        self,
        *,
        transcript: str,
        spec: dict[str, Any],
        project: Any,
    ) -> dict[str, Any]:
        """Hybrid-specific quality assessment.

        Evaluates visual coherence, audio continuity, narrative flow,
        emotional impact, and duration appropriateness for hybrid films.
        """
        base_result = self.review(
            transcript=transcript, spec=spec, project=project,
        )

        scenes = spec.get("scenes", [])
        if not scenes:
            base_result["publish_readiness_hybrid"] = 0.0
            return base_result

        visual = self._score_visual_coherence(scenes)
        audio = self._score_audio_continuity(scenes)
        narrative = self._score_narrative_flow(scenes)
        emotional = self._score_emotional_impact(scenes)
        duration = self._score_duration_appropriateness(scenes, transcript)

        hybrid_score = round(
            visual * 0.20
            + audio * 0.20
            + narrative * 0.25
            + emotional * 0.20
            + duration * 0.15,
            4,
        )

        if hybrid_score >= 0.75:
            hybrid_rec = "PUBLISH_READY"
        elif hybrid_score >= 0.50:
            hybrid_rec = "REVIEW_REQUIRED"
        else:
            hybrid_rec = "REJECT"

        base_result["publish_readiness_hybrid"] = hybrid_score
        base_result["hybrid_recommendation"] = hybrid_rec
        base_result["hybrid_dimensions"] = {
            "visual_coherence": round(visual, 4),
            "audio_continuity": round(audio, 4),
            "narrative_flow": round(narrative, 4),
            "emotional_impact": round(emotional, 4),
            "duration_appropriateness": round(duration, 4),
        }

        logger.info(
            "MetaReview (hybrid): readiness=%.4f → %s",
            hybrid_score, hybrid_rec,
        )

        return base_result

    @staticmethod
    def _score_visual_coherence(scenes: list[dict[str, Any]]) -> float:
        """Do animated scenes maintain consistent visual style?"""
        types = [s.get("scene_type", "talking_head") for s in scenes]
        if not any(t in ("animated", "composite") for t in types):
            return 1.0

        score = 0.8
        prev_type = None
        abrupt_changes = 0
        for t in types:
            if prev_type and prev_type != t:
                abrupt_changes += 1
            prev_type = t

        if abrupt_changes > len(types) * 0.7:
            score -= 0.2
        return max(0.0, min(1.0, score))

    @staticmethod
    def _score_audio_continuity(scenes: list[dict[str, Any]]) -> float:
        """Does audio flow naturally across scene type transitions?"""
        score = 0.9
        for i in range(1, len(scenes)):
            prev_type = scenes[i - 1].get("scene_type", "talking_head")
            curr_type = scenes[i].get("scene_type", "talking_head")
            if prev_type != curr_type:
                tp = scenes[i].get("tone_parameters", {})
                if not tp.get("transition_mood"):
                    score -= 0.05
        return max(0.0, min(1.0, score))

    @staticmethod
    def _score_narrative_flow(scenes: list[dict[str, Any]]) -> float:
        """Does the story make sense across scene type changes?"""
        score = 0.8
        for scene in scenes:
            scene_type = scene.get("scene_type", "talking_head")
            narration = scene.get("narration", "")
            if scene_type == "animated" and not narration:
                score -= 0.1
            if scene_type == "photo" and len(narration.split()) > 30:
                score -= 0.05
        return max(0.0, min(1.0, score))

    @staticmethod
    def _score_emotional_impact(scenes: list[dict[str, Any]]) -> float:
        """Are emotional peaks shown as talking_head?"""
        score = 0.7
        intensity_map = {
            "despair": 0.9, "grief": 0.8, "fear": 0.75, "loss": 0.7,
            "confusion": 0.5, "survival": 0.55, "resilience": 0.6,
            "reflection": 0.4, "neutral": 0.3,
        }

        if not scenes:
            return score

        intensities = [
            intensity_map.get(s.get("tone", "neutral"), 0.3) for s in scenes
        ]
        peak_idx = max(range(len(scenes)), key=lambda i: intensities[i])
        peak_type = scenes[peak_idx].get("scene_type", "talking_head")

        if peak_type in ("talking_head", "composite"):
            score += 0.3
        else:
            score += 0.1

        return max(0.0, min(1.0, score))

    @staticmethod
    def _score_duration_appropriateness(
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> float:
        """Is the hybrid film an appropriate length?"""
        total_dur = sum(s.get("duration", 0) for s in scenes)
        tx_words = len(transcript.split())
        tx_duration_est = (tx_words / 150.0) * 60.0

        if tx_duration_est == 0:
            return 0.5

        ratio = total_dur / tx_duration_est
        if 0.25 <= ratio <= 0.50:
            return 1.0
        if 0.15 <= ratio <= 0.60:
            return 0.7
        return 0.4

    # ── Recommendation logic ──────────────────────────────────────

    @staticmethod
    def _recommend(
        confidence: float,
        reasons: list[str],
    ) -> str:
        if confidence < 0.3:
            return "REJECT"
        if confidence < settings.meta_review_min_confidence:
            return "REVIEW_REQUIRED"
        return "PUBLISH"

    # ── Trend tracking ────────────────────────────────────────────

    @staticmethod
    def _check_trend(project: Any) -> dict[str, Any] | None:
        """Compare with previous meta_review.json if it exists."""
        try:
            review_path = project._project_dir() / "meta_review.json"
            if not review_path.exists():
                return None
            previous = json.loads(review_path.read_text(encoding="utf-8"))
            prev_confidence = previous.get("final_confidence", 0.0)
            prev_recommendation = previous.get("publish_recommendation", "UNKNOWN")
            prev_dims = previous.get("dimensions", {})

            dim_trends: dict[str, dict[str, float]] = {}
            for name, info in prev_dims.items():
                dim_trends[name] = {"previous": info.get("score", 0.0)}

            return {
                "previous_confidence": prev_confidence,
                "previous_recommendation": prev_recommendation,
                "dimension_scores": dim_trends,
                "previous_reviewed_at": previous.get("reviewed_at"),
            }
        except Exception:
            return None

    # ── Summary builder ───────────────────────────────────────────

    @staticmethod
    def _build_summary(
        confidence: float,
        recommendation: str,
        dimensions: dict[str, Any],
        reasons: list[str],
        action_items: list[str],
        fidelity_score: float,
        hal_score: float,
        project: Any,
        trend: dict[str, Any] | None,
    ) -> str:
        lines: list[str] = []
        lines.append(
            f"MetaAgent Review — confidence {confidence:.4f} → {recommendation}"
        )
        lines.append("")

        if recommendation == "PUBLISH":
            lines.append("═══ QUALITY CERTIFICATE ═══")
            lines.append(
                "This testimony film meets archival quality standards."
            )
            lines.append(f"  Narration fidelity: {fidelity_score:.3f}.")
            if hal_score >= 0.95:
                lines.append("  No hallucinations detected.")
            else:
                lines.append(f"  Hallucination score: {hal_score:.3f}.")
            consent = getattr(project, "consent_granted", None)
            if consent:
                lines.append("  Consent verified.")
            watermark = getattr(project, "watermark", None)
            if watermark:
                lines.append("  Watermark embedded.")
            lines.append("═══════════════════════════")
            lines.append("")

        elif recommendation == "REVIEW_REQUIRED":
            lines.append("── HUMAN REVIEW NEEDED ──")
            lines.append("The following items require human attention:")
            for i, item in enumerate(action_items, 1):
                lines.append(f"  {i}. {item}")
            if not action_items and reasons:
                for i, r in enumerate(reasons, 1):
                    lines.append(f"  {i}. {r}")
            lines.append("")

        elif recommendation == "REJECT":
            lines.append("── REJECTED ──")
            reject_reasons = [
                r for r in reasons
                if any(kw in r.lower() for kw in
                       ["critically", "no scenes", "hallucination", "ethical"])
            ]
            if reject_reasons:
                lines.append("Fundamental issue(s) preventing publication:")
                for r in reject_reasons:
                    lines.append(f"  • {r}")
            else:
                lines.append(
                    f"Confidence ({confidence:.4f}) is below reject "
                    f"threshold (0.30). Multiple quality dimensions failed."
                )
            lines.append("")

        lines.append("Dimension Breakdown:")
        for name, info in dimensions.items():
            lines.append(
                f"  {name:22s}  score={info['score']:.4f}  "
                f"weight={info['weight']:.2f}"
            )

        if trend:
            prev = trend["previous_confidence"]
            delta = confidence - prev
            direction = "improved" if delta > 0 else "regressed" if delta < 0 else "unchanged"
            lines.append("")
            lines.append(
                f"Trend: confidence {direction} from "
                f"{prev:.4f} → {confidence:.4f} "
                f"({'+' if delta >= 0 else ''}{delta:.4f}) "
                f"since last review."
            )
            for name, scores in trend.get("dimension_scores", {}).items():
                current = dimensions.get(name, {}).get("score", 0.0)
                prev_score = scores.get("previous", 0.0)
                d = current - prev_score
                if abs(d) >= 0.01:
                    lines.append(
                        f"  {name}: {prev_score:.3f} → {current:.3f} "
                        f"({'+' if d >= 0 else ''}{d:.3f})"
                    )

        if reasons:
            lines.append("")
            lines.append("Concerns:")
            for i, r in enumerate(reasons, 1):
                lines.append(f"  {i}. {r}")
        else:
            lines.append("")
            lines.append("No concerns identified.")

        return "\n".join(lines)

    # ── Persistence ───────────────────────────────────────────────

    @staticmethod
    def _save(result: dict[str, Any], project: Any) -> Path:
        project_dir = project._project_dir()
        project_dir.mkdir(parents=True, exist_ok=True)
        path = project_dir / "meta_review.json"
        path.write_text(
            json.dumps(result, indent=2, default=str),
            encoding="utf-8",
        )
        logger.info("MetaReview saved to %s", path)
        return path
