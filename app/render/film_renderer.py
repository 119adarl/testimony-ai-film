"""
Multi-scene film renderer with crossfade, Ken Burns, audio fades, and film grain.

Renders each scene as an individual clip, then concatenates them with
transitions into a final ``final.mp4``.

Usage::

    from app.render.film_renderer import FilmRenderer

    renderer = FilmRenderer()
    result = renderer.render_film(
        scenes=[
            {"image": "scene_00.png", "audio": "scene_00.wav",
             "subtitle": "I remember...", "duration": 5.0},
            ...
        ],
        output_dir="data/output/project_123",
    )
    print(result.video_path, result.duration_s)

Requires FFmpeg with libx264, aac, and filter support.
"""

from __future__ import annotations

import logging
import os
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CROSSFADE_DURATION = 0.5
_AUDIO_FADE_DURATION = 0.3
_KEN_BURNS_ZOOM = 1.05
_INTERVIEWER_FONTCOLOR = "0xB4DCFF"


def _subtitle_fontcolor(text: str) -> str:
    """Return the FFmpeg fontcolor for subtitle text.

    Interviewer text (wrapped in ``<i>...</i>`` by the diarizer) gets
    a light blue tint; survivor narration stays white.
    """
    if text.startswith("<i>") and text.endswith("</i>"):
        return _INTERVIEWER_FONTCOLOR
    return "white"


def _clean_subtitle(text: str) -> str:
    """Strip ``<i>`` tags and escape for FFmpeg drawtext."""
    clean = text.removeprefix("<i>").removesuffix("</i>")
    return clean.replace("'", "\u2019").replace(":", "\\:")


@dataclass(frozen=True)
class SceneTiming:
    """Timing metadata for a single scene in the final film."""

    index: int
    duration: float
    start_time: float
    end_time: float


@dataclass(frozen=True)
class FrameCheck:
    """Result of verifying a single extracted frame."""

    scene_index: int
    seek_time: float
    is_black: bool
    unique_colors: int
    has_subtitle_area: bool
    passed: bool


@dataclass(frozen=True)
class VerifyResult:
    """Outcome of post-render visual verification."""

    passed: bool
    frame_checks: list[FrameCheck] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FilmResult:
    """Outcome of a full film render."""

    video_path: str
    duration_s: float
    scene_count: int
    width: int
    height: int
    scene_timings: list[SceneTiming] = field(default_factory=list)
    total_film_duration_s: float = 0.0
    verify_result: VerifyResult | None = None


def _check_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise RuntimeError("FFmpeg not found on $PATH.")
    return path


def _probe_duration(file_path: str) -> float:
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


def compute_scene_timings(
    durations: list[float],
    crossfade_duration: float = _CROSSFADE_DURATION,
) -> tuple[list[SceneTiming], float]:
    """Derive per-scene start/end times and total film duration.

    Accounts for crossfade overlap between adjacent scenes.
    Total film duration = sum(durations) - (n-1) * crossfade.

    Returns:
        A tuple of (scene_timings list, total_film_duration).
    """
    if not durations:
        return [], 0.0

    timings: list[SceneTiming] = []
    cursor = 0.0

    for i, dur in enumerate(durations):
        timings.append(SceneTiming(
            index=i,
            duration=round(dur, 3),
            start_time=round(cursor, 3),
            end_time=round(cursor + dur, 3),
        ))
        cursor += dur
        if i < len(durations) - 1:
            cursor -= crossfade_duration

    total = round(cursor, 3)
    return timings, total


def _generate_black_frame(path: str, width: int, height: int) -> None:
    """Generate a black PNG at *path*. Uses Pillow if available, else minimal PNG."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image
        Image.new("RGB", (width, height), color=(0, 0, 0)).save(path)
    except ImportError:
        import zlib
        sig = b"\x89PNG\r\n\x1a\n"
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        raw_row = b"\x00" + b"\x00\x00\x00" * width
        raw_data = raw_row * height
        idat_data = zlib.compress(raw_data)

        def _chunk(ct: bytes, d: bytes) -> bytes:
            c = ct + d
            crc = struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
            return struct.pack(">I", len(d)) + c + crc

        with open(path, "wb") as f:
            f.write(sig)
            f.write(_chunk(b"IHDR", ihdr))
            f.write(_chunk(b"IDAT", idat_data))
            f.write(_chunk(b"IEND", b""))


def _generate_silent_audio(path: str, duration: float) -> None:
    """Generate a silent WAV at *path* using stdlib wave module."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    n = int(duration * 44100)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x00\x00" * n)


_drawtext_cache: bool | None = None
_subtitles_cache: bool | None = None


def _has_subtitles_filter() -> bool:
    """Check once whether the installed FFmpeg has the subtitles filter (libass)."""
    global _subtitles_cache
    if _subtitles_cache is not None:
        return _subtitles_cache
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        _subtitles_cache = False
        return False
    try:
        result = subprocess.run(
            [ffmpeg, "-filters"],
            capture_output=True, text=True, timeout=5,
        )
        _subtitles_cache = "subtitles" in result.stdout
    except Exception:
        _subtitles_cache = False
    return _subtitles_cache


def _probe_video_dimensions(file_path: str) -> tuple[int, int]:
    """Probe video width and height via ffprobe.  Falls back to 1024x576."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 1024, 576
    try:
        result = subprocess.run(
            [ffprobe, "-v", "quiet", "-select_streams", "v:0",
             "-show_entries", "stream=width,height",
             "-of", "csv=p=0:s=x", file_path],
            capture_output=True, text=True, timeout=10,
        )
        parts = result.stdout.strip().split("x")
        if len(parts) == 2:
            return int(parts[0]), int(parts[1])
    except Exception:
        pass
    return 1024, 576


def _srt_timestamp(seconds: float) -> str:
    """Format seconds as SRT timestamp ``HH:MM:SS,mmm``."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _wrap_text(text: str, max_chars: int = 55) -> list[str]:
    """Word-wrap *text* into lines of at most *max_chars* characters."""
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        test = f"{current} {word}".strip()
        if len(test) > max_chars and current:
            lines.append(current)
            current = word
        else:
            current = test
    if current:
        lines.append(current)
    return lines


def _build_srt_entries(
    scenes: list[dict[str, Any]],
    total_duration: float,
    max_lines_per_entry: int = 2,
) -> list[tuple[float, float, str]]:
    """Build ``(start, end, text)`` subtitle entries from scenes.

    Scene boundaries are distributed proportionally by word count
    (matching the audio segmenter logic).  Long narrations are split
    into multiple entries of at most *max_lines_per_entry* wrapped lines.
    """
    if not scenes:
        return []

    word_counts = [
        max(1, len((s.get("narration") or "").split()))
        for s in scenes
    ]
    total_words = sum(word_counts)

    entries: list[tuple[float, float, str]] = []
    cursor = 0.0

    for i, scene in enumerate(scenes):
        proportion = word_counts[i] / total_words
        scene_end = cursor + proportion * total_duration
        if i == len(scenes) - 1:
            scene_end = total_duration

        narration = (scene.get("narration") or "").strip()
        if not narration:
            cursor = scene_end
            continue

        scene_dur = scene_end - cursor
        lines = _wrap_text(narration)
        chunks: list[str] = []
        for j in range(0, len(lines), max_lines_per_entry):
            chunks.append("\n".join(lines[j:j + max_lines_per_entry]))

        if not chunks:
            cursor = scene_end
            continue

        chunk_dur = scene_dur / len(chunks)
        for k, chunk in enumerate(chunks):
            entry_start = cursor + k * chunk_dur
            entry_end = cursor + (k + 1) * chunk_dur
            entries.append((
                round(entry_start, 3),
                round(min(entry_end, total_duration), 3),
                chunk,
            ))

        cursor = scene_end

    return entries


def _write_srt(
    entries: list[tuple[float, float, str]],
    output_path: Path,
) -> None:
    """Write subtitle entries as an SRT file."""
    lines: list[str] = []
    for i, (start, end, text) in enumerate(entries, 1):
        lines.append(str(i))
        lines.append(f"{_srt_timestamp(start)} --> {_srt_timestamp(end)}")
        lines.append(text)
        lines.append("")
    output_path.write_text("\n".join(lines), encoding="utf-8")


def _has_drawtext() -> bool:
    """Check once whether the installed FFmpeg has the drawtext filter."""
    global _drawtext_cache
    if _drawtext_cache is not None:
        return _drawtext_cache
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        _drawtext_cache = False
        return False
    try:
        result = subprocess.run(
            [ffmpeg, "-filters"],
            capture_output=True, text=True, timeout=5,
        )
        _drawtext_cache = "drawtext" in result.stdout
    except Exception:
        _drawtext_cache = False
    return _drawtext_cache


def _burn_subtitle_pillow(
    image_path: str,
    subtitle: str,
    output_path: str,
    font_size: int = 24,
    max_chars: int = 50,
) -> None:
    """Burn subtitle text onto an image using Pillow.

    Used as a fallback when FFmpeg's drawtext filter is unavailable.
    The original image is read, text is drawn at the bottom, and the
    result is saved to *output_path* (may be the same as *image_path*).
    """
    from PIL import Image, ImageDraw, ImageFont

    img = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(img)
    w, h = img.size

    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", font_size)
    except (IOError, OSError):
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", font_size)
        except (IOError, OSError):
            font = ImageFont.load_default()

    words = subtitle.split()
    lines: list[str] = []
    current = ""
    for word in words:
        test = f"{current} {word}".strip()
        if len(test) > max_chars:
            if current:
                lines.append(current)
            current = word
        else:
            current = test
    if current:
        lines.append(current)
    lines = lines[:6]

    line_height = font_size + 6
    total_height = len(lines) * line_height
    y_start = h - total_height - 40

    padding = 10
    draw.rectangle(
        [0, y_start - padding, w, h],
        fill=(0, 0, 0, 0),
    )
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    overlay_draw.rectangle(
        [0, y_start - padding, w, h],
        fill=(0, 0, 0, 140),
    )
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(img)

    for i, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        text_w = bbox[2] - bbox[0]
        x = (w - text_w) // 2
        y = y_start + i * line_height

        for dx, dy in [(-1, -1), (-1, 1), (1, -1), (1, 1), (-2, 0), (2, 0), (0, -2), (0, 2)]:
            draw.text((x + dx, y + dy), line, fill=(0, 0, 0), font=font)
        draw.text((x, y), line, fill=(255, 255, 255), font=font)

    img.save(output_path)


