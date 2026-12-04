"""Edit Decision List — per-scene instructions for the renderer.

An :class:`EditPlan` is the output of the AI editor engine.  It tells
the renderer exactly how to handle every moment: how much talking head,
what kind of B-roll treatment, pacing, transitions, emphasis.

The renderer reads this plan and follows it frame by frame.  The plan
can also be saved to JSON and reviewed by a human editor before rendering.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SceneEdit:
    """Single editorial decision for one scene."""

    scene_index: int
    original_position: int
    display_position: int

    head_ratio: float
    broll_style: str
    transition_in: str
    transition_out: str

    pacing: str
    silence_before_s: float
    silence_after_s: float

    emphasis: float
    subtitle_style: str
    editorial_note: str

    image_direction: str

    scene_type: str = "animated"
    transition_to_next: str = "fade"

    zoom_intensity: float = 0.3
    color_temperature: str = "neutral"
    vignette_intensity: float = 0.2
    grain_intensity: float = 0.3
    subtitle_position: str = "bottom"

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_index": self.scene_index,
            "original_position": self.original_position,
            "display_position": self.display_position,
            "head_ratio": round(self.head_ratio, 2),
            "scene_type": self.scene_type,
            "transition_to_next": self.transition_to_next,
            "broll_style": self.broll_style,
            "transition_in": self.transition_in,
            "transition_out": self.transition_out,
            "pacing": self.pacing,
            "silence_before_s": round(self.silence_before_s, 1),
            "silence_after_s": round(self.silence_after_s, 1),
            "emphasis": round(self.emphasis, 2),
            "subtitle_style": self.subtitle_style,
            "editorial_note": self.editorial_note,
            "image_direction": self.image_direction,
            "zoom_intensity": round(self.zoom_intensity, 2),
            "color_temperature": self.color_temperature,
            "vignette_intensity": round(self.vignette_intensity, 2),
            "grain_intensity": round(self.grain_intensity, 2),
            "subtitle_position": self.subtitle_position,
        }


@dataclass
class EditPlan:
    """Complete editorial plan for a testimony film."""

    strategy: str
    scene_edits: list[SceneEdit]
    arc_shape: str
    total_scenes: int
    editorial_summary: str
    notes: list[str] = field(default_factory=list)
    rhythm_score: float = 0.0

    def display_order(self) -> list[int]:
        """Return scene indices in display order."""
        sorted_edits = sorted(self.scene_edits, key=lambda e: e.display_position)
        return [e.scene_index for e in sorted_edits]

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "arc_shape": self.arc_shape,
            "total_scenes": self.total_scenes,
            "editorial_summary": self.editorial_summary,
            "display_order": self.display_order(),
            "notes": self.notes,
            "rhythm_score": round(self.rhythm_score, 3),
            "scene_edits": [e.to_dict() for e in self.scene_edits],
        }

    def to_renderer_params(self) -> list[dict[str, Any]]:
        """Convert edit plan to renderer-compatible scene parameters.

        Returns one dict per scene (in display order) with all rendering
        instructions the renderer needs to build the final film.
        """
        sorted_edits = sorted(self.scene_edits, key=lambda e: e.display_position)
        params: list[dict[str, Any]] = []
        for e in sorted_edits:
            params.append({
                "scene_index": e.scene_index,
                "display_position": e.display_position,
                "head_ratio": round(e.head_ratio, 2),
                "scene_type": e.scene_type,
                "transition_to_next": e.transition_to_next,
                "broll_style": e.broll_style,
                "transition_in": e.transition_in,
                "transition_out": e.transition_out,
                "pacing": e.pacing,
                "silence_before_s": round(e.silence_before_s, 1),
                "silence_after_s": round(e.silence_after_s, 1),
                "emphasis": round(e.emphasis, 2),
                "subtitle_style": e.subtitle_style,
                "image_direction": e.image_direction,
                "zoom_intensity": round(e.zoom_intensity, 2),
                "color_temperature": e.color_temperature,
                "vignette_intensity": round(e.vignette_intensity, 2),
                "grain_intensity": round(e.grain_intensity, 2),
                "subtitle_position": e.subtitle_position,
            })
        return params

    def get_edit(self, scene_index: int) -> SceneEdit | None:
        """Return the edit decision for a given scene index."""
        for e in self.scene_edits:
            if e.scene_index == scene_index:
                return e
        return None
