"""Video rendering pipeline — FFmpeg-based scene composition."""

from app.render.simple_renderer import SimpleRenderer, RenderResult
from app.render.film_renderer import (
    FilmRenderer, FilmResult, SceneTiming, compute_scene_timings,
)

__all__ = [
    "SimpleRenderer", "RenderResult",
    "FilmRenderer", "FilmResult", "SceneTiming", "compute_scene_timings",
]