class FilmRenderer:
    """Renders a multi-scene film with transitions and effects.

    Pipeline:
      1. Each scene -> individual clip (image + audio + subtitle + Ken Burns)
      2. Audio fade in/out per clip
      3. Crossfade transitions between clips
      4. Film grain overlay on final composite
      5. Export to final.mp4
    """

    _FAST_CONCAT_THRESHOLD = 8

    def __init__(
        self,
        video_codec: str = "libx264",
        audio_codec: str = "aac",
        pixel_format: str = "yuv420p",
        width: int = 1024,
        height: int = 1024,
        font_size: int = 24,
        crossfade_duration: float = _CROSSFADE_DURATION,
        audio_fade_duration: float = _AUDIO_FADE_DURATION,
        ken_burns_zoom: float = _KEN_BURNS_ZOOM,
        film_grain_intensity: float = 0.03,
        film_grain: bool = True,
    ) -> None:
        self.video_codec = video_codec
        self.audio_codec = audio_codec
        self.pixel_format = pixel_format
        self.width = width
        self.height = height
        self.font_size = font_size
        self.crossfade_duration = crossfade_duration
        self.audio_fade_duration = audio_fade_duration
        self.ken_burns_zoom = ken_burns_zoom
        self.film_grain_intensity = film_grain_intensity
        self.film_grain = film_grain and os.environ.get("FILM_GRAIN", "1") != "0"

    # ── Resolution matching ──────────────────────────────────────────

    @staticmethod
    def _probe_video_resolution(video_path: str) -> tuple[int, int] | None:
        """Return ``(width, height)`` of a video, or ``None`` on failure."""
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            return None
        try:
            result = subprocess.run(
                [
                    ffprobe, "-v", "quiet",
                    "-select_streams", "v:0",
                    "-show_entries", "stream=width,height",
                    "-of", "csv=p=0",
                    video_path,
                ],
                capture_output=True, text=True, timeout=10,
            )
            parts = result.stdout.strip().split(",")
            if len(parts) == 2:
                return int(parts[0]), int(parts[1])
        except Exception:
            pass
        return None

    def _determine_output_resolution(
        self,
        source_video_path: str | None = None,
        image_paths: list[str] | None = None,
    ) -> tuple[int, int]:
        """Choose output resolution based on source material.

        For hybrid films:
        - Source video 16:9 (e.g. 640x360) -> 1280x720
        - Source video 4:3 (e.g. 640x480)  -> 960x720
        - No source video                  -> 1024x576 (widescreen)

        The resolution is always divisible by 2 for H.264 encoding.
        """
        if source_video_path:
            res = self._probe_video_resolution(source_video_path)
            if res:
                sw, sh = res
                aspect = sw / sh if sh > 0 else 16 / 9

                if abs(aspect - 16 / 9) < 0.1:
                    w, h = 1280, 720
                elif abs(aspect - 4 / 3) < 0.1:
                    w, h = 960, 720
                elif aspect > 1.5:
                    w = min(1920, max(1280, sw))
                    h = int(w / aspect)
                else:
                    h = min(1080, max(720, sh))
                    w = int(h * aspect)

                w += w % 2
                h += h % 2
                return w, h

        return 1024, 576

    @staticmethod
    def _crop_to_widescreen(
        image_path: str,
        output_path: str,
        target_w: int = 1280,
        target_h: int = 720,
    ) -> str:
        """Crop a square image to widescreen using rule-of-thirds.

        Instead of letterboxing, this crops the square image to 16:9.
        The crop is biased toward the upper third (where faces and
        figures typically appear in testimony illustrations).

        Returns the path to the cropped image.
        """
        try:
            from PIL import Image as _PILImage

            img = _PILImage.open(image_path)
            iw, ih = img.size

            target_aspect = target_w / target_h
            img_aspect = iw / ih

            if abs(img_aspect - target_aspect) < 0.05:
                img.save(output_path)
                return output_path

            if img_aspect < target_aspect:
                crop_h = int(iw / target_aspect)
                top = int(ih * 0.28) - crop_h // 2
                top = max(0, min(top, ih - crop_h))
                img = img.crop((0, top, iw, top + crop_h))
            else:
                crop_w = int(ih * target_aspect)
                left = (iw - crop_w) // 2
                img = img.crop((left, 0, left + crop_w, ih))

            img = img.resize((target_w, target_h), _PILImage.LANCZOS)
            img.save(output_path)
            return output_path
        except Exception:
            logger.debug(
                "Widescreen crop failed for %s — using original", image_path,
            )
            return image_path

    def _generate_title_card(
        self,
        output_dir: Path,
        *,
        title: str,
        speaker_name: str = "",
        year_recorded: int | str = "",
        source_archive: str = "",
        duration: float = 5.0,
    ) -> tuple[str, str, float]:
        """Create a dignified title card image and matching silent audio.

        Returns ``(image_path, audio_path, duration)``.
        """
        from PIL import Image, ImageDraw, ImageFont

        _BG = (44, 24, 16)       # dark brown #2C1810
        _CREAM = (245, 230, 211)  # warm cream #F5E6D3
        _GOLD = (196, 163, 90)    # muted gold #C4A35A

        img = Image.new("RGB", (self.width, self.height), color=_BG)
        draw = ImageDraw.Draw(img)

        def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
            for path in (
                "/System/Library/Fonts/Helvetica.ttc",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ):
                try:
                    return ImageFont.truetype(path, size)
                except (IOError, OSError):
                    continue
            return ImageFont.load_default()

        font_title = _load_font(48)
        font_speaker = _load_font(32)
        font_meta = _load_font(20)

        elements: list[tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont, tuple[int, int, int]]] = []
        elements.append((title, font_title, _CREAM))
        if speaker_name:
            elements.append((speaker_name, font_speaker, _CREAM))
        meta_parts = [str(year_recorded)] if year_recorded else []
        if source_archive:
            meta_parts.append(source_archive)
        if meta_parts:
            elements.append((" \u00b7 ".join(meta_parts), font_meta, _GOLD))

        line_gap = 20
        total_text_h = sum(
            draw.textbbox((0, 0), txt, font=fnt)[3] - draw.textbbox((0, 0), txt, font=fnt)[1]
            for txt, fnt, _ in elements
        ) + line_gap * (len(elements) - 1)

        y = (self.height - total_text_h) // 2
        for txt, fnt, color in elements:
            bbox = draw.textbbox((0, 0), txt, font=fnt)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            x = (self.width - tw) // 2
            draw.text((x, y), txt, fill=color, font=fnt)
            y += th + line_gap

        m = 30
        draw.rectangle([m, m, self.width - 1 - m, self.height - 1 - m],
                        outline=_CREAM, width=1)
        draw.rectangle([m + 4, m + 4, self.width - 1 - m - 4, self.height - 1 - m - 4],
                        outline=_CREAM, width=1)

        output_dir.mkdir(parents=True, exist_ok=True)
        img_path = str(output_dir / "title_card.png")
        aud_path = str(output_dir / "title_card.wav")

        img.save(img_path)
        _generate_silent_audio(aud_path, duration)
        logger.info("Title card generated: %s (%.1fs)", img_path, duration)

        return img_path, aud_path, duration

    def _render_scene_clip(
        self,
        *,
        image_path: str,
        audio_path: str,
        subtitle_text: str,
        clip_path: str,
        scene_index: int,
        duration: float | None = None,
        pause_after: float = 0.0,
        static: bool = False,
        ambient_path: str | None = None,
        audio_fade_in: float | None = None,
        audio_fade_out: float | None = None,
        ambient_volume: float = 1.0,
    ) -> float:
        """Render one scene with Ken Burns zoom + subtitle + audio fades.

        Args:
            duration:     Real audio duration in seconds.  When provided the
                          renderer uses this value directly instead of probing.
                          Falls back to ffprobe if ``None``.
            pause_after:  Seconds of silence to append after the narration
                          audio ends.  The image is held (Ken Burns continues)
                          for the pause duration.
            static:       When True the image is shown without Ken Burns zoom
                          (used for title cards).
            ambient_path: Optional WAV file with ambient drone to mix under
                          the narration audio.
        """
        ffmpeg = _check_ffmpeg()

        if duration is not None and duration > 0:
            audio_dur = duration
        else:
            audio_dur = _probe_duration(audio_path)
        if audio_dur <= 0:
            audio_dur = 5.0
            logger.warning(
                "Scene %d: could not determine duration — defaulting to %.1fs",
                scene_index, audio_dur,
            )

        clip_duration = audio_dur + max(0.0, pause_after)

        if static:
            vf_parts = [
                f"scale={self.width}:{self.height}:force_original_aspect_ratio=decrease,"
                f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:color=#1a1a1a,"
                f"fps=25",
            ]
        else:
            z = self.ken_burns_zoom
            vf_parts = [
                f"scale={self.width * 2}:{self.height * 2},"
                f"zoompan=z='min(zoom+{(z - 1) / (clip_duration * 25):.6f},{z})':"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={int(clip_duration * 25)}:s={self.width}x{self.height}:fps=25",
            ]

        if os.environ.get("COLOR_GRADE", "testimony") != "none":
            scene_vf = self._scene_type_vf("animated")
            if scene_vf:
                vf_parts.append(scene_vf)

        actual_image = image_path
        if subtitle_text and _has_drawtext():
            escaped = _clean_subtitle(subtitle_text)
            fc = _subtitle_fontcolor(subtitle_text)
            vf_parts.append(
                f"drawtext=text='{escaped}'"
                f":fontsize={self.font_size}"
                f":fontcolor={fc}:borderw=2:bordercolor=black"
                f":x=(w-text_w)/2:y=h-th-40"
            )
        elif subtitle_text:
            logger.debug(
                "Attempting Pillow subtitle burn for scene %d", scene_index,
            )
            try:
                sub_img = Path(clip_path).parent / f"sub_{scene_index:02d}.png"
                _burn_subtitle_pillow(
                    image_path, subtitle_text, str(sub_img),
                    font_size=self.font_size,
                )
                if sub_img.exists() and sub_img.stat().st_size > 0:
                    actual_image = str(sub_img)
                    logger.info(
                        "Scene %d: subtitle burned via Pillow → %s (%d bytes)",
                        scene_index, sub_img.name, sub_img.stat().st_size,
                    )
                else:
                    logger.warning(
                        "Scene %d: Pillow burn produced empty/missing file — "
                        "subtitle skipped",
                        scene_index,
                    )
            except Exception:
                logger.warning(
                    "Scene %d: Pillow subtitle burn failed — subtitle skipped",
                    scene_index, exc_info=True,
                )

        vf = ",".join(vf_parts)

        fade_in = audio_fade_in if audio_fade_in is not None else self.audio_fade_duration
        fade_out = audio_fade_out if audio_fade_out is not None else self.audio_fade_duration

        af_parts: list[str] = []
        if fade_in > 0:
            af_parts.append(f"afade=t=in:st=0:d={fade_in}")
        if fade_out > 0:
            fade_out_start = max(0, audio_dur - fade_out)
            af_parts.append(f"afade=t=out:st={fade_out_start:.2f}:d={fade_out}")
        if pause_after > 0:
            af_parts.append("apad")
        af = ",".join(af_parts) if af_parts else "anull"

        if ambient_path and Path(ambient_path).exists():
            amb_vol = f"volume={ambient_volume:.2f}" if ambient_volume != 1.0 else ""
            amb_chain = f"[2:a]{amb_vol}[amb]" if amb_vol else ""
            amb_ref = "[amb]" if amb_vol else "[2:a]"
            fc_parts_a = [f"[1:a]{af}[narr]"]
            if amb_chain:
                fc_parts_a.append(amb_chain)
            fc_parts_a.append(
                f"[narr]{amb_ref}amix=inputs=2:duration=first:dropout_transition=3[aout]"
            )
            fc = ";".join(fc_parts_a)
            cmd = [
                ffmpeg, "-y",
                "-loop", "1",
                "-i", actual_image,
                "-i", audio_path,
                "-i", ambient_path,
                "-vf", vf,
                "-filter_complex", fc,
                "-map", "0:v",
                "-map", "[aout]",
                "-c:v", self.video_codec,
                "-c:a", self.audio_codec,
                "-b:a", "192k",
                "-pix_fmt", self.pixel_format,
                "-t", f"{clip_duration:.3f}",
                clip_path,
            ]
        else:
            cmd = [
                ffmpeg, "-y",
                "-loop", "1",
                "-i", actual_image,
                "-i", audio_path,
                "-vf", vf,
                "-af", af,
                "-c:v", self.video_codec,
                "-c:a", self.audio_codec,
                "-b:a", "192k",
                "-pix_fmt", self.pixel_format,
                "-t", f"{clip_duration:.3f}",
                clip_path,
            ]

        logger.info(
            "Rendering scene clip %d → %s (audio=%.1fs + pause=%.1fs = %.1fs)",
            scene_index, clip_path, audio_dur, pause_after, clip_duration,
        )
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg scene clip {scene_index} failed (rc={proc.returncode}):\n"
                f"{proc.stderr[-500:]}"
            )

        return _probe_duration(clip_path) or clip_duration

    def _render_composite_scene_clip(
        self,
        *,
        video_clip_path: str,
        image_path: str,
        audio_path: str,
        subtitle_text: str,
        clip_path: str,
        scene_index: int,
        duration: float,
        head_ratio: float = 0.4,
        pause_after: float = 0.0,
        ambient_path: str | None = None,
        audio_fade_in: float | None = None,
        audio_fade_out: float | None = None,
        ambient_volume: float = 1.0,
    ) -> float:
        """Render a composite scene: talking head then dissolve to B-roll.

        The first *head_ratio* portion shows the survivor speaking on camera,
        then crossfades to the B-roll image with Ken Burns for the remainder.
        Audio plays continuously throughout.

        Args:
            video_clip_path: Path to the talking-head video clip for this scene.
            image_path:      Path to the B-roll image.
            audio_path:      Path to the scene audio (WAV).
            head_ratio:      Fraction of scene duration for the talking head
                             (0.0 = all B-roll, 1.0 = all talking head).
            pause_after:     Seconds of silence appended after the narration.
        """
        ffmpeg = _check_ffmpeg()

        if duration <= 0:
            duration = _probe_duration(audio_path)
        if duration <= 0:
            duration = 5.0

        clip_duration = duration + max(0.0, pause_after)

        if head_ratio >= 0.95:
            return self._render_video_only_clip(
                video_clip_path=video_clip_path,
                audio_path=audio_path,
                subtitle_text=subtitle_text,
                clip_path=clip_path,
                scene_index=scene_index,
                duration=duration,
                pause_after=pause_after,
                ambient_path=ambient_path,
            )

        xfade_dur = min(1.0, duration * 0.12)
        head_dur = max(1.0, duration * head_ratio)
        broll_visual_dur = clip_duration - head_dur + xfade_dur
        xfade_offset = max(0.5, head_dur - xfade_dur)

        z = self.ken_burns_zoom
        broll_frames = int(broll_visual_dur * 25) + 50

        fc_parts: list[str] = []

        head_chain = (
            f"[0:v]scale={self.width}:{self.height}:"
            f"force_original_aspect_ratio=decrease,"
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setpts=PTS-STARTPTS,fps=25"
        )
        if os.environ.get("COLOR_GRADE", "testimony") != "none":
            head_chain += ",eq=saturation=0.9"
        head_chain += "[head]"
        fc_parts.append(head_chain)

        fc_parts.append(
            f"[1:v]scale={self.width * 2}:{self.height * 2},"
            f"zoompan=z='min(zoom+{(z - 1) / max(1, broll_visual_dur * 25):.8f},{z})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={broll_frames}:s={self.width}x{self.height}:fps=25[broll]"
        )

        fc_parts.append(
            f"[head][broll]xfade=transition=fade:"
            f"duration={xfade_dur:.2f}:offset={xfade_offset:.2f}[xout]"
        )

        sub_filter = ""
        if subtitle_text and _has_drawtext():
            escaped = _clean_subtitle(subtitle_text)
            fc = _subtitle_fontcolor(subtitle_text)
            sub_filter = (
                f",[xout]drawtext=text='{escaped}'"
                f":fontsize={self.font_size}"
                f":fontcolor={fc}:borderw=2:bordercolor=black"
                f":x=(w-text_w)/2:y=h-th-40[vout]"
            )
        else:
            sub_filter = ";[xout]copy[vout]"

        if sub_filter.startswith(","):
            fc_parts[-1] = fc_parts[-1].replace("[xout]", "") + sub_filter
        else:
            fc_parts.append(sub_filter.lstrip(";"))

        fade_in = audio_fade_in if audio_fade_in is not None else self.audio_fade_duration
        fade_out = audio_fade_out if audio_fade_out is not None else self.audio_fade_duration

        af_parts: list[str] = []
        if fade_in > 0:
            af_parts.append(f"afade=t=in:st=0:d={fade_in}")
        if fade_out > 0:
            fade_out_start = max(0, duration - fade_out)
            af_parts.append(
                f"afade=t=out:st={fade_out_start:.2f}:d={fade_out}"
            )
        if pause_after > 0:
            af_parts.append("apad")
        af_str = ",".join(af_parts) if af_parts else "anull"

        audio_input_idx = 2
        if ambient_path and Path(ambient_path).exists():
            fc_parts.append(
                f"[{audio_input_idx}:a]{af_str}[narr];"
                f"[narr][3:a]amix=inputs=2:duration=first:dropout_transition=3[aout]"
            )
            audio_inputs = ["-i", audio_path, "-i", ambient_path]
            audio_map = "[aout]"
        else:
            fc_parts.append(f"[{audio_input_idx}:a]{af_str}[aout]")
            audio_inputs = ["-i", audio_path]
            audio_map = "[aout]"

        filter_complex = ";\n".join(fc_parts)

        cmd = [
            ffmpeg, "-y",
            "-i", video_clip_path,
            "-loop", "1", "-i", image_path,
            *audio_inputs,
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", audio_map,
            "-c:v", self.video_codec,
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-t", f"{clip_duration:.3f}",
            clip_path,
        ]

        logger.info(
            "Rendering composite scene %d → %s "
            "(head=%.1fs [%.0f%%] + broll=%.1fs, total=%.1fs)",
            scene_index, Path(clip_path).name,
            head_dur, head_ratio * 100,
            clip_duration - head_dur, clip_duration,
        )
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

        if proc.returncode != 0:
            logger.warning(
                "Composite render failed for scene %d — falling back to image-only.\n%s",
                scene_index, proc.stderr[-300:],
            )
            return self._render_scene_clip(
                image_path=image_path,
                audio_path=audio_path,
                subtitle_text=subtitle_text,
                clip_path=clip_path,
                scene_index=scene_index,
                duration=duration,
                pause_after=pause_after,
                ambient_path=ambient_path,
            )

        return _probe_duration(clip_path) or clip_duration

    def _render_photo_scene_clip(
        self,
        *,
        image_path: str,
        audio_path: str,
        clip_path: str,
        scene_index: int,
        duration: float | None = None,
        pause_after: float = 0.0,
        sepia: bool = False,
        ambient_path: str | None = None,
        audio_fade_in: float | None = None,
        audio_fade_out: float | None = None,
        ambient_volume: float = 1.0,
    ) -> float:
        """Render a photo scene with slow Ken Burns and archival desaturation.

        Photos get a very gentle zoom (1.02x) and reduced saturation for
        an archival feel.  No subtitle overlay — the image speaks for itself.
        Optional sepia tint for historical photos.
        """
        ffmpeg = _check_ffmpeg()

        if duration is not None and duration > 0:
            audio_dur = duration
        else:
            audio_dur = _probe_duration(audio_path)
        if audio_dur <= 0:
            audio_dur = 5.0

        clip_duration = audio_dur + max(0.0, pause_after)
        slow_zoom = 1.02
        frames = int(clip_duration * 25)

        vf_parts = [
            f"scale={self.width * 2}:{self.height * 2},"
            f"zoompan=z='min(zoom+{(slow_zoom - 1) / max(1, frames):.8f},{slow_zoom})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={self.width}x{self.height}:fps=25",
        ]
        if os.environ.get("COLOR_GRADE", "testimony") != "none":
            vf_parts.append("eq=saturation=0.6")
            if sepia:
                vf_parts.append("colorbalance=rs=0.15:gs=0.05:bs=-0.15")

        vf = ",".join(vf_parts)

        fade_in = audio_fade_in if audio_fade_in is not None else self.audio_fade_duration
        fade_out = audio_fade_out if audio_fade_out is not None else self.audio_fade_duration

        af_parts: list[str] = []
        if fade_in > 0:
            af_parts.append(f"afade=t=in:st=0:d={fade_in}")
        if fade_out > 0:
            fade_out_start = max(0, audio_dur - fade_out)
            af_parts.append(f"afade=t=out:st={fade_out_start:.2f}:d={fade_out}")
        if pause_after > 0:
            af_parts.append("apad")
        af = ",".join(af_parts) if af_parts else "anull"

        if ambient_path and Path(ambient_path).exists():
            amb_vol = f"volume={ambient_volume:.2f}" if ambient_volume != 1.0 else ""
            amb_chain = f"[2:a]{amb_vol}[amb]" if amb_vol else ""
            amb_ref = "[amb]" if amb_vol else "[2:a]"
            fc_parts_a = [f"[1:a]{af}[narr]"]
            if amb_chain:
                fc_parts_a.append(amb_chain)
            fc_parts_a.append(
                f"[narr]{amb_ref}amix=inputs=2:duration=first:dropout_transition=3[aout]"
            )
            fc = ";".join(fc_parts_a)
            cmd = [
                ffmpeg, "-y",
                "-loop", "1", "-i", image_path,
                "-i", audio_path,
                "-i", ambient_path,
                "-vf", vf,
                "-filter_complex", fc,
                "-map", "0:v",
                "-map", "[aout]",
                "-c:v", self.video_codec,
                "-c:a", self.audio_codec,
                "-b:a", "192k",
                "-pix_fmt", self.pixel_format,
                "-t", f"{clip_duration:.3f}",
                clip_path,
            ]
        else:
            cmd = [
                ffmpeg, "-y",
                "-loop", "1", "-i", image_path,
                "-i", audio_path,
                "-vf", vf,
                "-af", af,
                "-c:v", self.video_codec,
                "-c:a", self.audio_codec,
                "-b:a", "192k",
                "-pix_fmt", self.pixel_format,
                "-t", f"{clip_duration:.3f}",
                clip_path,
            ]

        logger.info(
            "Rendering photo scene %d → %s (%.1fs, sepia=%s)",
            scene_index, Path(clip_path).name, clip_duration, sepia,
        )
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg photo scene {scene_index} failed "
                f"(rc={proc.returncode}):\n{proc.stderr[-500:]}"
            )

        return _probe_duration(clip_path) or clip_duration

    def _render_video_only_clip(
        self,
        *,
        video_clip_path: str,
        audio_path: str,
        subtitle_text: str,
        clip_path: str,
        scene_index: int,
        duration: float,
        pause_after: float = 0.0,
        ambient_path: str | None = None,
        audio_fade_in: float | None = None,
        audio_fade_out: float | None = None,
        ambient_volume: float = 1.0,
    ) -> float:
        """Render a scene using only the talking-head video (no B-roll)."""
        ffmpeg = _check_ffmpeg()

        clip_duration = duration + max(0.0, pause_after)

        vf_parts = [
            f"scale={self.width}:{self.height}:"
            f"force_original_aspect_ratio=decrease,"
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps=25",
        ]

        if os.environ.get("COLOR_GRADE", "testimony") != "none":
            scene_vf = self._scene_type_vf("talking_head")
            if scene_vf:
                vf_parts.append(scene_vf)

        if subtitle_text and _has_drawtext():
            escaped = _clean_subtitle(subtitle_text)
            fc = _subtitle_fontcolor(subtitle_text)
            vf_parts.append(
                f"drawtext=text='{escaped}'"
                f":fontsize={self.font_size}"
                f":fontcolor={fc}:borderw=2:bordercolor=black"
                f":x=(w-text_w)/2:y=h-th-40"
            )

        vf = ",".join(vf_parts)

        fade_in = audio_fade_in if audio_fade_in is not None else self.audio_fade_duration
        fade_out = audio_fade_out if audio_fade_out is not None else self.audio_fade_duration

        af_parts: list[str] = []
        if fade_in > 0:
            af_parts.append(f"afade=t=in:st=0:d={fade_in}")
        if fade_out > 0:
            fade_out_start = max(0, duration - fade_out)
            af_parts.append(
                f"afade=t=out:st={fade_out_start:.2f}:d={fade_out}"
            )
        if pause_after > 0:
            af_parts.append("apad")
        af = ",".join(af_parts) if af_parts else "anull"

        cmd = [
            ffmpeg, "-y",
            "-i", video_clip_path,
            "-i", audio_path,
            "-vf", vf,
            "-af", af,
            "-map", "0:v",
            "-map", "1:a",
            "-c:v", self.video_codec,
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-shortest",
            "-t", f"{clip_duration:.3f}",
            clip_path,
        ]

        logger.info(
            "Rendering video-only scene %d → %s (%.1fs)",
            scene_index, Path(clip_path).name, clip_duration,
        )
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg video-only scene {scene_index} failed "
                f"(rc={proc.returncode}):\n{proc.stderr[-500:]}"
            )

        return _probe_duration(clip_path) or clip_duration

    def _concat_with_crossfade(
        self,
        clip_paths: list[str],
        output_path: str,
    ) -> None:
        """Concatenate clips with video crossfade and audio crossfade."""
        ffmpeg = _check_ffmpeg()

        if len(clip_paths) == 1:
            shutil.copy2(clip_paths[0], output_path)
            return

        durations = [_probe_duration(p) for p in clip_paths]

        inputs: list[str] = []
        for p in clip_paths:
            inputs.extend(["-i", p])

        n = len(clip_paths)
        cf = self.crossfade_duration

        filter_lines: list[str] = []

        for i in range(n):
            filter_lines.append(f"[{i}:v]setpts=PTS-STARTPTS[v{i}];")
            filter_lines.append(f"[{i}:a]asetpts=PTS-STARTPTS[a{i}];")

        if n == 2:
            offset = max(0, durations[0] - cf)
            filter_lines.append(
                f"[v0][v1]xfade=transition=fade:duration={cf}:offset={offset:.2f}[vout];"
            )
            filter_lines.append(
                f"[a0][a1]acrossfade=d={cf}:c1=tri:c2=tri[aout]"
            )
        else:
            prev_v = "v0"
            prev_a = "a0"
            cumulative = 0.0
            for i in range(1, n):
                cumulative += durations[i - 1] - cf
                out_v = "vout" if i == n - 1 else f"xv{i}"
                out_a = "aout" if i == n - 1 else f"xa{i}"
                filter_lines.append(
                    f"[{prev_v}][v{i}]xfade=transition=fade:"
                    f"duration={cf}:offset={cumulative:.2f}[{out_v}];"
                )
                filter_lines.append(
                    f"[{prev_a}][a{i}]acrossfade=d={cf}:c1=tri:c2=tri[{out_a}]"
                    + (";" if i < n - 1 else "")
                )
                prev_v = out_v
                prev_a = out_a

        filter_complex = "\n".join(filter_lines)

        cmd = [
            ffmpeg, "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", "[aout]",
            "-c:v", self.video_codec,
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-movflags", "+faststart",
            output_path,
        ]

        logger.info("Concatenating %d clips with crossfade", len(clip_paths))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg concat failed (rc={proc.returncode}):\n"
                f"{proc.stderr[-500:]}"
            )

    _HEAVY_TONES = frozenset({"grief", "despair", "fear", "mournful", "traumatic"})
    _BOUNDARY_FADE_S = 0.3
    _GRIEF_SILENCE_S = 1.5
    _CLOSING_SILENCE_S = 1.0

    def _prepare_audio_transitions(
        self,
        scenes: list[dict[str, Any]],
    ) -> None:
        """Set per-scene audio fade and silence parameters in place.

        Applies the following rules:
        - Fade-out at the end of a talking-head scene when the next
          scene is animated (no video).
        - Fade-in at the start of an animated scene when the previous
          scene was talking-head.
        - 1--2 seconds of silence after scenes with grief/despair tone.
        - 1 second of silence before the final scene (closing).
        """
        n = len(scenes)
        for i, scene in enumerate(scenes):
            scene.setdefault("audio_fade_in", 0.0)
            scene.setdefault("audio_fade_out", 0.0)
            scene.setdefault("silence_before_s", 0.0)
            scene.setdefault("silence_after_s", 0.0)

            stype = scene.get("scene_type", "")
            tone = scene.get("tone", "neutral")

            prev_type = scenes[i - 1].get("scene_type", "") if i > 0 else ""
            next_type = scenes[i + 1].get("scene_type", "") if i < n - 1 else ""

            if stype == "talking_head" and next_type == "animated":
                scene["audio_fade_out"] = max(
                    scene["audio_fade_out"], self._BOUNDARY_FADE_S,
                )
            if stype == "animated" and prev_type == "talking_head":
                scene["audio_fade_in"] = max(
                    scene["audio_fade_in"], self._BOUNDARY_FADE_S,
                )

            if tone in self._HEAVY_TONES:
                scene["silence_after_s"] = max(
                    scene["silence_after_s"], self._GRIEF_SILENCE_S,
                )

            if i == n - 2 and n > 2:
                scenes[n - 1]["silence_before_s"] = max(
                    scenes[n - 1].get("silence_before_s", 0.0),
                    self._CLOSING_SILENCE_S,
                )

    @staticmethod
    def _generate_silence_clip(
        output_path: str,
        duration_s: float,
        width: int,
        height: int,
        reference_clip: str | None = None,
    ) -> str:
        """Generate a short black-frame clip with silence for insertion."""
        ffmpeg = _check_ffmpeg()
        channels = 2
        sample_rate = 44100
        if reference_clip and Path(reference_clip).exists():
            ffprobe = shutil.which("ffprobe")
            if ffprobe:
                try:
                    r = subprocess.run(
                        [
                            ffprobe, "-v", "quiet",
                            "-select_streams", "a:0",
                            "-show_entries", "stream=channels,sample_rate",
                            "-of", "csv=p=0",
                            reference_clip,
                        ],
                        capture_output=True, text=True, timeout=10,
                    )
                    parts = r.stdout.strip().split(",")
                    if len(parts) == 2:
                        channels = int(parts[0])
                        sample_rate = int(parts[1])
                except Exception:
                    pass
        cmd = [
            ffmpeg, "-y",
            "-f", "lavfi", "-i",
            f"color=c=black:s={width}x{height}:d={duration_s:.3f}:r=25",
            "-f", "lavfi", "-i",
            f"anullsrc=channel_layout={'stereo' if channels >= 2 else 'mono'}"
            f":sample_rate={sample_rate}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-t", f"{duration_s:.3f}",
            output_path,
        ]
        subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return output_path

    @staticmethod
    def _transition_for_pair(from_type: str, to_type: str) -> tuple[str, float]:
        """Choose transition style and duration based on scene types.

        Returns ``(ffmpeg_xfade_transition_name, duration_seconds)``.

        Transition matrix:
            TALKING_HEAD → ANIMATED  : fade      1.5s  (gentle entry)
            ANIMATED → TALKING_HEAD  : fadeblack  1.0s  (through black)
            TALKING_HEAD → TALKING_HEAD: dissolve  0.5s  (minimal breath)
            ANIMATED → ANIMATED      : fade      0.8s  (smooth flow)
            TALKING_HEAD → PHOTO     : fadeblack  1.0s  (respectful pause)
            PHOTO → TALKING_HEAD     : fade      1.0s
            PHOTO → ANIMATED         : dissolve  1.0s
            COMPOSITE → any          : fade      0.8s  (already has xfade)
            any → any (default)      : fade      0.5s
        """
        key = (from_type, to_type)
        matrix: dict[tuple[str, str], tuple[str, float]] = {
            ("talking_head", "animated"):    ("fade", 1.5),
            ("animated", "talking_head"):    ("fadeblack", 1.0),
            ("talking_head", "talking_head"): ("dissolve", 0.5),
            ("animated", "animated"):        ("fade", 0.8),
            ("talking_head", "photo"):       ("fadeblack", 1.0),
            ("photo", "talking_head"):       ("fade", 1.0),
            ("photo", "animated"):           ("dissolve", 1.0),
            ("animated", "photo"):           ("fadeblack", 1.0),
            ("photo", "photo"):              ("dissolve", 0.8),
        }
        if key in matrix:
            return matrix[key]
        if from_type == "composite":
            return ("fade", 0.8)
        if to_type == "composite":
            return ("fade", 0.8)
        return ("fade", _CROSSFADE_DURATION)

    def _generate_black_hold(
        self,
        output_path: str,
        duration: float = 0.5,
        reference_clip: str | None = None,
    ) -> str:
        """Generate a short black video+silence clip for emotional pauses.

        When *reference_clip* is provided, the audio channel layout and
        sample rate are probed from it so the black hold is concat-safe.
        """
        ffmpeg = _check_ffmpeg()

        channels = "mono"
        sample_rate = 44100
        if reference_clip and Path(reference_clip).exists():
            try:
                probe = subprocess.run(
                    [ffmpeg.replace("ffmpeg", "ffprobe"),
                     "-v", "error",
                     "-select_streams", "a:0",
                     "-show_entries", "stream=channels,sample_rate",
                     "-of", "csv=p=0",
                     reference_clip],
                    capture_output=True, text=True, timeout=10,
                )
                parts = probe.stdout.strip().split(",")
                if len(parts) == 2:
                    sample_rate = int(parts[0])
                    ch_count = int(parts[1])
                    channels = "stereo" if ch_count >= 2 else "mono"
            except Exception:
                pass

        cmd = [
            ffmpeg, "-y",
            "-f", "lavfi", "-i",
            f"color=c=black:s={self.width}x{self.height}:d={duration}:r=25",
            "-f", "lavfi", "-i",
            f"anullsrc=r={sample_rate}:cl={channels}",
            "-c:v", self.video_codec,
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-shortest",
            "-t", f"{duration:.3f}",
            output_path,
        ]
        subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return output_path

    def _concat_with_typed_transitions(
        self,
        clip_paths: list[str],
        scene_types: list[str],
        output_path: str,
        scene_tones: list[str] | None = None,
    ) -> None:
        """Concatenate clips using per-pair transition styles.

        Each adjacent pair of clips gets a transition chosen by
        ``_transition_for_pair`` based on the scene types involved.

        When *scene_tones* is provided and an outgoing scene has an
        emotionally heavy tone (grief/despair/fear) while the incoming
        scene has a different tone, a 0.5 s black hold is inserted
        between them to give the viewer a moment to breathe.
        """
        ffmpeg = _check_ffmpeg()

        if len(clip_paths) == 1:
            shutil.copy2(clip_paths[0], output_path)
            return

        tones = scene_tones or ["neutral"] * len(clip_paths)

        expanded_clips: list[str] = []
        expanded_types: list[str] = []
        tmp_dir = Path(output_path).parent

        for i, clip in enumerate(clip_paths):
            expanded_clips.append(clip)
            expanded_types.append(scene_types[i] if i < len(scene_types) else "animated")

            if i < len(clip_paths) - 1:
                out_tone = tones[i].lower().strip() if i < len(tones) else "neutral"
                in_tone = tones[i + 1].lower().strip() if (i + 1) < len(tones) else "neutral"
                if out_tone in self._HEAVY_TONES and out_tone != in_tone:
                    bh_path = str(tmp_dir / f"black_hold_{i:02d}.mp4")
                    self._generate_black_hold(
                        bh_path, duration=0.5, reference_clip=clip,
                    )
                    if Path(bh_path).exists() and Path(bh_path).stat().st_size > 0:
                        expanded_clips.append(bh_path)
                        expanded_types.append("_black")
                        logger.info(
                            "Inserted 0.5s black hold after scene %d "
                            "(tone=%s → %s)",
                            i, out_tone, in_tone,
                        )

        durations = [_probe_duration(p) for p in expanded_clips]

        inputs: list[str] = []
        for p in expanded_clips:
            inputs.extend(["-i", p])

        n = len(expanded_clips)
        filter_lines: list[str] = []

        for i in range(n):
            filter_lines.append(f"[{i}:v]setpts=PTS-STARTPTS[v{i}];")
            filter_lines.append(f"[{i}:a]asetpts=PTS-STARTPTS[a{i}];")

        prev_v = "v0"
        prev_a = "a0"
        running_dur = durations[0]

        for i in range(1, n):
            ft = expanded_types[i - 1]
            tt = expanded_types[i]
            if "_black" in (ft, tt):
                trans, dur = "fade", 0.3
            else:
                trans, dur = self._transition_for_pair(ft, tt)

            dur = min(dur, running_dur * 0.4, durations[i] * 0.4)
            offset = max(0, running_dur - dur)
            running_dur = offset + durations[i]

            out_v = "vout" if i == n - 1 else f"xv{i}"
            out_a = "aout" if i == n - 1 else f"xa{i}"
            filter_lines.append(
                f"[{prev_v}][v{i}]xfade=transition={trans}:"
                f"duration={dur:.2f}:offset={offset:.2f}[{out_v}];"
            )
            filter_lines.append(
                f"[{prev_a}][a{i}]acrossfade=d={dur:.2f}:c1=tri:c2=tri"
                f"[{out_a}]" + (";" if i < n - 1 else "")
            )
            prev_v = out_v
            prev_a = out_a

        filter_complex = "\n".join(filter_lines)

        cmd = [
            ffmpeg, "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", "[aout]",
            "-c:v", self.video_codec,
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-movflags", "+faststart",
            output_path,
        ]

        logger.info(
            "Concatenating %d clips (%d with black holds) with typed transitions",
            len(clip_paths), len(expanded_clips) - len(clip_paths),
        )
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

        if proc.returncode != 0:
            logger.warning(
                "Typed-transition concat failed — falling back to standard "
                "crossfade.\n%s",
                proc.stderr[-300:],
            )
            self._concat_with_crossfade(clip_paths, output_path)

    def _concat_demuxer(
        self,
        clip_paths: list[str],
        output_path: str,
    ) -> None:
        """Concatenate clips using the FFmpeg concat demuxer (fast, no re-encode).

        Used for large clip counts (>{threshold}) where the crossfade
        filter_complex becomes prohibitively slow.  Trades crossfade
        transitions for a massive speed improvement.
        """
        ffmpeg = _check_ffmpeg()

        if len(clip_paths) == 1:
            shutil.copy2(clip_paths[0], output_path)
            return

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", prefix="concat_", delete=False,
        ) as f:
            list_path = f.name
            for p in clip_paths:
                f.write(f"file '{p}'\n")

        try:
            cmd = [
                ffmpeg, "-y",
                "-f", "concat",
                "-safe", "0",
                "-i", list_path,
                "-c", "copy",
                "-movflags", "+faststart",
                output_path,
            ]

            logger.info(
                "Fast concat (demuxer): %d clips → %s",
                len(clip_paths), output_path,
            )
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)

            if proc.returncode != 0:
                raise RuntimeError(
                    f"FFmpeg concat demuxer failed (rc={proc.returncode}):\n"
                    f"{proc.stderr[-500:]}"
                )
        finally:
            Path(list_path).unlink(missing_ok=True)

    # ── Color grading ──────────────────────────────────────────────────

    _GRADE_FILTERS: dict[str, str] = {
        "testimony": (
            "eq=brightness=0.02:contrast=1.1:saturation=0.85,"
            "colorbalance=rs=0.03:bs=-0.02"
        ),
        "archival": (
            "eq=saturation=0.4:contrast=1.05,"
            "colorbalance=rs=0.12:gs=0.04:bs=-0.10"
        ),
        "warm": (
            "eq=brightness=0.01:saturation=0.95,"
            "colorbalance=rs=0.06:gs=0.02:bs=-0.04"
        ),
    }

    @staticmethod
    def _scene_type_vf(scene_type: str) -> str:
        """Return a video-filter snippet for per-scene-type colour treatment.

        Applied during individual scene rendering to reduce visual clash
        between footage types.
        """
        if scene_type == "talking_head":
            return "eq=saturation=0.9"
        if scene_type == "animated":
            return "colorbalance=rs=0.02:gs=0.01"
        if scene_type == "photo":
            return "eq=saturation=0.6,colorbalance=rs=0.10:gs=0.03:bs=-0.08"
        return ""

    def _apply_color_grade(
        self,
        input_path: str,
        output_path: str,
        grade: str = "testimony",
    ) -> None:
        """Apply colour grading via FFmpeg filters.

        Grades:
        - ``testimony``: warm shadows, slightly desaturated, soft contrast
        - ``archival``:  heavy desaturation, sepia tint
        - ``warm``:      golden-hour warmth, soft
        - ``none``:      no-op (copy)
        """
        if grade == "none":
            shutil.copy2(input_path, output_path)
            return

        ffmpeg = _check_ffmpeg()
        vf = self._GRADE_FILTERS.get(grade, self._GRADE_FILTERS["testimony"])

        cmd = [
            ffmpeg, "-y",
            "-i", input_path,
            "-vf", vf,
            "-c:v", self.video_codec,
            "-c:a", "copy",
            "-pix_fmt", self.pixel_format,
            "-movflags", "+faststart",
            output_path,
        ]

        logger.info("Applying color grade %r", grade)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

        if proc.returncode != 0:
            logger.warning(
                "Color grade %r failed (rc=%d) — copying ungraded.\n%s",
                grade, proc.returncode, proc.stderr[-300:],
            )
            shutil.copy2(input_path, output_path)

    @staticmethod
    def _generate_lut(
        tone: str,
        output_path: str | Path,
    ) -> str:
        """Generate a minimal 3D LUT (.cube) tuned to the film's dominant tone.

        The LUT applies a subtle colour cast:
        - grief / mournful / traumatic: cool, slightly darker
        - resilience / hope / joyful: warmer, slightly brighter
        - neutral / other: near-identity with minimal warmth

        Returns the path to the written ``.cube`` file.
        """
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        size = 17
        tone_lower = tone.strip().lower()

        if tone_lower in ("grief", "mournful", "traumatic", "somber", "fear"):
            r_scale, g_scale, b_scale = 0.95, 0.96, 1.02
            brightness = -0.01
        elif tone_lower in ("resilience", "resilient", "hope", "hopeful", "joyful"):
            r_scale, g_scale, b_scale = 1.03, 1.01, 0.97
            brightness = 0.01
        else:
            r_scale, g_scale, b_scale = 1.01, 1.00, 0.99
            brightness = 0.0

        lines = [
            f"TITLE \"{tone} testimony grade\"",
            f"LUT_3D_SIZE {size}",
            "",
        ]
        for b_i in range(size):
            for g_i in range(size):
                for r_i in range(size):
                    r = r_i / (size - 1)
                    g = g_i / (size - 1)
                    b = b_i / (size - 1)
                    r_out = max(0.0, min(1.0, r * r_scale + brightness))
                    g_out = max(0.0, min(1.0, g * g_scale + brightness))
                    b_out = max(0.0, min(1.0, b * b_scale + brightness))
                    lines.append(f"{r_out:.6f} {g_out:.6f} {b_out:.6f}")

        out.write_text("\n".join(lines), encoding="utf-8")
        logger.info("LUT generated: tone=%s → %s", tone, out.name)
        return str(out)

    def _apply_final_post(
        self,
        input_path: str,
        output_path: str,
        grade: str = "testimony",
        lut_path: str | None = None,
    ) -> None:
        """Apply film grain, colour grade, and optional LUT in a single pass.

        Combines all post-processing into one FFmpeg invocation to avoid
        redundant re-encodes.
        """
        ffmpeg = _check_ffmpeg()
        vf_parts: list[str] = []

        if self.film_grain:
            intensity = self.film_grain_intensity
            vf_parts.append(f"noise=alls={int(intensity * 100)}:allf=t+u")

        if grade != "none":
            grade_vf = self._GRADE_FILTERS.get(grade, "")
            if grade_vf:
                vf_parts.append(grade_vf)

        if lut_path and Path(lut_path).exists():
            escaped = lut_path.replace("\\", "/").replace(":", "\\:")
            vf_parts.append(f"lut3d='{escaped}'")

        if not vf_parts:
            shutil.copy2(input_path, output_path)
            logger.info("No post-processing needed — copied directly")
            return

        vf = ",".join(vf_parts)
        cmd = [
            ffmpeg, "-y",
            "-i", input_path,
            "-vf", vf,
            "-c:v", self.video_codec,
            "-c:a", "copy",
            "-pix_fmt", self.pixel_format,
            "-movflags", "+faststart",
            output_path,
        ]

        logger.info(
            "Applying final post-processing: grain=%s, grade=%s, lut=%s",
            self.film_grain, grade, bool(lut_path),
        )
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

        if proc.returncode != 0:
            logger.warning(
                "Post-processing failed (rc=%d) — trying grain-only fallback.\n%s",
                proc.returncode, proc.stderr[-300:],
            )
            if self.film_grain:
                self._apply_film_grain(input_path, output_path)
            else:
                shutil.copy2(input_path, output_path)

    def _apply_film_grain(self, input_path: str, output_path: str) -> None:
        """Add a subtle film grain overlay to the final video."""
        ffmpeg = _check_ffmpeg()

        intensity = self.film_grain_intensity
        vf = f"noise=alls={int(intensity * 100)}:allf=t+u"

        cmd = [
            ffmpeg, "-y",
            "-i", input_path,
            "-vf", vf,
            "-c:v", self.video_codec,
            "-c:a", "copy",
            "-pix_fmt", self.pixel_format,
            "-movflags", "+faststart",
            output_path,
        ]

        logger.info("Applying film grain (intensity=%.2f)", intensity)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)

        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg grain failed (rc={proc.returncode}):\n"
                f"{proc.stderr[-500:]}"
            )

    def _verify_subtitles(
        self,
        video_path: str,
        duration: float,
    ) -> None:
        """Extract a frame at ~50% and check for subtitle text presence."""
        ffmpeg = _check_ffmpeg()
        seek = max(0.5, duration * 0.5)

        with tempfile.TemporaryDirectory(prefix="sub_verify_") as tmpdir:
            frame_path = str(Path(tmpdir) / "verify.png")
            proc = subprocess.run(
                [ffmpeg, "-y", "-ss", f"{seek:.2f}", "-i", video_path,
                 "-frames:v", "1", frame_path],
                capture_output=True, text=True, timeout=30,
            )
            if proc.returncode != 0 or not Path(frame_path).exists():
                logger.warning("Subtitle verify: could not extract frame")
                return

            try:
                from PIL import Image
                frame = Image.open(frame_path).convert("RGB")
                w, h = frame.size
                bottom = frame.crop((0, int(h * 0.8), w, h))
                unique_colors = len(set(list(bottom.getdata())))

                if unique_colors >= self._MIN_COLOR_DIVERSITY:
                    logger.info(
                        "Subtitle verify PASS: %d unique colors in bottom 20%%",
                        unique_colors,
                    )
                else:
                    logger.warning(
                        "Subtitle verify WARN: only %d unique colors in "
                        "bottom 20%% (threshold %d) — subtitles may be missing",
                        unique_colors, self._MIN_COLOR_DIVERSITY,
                    )
            except Exception:
                logger.debug(
                    "Subtitle verify: Pillow check skipped", exc_info=True,
                )

    _MIN_COLOR_DIVERSITY = 40

    def verify_output(
        self,
        video_path: str,
        scene_timings: list[SceneTiming],
        has_title_card: bool = False,
    ) -> VerifyResult:
        """Extract a frame from each scene's midpoint and check visual quality.

        Checks that frames are not all-black, have reasonable colour
        diversity, and show bright pixels in the subtitle area (bottom
        20%).  This is advisory — it never raises.

        When *has_title_card* is True, scene index 0 (the title card)
        is excluded from checks because its low colour diversity and
        absence of bottom subtitles are by design.
        """
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return VerifyResult(passed=True, warnings=["ffmpeg not found — skipped"])

        checks: list[FrameCheck] = []
        warnings: list[str] = []

        with tempfile.TemporaryDirectory(prefix="verify_output_") as tmpdir:
            for timing in scene_timings:
                if has_title_card and timing.index == 0:
                    logger.info("Scene 0 (title card) — skipped from verification")
                    continue

                seek = timing.start_time + timing.duration / 2
                frame_path = str(Path(tmpdir) / f"frame_{timing.index:02d}.png")

                try:
                    proc = subprocess.run(
                        [ffmpeg, "-y", "-ss", f"{seek:.2f}", "-i", video_path,
                         "-frames:v", "1", "-update", "1", frame_path],
                        capture_output=True, text=True, timeout=10,
                    )
                    if proc.returncode != 0 or not Path(frame_path).exists():
                        warnings.append(f"scene {timing.index}: frame extraction failed")
                        continue
                except Exception as exc:
                    warnings.append(f"scene {timing.index}: frame extraction error: {exc}")
                    continue

                try:
                    from PIL import Image

                    frame = Image.open(frame_path).convert("RGB")
                    pixels = list(frame.getdata())
                    total = len(pixels)

                    pixel_sum = sum(r + g + b for r, g, b in pixels)
                    is_black = pixel_sum < total * 3 * 5

                    unique_colors = len(set(pixels[:10000]))

                    w, h = frame.size
                    bottom = list(frame.crop((0, int(h * 0.8), w, h)).getdata())
                    bright_in_bottom = sum(
                        1 for r, g, b in bottom if r > 200 and g > 200 and b > 200
                    )
                    has_subtitle_area = (bright_in_bottom / max(1, len(bottom))) > 0.005

                    passed = not is_black and unique_colors > self._MIN_COLOR_DIVERSITY

                    check = FrameCheck(
                        scene_index=timing.index,
                        seek_time=round(seek, 2),
                        is_black=is_black,
                        unique_colors=unique_colors,
                        has_subtitle_area=has_subtitle_area,
                        passed=passed,
                    )
                    checks.append(check)

                    if is_black:
                        warnings.append(f"scene {timing.index}: frame is all black at {seek:.1f}s")
                    if unique_colors <= self._MIN_COLOR_DIVERSITY:
                        warnings.append(
                            f"scene {timing.index}: low colour diversity ({unique_colors} colours)"
                        )
                    if not has_subtitle_area:
                        warnings.append(f"scene {timing.index}: no subtitles detected in bottom 20%")

                except Exception as exc:
                    warnings.append(f"scene {timing.index}: Pillow analysis failed: {exc}")

        passed_count = sum(1 for c in checks if c.passed)
        total_checked = len(checks)
        all_passed = passed_count == total_checked and total_checked > 0
        label = "content scenes" if has_title_card else "scenes"
        logger.info(
            "Verification: %d/%d %s OK%s",
            passed_count, total_checked, label,
            "" if all_passed else f" — {len(warnings)} warning(s)",
        )
        for w in warnings:
            logger.warning("Verify: %s", w)

        return VerifyResult(passed=all_passed, frame_checks=checks, warnings=warnings)

    @staticmethod
    def _dominant_tone(scenes: list[dict[str, Any]]) -> str:
        """Return the most common tone string across scenes."""
        from collections import Counter
        tones = [s.get("tone", "neutral") for s in scenes if s.get("tone")]
        if not tones:
            return "neutral"
        return Counter(tones).most_common(1)[0][0]

    def render_film(
        self,
        scenes: list[dict[str, Any]],
        output_dir: str | Path,
        output_filename: str = "final.mp4",
        has_title_card: bool = False,
    ) -> FilmResult:
        """Render a complete multi-scene film.

        Args:
            scenes: List of dicts with keys:
                - ``image``: path to scene image
                - ``audio``: path to scene audio
                - ``subtitle``: narration text (optional)
                - ``duration``: real audio duration in seconds (optional
                  but strongly recommended — avoids probing)
            output_dir:      Directory for the final film.
            output_filename: Name of the output file.

        Returns:
            A ``FilmResult`` with the path, duration, scene count,
            and per-scene timing.
        """
        if not scenes:
            raise ValueError("No scenes to render.")

        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        final_path = out / output_filename

        t0 = time.perf_counter()
        real_durations: list[float] = []

        self._prepare_audio_transitions(scenes)

        with tempfile.TemporaryDirectory(prefix="testimony_render_") as tmpdir:
            tmp = Path(tmpdir)
            clip_paths: list[str] = []

            ambient_enabled = os.environ.get("AMBIENT_AUDIO", "1") != "0"
            ambient_tone = self._dominant_tone(scenes) if ambient_enabled else "neutral"
            if ambient_enabled:
                logger.info(
                    "Ambient audio ENABLED (dominant tone=%s, %d scenes)",
                    ambient_tone, len(scenes),
                )

            scene_types: list[str] = []
            scene_tones: list[str] = []

            for i, scene in enumerate(scenes):
                scene_type = scene.get("scene_type", "")

                # ── Silence before this scene ─────────────────
                sil_before = scene.get("silence_before_s", 0.0)
                if sil_before > 0:
                    sil_path = str(tmp / f"sil_before_{i:02d}.mp4")
                    ref = clip_paths[-1] if clip_paths else None
                    self._generate_silence_clip(
                        sil_path, sil_before,
                        self.width, self.height,
                        reference_clip=ref,
                    )
                    if Path(sil_path).exists():
                        clip_paths.append(sil_path)
                        real_durations.append(sil_before)
                        scene_types.append("silence")
                        scene_tones.append("neutral")
                        logger.info(
                            "Scene %d: inserted %.1fs silence before",
                            i, sil_before,
                        )

                # ── Ambient audio ─────────────────────────────
                ambient_wav: str | None = None
                amb_vol = 1.0
                if scene_type == "talking_head":
                    amb_vol = 0.15
                elif scene_type == "animated":
                    amb_vol = 1.4
                elif scene_type == "photo":
                    amb_vol = 0.8

                if ambient_enabled:
                    scene_dur = scene.get("duration") or 10.0
                    clip_total = scene_dur + scene.get("pause_after", 0.0)
                    amb_path = tmp / f"amb_{i:02d}.wav"
                    try:
                        from app.audio.ambient import generate_ambient_track
                        generate_ambient_track(
                            duration_s=clip_total,
                            tone=scene.get("tone", ambient_tone),
                            output_path=amb_path,
                        )
                        ambient_wav = str(amb_path)
                    except Exception:
                        logger.debug("Ambient slice %d failed", i, exc_info=True)

                clip_file = str(tmp / f"clip_{i:02d}.mp4")

                fade_kw = dict(
                    audio_fade_in=scene.get("audio_fade_in"),
                    audio_fade_out=scene.get("audio_fade_out"),
                    ambient_volume=amb_vol,
                )

                if scene_type == "talking_head" and scene.get("video_clip") and Path(scene["video_clip"]).exists():
                    clip_dur = self._render_video_only_clip(
                        video_clip_path=scene["video_clip"],
                        audio_path=scene["audio"],
                        subtitle_text=scene.get("subtitle", ""),
                        clip_path=clip_file,
                        scene_index=i,
                        duration=scene.get("duration") or 10.0,
                        pause_after=scene.get("pause_after", 0.0),
                        ambient_path=ambient_wav,
                        **fade_kw,
                    )
                elif scene_type == "animated":
                    clip_dur = self._render_scene_clip(
                        image_path=scene["image"],
                        audio_path=scene["audio"],
                        subtitle_text=scene.get("subtitle", ""),
                        clip_path=clip_file,
                        scene_index=i,
                        duration=scene.get("duration"),
                        pause_after=scene.get("pause_after", 0.0),
                        ambient_path=ambient_wav,
                        **fade_kw,
                    )
                elif scene_type == "photo":
                    clip_dur = self._render_photo_scene_clip(
                        image_path=scene["image"],
                        audio_path=scene["audio"],
                        clip_path=clip_file,
                        scene_index=i,
                        duration=scene.get("duration"),
                        pause_after=scene.get("pause_after", 0.0),
                        sepia=scene.get("sepia", False),
                        ambient_path=ambient_wav,
                        **fade_kw,
                    )
                elif scene_type == "composite" and scene.get("video_clip") and Path(scene["video_clip"]).exists():
                    clip_dur = self._render_composite_scene_clip(
                        video_clip_path=scene["video_clip"],
                        image_path=scene["image"],
                        audio_path=scene["audio"],
                        subtitle_text=scene.get("subtitle", ""),
                        clip_path=clip_file,
                        scene_index=i,
                        duration=scene.get("duration") or 10.0,
                        head_ratio=scene.get("head_ratio", 0.4),
                        pause_after=scene.get("pause_after", 0.0),
                        ambient_path=ambient_wav,
                        **fade_kw,
                    )
                elif scene.get("video_clip") and Path(scene["video_clip"]).exists():
                    clip_dur = self._render_composite_scene_clip(
                        video_clip_path=scene["video_clip"],
                        image_path=scene["image"],
                        audio_path=scene["audio"],
                        subtitle_text=scene.get("subtitle", ""),
                        clip_path=clip_file,
                        scene_index=i,
                        duration=scene.get("duration") or 10.0,
                        head_ratio=scene.get("head_ratio", 0.4),
                        pause_after=scene.get("pause_after", 0.0),
                        ambient_path=ambient_wav,
                        **fade_kw,
                    )
                else:
                    clip_dur = self._render_scene_clip(
                        image_path=scene["image"],
                        audio_path=scene["audio"],
                        subtitle_text=scene.get("subtitle", ""),
                        clip_path=clip_file,
                        scene_index=i,
                        duration=scene.get("duration"),
                        pause_after=scene.get("pause_after", 0.0),
                        static=scene.get("static", False),
                        ambient_path=ambient_wav,
                        **fade_kw,
                    )

                scene_types.append(scene_type or ("composite" if scene.get("video_clip") else "animated"))
                scene_tones.append(scene.get("tone", "neutral"))
                real_durations.append(clip_dur)
                clip_paths.append(clip_file)

                # ── Silence after this scene ──────────────────
                sil_after = scene.get("silence_after_s", 0.0)
                if sil_after > 0:
                    sil_path = str(tmp / f"sil_after_{i:02d}.mp4")
                    self._generate_silence_clip(
                        sil_path, sil_after,
                        self.width, self.height,
                        reference_clip=clip_file,
                    )
                    if Path(sil_path).exists():
                        clip_paths.append(sil_path)
                        real_durations.append(sil_after)
                        scene_types.append("silence")
                        scene_tones.append("neutral")
                        logger.info(
                            "Scene %d: inserted %.1fs silence after",
                            i, sil_after,
                        )

            if len(clip_paths) == 1:
                concat_path = clip_paths[0]
            elif len(clip_paths) > self._FAST_CONCAT_THRESHOLD:
                concat_path = str(tmp / "concat.mp4")
                self._concat_demuxer(clip_paths, concat_path)
            elif len(scene_types) == len(clip_paths) and any(scene_types):
                concat_path = str(tmp / "concat.mp4")
                self._concat_with_typed_transitions(
                    clip_paths, scene_types, concat_path,
                    scene_tones=scene_tones,
                )
            else:
                concat_path = str(tmp / "concat.mp4")
                self._concat_with_crossfade(clip_paths, concat_path)

            color_grade = os.environ.get("COLOR_GRADE", "testimony")
            lut_file: str | None = None
            if color_grade != "none":
                lut_path = tmp / "testimony.cube"
                lut_file = self._generate_lut(ambient_tone, str(lut_path))

            if self.film_grain or color_grade != "none":
                self._apply_final_post(
                    concat_path, str(final_path),
                    grade=color_grade, lut_path=lut_file,
                )
            else:
                shutil.copy2(concat_path, str(final_path))
                logger.info("No post-processing — copied directly")

        elapsed_ms = (time.perf_counter() - t0) * 1000
        probed_duration = _probe_duration(str(final_path))

        has_subtitles = any(s.get("subtitle") for s in scenes)
        if has_subtitles:
            self._verify_subtitles(str(final_path), probed_duration)

        timings, total_film = compute_scene_timings(
            real_durations, self.crossfade_duration,
        )

        verify = None
        try:
            verify = self.verify_output(str(final_path), timings, has_title_card=has_title_card)
        except Exception:
            logger.warning("Post-render verification failed", exc_info=True)

        logger.info(
            "Film complete: %s (probed=%.1fs, computed=%.1fs, "
            "%d scenes, %.0f ms render)",
            final_path, probed_duration, total_film,
            len(scenes), elapsed_ms,
        )

        return FilmResult(
            video_path=str(final_path),
            duration_s=round(probed_duration, 2),
            scene_count=len(scenes),
            width=self.width,
            height=self.height,
            scene_timings=timings,
            total_film_duration_s=total_film,
            verify_result=verify,
        )

    def render_from_filmspec(
        self,
        spec: dict[str, Any],
        image_paths: list[str],
        audio_paths: list[str],
        output_dir: str | Path,
        output_filename: str = "final.mp4",
        audio_durations: list[float] | None = None,
        video_clip_paths: list[str] | None = None,
    ) -> FilmResult:
        """Build the final film from a FilmSpec and its generated assets.

        When *video_clip_paths* is provided (one per scene), each scene
        is rendered as a composite: the survivor speaking on camera for
        the first portion, then crossfading to the B-roll image with
        Ken Burns for the remainder.  The head/B-roll ratio varies by
        scene position (more talking head at the start and end).

        Args:
            spec:              A validated FilmSpec dict with ``scenes``.
            image_paths:       Ordered list of image file paths (one per scene).
            audio_paths:       Ordered list of audio file paths (one per scene).
            output_dir:        Directory for the final film.
            output_filename:   Name of the output file.
            audio_durations:   Real durations in seconds, one per scene.
            video_clip_paths:  Optional list of talking-head video clips
                               (one per scene).  ``None`` entries fall back
                               to image-only rendering.

        Returns:
            A ``FilmResult`` with the video path, duration, timing,
            and scene count.
        """
        scenes = spec.get("scenes", [])
        if not scenes:
            raise ValueError("FilmSpec contains no scenes.")

        n = len(scenes)
        if len(image_paths) != n:
            raise ValueError(
                f"Image count ({len(image_paths)}) does not match "
                f"scene count ({n})."
            )
        if len(audio_paths) != n:
            raise ValueError(
                f"Audio count ({len(audio_paths)}) does not match "
                f"scene count ({n})."
            )

        if audio_durations is not None and len(audio_durations) != n:
            raise ValueError(
                f"Duration count ({len(audio_durations)}) does not match "
                f"scene count ({n})."
            )

        if video_clip_paths and len(video_clip_paths) != n:
            raise ValueError(
                f"Video clip count ({len(video_clip_paths)}) does not match "
                f"scene count ({n})."
            )

        # ── Resolve output resolution from source material ────
        first_video = None
        if video_clip_paths:
            first_video = next(
                (p for p in video_clip_paths if p and Path(p).exists()),
                None,
            )
        det_w, det_h = self._determine_output_resolution(
            source_video_path=first_video,
            image_paths=image_paths,
        )
        if det_w != self.width or det_h != self.height:
            logger.info(
                "Resolution adapted: %dx%d → %dx%d (from source material)",
                self.width, self.height, det_w, det_h,
            )
            self.width = det_w
            self.height = det_h

        widescreen_mode = os.environ.get("WIDESCREEN_CROP", "1") != "0"
        target_aspect = self.width / self.height if self.height > 0 else 16 / 9

        for i, (img, aud) in enumerate(zip(image_paths, audio_paths)):
            if not Path(img).exists():
                logger.warning("Scene %d image missing — generating black frame: %s", i, img)
                _generate_black_frame(img, self.width, self.height)
            elif widescreen_mode and target_aspect > 1.2:
                try:
                    from PIL import Image as _PILImg
                    with _PILImg.open(img) as _check:
                        iw, ih = _check.size
                    img_aspect = iw / ih
                    if abs(img_aspect - 1.0) < 0.15:
                        scene_type = ""
                        if i < len(scenes):
                            scene_type = scenes[i].get("scene_type", "")
                        if scene_type != "photo":
                            cropped = str(Path(img).parent / f"ws_{Path(img).name}")
                            self._crop_to_widescreen(
                                img, cropped,
                                target_w=self.width, target_h=self.height,
                            )
                            if Path(cropped).exists() and Path(cropped).stat().st_size > 0:
                                image_paths[i] = cropped
                except Exception:
                    pass
            if not Path(aud).exists():
                logger.warning("Scene %d audio missing — generating silent audio: %s", i, aud)
                dur = audio_durations[i] if audio_durations and i < len(audio_durations) else 5.0
                _generate_silent_audio(aud, dur)

        render_scenes: list[dict[str, Any]] = []
        title_card_added = False

        title = spec.get("title")
        if title:
            try:
                tc_img, tc_aud, tc_dur = self._generate_title_card(
                    Path(output_dir),
                    title=title,
                    speaker_name=spec.get("speaker_name", ""),
                    year_recorded=spec.get("year_recorded", ""),
                    source_archive=spec.get("source_archive", ""),
                )
                render_scenes.append({
                    "image": tc_img,
                    "audio": tc_aud,
                    "subtitle": "",
                    "duration": tc_dur,
                    "pause_after": 0.0,
                    "static": True,
                })
                title_card_added = True
            except Exception:
                logger.warning(
                    "Title card generation failed — skipping", exc_info=True,
                )

        has_video = video_clip_paths and any(
            p and Path(p).exists() for p in video_clip_paths
        )
        if has_video:
            logger.info(
                "Documentary mode: %d video clips available for %d scenes",
                sum(1 for p in video_clip_paths if p and Path(p).exists()),  # type: ignore[union-attr]
                n,
            )

        for i, scene in enumerate(scenes):
            head_ratio = 0.40
            if i == 0:
                head_ratio = 0.65
            elif i == n - 1:
                head_ratio = 0.80
            elif i == 1:
                head_ratio = 0.50

            vid_clip = None
            if video_clip_paths and i < len(video_clip_paths):
                vid_clip = video_clip_paths[i]
                if vid_clip and not Path(vid_clip).exists():
                    vid_clip = None

            entry: dict[str, Any] = {
                "image": image_paths[i],
                "audio": audio_paths[i],
                "subtitle": scene.get("narration", ""),
                "duration": (
                    audio_durations[i] if audio_durations is not None
                    else scene.get("duration")
                ),
                "pause_after": scene.get("pause_after_seconds", 0.0),
                "tone": scene.get("tone", "neutral"),
            }

            if scene.get("scene_type"):
                entry["scene_type"] = scene["scene_type"]
            if scene.get("sepia"):
                entry["sepia"] = True

            if vid_clip:
                entry["video_clip"] = vid_clip
                entry["head_ratio"] = scene.get("head_ratio", head_ratio)
                if not entry.get("scene_type"):
                    entry["scene_type"] = "composite"

            render_scenes.append(entry)

        return self.render_film(
            scenes=render_scenes,
            output_dir=output_dir,
            output_filename=output_filename,
            has_title_card=title_card_added,
        )

    def _burn_subtitles_ffmpeg(
        self,
        source_video: str,
        srt_path: str,
        output_path: str,
    ) -> None:
        """Burn subtitles via the native ffmpeg subtitles filter (fast path).

        Requires ffmpeg built with libass (``_has_subtitles_filter()``).
        """
        ffmpeg = _check_ffmpeg()

        force_style = (
            "FontName=Helvetica,"
            "FontSize=22,"
            "PrimaryColour=&H00FFFFFF,"
            "OutlineColour=&H00000000,"
            "BackColour=&H80000000,"
            "BorderStyle=4,"
            "Outline=1,"
            "Shadow=0,"
            "MarginV=40"
        )

        srt_escaped = srt_path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        vf = f"subtitles='{srt_escaped}':force_style='{force_style}'"

        cmd = [
            ffmpeg, "-y",
            "-i", source_video,
            "-vf", vf,
            "-c:v", self.video_codec,
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-movflags", "+faststart",
            output_path,
        ]

        logger.info(
            "Burning subtitles via ffmpeg subtitles filter (fast path): %s",
            Path(srt_path).name,
        )

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError(
                f"ffmpeg subtitles filter failed (rc={proc.returncode}):\n"
                f"{proc.stderr[-500:]}"
            )

        logger.info("ffmpeg subtitle burn complete → %s", output_path)

    def _burn_subtitles_pyav(
        self,
        source_video: str,
        srt_entries: list[tuple[float, float, str]],
        output_path: str,
        width: int,
        height: int,
    ) -> None:
        """Burn subtitles onto a video using PyAV for decoding and Pillow for text.

        Optimisations over the naive approach:
        - Pre-renders subtitle band images and caches them by text key
        - Reuses the cached band for consecutive frames with identical text
        - Skips Pillow compositing entirely for frames with no active subtitle
        """
        import av
        from PIL import Image, ImageDraw, ImageFont

        def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
            for path in (
                "/System/Library/Fonts/Helvetica.ttc",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            ):
                try:
                    return ImageFont.truetype(path, size)
                except (IOError, OSError):
                    continue
            return ImageFont.load_default()

        font = _load_font(self.font_size)

        band_cache: dict[str, Image.Image] = {}

        _INTERVIEWER_COLOR = (180, 220, 255)

        def _render_subtitle_band(text: str) -> Image.Image:
            """Pre-render a subtitle overlay band (RGBA) for reuse.

            Text wrapped in ``<i>...</i>`` (non-primary speaker) is
            rendered in a distinct blue-white colour.
            """
            if text in band_cache:
                return band_cache[text]

            is_italic = text.startswith("<i>") and text.endswith("</i>")
            clean = text.removeprefix("<i>").removesuffix("</i>") if is_italic else text
            fg_color = _INTERVIEWER_COLOR if is_italic else (255, 255, 255)

            lines = clean.split("\n")[:3]
            line_height = self.font_size + 6
            total_text_h = len(lines) * line_height
            y_start = height - total_text_h - 40

            band = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(band)
            draw.rectangle(
                [0, y_start - 10, width, height],
                fill=(0, 0, 0, 140),
            )
            for i, line in enumerate(lines):
                bbox = draw.textbbox((0, 0), line, font=font)
                text_w = bbox[2] - bbox[0]
                x = (width - text_w) // 2
                y = y_start + i * line_height
                for dx, dy in [(-1, -1), (-1, 1), (1, -1), (1, 1)]:
                    draw.text(
                        (x + dx, y + dy), line,
                        fill=(0, 0, 0), font=font,
                    )
                draw.text((x, y), line, fill=fg_color, font=font)

            band_cache[text] = band
            return band

        ffmpeg = _check_ffmpeg()
        encode_cmd = [
            ffmpeg, "-y",
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            "-s", f"{width}x{height}",
            "-r", "25",
            "-i", "pipe:0",
            "-i", source_video,
            "-map", "0:v",
            "-map", "1:a",
            "-c:v", self.video_codec,
            "-c:a", self.audio_codec,
            "-b:a", "192k",
            "-pix_fmt", self.pixel_format,
            "-movflags", "+faststart",
            "-shortest",
            output_path,
        ]

        logger.info(
            "Burning %d subtitle entries via PyAV + Pillow [optimised] (%dx%d)",
            len(srt_entries), width, height,
        )

        encode_proc = subprocess.Popen(
            encode_cmd, stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )

        container = av.open(source_video)
        video_stream = container.streams.video[0]
        video_stream.thread_type = "AUTO"

        frame_count = 0
        prev_text: str | None = None
        prev_band: Image.Image | None = None

        for frame in container.decode(video=0):
            ts = float(frame.pts * video_stream.time_base)

            img = frame.to_image().convert("RGB")
            if img.size != (width, height):
                img = img.resize((width, height), Image.LANCZOS)

            active_text: str | None = None
            for start, end, text in srt_entries:
                if start <= ts < end:
                    active_text = text
                    break

            if active_text:
                if active_text == prev_text and prev_band is not None:
                    band = prev_band
                else:
                    band = _render_subtitle_band(active_text)
                    prev_text = active_text
                    prev_band = band

                img = Image.alpha_composite(
                    img.convert("RGBA"), band,
                ).convert("RGB")
            else:
                prev_text = None
                prev_band = None

            encode_proc.stdin.write(img.tobytes())  # type: ignore[union-attr]
            frame_count += 1

            if frame_count % 500 == 0:
                logger.debug(
                    "PyAV subtitle burn: %d frames processed (%.1fs)",
                    frame_count, ts,
                )

        container.close()
        encode_proc.stdin.close()  # type: ignore[union-attr]
        encode_proc.wait(timeout=120)

        if encode_proc.returncode != 0:
            stderr = (encode_proc.stderr.read() or b"").decode()[-500:]
            raise RuntimeError(
                f"Subtitle encode failed (rc={encode_proc.returncode}):\n"
                f"{stderr}"
            )

        logger.info(
            "PyAV subtitle burn complete: %d frames (%d cached bands) → %s",
            frame_count, len(band_cache), output_path,
        )

    def render_from_source_video(
        self,
        source_video: str,
        scenes: list[dict[str, Any]],
        output_dir: str | Path,
        title: str | None = None,
        speaker_name: str = "",
        year: int | str = "",
        source_archive: str = "",
        output_filename: str = "final.mp4",
        subtitle_blocks: list[dict[str, Any]] | None = None,
    ) -> FilmResult:
        """Render final video from original footage with burned subtitles.

        Instead of compositing generated images, this method takes the
        original video recording, burns scene narration as timed
        subtitles, optionally prepends a title card, and outputs the
        final film.

        When *subtitle_blocks* is provided (from Whisper), subtitles
        are precisely aligned to speech.  Otherwise timing is estimated
        proportionally by word count.
        """
        ffmpeg = _check_ffmpeg()
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)

        det_w, det_h = self._determine_output_resolution(
            source_video_path=source_video,
        )
        if det_w != self.width or det_h != self.height:
            logger.info(
                "Source-video resolution adapted: %dx%d → %dx%d",
                self.width, self.height, det_w, det_h,
            )
            self.width = det_w
            self.height = det_h
        final_path = out / output_filename

        t0 = time.perf_counter()

        video_duration = _probe_duration(source_video)
        if video_duration <= 0:
            raise ValueError(
                f"Source video has zero or negative duration: {source_video}"
            )

        vid_w, vid_h = _probe_video_dimensions(source_video)
        logger.info(
            "Source video: %s (%.1fs, %dx%d)",
            Path(source_video).name, video_duration, vid_w, vid_h,
        )

        if subtitle_blocks:
            srt_entries = [
                (blk["start_s"], blk["end_s"], blk["text"])
                for blk in subtitle_blocks
            ]
            logger.info(
                "Subtitle entries: %d (Whisper-timed)",
                len(srt_entries),
            )
        else:
            srt_entries = _build_srt_entries(scenes, video_duration)
            logger.info(
                "Subtitle entries: %d (proportional, from %d scenes)",
                len(srt_entries), len(scenes),
            )

        with tempfile.TemporaryDirectory(prefix="testimony_srcvid_") as tmpdir:
            tmp = Path(tmpdir)

            subtitled_path = str(tmp / "subtitled.mp4")

            if srt_entries and _has_subtitles_filter():
                srt_file = tmp / "subs.srt"
                _write_srt(srt_entries, srt_file)
                try:
                    self._burn_subtitles_ffmpeg(
                        source_video, str(srt_file), subtitled_path,
                    )
                    logger.info("Fast path (ffmpeg subtitles filter) succeeded")
                except RuntimeError:
                    logger.warning(
                        "ffmpeg subtitles filter failed — "
                        "falling back to PyAV + Pillow",
                        exc_info=True,
                    )
                    self._burn_subtitles_pyav(
                        source_video, srt_entries, subtitled_path,
                        vid_w, vid_h,
                    )
            elif srt_entries:
                self._burn_subtitles_pyav(
                    source_video, srt_entries, subtitled_path,
                    vid_w, vid_h,
                )
            else:
                cmd = [
                    ffmpeg, "-y",
                    "-i", source_video,
                    "-c:v", self.video_codec,
                    "-c:a", self.audio_codec,
                    "-b:a", "192k",
                    "-pix_fmt", self.pixel_format,
                    "-movflags", "+faststart",
                    subtitled_path,
                ]
                proc = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=600,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"Source video re-encode failed "
                        f"(rc={proc.returncode}):\n{proc.stderr[-500:]}"
                    )

            clips_to_concat: list[str] = []
            tc_duration = 0.0

            if title:
                orig_w, orig_h = self.width, self.height
                self.width, self.height = vid_w, vid_h
                try:
                    tc_img, tc_aud, tc_dur = self._generate_title_card(
                        tmp,
                        title=title,
                        speaker_name=speaker_name,
                        year_recorded=year,
                        source_archive=source_archive,
                    )
                finally:
                    self.width, self.height = orig_w, orig_h

                title_clip = str(tmp / "title_clip.mp4")
                cmd = [
                    ffmpeg, "-y",
                    "-loop", "1", "-i", tc_img,
                    "-i", tc_aud,
                    "-vf",
                    f"scale={vid_w}:{vid_h}:"
                    f"force_original_aspect_ratio=decrease,"
                    f"pad={vid_w}:{vid_h}:(ow-iw)/2:(oh-ih)/2:"
                    f"color=#2C1810,fps=25",
                    "-c:v", self.video_codec,
                    "-c:a", self.audio_codec,
                    "-b:a", "192k",
                    "-pix_fmt", self.pixel_format,
                    "-t", f"{tc_dur:.3f}",
                    title_clip,
                ]
                proc = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=60,
                )
                if proc.returncode == 0:
                    clips_to_concat.append(title_clip)
                    tc_duration = tc_dur
                    logger.info(
                        "Title card: %.1fs (%dx%d)", tc_dur, vid_w, vid_h,
                    )
                else:
                    logger.warning(
                        "Title card clip failed — skipping: %s",
                        proc.stderr[-200:],
                    )

            clips_to_concat.append(subtitled_path)

            if len(clips_to_concat) > 1:
                pre_ambient = str(tmp / "concat.mp4")
                self._concat_demuxer(clips_to_concat, pre_ambient)
            else:
                pre_ambient = subtitled_path

            pre_grain = pre_ambient
            ambient_enabled = os.environ.get("AMBIENT_AUDIO", "1") != "0"
            if ambient_enabled and srt_entries:
                try:
                    from app.audio.ambient import generate_ambient_track

                    dominant_tone = self._dominant_tone(scenes)
                    total_dur = _probe_duration(pre_ambient)
                    if total_dur > 0:
                        amb_wav = str(tmp / "ambient_full.wav")
                        generate_ambient_track(
                            duration_s=total_dur,
                            tone=dominant_tone,
                            output_path=amb_wav,
                        )

                        mixed_path = str(tmp / "with_ambient.mp4")
                        mix_cmd = [
                            ffmpeg, "-y",
                            "-i", pre_ambient,
                            "-i", amb_wav,
                            "-filter_complex",
                            "[0:a][1:a]amix=inputs=2:duration=first:"
                            "dropout_transition=3:weights=1 0.15[aout]",
                            "-map", "0:v",
                            "-map", "[aout]",
                            "-c:v", "copy",
                            "-c:a", self.audio_codec,
                            "-b:a", "192k",
                            "-movflags", "+faststart",
                            mixed_path,
                        ]
                        proc = subprocess.run(
                            mix_cmd, capture_output=True,
                            text=True, timeout=300,
                        )
                        if proc.returncode == 0:
                            pre_grain = mixed_path
                            logger.info(
                                "Ambient mixed into source video "
                                "(tone=%s, %.1fs)",
                                dominant_tone, total_dur,
                            )
                        else:
                            logger.warning(
                                "Ambient mix failed — using original: %s",
                                proc.stderr[-200:],
                            )
                except Exception:
                    logger.debug(
                        "Ambient generation failed — skipping",
                        exc_info=True,
                    )

            color_grade = os.environ.get("COLOR_GRADE", "testimony")
            lut_file: str | None = None
            if color_grade != "none":
                dominant_tone_lut = self._dominant_tone(scenes)
                lut_path_src = tmp / "testimony.cube"
                lut_file = self._generate_lut(dominant_tone_lut, str(lut_path_src))

            if self.film_grain or color_grade != "none":
                self._apply_final_post(
                    pre_grain, str(final_path),
                    grade=color_grade, lut_path=lut_file,
                )
            else:
                shutil.copy2(pre_grain, str(final_path))
                logger.info("No post-processing — copied directly")

        elapsed_ms = (time.perf_counter() - t0) * 1000
        probed = _probe_duration(str(final_path))

        word_counts = [
            max(1, len((s.get("narration") or "").split()))
            for s in scenes
        ]
        total_words = sum(word_counts)
        scene_durations = [
            round((wc / total_words) * video_duration, 3)
            for wc in word_counts
        ]
        if tc_duration > 0:
            scene_durations.insert(0, tc_duration)

        timings, total_film = compute_scene_timings(
            scene_durations, crossfade_duration=0.0,
        )

        logger.info(
            "Source video render complete: %s "
            "(probed=%.1fs, computed=%.1fs, %d scenes, %.0f ms)",
            final_path, probed, total_film, len(scenes), elapsed_ms,
        )

        return FilmResult(
            video_path=str(final_path),
            duration_s=round(probed, 2),
            scene_count=len(scenes),
            width=vid_w,
            height=vid_h,
            scene_timings=timings,
            total_film_duration_s=total_film,
        )
