"""
workflow/agents.py

This module defines skeleton classes for agents used in a multi‑agent
pipeline. These agents are intended to operate within a framework
such as LangGraph or CrewAI, but they do not implement the framework
interfaces directly. They define clear responsibilities and provide
hooks where you can plug in model calls, data access and logging.
"""

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class Scene:
    index: int
    narration: str
    visual_prompt: str
    tone: str
    duration: int


class PlannerAgent:
    """Split a transcript into a sequence of scenes with prompts and durations."""
    def __init__(self, style: str) -> None:
        self.style = style

    def plan(self, transcript: str) -> Dict[str, Any]:
        """Return a FilmSpec dictionary from the raw transcript.

        In a production system this would call an LLM with a planning
        prompt (see ``prompt_templates/planning.md``) to produce a
        structured plan. Here you should implement the call and
        post‑processing.
        """
        raise NotImplementedError


class StoryboardAgent:
    """Generate images or video clips based on scene prompts and style."""
    def __init__(self, style_profile: Dict[str, Any]) -> None:
        self.style_profile = style_profile

    def generate(self, scenes: List[Scene]) -> List[str]:
        """Return a list of file paths for generated images or videos.

        Use a text‑to‑image model like Stable Diffusion (via ComfyUI or
        similar) or call an API. This method should respect the
        ``style_profile`` and the visual prompts on each scene.
        """
        raise NotImplementedError


class AudioAgent:
    """Generate or clean narration audio for each scene."""
    def __init__(self) -> None:
        pass

    def generate(self, scenes: List[Scene]) -> List[str]:
        """Return a list of file paths for audio clips.

        You might use an external TTS service or clean the original
        testimony audio. Ensure tone and pacing are respectful.
        """
        raise NotImplementedError


class QAAgent:
    """Review the FilmSpec and generated assets for fidelity and tone."""
    def __init__(self) -> None:
        pass

    def review(self, spec: Dict[str, Any], transcript: str) -> Dict[str, Any]:
        """Return a QA report indicating issues and suggested fixes."""
        raise NotImplementedError
