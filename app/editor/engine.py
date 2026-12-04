"""AI Editor Engine — thinks like an experienced documentary editor.

Takes raw filmspec scenes and produces an :class:`EditPlan` that tells
the renderer exactly how to assemble the film.  The engine makes
professional editorial decisions:

    - **Where to show the speaker's face** and for how long
    - **Where to cut to B-roll imagery** and what kind
    - **Pacing** — when to breathe, when to accelerate
    - **Emphasis** — which moments deserve extra weight
    - **Transitions** — dissolve vs. cut vs. hold
    - **Scene order** — respects chronology but finds the best entry point

Two modes:
    - **Heuristic** (default): fast, no LLM, calibrated on testimony text
    - **LLM-enhanced** (when API key present): uses GPT to refine decisions

Usage::

    from app.editor.engine import EditorEngine

    engine = EditorEngine()
    plan = engine.create_edit_plan(filmspec_scenes)
    print(plan.to_dict())
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.editor.analyzer import NarrativeAnalysis, SceneProfile, analyze_scenes
from app.editor.edit_plan import EditPlan, SceneEdit

logger = logging.getLogger(__name__)

# ── B-roll visual style vocabulary ────────────────────────────────────────

_TONE_TO_BROLL: dict[str, str] = {
    "grief": "slow_dissolve",
    "fear": "quick_cut",
    "despair": "static_hold",
    "confusion": "handheld_drift",
    "survival": "slow_zoom",
    "resilience": "push_in",
    "reflection": "gentle_pan",
    "loss": "slow_dissolve",
    "neutral": "ken_burns",
}

_TONE_TO_IMAGE_STYLE: dict[str, str] = {
    "grief": "muted charcoal sketch, soft shadows, somber atmosphere",
    "fear": "dark documentary photograph, high contrast, stark shadows",
    "despair": "desaturated photograph, heavy grain, empty spaces",
    "confusion": "blurred photograph, disorienting angle, motion blur",
    "survival": "documentary photograph, natural light, hint of warmth",
    "resilience": "warm sepia photograph, golden hour light",
    "reflection": "soft-focus photograph, gentle warm tones, contemplative",
    "loss": "faded photograph, edges darkened, nostalgic grain",
    "neutral": "documentary photograph, natural light, neutral palette",
}


class EditorEngine:
    """AI-powered editorial decision engine."""

    def __init__(self, *, strategy: str | None = None) -> None:
        self._forced_strategy = strategy

    def create_edit_plan(
        self,
        scenes: list[dict[str, Any]],
        *,
        has_video: bool = False,
        speaker_name: str = "",
    ) -> EditPlan:
        """Analyze scenes and produce a complete editorial plan.

        Args:
            scenes:        List of filmspec scene dicts (must have ``narration``).
            has_video:     Whether talking-head video footage is available.
            speaker_name:  Speaker name for editorial notes.
        """
        analysis = analyze_scenes(scenes)
        strategy = self._forced_strategy or analysis.recommended_strategy

        logger.info(
            "Editor analysis: %d scenes, arc=%s, hook=scene %d, "
            "climax=scene %d, strategy=%s",
            len(scenes), analysis.arc_shape, analysis.hook_scene,
            analysis.climax_scene, strategy,
        )

        scene_order = self._decide_order(scenes, analysis, strategy)

        edits: list[SceneEdit] = []
        for display_pos, orig_idx in enumerate(scene_order):
            profile = analysis.profiles[orig_idx]
            scene = scenes[orig_idx]

            edit = self._make_scene_edit(
                profile=profile,
                scene=scene,
                display_position=display_pos,
                total_scenes=len(scenes),
                analysis=analysis,
                has_video=has_video,
                speaker_name=speaker_name,
            )
            edits.append(edit)

        summary = self._write_editorial_summary(
            analysis, strategy, has_video, speaker_name,
        )

        self._set_transitions_to_next(edits, analysis)

        rhythm = 0.0
        if has_video and len(edits) > 1:
            self._enforce_hybrid_pacing(edits, analysis)
            self._calibrate_hybrid_pauses(edits)
            rhythm = self._compute_rhythm_score(edits)

            if rhythm < 0.4 and len(edits) >= 5:
                self._reorder_for_rhythm(edits, analysis)
                self._set_transitions_to_next(edits, analysis)
                self._calibrate_hybrid_pauses(edits)
                rhythm = self._compute_rhythm_score(edits)
                logger.info(
                    "Hybrid rhythm reordering applied — new rhythm=%.3f",
                    rhythm,
                )

        plan = EditPlan(
            strategy=strategy,
            scene_edits=edits,
            arc_shape=analysis.arc_shape,
            total_scenes=len(scenes),
            editorial_summary=summary,
            notes=analysis.editorial_notes,
            rhythm_score=rhythm,
        )

        if has_video:
            logger.info(
                "Hybrid pacing: rhythm=%.3f, types=%s",
                rhythm,
                "-".join(
                    e.scene_type[:1].upper()
                    for e in sorted(edits, key=lambda x: x.display_position)
                ),
            )

        logger.info(
            "Edit plan created: strategy=%s, %d scenes, order=%s",
            strategy, len(edits), plan.display_order(),
        )
        return plan

    def _decide_order(
        self,
        scenes: list[dict],
        analysis: NarrativeAnalysis,
        strategy: str,
    ) -> list[int]:
        """Decide scene presentation order based on strategy.

        For testimony, we generally preserve chronological order but may
        choose a different entry point.
        """
        n = len(scenes)
        natural = list(range(n))

        if strategy == "chronological" or n <= 3:
            return natural

        if strategy == "hook_first" and analysis.hook_scene > 0:
            hook = analysis.hook_scene
            if hook < n // 2:
                order = [hook]
                order.extend(i for i in range(n) if i != hook)
                logger.info(
                    "Hook-first: moving scene %d to front", hook,
                )
                return order

        if strategy == "documentary":
            return self._documentary_order(scenes, analysis)

        return natural

    def _documentary_order(
        self,
        scenes: list[dict],
        analysis: NarrativeAnalysis,
    ) -> list[int]:
        """Documentary editor's ordering: tease → context → build → climax → reflect.

        For testimony films, this means:
        1. Start with a compelling moment (the hook or a striking scene)
        2. Step back to context/introduction
        3. Build chronologically through the story
        4. End with reflection (always last)
        """
        n = len(scenes)
        if n <= 4:
            return list(range(n))

        profiles = analysis.profiles
        hook = analysis.hook_scene
        climax = analysis.climax_scene

        if hook == 0 or climax == 0:
            return list(range(n))

        if hook > 0 and hook != climax and hook < n - 1:
            order = [hook, 0]
            order.extend(i for i in range(1, n) if i != hook)
            return order

        best_tease = max(
            range(1, min(n // 2 + 1, n - 1)),
            key=lambda i: profiles[i].editorial_power,
        )
        if profiles[best_tease].editorial_power > profiles[0].editorial_power * 1.3:
            order = [best_tease, 0]
            order.extend(i for i in range(1, n) if i != best_tease)
            return order

        return list(range(n))

    def _make_scene_edit(
        self,
        *,
        profile: SceneProfile,
        scene: dict,
        display_position: int,
        total_scenes: int,
        analysis: NarrativeAnalysis,
        has_video: bool,
        speaker_name: str,
    ) -> SceneEdit:
        """Produce editorial instructions for a single scene."""
        tone = profile.dominant_tone
        idx = profile.scene_index
        pos_ratio = display_position / max(total_scenes - 1, 1)

        # -- Head ratio (how much talking head vs B-roll) --
        head_ratio = self._compute_head_ratio(
            profile, pos_ratio, has_video, total_scenes,
        )

        # -- B-roll style --
        broll = _TONE_TO_BROLL.get(tone, "ken_burns")
        if profile.tension > 0.7:
            broll = "quick_cut"
        elif profile.resolution > 0.6:
            broll = "gentle_pan"

        # -- Transitions --
        transition_in, transition_out = self._choose_transitions(
            profile, display_position, total_scenes,
        )

        # -- Pacing --
        pacing = self._choose_pacing(profile, pos_ratio)

        # -- Silence/breathing --
        silence_before, silence_after = self._compute_silence(
            profile, display_position, total_scenes,
        )

        # -- Emphasis --
        emphasis = profile.editorial_power

        # -- Subtitle style --
        if profile.emotional_intensity > 0.8:
            sub_style = "emphasized"
        elif profile.intimacy > 0.6 and profile.resolution > 0.5:
            sub_style = "whisper"
        else:
            sub_style = "normal"

        # -- Editorial note --
        note = self._write_scene_note(
            profile, display_position, total_scenes, has_video, speaker_name,
        )

        # -- Image direction --
        image_dir = self._image_direction(scene, profile)

        # -- Zoom intensity --
        zoom = self._compute_zoom_intensity(profile, pos_ratio)

        # -- Color temperature --
        color_temp = self._compute_color_temperature(profile)

        # -- Vignette --
        vignette = self._compute_vignette(profile)

        # -- Film grain --
        grain = self._compute_grain(profile)

        # -- Subtitle position --
        sub_pos = self._compute_subtitle_position(profile, head_ratio)

        # -- Scene type recommendation --
        scene_type = self._recommend_scene_type(
            profile, scene, display_position, total_scenes, has_video,
        )

        # -- Refine head_ratio based on scene_type --
        head_ratio = self._refine_head_ratio_for_type(
            head_ratio, scene_type, profile, has_video,
        )

        # -- Transition to next scene --
        transition_to_next = "fade"

        return SceneEdit(
            scene_index=idx,
            original_position=idx,
            display_position=display_position,
            head_ratio=head_ratio,
            scene_type=scene_type,
            transition_to_next=transition_to_next,
            broll_style=broll,
            transition_in=transition_in,
            transition_out=transition_out,
            pacing=pacing,
            silence_before_s=silence_before,
            silence_after_s=silence_after,
            emphasis=emphasis,
            subtitle_style=sub_style,
            editorial_note=note,
            image_direction=image_dir,
            zoom_intensity=zoom,
            color_temperature=color_temp,
            vignette_intensity=vignette,
            grain_intensity=grain,
            subtitle_position=sub_pos,
        )

    def _compute_head_ratio(
        self,
        profile: SceneProfile,
        pos_ratio: float,
        has_video: bool,
        total: int,
    ) -> float:
        """Decide how much talking head to show.

        Professional editors show the speaker's face when:
        - Introducing the speaker (opening)
        - Very personal / intimate moments
        - The climax — to see their expression
        - The closing — personal connection with viewer

        They cut to B-roll when:
        - Describing visual scenes (places, events)
        - The narrative is descriptive, not personal
        - Building atmosphere
        """
        if not has_video:
            return 0.0

        if profile.is_opening or pos_ratio < 0.08:
            return 0.85

        if profile.is_closing or pos_ratio > 0.92:
            return 0.80

        base = 0.35

        base += profile.intimacy * 0.20
        base += profile.emotional_intensity * 0.15

        base -= profile.visual_potential * 0.15
        base -= profile.tension * 0.10

        if profile.resolution > 0.6:
            base += 0.15

        if pos_ratio < 0.2:
            base += 0.10
        elif pos_ratio > 0.8:
            base += 0.10

        return max(0.15, min(0.90, base))

    @staticmethod
    def _recommend_scene_type(
        profile: SceneProfile,
        scene: dict,
        display_position: int,
        total_scenes: int,
        has_video: bool,
    ) -> str:
        """Recommend scene_type based on content analysis.

        Rules (in priority order):
          a. First scene: ``composite`` (introduce the speaker)
          b. Last scene: ``talking_head`` (let them have the last word)
          c. Emotional peaks (intensity > 0.7 + grief/fear): ``talking_head``
          d. Descriptive content (visual_potential > 0.6): ``animated``
          e. Personal memory (I/we/my + past tense): ``composite``
          f. Reflection/silence (low word density, reflective): ``talking_head``
          g. Default: ``animated``
        """
        if not has_video:
            return "animated"

        if display_position == 0:
            return "composite"

        if display_position == total_scenes - 1:
            return "talking_head"

        tone = profile.dominant_tone

        if profile.emotional_intensity > 0.7 and tone in ("grief", "fear", "despair"):
            return "talking_head"

        if profile.visual_potential > 0.6:
            return "animated"

        narration = scene.get("narration", "")
        _PERSONAL_MEMORY = re.compile(
            r"\b(I |we |my )\b.*\b(was|were|had|went|saw|heard|came|took|left|lost)\b",
            re.IGNORECASE,
        )
        if _PERSONAL_MEMORY.search(narration):
            return "composite"

        if profile.is_reflection or (
            profile.word_count < 30 and tone in ("reflection", "resilience")
        ):
            return "talking_head"

        return "animated"

    @staticmethod
    def _refine_head_ratio_for_type(
        base_ratio: float,
        scene_type: str,
        profile: SceneProfile,
        has_video: bool,
    ) -> float:
        """Adjust head_ratio to be consistent with the recommended scene_type."""
        if not has_video:
            return 0.0

        if scene_type == "talking_head":
            if profile.emotional_intensity > 0.7:
                return 0.80
            return max(base_ratio, 0.70)

        if scene_type == "animated":
            return min(base_ratio, 0.30)

        if scene_type == "composite":
            return max(0.35, min(0.55, base_ratio))

        return base_ratio

    def _choose_transitions(
        self,
        profile: SceneProfile,
        pos: int,
        total: int,
    ) -> tuple[str, str]:
        """Choose in/out transitions.

        fade    — soft, gentle, dignified
        cut     — sharp, dramatic, urgent
        dissolve — contemplative, connecting two ideas
        """
        if pos == 0:
            t_in = "fade"
        elif profile.tension > 0.7:
            t_in = "cut"
        elif profile.resolution > 0.5:
            t_in = "dissolve"
        else:
            t_in = "fade"

        if pos == total - 1:
            t_out = "fade"
        elif profile.tension > 0.6:
            t_out = "cut"
        else:
            t_out = "fade"

        return t_in, t_out

    def _choose_pacing(self, profile: SceneProfile, pos_ratio: float) -> str:
        """Choose pacing: breathe / normal / urgent / contemplative."""
        if profile.tension > 0.7:
            return "urgent"
        if profile.resolution > 0.6 or pos_ratio > 0.85:
            return "contemplative"
        if profile.emotional_intensity > 0.7:
            return "breathe"
        if pos_ratio < 0.15:
            return "breathe"
        return "normal"

    def _compute_silence(
        self,
        profile: SceneProfile,
        pos: int,
        total: int,
    ) -> tuple[float, float]:
        """Compute silence before/after a scene in seconds.

        Silence is an editorial tool — it creates weight, lets
        moments land, gives the viewer time to process.
        """
        before = 0.0
        after = 0.0

        if pos == 0:
            before = 0.5

        if profile.emotional_intensity > 0.8:
            after = 1.5
        elif profile.emotional_intensity > 0.6:
            after = 0.8

        if profile.tension > 0.7 and pos > 0:
            before = 0.5

        if pos == total - 1:
            after = 2.0

        return before, after

    def _image_direction(self, scene: dict, profile: SceneProfile) -> str:
        """Generate an image prompt direction for B-roll generation.

        This is what an experienced editor would tell the image team:
        'I need a shot of...'
        """
        narration = scene.get("narration", "")
        tone = profile.dominant_tone
        style = _TONE_TO_IMAGE_STYLE.get(tone, _TONE_TO_IMAGE_STYLE["neutral"])

        subjects = self._extract_visual_subjects(narration)
        if subjects:
            direction = f"{style} — {subjects}"
        else:
            direction = f"{style} — atmospheric, evocative of {tone}"

        if len(direction) > 150:
            direction = direction[:147] + "..."
        return direction

    @staticmethod
    def _extract_visual_subjects(text: str) -> str:
        """Pull the most visual/concrete subject from narration text.

        An experienced editor reads the text and asks: 'What should the
        viewer SEE while hearing these words?'
        """
        place_patterns = re.compile(
            r"\b(ghetto|camp|cellar|attic|apartment|house|street|"
            r"river|forest|station|train|gate|fence|kitchen|"
            r"church|synagogue|school|factory|bridge|"
            r"Krakow|Warsaw|Auschwitz|Berlin|Vienna)\b",
            re.IGNORECASE,
        )
        person_patterns = re.compile(
            r"\b(my (?:father|mother|brother|sister|grandfather|"
            r"grandmother|uncle|aunt|child|son|daughter|wife|husband))\b",
            re.IGNORECASE,
        )
        action_patterns = re.compile(
            r"\b(hiding|running|walking|crying|praying|"
            r"marching|standing|sitting|waiting|sleeping|"
            r"eating|working|playing|singing|reading)\b",
            re.IGNORECASE,
        )

        persons = person_patterns.findall(text)
        places = place_patterns.findall(text)
        actions = action_patterns.findall(text)

        parts: list[str] = []
        if persons:
            parts.append(persons[0])
        if actions:
            parts.append(actions[0])
        if places:
            parts.append(f"in {places[0]}" if parts else places[0])

        if not parts:
            sentences = re.split(r'[.!?]', text)
            first = sentences[0].strip() if sentences else text[:80]
            if len(first) > 60:
                first = first[:57] + "..."
            return first

        return ", ".join(parts)

    def _write_scene_note(
        self,
        profile: SceneProfile,
        pos: int,
        total: int,
        has_video: bool,
        speaker_name: str,
    ) -> str:
        """Write a human-readable editorial note for this scene.

        Like a note a senior editor would scribble in the margins.
        """
        speaker = speaker_name or "the speaker"
        notes: list[str] = []

        if pos == 0:
            notes.append(f"OPEN on {speaker}'s face — let the viewer connect")
        elif pos == total - 1:
            notes.append(f"CLOSE on {speaker} — hold, let it land")

        if profile.emotional_intensity > 0.8:
            notes.append("HIGH EMOTION — hold on face, let silence breathe")
        if profile.tension > 0.7:
            notes.append("TENSION — tighter cuts, darker B-roll")
        if profile.has_hook:
            notes.append("HOOK moment — this grabs the viewer")
        if profile.resolution > 0.6:
            notes.append("RESOLUTION — slow down, wider shots, warmth")
        if profile.visual_potential > 0.7:
            notes.append("STRONG VISUALS in narration — lean into B-roll")

        if not notes:
            notes.append("Standard pacing — balanced head/B-roll")

        return "; ".join(notes)

    def _write_editorial_summary(
        self,
        analysis: NarrativeAnalysis,
        strategy: str,
        has_video: bool,
        speaker_name: str,
    ) -> str:
        """Write a director's summary of the editorial approach."""
        speaker = speaker_name or "the speaker"
        mode = "documentary intercut" if has_video else "B-roll montage"

        climax_p = analysis.profiles[analysis.climax_scene]
        lines = [
            f"Strategy: {strategy} ({mode})",
            f"Arc: {analysis.arc_shape} — "
            f"climax at scene {analysis.climax_scene} "
            f"({climax_p.dominant_tone}, power={climax_p.editorial_power:.2f})",
        ]
        if has_video:
            avg_head = sum(
                1 for p in analysis.profiles
                if p.intimacy > 0.4 or p.emotional_intensity > 0.6
            )
            lines.append(
                f"~{avg_head}/{len(analysis.profiles)} scenes favor "
                f"close-up of {speaker}"
            )
        if analysis.editorial_notes:
            lines.append("Notes: " + "; ".join(analysis.editorial_notes[:3]))

        return " | ".join(lines)

    @staticmethod
    def _set_transitions_to_next(
        edits: list[SceneEdit],
        analysis: NarrativeAnalysis,
    ) -> None:
        """Set transition_to_next for each scene based on type pairings.

        Rules:
          - talking_head → animated: ``fade`` (1.5s feel)
          - animated → talking_head: ``fadeblack`` (1.0s feel)
          - same type → same type: ``dissolve``
          - before emotional peak: ``fadeblack`` (pause for impact)
          - last scene: ``fade`` (closing)
        """
        sorted_edits = sorted(edits, key=lambda e: e.display_position)

        for i, edit in enumerate(sorted_edits):
            if i == len(sorted_edits) - 1:
                edit.transition_to_next = "fade"
                continue

            next_edit = sorted_edits[i + 1]

            next_profile = analysis.profiles[next_edit.scene_index]
            if next_profile.emotional_intensity > 0.7 and next_profile.dominant_tone in (
                "grief", "fear", "despair",
            ):
                edit.transition_to_next = "fadeblack"
                continue

            current_type = edit.scene_type
            next_type = next_edit.scene_type

            if current_type == next_type:
                edit.transition_to_next = "dissolve"
            elif current_type == "talking_head" and next_type == "animated":
                edit.transition_to_next = "fade"
            elif current_type == "animated" and next_type == "talking_head":
                edit.transition_to_next = "fadeblack"
            else:
                edit.transition_to_next = "fade"

    @staticmethod
    def _compute_zoom_intensity(profile: SceneProfile, pos_ratio: float) -> float:
        """Higher for tension/fear, lower for reflection/closing."""
        base = 0.3
        if profile.dominant_tone in ("fear", "despair"):
            base = 0.7
        elif profile.tension > 0.7:
            base = 0.65
        elif profile.dominant_tone in ("grief", "loss"):
            base = 0.5
        elif profile.dominant_tone in ("reflection", "resilience"):
            base = 0.2

        if profile.is_closing or pos_ratio > 0.9:
            base = min(base, 0.15)

        return max(0.0, min(1.0, base))

    @staticmethod
    def _compute_color_temperature(profile: SceneProfile) -> str:
        """Warm for hope/resilience, cool for grief, cold for fear/despair."""
        tone = profile.dominant_tone

        if profile.is_memory:
            if tone in ("fear", "despair"):
                return "cold"
            return "warm"

        if tone in ("resilience", "survival"):
            return "warm"
        if tone == "reflection":
            return "warm" if profile.resolution > 0.5 else "neutral"
        if tone in ("grief", "loss"):
            return "cool"
        if tone in ("fear", "despair"):
            return "cold"
        return "neutral"

    @staticmethod
    def _compute_vignette(profile: SceneProfile) -> float:
        """Heavier for emotional/intimate scenes."""
        base = 0.2
        base += profile.emotional_intensity * 0.3
        base += profile.intimacy * 0.25
        if profile.is_memory:
            base += 0.15
        return max(0.0, min(1.0, base))

    @staticmethod
    def _compute_grain(profile: SceneProfile) -> float:
        """Heavier for historical/memory scenes, lighter for reflection."""
        if profile.is_memory:
            return max(0.5, min(1.0, 0.5 + profile.tension * 0.3))
        if profile.is_reflection:
            return 0.1
        base = 0.3
        if profile.dominant_tone in ("grief", "loss", "despair"):
            base = 0.5
        elif profile.dominant_tone in ("resilience", "survival"):
            base = 0.2
        return max(0.0, min(1.0, base))

    @staticmethod
    def _compute_subtitle_position(profile: SceneProfile, head_ratio: float) -> str:
        """Top when speaker face is prominent, bottom for B-roll scenes."""
        if profile.is_opening or profile.is_closing:
            return "top"
        if head_ratio > 0.6:
            return "top"
        return "bottom"

    # ── Hybrid pacing ─────────────────────────────────────────────────────

    _MAX_CONSECUTIVE_SAME_TYPE = 3

    @staticmethod
    def _compute_rhythm_score(edits: list[SceneEdit]) -> float:
        """Score the alternation pattern quality.

        ``rhythm = type_changes / (total - 1)``

        A film that alternates types every scene scores 1.0; a film with
        all scenes of the same type scores 0.0.
        """
        if len(edits) < 2:
            return 1.0

        ordered = sorted(edits, key=lambda e: e.display_position)
        changes = sum(
            1 for a, b in zip(ordered, ordered[1:])
            if a.scene_type != b.scene_type
        )
        return changes / (len(ordered) - 1)

    def _enforce_hybrid_pacing(
        self,
        edits: list[SceneEdit],
        analysis: NarrativeAnalysis,
    ) -> None:
        """Apply hybrid pacing rules to scene types in-place.

        Rules:
          a. Never more than ``_MAX_CONSECUTIVE_SAME_TYPE`` scenes of one type.
          b. After 2 animated scenes, insert a talking_head scene.
          c. After a heavy emotional talking_head, follow with animated.
          d. Photo scenes act as "rest stops" after intense sequences.
        """
        ordered = sorted(edits, key=lambda e: e.display_position)

        for i in range(2, len(ordered)):
            run_type = ordered[i - 1].scene_type
            run_len = 1
            for j in range(i - 2, -1, -1):
                if ordered[j].scene_type == run_type:
                    run_len += 1
                else:
                    break

            if ordered[i].scene_type == run_type and run_len >= self._MAX_CONSECUTIVE_SAME_TYPE:
                if run_type == "animated":
                    ordered[i].scene_type = "talking_head"
                elif run_type == "talking_head":
                    ordered[i].scene_type = "animated"
                elif run_type == "composite":
                    ordered[i].scene_type = "talking_head"

        for i in range(2, len(ordered)):
            if (
                ordered[i - 2].scene_type == "animated"
                and ordered[i - 1].scene_type == "animated"
                and ordered[i].scene_type == "animated"
            ):
                ordered[i].scene_type = "talking_head"

        for i in range(1, len(ordered)):
            prev = ordered[i - 1]
            prev_profile = analysis.profiles[prev.scene_index]
            if (
                prev.scene_type == "talking_head"
                and prev_profile.emotional_intensity > 0.7
                and prev_profile.dominant_tone in ("grief", "fear", "despair")
                and ordered[i].scene_type == "talking_head"
            ):
                ordered[i].scene_type = "animated"

        intense_run = 0
        for i, edit in enumerate(ordered):
            profile = analysis.profiles[edit.scene_index]
            if profile.emotional_intensity > 0.6 or profile.tension > 0.6:
                intense_run += 1
            else:
                intense_run = 0

            if intense_run >= 3 and i + 1 < len(ordered):
                next_edit = ordered[i + 1]
                if next_edit.scene_type not in ("photo",):
                    next_profile = analysis.profiles[next_edit.scene_index]
                    if next_profile.visual_potential < 0.7:
                        next_edit.scene_type = "photo"
                        intense_run = 0

    def _calibrate_hybrid_pauses(self, edits: list[SceneEdit]) -> None:
        """Add transition-specific silence for hybrid films.

        - talking_head → animated: +0.5 s after
        - animated → talking_head: +0.3 s after
        - After photo scenes: +1.0 s after
        - Before the closing scene: +1.5 s before
        """
        ordered = sorted(edits, key=lambda e: e.display_position)

        for i, edit in enumerate(ordered):
            if i < len(ordered) - 1:
                nxt = ordered[i + 1]

                if edit.scene_type == "talking_head" and nxt.scene_type == "animated":
                    edit.silence_after_s = max(edit.silence_after_s, 0.5)

                if edit.scene_type == "animated" and nxt.scene_type == "talking_head":
                    edit.silence_after_s = max(edit.silence_after_s, 0.3)

            if edit.scene_type == "photo":
                edit.silence_after_s = max(edit.silence_after_s, 1.0)

            if i == len(ordered) - 1:
                edit.silence_before_s = max(edit.silence_before_s, 1.5)

    def _reorder_for_rhythm(
        self,
        edits: list[SceneEdit],
        analysis: NarrativeAnalysis,
    ) -> None:
        """Break up clusters by moving non-chronological scenes.

        Only moves scenes that aren't anchored to a specific position
        (not first, not last, not the climax, not chronologically critical).
        """
        ordered = sorted(edits, key=lambda e: e.display_position)
        n = len(ordered)
        if n < 5:
            return

        climax_idx = analysis.climax_scene
        locked = {0, n - 1}
        for i, e in enumerate(ordered):
            if e.scene_index == climax_idx:
                locked.add(i)
                break

        for _ in range(3):
            best_swap = None
            best_gain = 0

            for i in range(1, n - 1):
                if i in locked:
                    continue

                run_start = i
                while run_start > 0 and ordered[run_start - 1].scene_type == ordered[i].scene_type:
                    run_start -= 1
                run_end = i
                while run_end < n - 1 and ordered[run_end + 1].scene_type == ordered[i].scene_type:
                    run_end += 1
                run_len = run_end - run_start + 1

                if run_len < 3:
                    continue

                for j in range(1, n - 1):
                    if j in locked or j == i:
                        continue
                    if ordered[j].scene_type == ordered[i].scene_type:
                        continue

                    gain = run_len - 2
                    if gain > best_gain:
                        best_swap = (i, j)
                        best_gain = gain

            if best_swap is None:
                break

            i, j = best_swap
            ordered[i].display_position, ordered[j].display_position = (
                ordered[j].display_position,
                ordered[i].display_position,
            )
            ordered.sort(key=lambda e: e.display_position)
