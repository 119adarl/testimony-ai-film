"""
FilmSpec Composer (Full Strict Mode) — assembles a schema-compliant
FilmSpec JSON from all upstream agent outputs.

This is the final assembly step.  It takes structured scenes, tone
labels, visual concepts, narration text, duration planning, and
character descriptors and produces a single FilmSpec dict that passes
``validate_film_spec`` with zero errors.

Intelligent curation:
  - **Scene merging** — redundant/similar scenes are merged rather
    than truncated when count exceeds 14.
  - **Opening/closing enforcement** — first scene must have a hook,
    last scene must be reflective/resolution.
  - **Pacing enforcement** — no 3+ consecutive same-tone scenes,
    breathing room after high-intensity scenes.
  - **Title generation** — extracts compelling first-person quotes.

Usage::

    from app.agents.filmspec_composer import FilmSpecComposer

    composer = FilmSpecComposer()
    filmspec = composer.compose(
        scene_structure=scene_structure,
        narration_scripts=narration_scripts,
        duration_plan=duration_plan,
        visual_plan=visual_plan,
        tone_labels=tone_labels,
        character_descriptors=character_descriptors,
        metadata=metadata,
    )
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

_VALID_TONES = frozenset({
    "grief", "fear", "despair", "confusion", "survival",
    "resilience", "reflection", "loss", "neutral",
})

_VALID_SCENE_TYPES = frozenset({
    "talking_head", "animated", "composite", "photo",
})

_VALID_TRANSITION_TYPES = frozenset({
    "fade", "fadeblack", "dissolve", "cut",
})

_DEFAULT_TONE = "neutral"
_MAX_NARRATION_LEN = 2000
_MAX_VISUAL_PROMPT_LEN = 2000


class FilmSpecComposerError(Exception):
    """Raised when composition cannot produce a valid FilmSpec."""


class FilmSpecComposer:
    """Assembles a full FilmSpec from structured upstream outputs."""

    def compose(
        self,
        *,
        scene_structure: dict[str, Any] | None = None,
        narration_scripts: dict[str, Any] | None = None,
        duration_plan: dict[str, Any] | None = None,
        visual_plan: dict[str, Any] | None = None,
        tone_labels: list[dict[str, Any]] | None = None,
        character_descriptors: dict[str, Any] | None = None,
        style_profile: dict[str, Any] | None = None,
        tone_parameters_map: dict[str, dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compose a complete FilmSpec dict.

        Args:
            scene_structure:     Output of ``SceneStructurer.segment()``.
            narration_scripts:   Output of ``NarrationComposer.compose()``.
            duration_plan:       Output of ``DurationPlanner.plan()``.
            visual_plan:         Output of ``VisualPlanner.plan()``.
            tone_labels:         List of ``{scene_id, dominant_tone, ...}``.
            character_descriptors: Output of ``CharacterDescriptorStabilizer``.
            style_profile:       Output of ``StyleArchitect.extract()``.
            tone_parameters_map: ``{scene_id: tone_parameters_dict}``.
            metadata:            Dict with ``speaker_name``, ``source_archive``,
                                 ``year_recorded``, ``language``,
                                 ``consent_granted``, ``prompt_hash``, etc.

        Returns:
            A dict that passes ``validate_film_spec()`` with zero errors.
        """
        meta = metadata or {}
        scenes_raw = (scene_structure or {}).get("scenes", [])
        narrations = self._index_by_id(
            (narration_scripts or {}).get("narrations", []),
        )
        durations = self._index_by_id(
            (duration_plan or {}).get("durations", []),
        )
        visuals = self._index_by_id(
            (visual_plan or {}).get("visual_plans", []),
        )
        tones = self._index_by_id(tone_labels or [])
        tp_map = tone_parameters_map or {}

        composed_scenes: list[dict[str, Any]] = []
        for idx, raw in enumerate(scenes_raw):
            scene_id = f"scene_{idx + 1:02d}"
            sid_key = raw.get("scene_id", scene_id)

            scene = self._compose_scene(
                index=idx,
                scene_id=scene_id,
                raw=raw,
                narration=narrations.get(sid_key),
                duration=durations.get(sid_key),
                visual=visuals.get(sid_key),
                tone_info=tones.get(sid_key),
                tone_params=tp_map.get(sid_key),
            )
            composed_scenes.append(scene)

        if not composed_scenes:
            raise FilmSpecComposerError(
                "No scenes to compose — scene_structure is empty or missing"
            )

        composed_scenes = self.curate_scenes(composed_scenes)

        filmspec = self._build_envelope(composed_scenes, meta)

        if character_descriptors:
            cd = self._build_character_descriptor(character_descriptors)
            if cd:
                filmspec["character_descriptor"] = cd

        if style_profile:
            sp = self._build_style_profile(style_profile)
            if sp:
                filmspec["style_profile"] = sp

        logger.info(
            "FilmSpecComposer: %d scenes assembled, version=%s",
            len(composed_scenes), filmspec["version"],
        )

        return filmspec

    def compose_from_spec(
        self,
        *,
        spec: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Re-compose a FilmSpec from an existing (mutated) spec dict.

        Useful when upstream agents have already mutated the spec's
        scenes in-place and we need to produce a clean, schema-
        compliant output.
        """
        meta = metadata or {}
        scenes = spec.get("scenes", [])

        composed_scenes: list[dict[str, Any]] = []
        for idx, scene in enumerate(scenes):
            scene_id = f"scene_{idx + 1:02d}"
            composed_scenes.append(self._normalise_scene(idx, scene_id, scene))

        if not composed_scenes:
            raise FilmSpecComposerError(
                "No scenes in spec — cannot compose"
            )

        composed_scenes = self.curate_scenes(composed_scenes)

        meta.setdefault("speaker_name", spec.get("speaker_name", "Unknown"))
        meta.setdefault("source_archive", spec.get("source_archive", "unknown"))
        meta.setdefault("year_recorded", spec.get("year_recorded", 2000))
        meta.setdefault("language", spec.get("language", "en"))
        meta.setdefault(
            "consent_granted",
            (spec.get("consent") or {}).get("rights_granted", False),
        )
        meta.setdefault("prompt_hash", spec.get("prompt_hash"))
        meta.setdefault("style_profile_id", spec.get("style_profile_id"))
        meta.setdefault("title", spec.get("title"))
        meta.setdefault("summary", spec.get("summary"))
        meta.setdefault("total_duration_seconds",
                        spec.get("total_duration_seconds"))

        filmspec = self._build_envelope(composed_scenes, meta)

        if spec.get("character_descriptor"):
            filmspec["character_descriptor"] = spec["character_descriptor"]
        if spec.get("style_profile"):
            filmspec["style_profile"] = spec["style_profile"]
        if spec.get("style_guide"):
            filmspec["style_guide"] = spec["style_guide"]
        if spec.get("visual_consistency"):
            filmspec["visual_consistency"] = spec["visual_consistency"]
        if spec.get("ethical_flags"):
            filmspec["ethical_flags"] = spec["ethical_flags"]
        if spec.get("regeneration_history"):
            filmspec["regeneration_history"] = spec["regeneration_history"]
        if spec.get("hybrid_metadata"):
            filmspec["hybrid_metadata"] = spec["hybrid_metadata"]
        if spec.get("character_lock"):
            filmspec["character_lock"] = spec["character_lock"]

        return filmspec

    # ── Scene composition ─────────────────────────────────────────

    def _compose_scene(
        self,
        *,
        index: int,
        scene_id: str,
        raw: dict[str, Any],
        narration: dict[str, Any] | None,
        duration: dict[str, Any] | None,
        visual: dict[str, Any] | None,
        tone_info: dict[str, Any] | None,
        tone_params: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Compose a single scene from upstream agent outputs."""
        nar_text = ""
        if narration:
            nar_text = narration.get("narration_text", "")
        if not nar_text:
            nar_text = raw.get("narration", raw.get("scene_summary", ""))
        nar_text = self._clamp_str(nar_text, _MAX_NARRATION_LEN)
        if not nar_text:
            nar_text = f"Scene {index + 1}"

        visual_prompt = ""
        if visual:
            visual_prompt = visual.get("visual_concept", "")
        if not visual_prompt:
            visual_prompt = raw.get("visual_prompt", "")
        visual_prompt = self._clamp_str(visual_prompt, _MAX_VISUAL_PROMPT_LEN)
        if not visual_prompt:
            visual_prompt = f"Scene {index + 1} visual"

        tone = _DEFAULT_TONE
        if tone_info:
            t = tone_info.get("dominant_tone", "")
            if t in _VALID_TONES:
                tone = t
        if tone == _DEFAULT_TONE:
            t = raw.get("dominant_tone", raw.get("tone", ""))
            if t in _VALID_TONES:
                tone = t

        dur = 10.0
        if duration:
            dur = duration.get("estimated_duration_seconds", 10.0)
        elif raw.get("duration"):
            dur = raw["duration"]
        dur = max(0.1, min(600.0, float(dur)))

        confidence = 0.0
        if tone_info and "tone_confidence_score" in tone_info:
            confidence = tone_info["tone_confidence_score"]
        confidence = max(0.0, min(1.0, float(confidence)))

        scene_type = raw.get("scene_type", "animated")
        if scene_type not in _VALID_SCENE_TYPES:
            scene_type = "animated"

        head_ratio = raw.get("head_ratio", 0.40)
        try:
            head_ratio = max(0.0, min(1.0, float(head_ratio)))
        except (TypeError, ValueError):
            head_ratio = 0.40

        transition_type = raw.get("transition_type", "fade")
        if transition_type not in _VALID_TRANSITION_TYPES:
            transition_type = "fade"

        scene: dict[str, Any] = {
            "index": index,
            "id": scene_id,
            "narration": nar_text,
            "visual_prompt": visual_prompt,
            "tone": tone,
            "duration": round(dur, 2),
            "confidence": round(confidence, 3),
            "image_uri": f"output/{scene_id}.png",
            "audio_uri": f"output/{scene_id}.wav",
            "qa_status": "pending",
            "scene_type": scene_type,
            "head_ratio": round(head_ratio, 2),
            "transition_type": transition_type,
        }

        if raw.get("original_footage_start_s") is not None:
            scene["original_footage_start_s"] = round(float(raw["original_footage_start_s"]), 3)
        if raw.get("original_footage_end_s") is not None:
            scene["original_footage_end_s"] = round(float(raw["original_footage_end_s"]), 3)
        if raw.get("photo_frame_path"):
            scene["photo_frame_path"] = raw["photo_frame_path"]

        if visual and visual.get("visual_concept"):
            compiled = visual_prompt
            if len(compiled) <= 4000:
                scene["visual_prompt_compiled"] = compiled

        if tone_params:
            scene["tone_parameters"] = tone_params

        return scene

    def _normalise_scene(
        self,
        index: int,
        scene_id: str,
        scene: dict[str, Any],
    ) -> dict[str, Any]:
        """Normalise an existing scene dict to strict schema compliance."""
        narration = self._clamp_str(
            scene.get("narration", f"Scene {index + 1}"),
            _MAX_NARRATION_LEN,
        ) or f"Scene {index + 1}"

        visual_prompt = self._clamp_str(
            scene.get("visual_prompt", f"Scene {index + 1} visual"),
            _MAX_VISUAL_PROMPT_LEN,
        ) or f"Scene {index + 1} visual"

        tone = scene.get("tone", _DEFAULT_TONE)
        if tone not in _VALID_TONES:
            tone = _DEFAULT_TONE

        dur = max(0.1, min(600.0, float(scene.get("duration", 10.0))))
        conf = max(0.0, min(1.0, float(scene.get("confidence", 0.0))))

        scene_type = scene.get("scene_type", "animated")
        if scene_type not in _VALID_SCENE_TYPES:
            scene_type = "animated"

        head_ratio = scene.get("head_ratio", 0.40)
        try:
            head_ratio = max(0.0, min(1.0, float(head_ratio)))
        except (TypeError, ValueError):
            head_ratio = 0.40

        transition_type = scene.get("transition_type", "fade")
        if transition_type not in _VALID_TRANSITION_TYPES:
            transition_type = "fade"

        result: dict[str, Any] = {
            "index": index,
            "id": scene_id,
            "narration": narration,
            "visual_prompt": visual_prompt,
            "tone": tone,
            "duration": round(dur, 2),
            "confidence": round(conf, 3),
            "image_uri": scene.get("image_uri", f"output/{scene_id}.png"),
            "audio_uri": scene.get("audio_uri", f"output/{scene_id}.wav"),
            "qa_status": scene.get("qa_status", "pending"),
            "scene_type": scene_type,
            "head_ratio": round(head_ratio, 2),
            "transition_type": transition_type,
        }

        vpc = scene.get("visual_prompt_compiled")
        if vpc and len(vpc) <= 4000:
            result["visual_prompt_compiled"] = vpc

        tp = scene.get("tone_parameters")
        if isinstance(tp, dict) and "speech_rate" in tp:
            result["tone_parameters"] = tp

        st = scene.get("start_time")
        if isinstance(st, (int, float)):
            result["start_time"] = round(float(st), 3)

        et = scene.get("end_time")
        if isinstance(et, (int, float)):
            result["end_time"] = round(float(et), 3)

        if scene.get("original_footage_start_s") is not None:
            result["original_footage_start_s"] = round(float(scene["original_footage_start_s"]), 3)
        if scene.get("original_footage_end_s") is not None:
            result["original_footage_end_s"] = round(float(scene["original_footage_end_s"]), 3)
        if scene.get("photo_frame_path"):
            result["photo_frame_path"] = scene["photo_frame_path"]
        if scene.get("video_clip_path"):
            result["video_clip_path"] = scene["video_clip_path"]

        return result

    # ── Envelope ──────────────────────────────────────────────────

    @staticmethod
    def _build_envelope(
        scenes: list[dict[str, Any]],
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        """Build the top-level FilmSpec wrapper."""
        consent_granted = bool(meta.get("consent_granted", False))
        consent: dict[str, Any] = {"rights_granted": consent_granted}
        license_val = meta.get("license")
        if license_val:
            consent["license"] = license_val
        terms = meta.get("terms")
        if terms:
            consent["terms"] = terms

        prompt_hash = meta.get("prompt_hash")
        if prompt_hash and not isinstance(prompt_hash, str):
            prompt_hash = None
        if prompt_hash and len(prompt_hash) != 64:
            prompt_hash = None

        return {
            "version": meta.get("version", "v1"),
            "created_at": meta.get(
                "created_at", datetime.now(timezone.utc).isoformat(),
            ),
            "updated_at": meta.get("updated_at"),
            "source_archive": meta.get("source_archive", "unknown"),
            "archive_record_id": meta.get("archive_record_id"),
            "speaker_name": meta.get("speaker_name", "Unknown"),
            "year_recorded": int(meta.get("year_recorded", 2000)),
            "language": meta.get("language", "en"),
            "style_profile_id": meta.get("style_profile_id"),
            "prompt_hash": prompt_hash,
            "consent": consent,
            "ethical_flags": meta.get("ethical_flags", []),
            "qa_status": meta.get("qa_status", "draft"),
            "title": meta.get("title"),
            "summary": meta.get("summary"),
            "total_duration_seconds": meta.get("total_duration_seconds"),
            "scenes": scenes,
            "regeneration_history": meta.get("regeneration_history", []),
        }

    # ── Character descriptor ──────────────────────────────────────

    @staticmethod
    def _build_character_descriptor(
        cd_result: dict[str, Any],
    ) -> dict[str, str] | None:
        """Build a schema-compliant character_descriptor from stabilizer output."""
        characters = cd_result.get("characters", [])
        if not characters:
            return None

        primary = characters[0]
        desc = primary.get("descriptor", {})

        silhouette = desc.get("physical") or "single figure"
        clothing = desc.get("clothing") or "period clothing, muted tones"
        age = desc.get("age") or "unspecified age"
        lighting = "soft diffused side-lighting, warm shadows"

        return {
            "silhouette": silhouette,
            "clothing": clothing,
            "age": age,
            "lighting_style": lighting,
        }

    # ── Style profile ─────────────────────────────────────────────

    @staticmethod
    def _build_style_profile(
        sp: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Pass through a style profile, ensuring required fields."""
        required = [
            "color_palette", "lighting_model", "character_descriptor",
            "silhouette_rules", "symbolism_limits",
        ]
        if not all(sp.get(k) for k in required):
            return None
        return sp

    # ── Scene curation ──────────────────────────────────────────

    def curate_scenes(
        self,
        scenes: list[dict[str, Any]],
        *,
        max_scenes: int = 14,
        transcript: str = "",
    ) -> list[dict[str, Any]]:
        """Intelligently curate scenes: merge, enforce opening/closing, fix pacing.

        This is the master curation pipeline that applies all quality
        enforcement in sequence.
        """
        result = list(scenes)

        if len(result) > max_scenes:
            result = self._merge_redundant_scenes(result, max_scenes)

        result = self._enforce_opening(result)
        result = self._enforce_closing(result)
        result = self._enforce_pacing(result)

        for i, scene in enumerate(result):
            scene["index"] = i
            scene["id"] = f"scene_{i + 1:02d}"

        return result

    def _merge_redundant_scenes(
        self,
        scenes: list[dict[str, Any]],
        target: int,
    ) -> list[dict[str, Any]]:
        """Merge similar/redundant scenes to reach target count."""
        result = list(scenes)

        while len(result) > target:
            best_pair = -1
            best_score = -1.0

            for i in range(len(result) - 1):
                score = self._merge_affinity(result[i], result[i + 1])
                if score > best_score:
                    best_score = score
                    best_pair = i

            if best_pair < 0:
                break

            merged = self._merge_two_scenes(result[best_pair], result[best_pair + 1])
            result = result[:best_pair] + [merged] + result[best_pair + 2:]
            logger.debug(
                "Merged scenes at position %d (affinity=%.2f), now %d scenes",
                best_pair, best_score, len(result),
            )

        return result

    @staticmethod
    def _merge_affinity(a: dict, b: dict) -> float:
        """Score how suitable two adjacent scenes are for merging (higher = better)."""
        score = 0.0

        if a.get("tone") == b.get("tone"):
            score += 0.4

        narr_a = set(re.findall(r"[a-z]+", a.get("narration", "").lower()))
        narr_b = set(re.findall(r"[a-z]+", b.get("narration", "").lower()))
        if narr_a and narr_b:
            overlap = len(narr_a & narr_b) / max(len(narr_a | narr_b), 1)
            score += overlap * 0.4

        wc_a = len(a.get("narration", "").split())
        wc_b = len(b.get("narration", "").split())
        if wc_a < 30 or wc_b < 30:
            score += 0.2

        return score

    @staticmethod
    def _merge_two_scenes(a: dict, b: dict) -> dict:
        """Merge two scenes, combining narration and picking stronger tone."""
        combined_narration = a.get("narration", "") + " " + b.get("narration", "")

        _TONE_STRENGTH = {
            "despair": 0.9, "fear": 0.85, "grief": 0.75, "loss": 0.6,
            "survival": 0.65, "confusion": 0.5, "resilience": 0.55,
            "reflection": 0.4, "neutral": 0.2,
        }
        tone_a = _TONE_STRENGTH.get(a.get("tone", "neutral"), 0.2)
        tone_b = _TONE_STRENGTH.get(b.get("tone", "neutral"), 0.2)
        stronger_tone = a.get("tone", "neutral") if tone_a >= tone_b else b.get("tone", "neutral")

        merged = dict(a)
        merged["narration"] = combined_narration.strip()
        merged["tone"] = stronger_tone
        merged["duration"] = a.get("duration", 10) + b.get("duration", 10)
        merged["visual_prompt"] = a.get("visual_prompt", "")

        if b.get("end_time") is not None:
            merged["end_time"] = b["end_time"]

        return merged

    def _enforce_opening(self, scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Ensure the first scene has a strong hook."""
        if len(scenes) < 3:
            return scenes

        _HOOK_WORDS = re.compile(
            r"\b(I remember|the first time|that day|everything changed|"
            r"never forget|still hear|still see|haunts|the last time|"
            r"hell|death|killed|murdered|couldn't believe|"
            r"this is a photo|my name is)\b",
            re.IGNORECASE,
        )

        def _hook_strength(scene: dict) -> int:
            narr = scene.get("narration", "")
            return len(_HOOK_WORDS.findall(narr))

        first_strength = _hook_strength(scenes[0])

        if first_strength >= 2:
            return scenes

        first_third = len(scenes) // 3
        best_idx = 0
        best_score = first_strength
        for i in range(1, max(first_third, 2)):
            s = _hook_strength(scenes[i])
            if s > best_score:
                best_score = s
                best_idx = i

        if best_idx > 0 and best_score > first_strength:
            logger.info(
                "Swapping opening: scene 0 (hook=%d) with scene %d (hook=%d)",
                first_strength, best_idx, best_score,
            )
            scenes[0], scenes[best_idx] = scenes[best_idx], scenes[0]

        return scenes

    def _enforce_closing(self, scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Ensure the last scene has a reflective/resolution tone."""
        if len(scenes) < 3:
            return scenes

        _RESOLUTION_TONES = {"reflection", "resilience", "survival"}
        last_tone = scenes[-1].get("tone", "neutral")

        if last_tone in _RESOLUTION_TONES:
            return scenes

        for i in range(len(scenes) - 2, max(len(scenes) // 2, 0) - 1, -1):
            if scenes[i].get("tone") in _RESOLUTION_TONES:
                logger.info(
                    "Swapping closing: scene %d (tone=%s) with scene %d (tone=%s)",
                    len(scenes) - 1, last_tone, i, scenes[i].get("tone"),
                )
                scenes[-1], scenes[i] = scenes[i], scenes[-1]
                return scenes

        return scenes

    def _enforce_pacing(self, scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Fix pacing: break tone runs, add breathing room."""
        if len(scenes) < 4:
            return scenes

        _HIGH_INTENSITY = {"despair", "fear", "grief"}

        for i in range(2, len(scenes)):
            if (scenes[i].get("tone") == scenes[i - 1].get("tone") ==
                    scenes[i - 2].get("tone") and
                    scenes[i].get("tone") != "neutral"):
                best_swap = None
                for j in range(i + 1, min(i + 4, len(scenes))):
                    if scenes[j].get("tone") != scenes[i].get("tone"):
                        best_swap = j
                        break
                if best_swap is not None:
                    logger.debug(
                        "Breaking tone run at %d: swapping with %d",
                        i, best_swap,
                    )
                    scenes[i], scenes[best_swap] = scenes[best_swap], scenes[i]

        for i in range(len(scenes) - 1):
            if scenes[i].get("tone") in _HIGH_INTENSITY:
                current_pause = scenes[i].get("pause_after_seconds", 0)
                if current_pause < 1.0:
                    scenes[i]["pause_after_seconds"] = 1.5

        n = len(scenes)
        third = max(n // 3, 1)
        _INTENSITY_MAP = {
            "despair": 1.0, "fear": 0.85, "grief": 0.75, "loss": 0.6,
            "survival": 0.65, "confusion": 0.5, "resilience": 0.55,
            "reflection": 0.4, "neutral": 0.2,
        }

        def _avg_intensity(sc_list: list[dict]) -> float:
            if not sc_list:
                return 0.0
            return sum(
                _INTENSITY_MAP.get(s.get("tone", "neutral"), 0.3) for s in sc_list
            ) / len(sc_list)

        first_int = _avg_intensity(scenes[:third])
        mid_int = _avg_intensity(scenes[third:2 * third])
        last_int = _avg_intensity(scenes[2 * third:])

        if mid_int < first_int or mid_int < last_int:
            logger.info(
                "Mid-section intensity (%.2f) lower than first (%.2f) or "
                "last (%.2f) — consider restructuring",
                mid_int, first_int, last_int,
            )

        return scenes

    # ── Title generation ─────────────────────────────────────────

    @staticmethod
    def generate_title(spec: dict[str, Any], transcript: str) -> str:
        """Extract a compelling title from the testimony.

        Strategy:
          - Find first-person declarations with emotional weight
          - Prefer direct quotes under 8 words
          - Fall back to speaker name + "Testimony"
        """
        _TITLE_PATTERNS = re.compile(
            r"(I(?:'m| am) (?:a |not |still )[\w\s]{3,30}[.!]|"
            r"they (?:couldn't|could not|didn't|did not|never) [\w\s]{3,30}[.!]|"
            r"I (?:never|always|still|will never) [\w\s]{3,30}[.!]|"
            r"we (?:managed|survived|never) [\w\s]{3,30}[.!])",
            re.IGNORECASE,
        )

        _POWER_WORDS = re.compile(
            r"\b(soul|integrity|victim|survivor|human|remember|"
            r"never forget|courage|hope|believe|free|alive|"
            r"couldn't|never made|didn't succeed)\b",
            re.IGNORECASE,
        )

        candidates: list[tuple[str, int]] = []

        sentences = re.split(r'[.!?]+', transcript)
        for sent in sentences:
            sent = sent.strip()
            if not sent or len(sent.split()) > 12:
                continue

            power_hits = len(_POWER_WORDS.findall(sent))
            if power_hits == 0:
                continue

            is_first_person = bool(re.match(r"^(I |they |we )", sent, re.IGNORECASE))
            score = power_hits * 2 + (3 if is_first_person else 0)

            if len(sent.split()) <= 8:
                score += 2

            candidates.append((sent, score))

        for match in _TITLE_PATTERNS.finditer(transcript):
            phrase = match.group(0).rstrip(".!? ")
            power_hits = len(_POWER_WORDS.findall(phrase))
            candidates.append((phrase, power_hits * 2 + 3))

        if candidates:
            candidates.sort(key=lambda x: x[1], reverse=True)
            best = candidates[0][0].strip().rstrip(".!? ")
            words = best.split()
            if len(words) > 8:
                best = " ".join(words[:8])
            return best

        speaker = spec.get("speaker_name", "")
        if speaker and speaker not in ("Unknown", "Unknown Speaker"):
            return f"{speaker}'s Testimony"
        return "Testimony"

    # ── Helpers ───────────────────────────────────────────────────

    @staticmethod
    def _index_by_id(
        items: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Index a list of dicts by ``scene_id``."""
        result: dict[str, dict[str, Any]] = {}
        for item in items:
            sid = item.get("scene_id", item.get("id"))
            if sid:
                result[sid] = item
        return result

    @staticmethod
    def _clamp_str(value: str, max_len: int) -> str:
        """Truncate a string to max_len if needed."""
        if not value:
            return ""
        if len(value) > max_len:
            return value[:max_len - 3] + "..."
        return value

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(filmspec: dict[str, Any]) -> list[str]:
        """Validate composed FilmSpec structure and quality. Returns issues (empty = ok)."""
        issues: list[str] = []

        for field in ("version", "created_at", "source_archive",
                       "speaker_name", "year_recorded", "language",
                       "consent", "qa_status", "scenes"):
            if field not in filmspec:
                issues.append(f"MISSING_FIELD: required top-level '{field}'")

        version = filmspec.get("version", "")
        if not isinstance(version, str) or not version.startswith("v"):
            issues.append(f"BAD_VERSION: '{version}' does not match ^v[0-9]+$")

        consent = filmspec.get("consent", {})
        if not isinstance(consent, dict) or "rights_granted" not in consent:
            issues.append("MISSING_CONSENT: consent.rights_granted required")

        scenes = filmspec.get("scenes", [])
        if not scenes:
            issues.append("NO_SCENES: FilmSpec has zero scenes")

        seen_ids: set[str] = set()
        seen_narrations: list[tuple[int, str]] = []

        for i, scene in enumerate(scenes):
            sid = scene.get("id", "")
            expected = f"scene_{i + 1:02d}"
            if sid != expected:
                issues.append(
                    f"BAD_SCENE_ID: scene[{i}] id='{sid}' expected '{expected}'"
                )
            if sid in seen_ids:
                issues.append(f"DUPLICATE_ID: '{sid}' appears more than once")
            seen_ids.add(sid)

            if scene.get("index") != i:
                issues.append(
                    f"BAD_INDEX: scene[{i}] index={scene.get('index')} "
                    f"expected {i}"
                )

            for req in ("narration", "visual_prompt", "tone", "duration",
                         "confidence", "image_uri", "audio_uri"):
                if req not in scene:
                    issues.append(
                        f"MISSING_SCENE_FIELD: {sid} missing '{req}'"
                    )

            narration = scene.get("narration", "")
            if not narration or narration.startswith("Scene "):
                issues.append(f"EMPTY_NARRATION: {sid} has no real narration text")

            vp = scene.get("visual_prompt", "")
            if not vp or vp.endswith("visual"):
                issues.append(f"EMPTY_VISUAL: {sid} has no real visual_prompt")

            tone = scene.get("tone", "")
            if tone not in _VALID_TONES:
                issues.append(f"BAD_TONE: {sid} tone='{tone}'")

            if narration:
                narr_words = set(re.findall(r"[a-z]+", narration.lower()))
                for prev_i, prev_narr in seen_narrations:
                    prev_words = set(re.findall(r"[a-z]+", prev_narr.lower()))
                    if narr_words and prev_words:
                        overlap = len(narr_words & prev_words) / max(
                            len(narr_words | prev_words), 1
                        )
                        if overlap > 0.85:
                            issues.append(
                                f"DUPLICATE_NARRATION: {sid} narration is ~{overlap:.0%} "
                                f"similar to scene_{prev_i + 1:02d}"
                            )
                seen_narrations.append((i, narration))

        if len(scenes) >= 4:
            tones = [s.get("tone", "neutral") for s in scenes]

            _HIGH_INTENSITY = {"despair", "fear", "grief"}
            _RESOLUTION = {"reflection", "resilience", "survival"}
            intensities = [
                {"despair": 1.0, "fear": 0.85, "grief": 0.75, "loss": 0.6,
                 "survival": 0.65, "confusion": 0.5, "resilience": 0.55,
                 "reflection": 0.4, "neutral": 0.2}.get(t, 0.3)
                for t in tones
            ]

            if len(intensities) >= 3:
                peak_pos = intensities.index(max(intensities))
                rel_pos = peak_pos / max(len(intensities) - 1, 1)
                if rel_pos < 0.2:
                    issues.append(
                        "ARC_PEAK_EARLY: emotional climax in the first 20% of scenes"
                    )
                elif rel_pos > 0.95:
                    issues.append(
                        "ARC_PEAK_LATE: emotional climax at the very end with no resolution"
                    )

            if tones[-1] in _HIGH_INTENSITY:
                issues.append(
                    f"NO_RESOLUTION: last scene tone is '{tones[-1]}' — "
                    f"should end with reflection/resilience"
                )

            for k in range(2, len(tones)):
                if tones[k] == tones[k - 1] == tones[k - 2] and tones[k] != "neutral":
                    issues.append(
                        f"TONE_RUN: 3+ consecutive '{tones[k]}' scenes "
                        f"starting at scene_{k - 1:02d}"
                    )
                    break

        return issues
