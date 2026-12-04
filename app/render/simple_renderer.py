"""
Simple video renderer using FFmpeg — single-scene and full-preview modes.

Single-scene mode (``render``) combines one image + one audio track,
burns subtitle text, and outputs an MP4 file.

Preview mode (``render_preview``) assembles an entire filmspec into a
watchable video in seconds, using Pillow for subtitle burning and the
FFmpeg concat demuxer for zero-re-encode joining.

Usage::

    from app.render.simple_renderer import SimpleRenderer

    renderer = SimpleRenderer()

    # Single scene
    result = renderer.render(
        image_path="scene_00.png",
        audio_path="scene_00.wav",
        subtitle_text="I remember the day everything changed.",
        output_path="scene_00.mp4",
    )

    # Full preview
    preview_path = renderer.render_preview(
        spec=filmspec_dict,
        image_paths=["s00.png", "s01.png", ...],
        audio_paths=["s00.wav", "s01.wav", ...],
        output_dir="preview/",
    )

Requires FFmpeg and Pillow.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_PREVIEW_WIDTH = 1024
_PREVIEW_HEIGHT = 1024
_TITLE_CARD_DURATION = 2.0
_SUBTITLE_FONT_SIZE = 22
_SUBTITLE_LINE_WIDTH = 55
_SUBTITLE_BAND_HEIGHT = 80
_SUBTITLE_BAND_ALPHA = 160


@dataclass(frozen=True)
class RenderResult:
    """Outcome of a single-scene render."""

    video_path: str
    duration_s: float
    width: int
    height: int


def _check_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise RuntimeError(
            "FFmpeg not found on $PATH. Install it: "
            "brew install ffmpeg (macOS) / apt install ffmpeg (Linux)"
        )
    return path


def _probe_duration(file_path: str) -> float:
    """Get the duration of a media file via ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        result = subprocess.run(
            [
                ffprobe, "-v", "quiet",
                "-show_entries", "format=duration",
                "-of", "csv=p=0",
                file_path,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return float(result.stdout.strip()) if result.stdout.strip() else 0.0
    except Exception:
        return 0.0


# ── Pillow helpers ───────────────────────────────────────────────

def _get_font(size: int):
    """Load a TrueType font, falling back to the default bitmap font."""
    from PIL import ImageFont

    candidates = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNSText.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _burn_subtitle(
    image_path: Path,
    text: str,
    output_path: Path,
    width: int = _PREVIEW_WIDTH,
    height: int = _PREVIEW_HEIGHT,
) -> None:
    """Burn subtitle text onto a copy of the image using Pillow.

    Creates a semi-transparent black band at the bottom with white text.
    The image is resized/padded to the target dimensions.
    """
    from PIL import Image, ImageDraw

    img = Image.open(image_path).convert("RGBA")
    img = _fit_image(img, width, height)

    if text.strip():
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        font = _get_font(_SUBTITLE_FONT_SIZE)

        wrapped = textwrap.fill(text, width=_SUBTITLE_LINE_WIDTH)
        lines = wrapped.split("\n")
        line_height = _SUBTITLE_FONT_SIZE + 4
        band_h = max(_SUBTITLE_BAND_HEIGHT, len(lines) * line_height + 20)
        band_top = height - band_h

        draw.rectangle(
            [(0, band_top), (width, height)],
            fill=(0, 0, 0, _SUBTITLE_BAND_ALPHA),
        )

        y = band_top + 10
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            tw = bbox[2] - bbox[0]
            x = (width - tw) // 2
            draw.text((x, y), line, fill=(255, 255, 255, 255), font=font)
            y += line_height

        img = Image.alpha_composite(img, overlay)

    img.convert("RGB").save(str(output_path), "PNG")


def _fit_image(img, width: int, height: int):
    """Resize and pad image to exact dimensions, preserving aspect ratio."""
    from PIL import Image

    img.thumbnail((width, height), Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    x = (width - img.width) // 2
    y = (height - img.height) // 2
    canvas.paste(img, (x, y))
    return canvas


def _create_title_card(
    output_path: Path,
    title: str,
    subtitle: str = "",
    width: int = _PREVIEW_WIDTH,
    height: int = _PREVIEW_HEIGHT,
) -> None:
    """Create a title card image: black background with centered white text."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    font_title = _get_font(36)
    font_sub = _get_font(22)

    bbox = draw.textbbox((0, 0), title, font=font_title)
    tw = bbox[2] - bbox[0]
    x = (width - tw) // 2
    y = height // 2 - 40
    draw.text((x, y), title, fill=(255, 255, 255), font=font_title)

    if subtitle:
        bbox_s = draw.textbbox((0, 0), subtitle, font=font_sub)
        tw_s = bbox_s[2] - bbox_s[0]
        x_s = (width - tw_s) // 2
        draw.text((x_s, y + 50), subtitle, fill=(180, 180, 180), font=font_sub)

    img.save(str(output_path), "PNG")


def _generate_silence(output_path: Path, duration: float) -> None:
    """Generate a silent WAV file of the given duration."""
    ffmpeg = _check_ffmpeg()
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi",
        "-i", f"anullsrc=r=44100:cl=mono",
        "-t", f"{duration:.2f}",
        "-c:a", "pcm_s16le",
        str(output_path),
    ]
    subprocess.run(cmd, capture_output=True, timeout=10)


class SimpleRenderer:
    """Renders scenes: single-scene mode and full-preview mode.

    Single-scene (``render``): image + audio + burned subtitle -> MP4.
    Preview (``render_preview``): all scenes -> fast watchable MP4.

    Preview uses Pillow for subtitle burning and FFmpeg ``ultrafast``
    preset with the concat demuxer for maximum speed.
    """

    def __init__(
        self,
        video_codec: str = "libx264",
        audio_codec: str = "aac",
        pixel_format: str = "yuv420p",
        font_size: int = 24,
        font_color: str = "white",
        outline_color: str = "black",
        outline_width: int = 2,
    ) -> None:
        self.video_codec = video_codec
        self.audio_codec = audio_codec
        self.pixel_format = pixel_format
        self.font_size = font_size
        self.font_color = font_color
        self.outline_color = outline_color
        self.outline_width = outline_width

    # ── Single-scene render (original) ────────────────────────────

    def render(
        self,
        image_path: str | Path,
        audio_path: str | Path,
        output_path: str | Path,
        subtitle_text: str = "",
        width: int = 1024,
        height: int = 1024,
    ) -> RenderResult:
        """Combine image + audio into an MP4 with optional subtitle.

        Args:
            image_path:    Path to the scene image (PNG/JPEG).
            audio_path:    Path to the scene audio (WAV/MP3).
            output_path:   Where to write the output MP4.
            subtitle_text: Text to burn as subtitle (empty = no sub).
            width:         Output video width.
            height:        Output video height.

        Returns:
            A ``RenderResult`` with video path and duration.
        """
        ffmpeg = _check_ffmpeg()
        img = Path(image_path)
        aud = Path(audio_path)
        out = Path(output_path)

        if not img.exists():
            raise FileNotFoundError(f"Image not found: {img}")
        if not aud.exists():
            raise FileNotFoundError(f"Audio not found: {aud}")

        out.parent.mkdir(parents=True, exist_ok=True)

        audio_dur = _probe_duration(str(aud))

        filter_parts: list[str] = [
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
        ]

        if subtitle_text:
            escaped = subtitle_text.replace("'", "\u2019").replace(":", "\\:")
            filter_parts.append(
                f"drawtext=text='{escaped}'"
                f":fontsize={self.font_size}"
                f":fontcolor={self.font_color}"
                f":borderw={self.outline_width}"
                f":bordercolor={self.outline_color}"
                f":x=(w-text_w)/2"
                f":y=h-th-40"
            )

        vf = ",".join(filter_parts)

        cmd = [
            ffmpeg, "-y",
            "-loop", "1",
            "-i", str(img),
            "-i", str(aud),
            "-vf", vf,
            "-c:v", self.video_codec,
            "-tune", "stillimage",
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-shortest",
            "-movflags", "+faststart",
            str(out),
        ]

        logger.info("Rendering %s → %s", img.name, out.name)
        t0 = time.perf_counter()

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
        )

        elapsed_ms = (time.perf_counter() - t0) * 1000

        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg exited with code {proc.returncode}:\n"
                f"{proc.stderr[-1000:]}"
            )

        duration = _probe_duration(str(out)) or audio_dur
        logger.info("Rendered %s (%.1fs, %.0f ms)", out.name, duration, elapsed_ms)

        return RenderResult(
            video_path=str(out),
            duration_s=round(duration, 2),
            width=width,
            height=height,
        )

    # ── Fast preview render ───────────────────────────────────────

    def render_preview(
        self,
        spec: dict[str, Any],
        image_paths: list[str],
        audio_paths: list[str],
        output_dir: str,
        audio_durations: list[float] | None = None,
    ) -> str:
        """Render a fast preview video. Returns output path.

        No Ken Burns, no crossfades, no film grain. Just:
        - Static images with Pillow-burned subtitle text
        - Audio track
        - Hard cuts between scenes
        - Title card prepended

        Args:
            spec:             The filmspec dict (needs ``scenes`` and
                              optionally ``title``).
            image_paths:      One image per scene.
            audio_paths:      One audio file per scene.
            output_dir:       Directory for output files.
            audio_durations:  Optional pre-computed durations per scene
                              (avoids ffprobe calls).

        Returns:
            Path to the final preview MP4.
        """
        ffmpeg = _check_ffmpeg()
        t_total = time.perf_counter()

        scenes = spec.get("scenes", [])
        n = min(len(scenes), len(image_paths), len(audio_paths))
        if n == 0:
            raise ValueError("No scenes to render")

        out_dir = Path(output_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir = out_dir / "_preview_tmp"
        tmp_dir.mkdir(exist_ok=True)

        clip_paths: list[str] = []

        # ── Title card ────────────────────────────────────────────
        title = spec.get("title", "Testimony Preview")
        subtitle = spec.get("speaker_name", "")
        title_img = tmp_dir / "title_card.png"
        title_audio = tmp_dir / "title_card_silence.wav"
        title_clip = tmp_dir / "title_card.mp4"

        _create_title_card(title_img, title, subtitle)
        _generate_silence(title_audio, _TITLE_CARD_DURATION)
        self._render_clip(
            ffmpeg, title_img, title_audio, title_clip,
        )
        clip_paths.append(str(title_clip))

        # ── Scene clips ──────────────────────────────────────────
        for i in range(n):
            scene = scenes[i]
            img_p = Path(image_paths[i])
            aud_p = Path(audio_paths[i])

            if not img_p.exists():
                logger.warning("Skipping scene %d: image missing (%s)", i, img_p)
                continue
            if not aud_p.exists():
                logger.warning("Skipping scene %d: audio missing (%s)", i, aud_p)
                continue

            narration = ""
            for key in ("narration", "narration_text", "script"):
                val = scene.get(key)
                if val and isinstance(val, str) and val.strip():
                    narration = val.strip()
                    break

            sub_img = tmp_dir / f"scene_{i:02d}_sub.png"
            _burn_subtitle(img_p, narration, sub_img)

            clip_out = tmp_dir / f"scene_{i:02d}.mp4"
            self._render_clip(ffmpeg, sub_img, aud_p, clip_out)
            clip_paths.append(str(clip_out))

        # ── Concatenate ──────────────────────────────────────────
        preview_path = out_dir / "preview.mp4"
        self._concat_clips(ffmpeg, clip_paths, preview_path)

        elapsed = time.perf_counter() - t_total
        duration = _probe_duration(str(preview_path))
        logger.info(
            "Preview rendered: %d scenes, %.1fs video, %.1fs elapsed",
            n, duration, elapsed,
        )

        # Clean up temp files
        for f in tmp_dir.iterdir():
            f.unlink(missing_ok=True)
        tmp_dir.rmdir()

        return str(preview_path)

    @staticmethod
    def _render_clip(
        ffmpeg: str,
        image_path: Path,
        audio_path: Path,
        output_path: Path,
    ) -> None:
        """Render a single clip: static image + audio, ultrafast."""
        cmd = [
            ffmpeg, "-y",
            "-loop", "1",
            "-i", str(image_path),
            "-i", str(audio_path),
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-tune", "stillimage",
            "-c:a", "aac",
            "-b:a", "128k",
            "-pix_fmt", "yuv420p",
            "-shortest",
            "-movflags", "+faststart",
            str(output_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Scene render failed ({output_path.name}):\n"
                f"{proc.stderr[-500:]}"
            )

    # ── Hybrid preview render ────────────────────────────────────

    def render_hybrid_preview(
        self,
        spec: dict[str, Any],
        output_path: str,
        image_dir: str | None = None,
        video_path: str | None = None,
    ) -> str:
        """Generate a quick preview of the hybrid film.

        - Animated scenes: show image for 3 seconds (no Ken Burns)
        - Talking_head scenes: show a 3-second clip from source video
        - Composite: show 1.5s video + 1.5s image
        - Photo: show photo for 3 seconds
        - No audio (speed!)
        - No subtitles (speed!)
        - Low resolution (480p)
        - Concat with hard cuts (no crossfade)
        """
        ffmpeg = _check_ffmpeg()
        t_total = time.perf_counter()

        scenes = spec.get("scenes", [])
        if not scenes:
            raise ValueError("No scenes to render")

        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir = out_path.parent / "_hybrid_preview_tmp"
        tmp_dir.mkdir(exist_ok=True)

        clip_paths: list[str] = []
        _SCENE_TYPE_COLORS = {
            "talking_head": "0x3366FF",
            "animated":     "0xFF6633",
            "composite":    "0x33CC66",
            "photo":        "0xFFCC00",
        }

        for i, scene in enumerate(scenes):
            scene_type = scene.get("scene_type", "talking_head")
            color = _SCENE_TYPE_COLORS.get(scene_type, "0x888888")
            clip_out = tmp_dir / f"clip_{i:02d}.mp4"

            image_path = None
            if image_dir:
                for ext in (".png", ".jpg", ".jpeg"):
                    candidate = Path(image_dir) / f"scene_{i:02d}{ext}"
                    if candidate.exists():
                        image_path = candidate
                        break

            if scene_type == "talking_head" and video_path and Path(video_path).exists():
                start_s = scene.get("transcript_reference_start_s", i * 30)
                cmd = [
                    ffmpeg, "-y",
                    "-ss", str(start_s), "-t", "3",
                    "-i", video_path,
                    "-vf", (
                        f"scale=640:360,drawbox=x=0:y=0:w=iw:h=8:"
                        f"color={color}:t=fill,"
                        f"drawtext=text='{scene_type}':"
                        f"fontsize=14:fontcolor=white:x=10:y=14"
                    ),
                    "-an", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p",
                    str(clip_out),
                ]
            elif image_path and image_path.exists():
                cmd = [
                    ffmpeg, "-y",
                    "-loop", "1", "-i", str(image_path), "-t", "3",
                    "-vf", (
                        f"scale=640:360,drawbox=x=0:y=0:w=iw:h=8:"
                        f"color={color}:t=fill,"
                        f"drawtext=text='{scene_type}':"
                        f"fontsize=14:fontcolor=white:x=10:y=14"
                    ),
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p",
                    str(clip_out),
                ]
            else:
                cmd = [
                    ffmpeg, "-y",
                    "-f", "lavfi",
                    "-i", f"color=c=0x222222:s=640x360:d=3:r=24",
                    "-vf", (
                        f"drawbox=x=0:y=0:w=iw:h=8:"
                        f"color={color}:t=fill,"
                        f"drawtext=text='Scene {i} ({scene_type})':"
                        f"fontsize=18:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2"
                    ),
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p",
                    str(clip_out),
                ]

            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if proc.returncode == 0:
                clip_paths.append(str(clip_out))
            else:
                logger.warning("Hybrid preview clip %d failed: %s", i, proc.stderr[-200:])

        if not clip_paths:
            raise RuntimeError("No preview clips were generated")

        self._concat_clips(ffmpeg, clip_paths, out_path)

        self._generate_timeline_image(scenes, out_path.parent / "timeline.png")

        elapsed = time.perf_counter() - t_total
        logger.info(
            "Hybrid preview: %d scenes, %.1fs elapsed → %s",
            len(scenes), elapsed, out_path,
        )

        for f in tmp_dir.iterdir():
            f.unlink(missing_ok=True)
        tmp_dir.rmdir()

        return str(out_path)

    @staticmethod
    def _generate_timeline_image(
        scenes: list[dict[str, Any]],
        output_path: Path,
    ) -> None:
        """Generate a timeline PNG showing scene layout as colored blocks."""
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            logger.debug("Pillow not available for timeline image")
            return

        width = 1200
        height = 80
        img = Image.new("RGB", (width, height), (30, 30, 30))
        draw = ImageDraw.Draw(img)

        colors = {
            "talking_head": (51, 102, 255),
            "animated":     (255, 102, 51),
            "composite":    (51, 204, 102),
            "photo":        (255, 204, 0),
        }

        total_dur = sum(s.get("duration", 10) for s in scenes) or 1
        x = 0
        for i, scene in enumerate(scenes):
            dur = scene.get("duration", 10)
            w = max(2, int((dur / total_dur) * width))
            scene_type = scene.get("scene_type", "talking_head")
            color = colors.get(scene_type, (128, 128, 128))

            draw.rectangle([(x, 0), (x + w - 1, height - 1)], fill=color)

            if w > 20:
                font = _get_font(12)
                draw.text((x + 3, height // 2 - 6), str(i), fill=(255, 255, 255), font=font)

            x += w

        img.save(str(output_path), "PNG")
        logger.info("Timeline image saved: %s", output_path)

    @staticmethod
    def _concat_clips(
        ffmpeg: str,
        clip_paths: list[str],
        output_path: Path,
    ) -> None:
        """Concatenate clips using the FFmpeg concat demuxer."""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False,
            dir=str(output_path.parent),
        ) as f:
            for cp in clip_paths:
                f.write(f"file '{cp}'\n")
            list_path = f.name

        try:
            cmd = [
                ffmpeg, "-y",
                "-f", "concat",
                "-safe", "0",
                "-i", list_path,
                "-c", "copy",
                "-movflags", "+faststart",
                str(output_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Concat failed:\n{proc.stderr[-500:]}"
                )
        finally:
            Path(list_path).unlink(missing_ok=True)
