"""
Image generation for testimony documentary films.

Backends:
  1. **DALLEImageGenerator** — OpenAI DALL-E 3 / DALL-E 2 via the
     official SDK, with prompt engineering, prompt-hash caching,
     per-run cost tracking, and automatic fallback.
  2. **ImageGenerator** — local Stable Diffusion XL via HuggingFace
     diffusers, with HTTP fallback chain and Pillow placeholder.

Fallback chain (generate_from_filmspec):
  DALL-E 3  →  DALL-E 2  →  HTTP endpoints  →  Pillow placeholder.

Usage::

    from app.image.generator import DALLEImageGenerator, ImageGenerator

    # Preferred: DALL-E with caching and cost tracking
    dalle = DALLEImageGenerator()
    result = dalle.generate("scene prompt", output_dir="/tmp/imgs", scene_index=0)

    # Fallback: local/HTTP pipeline
    gen = ImageGenerator()
    result = gen.generate(prompt="...", output_dir="/tmp/imgs", scene_index=0)
"""

from __future__ import annotations

import hashlib
import logging
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import torch
    _TORCH_AVAILABLE = True
except ImportError:
    torch = None  # type: ignore[assignment]
    _TORCH_AVAILABLE = False

try:
    from diffusers import StableDiffusionXLPipeline as _SDXL  # noqa: F401
    _DIFFUSERS_AVAILABLE = True
except ImportError:
    _DIFFUSERS_AVAILABLE = False

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = "stabilityai/stable-diffusion-xl-base-1.0"
_DEFAULT_WIDTH = 1024
_DEFAULT_HEIGHT = 1024
_DEFAULT_STEPS = 30
_DEFAULT_GUIDANCE = 7.5


@dataclass(frozen=True)
class ImageResult:
    """Outcome of a single image generation."""

    image_path: str
    seed: int
    generation_time_ms: float
    width: int = _DEFAULT_WIDTH
    height: int = _DEFAULT_HEIGHT
    model: str = _DEFAULT_MODEL


_COST_PER_IMAGE: dict[str, float] = {
    "dall-e-3-standard": 0.04,
    "dall-e-3-hd": 0.08,
    "dall-e-2": 0.02,
}

_MAX_IMAGES_PER_RUN = 50


@dataclass
class CostTracker:
    """Tracks image generation cost and volume within a single run."""

    images_generated: int = 0
    total_cost_usd: float = 0.0
    cost_breakdown: dict[str, int] = field(default_factory=dict)

    def record(self, model: str, quality: str = "standard") -> None:
        key = f"{model}-{quality}" if model.startswith("dall-e-3") else model
        cost = _COST_PER_IMAGE.get(key, 0.0)
        self.total_cost_usd += cost
        self.images_generated += 1
        self.cost_breakdown[key] = self.cost_breakdown.get(key, 0) + 1

    @property
    def budget_remaining(self) -> int:
        return max(0, _MAX_IMAGES_PER_RUN - self.images_generated)

    def summary(self) -> str:
        parts = ", ".join(f"{k}: {v}" for k, v in sorted(self.cost_breakdown.items()))
        return (
            f"Images: {self.images_generated} generated, "
            f"${self.total_cost_usd:.2f} spent [{parts}]"
        )


def build_testimony_prompt(
    scene: dict[str, Any],
    style_profile: dict[str, Any] | None = None,
) -> str:
    """Build a DALL-E prompt optimized for testimony illustration.

    Rules:
      - Charcoal/watercolor style in muted earth tones
      - Derived from the scene's visual_description or image_prompt
      - No text in the image, no recognizable faces
      - Environments, objects, atmospheres only
      - Era-appropriate details from style_profile
    """
    base_style = (
        "Charcoal and watercolor illustration. Muted earth tones. "
        "No text. No recognizable faces. "
        "Atmospheric, documentary style. "
    )

    visual = (
        scene.get("visual_description")
        or scene.get("image_prompt")
        or scene.get("visual_prompt_compiled")
        or scene.get("visual_prompt", "")
    )

    era = (style_profile or {}).get("era", "")
    if era:
        base_style += f"Setting: {era}. "

    tone = scene.get("tone", "neutral")
    tone_hint = _DALLE_TONE_SUFFIXES.get(tone, "")
    if tone_hint:
        base_style += f"{tone_hint} "

    prompt = f"{base_style}{visual}".strip()
    return prompt[:4000]


def _prompt_hash(prompt: str) -> str:
    """Deterministic hash of a prompt for caching."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


class DALLEImageGenerator:
    """DALL-E 3/2 image generator with caching, cost tracking, and fallback.

    Fallback chain: DALL-E 3 → DALL-E 2 → placeholder.
    Images are cached by prompt hash so re-runs are free.
    """

    def __init__(self, api_key: str | None = None) -> None:
        import os
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY")
        self.client: Any = None
        if self.api_key:
            try:
                from openai import OpenAI
                self.client = OpenAI(api_key=self.api_key)
            except ImportError:
                logger.warning("openai package not installed — DALL-E disabled")
        self.cost = CostTracker()

    @property
    def available(self) -> bool:
        return self.client is not None

    def generate(
        self,
        prompt: str,
        output_dir: str | Path,
        scene_index: int = 0,
        size: str = "1024x1024",
        quality: str = "standard",
        style: str = "vivid",
    ) -> ImageResult:
        """Generate an image via DALL-E and return the local file path.

        Downloads the image from the URL returned by the API.
        Caches by prompt hash so identical prompts reuse existing files.
        Falls back through DALL-E 3 → DALL-E 2 → placeholder.
        """
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        filename = f"scene_{scene_index:02d}.png"
        save_path = out / filename

        phash = _prompt_hash(prompt)
        cached = out / f".cache_{phash}.png"
        if cached.exists() and cached.stat().st_size > _MIN_IMAGE_BYTES:
            import shutil
            shutil.copy2(cached, save_path)
            logger.info("Cache hit for scene %d (hash=%s)", scene_index, phash)
            return ImageResult(
                image_path=str(save_path), seed=0,
                generation_time_ms=0.0, model="dall-e-3-cached",
            )

        if self.cost.budget_remaining <= 0:
            logger.warning("Image budget exhausted (%d/%d) — using placeholder",
                           self.cost.images_generated, _MAX_IMAGES_PER_RUN)
            return self._placeholder_result(prompt, save_path)

        t0 = time.perf_counter()

        result = self._try_dalle3(prompt, save_path, size, quality, style)
        if result:
            self._cache_image(save_path, cached)
            self.cost.record("dall-e-3", quality)
            elapsed = (time.perf_counter() - t0) * 1000
            return ImageResult(
                image_path=str(save_path), seed=0,
                generation_time_ms=round(elapsed, 1), model="dall-e-3",
            )

        result = self._try_dalle2(prompt, save_path)
        if result:
            self._cache_image(save_path, cached)
            self.cost.record("dall-e-2")
            elapsed = (time.perf_counter() - t0) * 1000
            return ImageResult(
                image_path=str(save_path), seed=0,
                generation_time_ms=round(elapsed, 1), model="dall-e-2",
            )

        return self._placeholder_result(prompt, save_path, t0=t0)

    def _try_dalle3(
        self,
        prompt: str,
        save_path: Path,
        size: str,
        quality: str,
        style: str,
    ) -> bool:
        if not self.client:
            return False
        try:
            safe_prompt = f"{_DALLE_SAFETY_PREFIX}{prompt[:3800]}"
            response = self.client.images.generate(
                model="dall-e-3",
                prompt=safe_prompt,
                size=size,
                quality=quality,
                style=style,
                n=1,
                response_format="b64_json",
            )
            import base64
            b64 = response.data[0].b64_json
            if not b64:
                return False
            img_bytes = base64.b64decode(b64)
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_bytes(img_bytes)
            if save_path.stat().st_size < _MIN_IMAGE_BYTES:
                save_path.unlink(missing_ok=True)
                return False
            tone = _detect_tone_from_prompt(prompt)
            _apply_tone_grading(save_path, tone)
            if _ARCHIVAL_ENABLED:
                _apply_archival_treatment(save_path)
            logger.info("DALL-E 3 generated: %s (%d bytes)",
                        save_path, save_path.stat().st_size)
            return True
        except Exception as exc:
            logger.debug("DALL-E 3 failed: %s", exc)
            return False

    def _try_dalle2(self, prompt: str, save_path: Path) -> bool:
        if not self.client:
            return False
        try:
            short = _simplify_prompt(prompt, max_len=900)
            safe_prompt = f"{_DALLE_SAFETY_PREFIX}{short}"
            response = self.client.images.generate(
                model="dall-e-2",
                prompt=safe_prompt[:1000],
                size="1024x1024",
                n=1,
                response_format="b64_json",
            )
            import base64
            b64 = response.data[0].b64_json
            if not b64:
                return False
            img_bytes = base64.b64decode(b64)
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_path.write_bytes(img_bytes)
            if save_path.stat().st_size < _MIN_IMAGE_BYTES:
                save_path.unlink(missing_ok=True)
                return False
            tone = _detect_tone_from_prompt(prompt)
            _apply_tone_grading(save_path, tone)
            if _ARCHIVAL_ENABLED:
                _apply_archival_treatment(save_path)
            logger.info("DALL-E 2 generated: %s (%d bytes)",
                        save_path, save_path.stat().st_size)
            return True
        except Exception as exc:
            logger.debug("DALL-E 2 failed: %s", exc)
            return False

    @staticmethod
    def _cache_image(save_path: Path, cached: Path) -> None:
        import shutil
        try:
            shutil.copy2(save_path, cached)
        except OSError:
            pass

    @staticmethod
    def _placeholder_result(
        prompt: str, save_path: Path, *, t0: float | None = None,
    ) -> ImageResult:
        start = t0 or time.perf_counter()
        _generate_placeholder(prompt, save_path, _DEFAULT_WIDTH, _DEFAULT_HEIGHT)
        elapsed = (time.perf_counter() - start) * 1000
        return ImageResult(
            image_path=str(save_path), seed=0,
            generation_time_ms=round(elapsed, 1), model="placeholder",
        )


def _select_device() -> str:
    """Pick the best available accelerator."""
    if not _TORCH_AVAILABLE:
        return "cpu"
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


_TONE_COLORS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "neutral":    ((212, 197, 169), (139, 125, 107)),
    "fear":       ((139, 0, 0),     (45, 0, 0)),
    "grief":      ((70, 130, 180),  (47, 79, 79)),
    "despair":    ((90, 60, 120),   (30, 15, 50)),
    "confusion":  ((147, 112, 219), (72, 61, 139)),
    "survival":   ((205, 133, 63),  (139, 69, 19)),
    "resilience": ((34, 139, 34),   (11, 59, 11)),
    "reflection": ((106, 90, 205),  (25, 25, 112)),
    "loss":       ((100, 130, 180), (50, 70, 100)),
}


def _detect_tone_from_prompt(prompt: str) -> str:
    """Extract the emotional tone keyword from a visual prompt string."""
    prompt_lower = prompt.lower()
    for tone in _TONE_COLORS:
        if tone in prompt_lower:
            return tone
    return "neutral"


_TONE_STYLE_HINTS: dict[str, str] = {
    "neutral":    "documentary photograph, muted colors, ",
    "fear":       "dark dramatic scene, shadows, ",
    "grief":      "somber melancholy scene, blue tones, ",
    "despair":    "bleak desolate scene, muted shadows, ",
    "confusion":  "chaotic disorienting scene, muted, ",
    "survival":   "tense scene, harsh lighting, ",
    "resilience": "strong determined scene, earth tones, ",
    "reflection": "contemplative scene, twilight, ",
    "loss":       "somber faded scene, washed tones, ",
}


def _simplify_prompt(prompt: str, max_len: int = 200) -> str:
    """Strip style/character-lock brackets and truncate for HTTP APIs."""
    import re

    tone = _detect_tone_from_prompt(prompt)
    stripped = re.sub(r"\[.*?\]", "", prompt, flags=re.DOTALL).strip()
    stripped = re.sub(r"\s{2,}", " ", stripped)

    if len(stripped) > max_len:
        cut = stripped[:max_len]
        last_space = cut.rfind(" ")
        if last_space > max_len // 2:
            cut = cut[:last_space]
        stripped = cut.rstrip(" ,;—-")

    hint = _TONE_STYLE_HINTS.get(tone, _TONE_STYLE_HINTS["neutral"])
    return hint + stripped


def _extract_scene_index(save_path: Path) -> int:
    """Pull the zero-based scene number from a filename like scene_03.png."""
    import re
    m = re.search(r"scene_(\d+)", save_path.stem)
    return int(m.group(1)) if m else 0


def _generate_placeholder(prompt: str, save_path: Path, width: int, height: int) -> None:
    """Create an atmospheric, tone-appropriate scene card using Pillow."""
    import random as _rng
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

    tone = _detect_tone_from_prompt(prompt)
    top_color, bot_color = _TONE_COLORS.get(tone, _TONE_COLORS["neutral"])

    # --- gradient background ---
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        ratio = y / height
        r = int(top_color[0] + (bot_color[0] - top_color[0]) * ratio)
        g = int(top_color[1] + (bot_color[1] - top_color[1]) * ratio)
        b = int(top_color[2] + (bot_color[2] - top_color[2]) * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # --- noise texture overlay (subtle grain) ---
    seed = hash(prompt) & 0xFFFFFFFF
    rng = _rng.Random(seed)
    noise = Image.new("RGB", (width, height))
    noise_pixels = noise.load()
    for ny in range(0, height, 2):
        for nx in range(0, width, 2):
            jitter = rng.randint(-18, 18)
            noise_pixels[nx, ny] = (128 + jitter, 128 + jitter, 128 + jitter)
            if nx + 1 < width:
                noise_pixels[nx + 1, ny] = (128 + jitter, 128 + jitter, 128 + jitter)
            if ny + 1 < height:
                noise_pixels[nx, ny + 1] = (128 + jitter, 128 + jitter, 128 + jitter)
            if nx + 1 < width and ny + 1 < height:
                noise_pixels[nx + 1, ny + 1] = (128 + jitter, 128 + jitter, 128 + jitter)
    noise = noise.filter(ImageFilter.GaussianBlur(radius=1))
    img = ImageChops.multiply(img, noise)
    img = ImageChops.add(img, img)

    # --- vignette (darken edges) ---
    vignette = Image.new("L", (width, height), 0)
    vdraw = ImageDraw.Draw(vignette)
    cx, cy = width // 2, height // 2
    max_r = int((cx ** 2 + cy ** 2) ** 0.5)
    for r_step in range(max_r, 0, -4):
        brightness = int(200 + 55 * (r_step / max_r) ** 0.6)
        vdraw.ellipse(
            [cx - r_step, cy - r_step, cx + r_step, cy + r_step],
            fill=brightness,
        )
    img = ImageChops.multiply(
        img, Image.merge("RGB", [vignette, vignette, vignette])
    )

    draw = ImageDraw.Draw(img)

    # --- fonts (platform-safe fallback chain) ---
    def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        for path in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ):
            try:
                return ImageFont.truetype(path, size)
            except (IOError, OSError):
                continue
        return ImageFont.load_default()

    font_scene = _load_font(72)
    font_badge = _load_font(28)
    font_body = _load_font(22)

    # --- scene number (large, top-center) ---
    scene_idx = _extract_scene_index(save_path)
    scene_text = f"Scene {scene_idx + 1:02d}"
    bbox = draw.textbbox((0, 0), scene_text, font=font_scene)
    tw = bbox[2] - bbox[0]
    x_scene = (width - tw) // 2
    y_scene = 60
    draw.text((x_scene + 2, y_scene + 2), scene_text, fill=(0, 0, 0, 120), font=font_scene)
    draw.text((x_scene, y_scene), scene_text, fill=(255, 255, 255), font=font_scene)

    # --- tone pill badge (below scene number) ---
    badge_text = f"  {tone.upper()}  "
    badge_bbox = draw.textbbox((0, 0), badge_text, font=font_badge)
    badge_w = badge_bbox[2] - badge_bbox[0] + 24
    badge_h = badge_bbox[3] - badge_bbox[1] + 16
    badge_x = (width - badge_w) // 2
    badge_y = y_scene + (bbox[3] - bbox[1]) + 30
    pill_color = (
        min(255, top_color[0] + 30),
        min(255, top_color[1] + 30),
        min(255, top_color[2] + 30),
    )
    draw.rounded_rectangle(
        [badge_x, badge_y, badge_x + badge_w, badge_y + badge_h],
        radius=badge_h // 2,
        fill=pill_color,
    )
    draw.text(
        (badge_x + 12, badge_y + 8),
        badge_text.strip(),
        fill=(255, 255, 255),
        font=font_badge,
    )

    # --- extract narration from the prompt ---
    narration = prompt
    if "\u2014" in prompt:
        narration = prompt.split("\u2014", 1)[1].strip()
    if narration.startswith("[STYLE PROFILE:"):
        bracket_end = narration.find("]")
        if bracket_end > 0:
            narration = narration[bracket_end + 1:].strip()
            if "\u2014" in narration:
                narration = narration.split("\u2014", 1)[1].strip()

    # --- word-wrap ---
    words = narration.split()
    lines: list[str] = []
    current = ""
    for w in words:
        test = f"{current} {w}".strip()
        if len(test) > 48:
            if current:
                lines.append(current)
            current = w
        else:
            current = test
    if current:
        lines.append(current)
    lines = lines[:12]

    # --- semi-transparent dark overlay band for narration ---
    line_height = 32
    total_text_height = len(lines) * line_height
    band_top = height - total_text_height - 100
    band_bottom = height - 20

    overlay = Image.new("RGBA", (width, band_bottom - band_top), (0, 0, 0, 160))
    img_rgba = img.convert("RGBA")
    img_rgba.paste(
        Image.alpha_composite(
            img_rgba.crop((0, band_top, width, band_bottom)),
            overlay,
        ),
        (0, band_top),
    )
    img = img_rgba.convert("RGB")
    draw = ImageDraw.Draw(img)

    y_text = band_top + 30
    for i, line in enumerate(lines):
        alpha = 240 if i < len(lines) - 1 else 180
        bbox = draw.textbbox((0, 0), line, font=font_body)
        tw = bbox[2] - bbox[0]
        x = (width - tw) // 2
        draw.text((x, y_text + i * line_height), line, fill=(alpha, alpha, alpha), font=font_body)

    # --- 2px white border ---
    draw.rectangle([0, 0, width - 1, height - 1], outline=(255, 255, 255), width=2)

    img.save(str(save_path))


_HTTP_TIMEOUT_S = 15
_MIN_IMAGE_BYTES = 5000

_DALLE_SAFETY_PREFIX = (
    "Documentary-style illustration for a Holocaust testimony film. "
    "Respectful, dignified, historically accurate. "
    "No graphic violence. No faces of real people. "
)

_DALLE_TONE_SUFFIXES: dict[str, str] = {
    "neutral":    "Muted documentary colours, natural lighting.",
    "fear":       "Dark high-contrast palette, deep shadows, ominous atmosphere.",
    "grief":      "Muted charcoal tones, subdued blues, heavy stillness.",
    "despair":    "Bleak desaturated tones, oppressive darkness.",
    "confusion":  "Hazy, disorienting composition, muted violets.",
    "survival":   "Harsh earth tones, gritty textures, tense lighting.",
    "resilience": "Warm earth tones, sturdy composition, quiet strength.",
    "reflection": "Soft twilight palette, contemplative atmosphere.",
    "loss":       "Faded washed tones, melancholy stillness.",
    "hope":       "Warm sepia glow, gentle light breaking through.",
}

_DALLE_RATE_LIMIT_S = 3.0
_dalle_last_call: float = 0.0

import os as _os

_OPENAI_API_KEY = _os.environ.get("LLM_API_KEY", "") or _os.environ.get("OPENAI_API_KEY", "")
_HF_TOKEN = _os.environ.get("HF_TOKEN", "")
_LIMEWIRE_API_KEY = _os.environ.get("LIMEWIRE_API_KEY", "")
_TOGETHER_API_KEY = _os.environ.get("TOGETHER_API_KEY", "")
_POLLINATIONS_API_KEY = _os.environ.get("POLLINATIONS_API_KEY", "")
_CLOUDFLARE_ACCOUNT_ID = _os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
_CLOUDFLARE_API_TOKEN = _os.environ.get("CLOUDFLARE_API_TOKEN", "")
_HF_MODEL = "black-forest-labs/FLUX.1-schnell"


def _validate_and_save(data: bytes, save_path: Path) -> bool:
    """Write image bytes to disk and reject responses that are too small."""
    save_path.parent.mkdir(parents=True, exist_ok=True)
    save_path.write_bytes(data)
    if save_path.stat().st_size < _MIN_IMAGE_BYTES:
        logger.debug("Image too small (%d bytes) — likely an error page", save_path.stat().st_size)
        save_path.unlink(missing_ok=True)
        return False
    return True


def _try_pollinations(
    prompt: str, save_path: Path, width: int, height: int, seed: int,
) -> bool:
    """Pollinations.ai — free key from enter.pollinations.ai, GET-based.

    Uses the gen.pollinations.ai endpoint with the ``flux`` model.
    Requires POLLINATIONS_API_KEY env var (free keys available).
    """
    if not _POLLINATIONS_API_KEY:
        logger.debug("POLLINATIONS_API_KEY not set — skipping Pollinations endpoint")
        return False
    import requests

    encoded = urllib.parse.quote(prompt[:500])
    url = f"https://gen.pollinations.ai/image/{encoded}"
    params: dict[str, str | int] = {
        "model": "flux",
        "width": width,
        "height": height,
        "seed": seed,
        "nologo": "true",
        "key": _POLLINATIONS_API_KEY,
    }

    try:
        resp = requests.get(
            url, params=params, timeout=45,
            allow_redirects=True,
            headers={"Accept": "image/*", "User-Agent": "Testimony/1.0"},
        )
        if resp.status_code != 200:
            logger.debug("Pollinations returned %d", resp.status_code)
            return False
        ct = resp.headers.get("Content-Type", "")
        if "image" not in ct and len(resp.content) < _MIN_IMAGE_BYTES:
            logger.debug("Pollinations: not an image (Content-Type: %s)", ct)
            return False
        return _validate_and_save(resp.content, save_path)
    except Exception as exc:
        logger.debug("Pollinations failed: %s", exc)
        return False


def _try_cloudflare(
    prompt: str, save_path: Path, width: int, height: int, seed: int,
) -> bool:
    """Cloudflare Workers AI — free tier (10k req/day), requires account ID + token."""
    if not _CLOUDFLARE_ACCOUNT_ID or not _CLOUDFLARE_API_TOKEN:
        logger.debug("CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN not set — skipping")
        return False
    import requests

    model = "@cf/stabilityai/stable-diffusion-xl-base-1.0"
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{_CLOUDFLARE_ACCOUNT_ID}/ai/run/{model}"
    )
    headers = {
        "Authorization": f"Bearer {_CLOUDFLARE_API_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "prompt": prompt[:500],
        "width": min(width, 1024),
        "height": min(height, 1024),
    }

    try:
        resp = requests.post(
            url, json=payload, headers=headers, timeout=_HTTP_TIMEOUT_S,
        )
        if resp.status_code != 200:
            logger.debug("Cloudflare returned %d: %s", resp.status_code, resp.text[:200])
            return False
        ct = resp.headers.get("Content-Type", "")
        if "image" in ct or "octet-stream" in ct:
            return _validate_and_save(resp.content, save_path)
        logger.debug("Cloudflare: unexpected Content-Type %s", ct)
        return False
    except Exception as exc:
        logger.debug("Cloudflare Workers AI failed: %s", exc)
        return False


def _try_huggingface(
    prompt: str, save_path: Path, width: int, height: int, seed: int,
) -> bool:
    """Hugging Face Inference API — free tier, requires HF_TOKEN."""
    if not _HF_TOKEN:
        logger.debug("HF_TOKEN not set — skipping Hugging Face endpoint")
        return False
    import requests

    url = f"https://api-inference.huggingface.co/models/{_HF_MODEL}"
    headers = {
        "Authorization": f"Bearer {_HF_TOKEN}",
        "Accept": "image/*",
        "User-Agent": "Testimony/1.0",
    }
    payload = {"inputs": prompt[:500]}

    try:
        resp = requests.post(
            url, json=payload, headers=headers, timeout=_HTTP_TIMEOUT_S,
        )
        if resp.status_code == 503:
            logger.debug("HF model loading (503) — skipping")
            return False
        if resp.status_code != 200:
            logger.debug("HF Inference API returned %d", resp.status_code)
            return False
        ct = resp.headers.get("Content-Type", "")
        if "image" not in ct and "octet-stream" not in ct:
            logger.debug("HF response not an image (Content-Type: %s)", ct)
            return False
        return _validate_and_save(resp.content, save_path)
    except Exception as exc:
        logger.debug("HF Inference API failed: %s", exc)
        return False


def _try_limewire(
    prompt: str, save_path: Path, width: int, height: int, seed: int,
) -> bool:
    """LimeWire Image Generation API — freemium, requires LIMEWIRE_API_KEY."""
    if not _LIMEWIRE_API_KEY:
        logger.debug("LIMEWIRE_API_KEY not set — skipping LimeWire endpoint")
        return False
    import requests

    url = "https://api.limewire.com/api/image/generation"
    headers = {
        "Authorization": f"Bearer {_LIMEWIRE_API_KEY}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Testimony/1.0",
    }
    payload = {
        "prompt": prompt[:500],
        "aspect_ratio": "1:1",
    }

    try:
        resp = requests.post(
            url, json=payload, headers=headers, timeout=_HTTP_TIMEOUT_S,
        )
        if resp.status_code != 200:
            logger.debug("LimeWire returned %d", resp.status_code)
            return False
        data = resp.json()
        image_url = None
        for item in data.get("data", []):
            if item.get("asset_url"):
                image_url = item["asset_url"]
                break
        if not image_url:
            logger.debug("LimeWire response had no asset_url")
            return False
        img_resp = requests.get(image_url, timeout=_HTTP_TIMEOUT_S)
        if img_resp.status_code != 200:
            logger.debug("LimeWire image download returned %d", img_resp.status_code)
            return False
        return _validate_and_save(img_resp.content, save_path)
    except Exception as exc:
        logger.debug("LimeWire failed: %s", exc)
        return False


def _try_openai_dalle(
    prompt: str, save_path: Path, width: int, height: int, seed: int,
) -> bool:
    """OpenAI DALL-E 3 — uses LLM_API_KEY or OPENAI_API_KEY.

    Prepends a safety prefix for Holocaust testimony content and appends
    tone-based style hints.  Enforces a minimum interval of
    ``_DALLE_RATE_LIMIT_S`` seconds between API calls.
    """
    global _dalle_last_call

    if not _OPENAI_API_KEY:
        logger.debug("No OpenAI API key — skipping DALL-E endpoint")
        return False
    import requests

    tone = _detect_tone_from_prompt(prompt)
    tone_suffix = _DALLE_TONE_SUFFIXES.get(tone, _DALLE_TONE_SUFFIXES["neutral"])
    dalle_prompt = f"{_DALLE_SAFETY_PREFIX}{prompt[:3800]} {tone_suffix}"

    elapsed_since_last = time.monotonic() - _dalle_last_call
    if elapsed_since_last < _DALLE_RATE_LIMIT_S:
        wait = _DALLE_RATE_LIMIT_S - elapsed_since_last
        logger.debug("DALL-E rate limit: sleeping %.1f s", wait)
        time.sleep(wait)

    size = "1024x1024"
    if width > 1024 and height <= 1024:
        size = "1792x1024"
    elif height > 1024 and width <= 1024:
        size = "1024x1792"

    url = "https://api.openai.com/v1/images/generations"
    headers = {
        "Authorization": f"Bearer {_OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "dall-e-3",
        "prompt": dalle_prompt,
        "n": 1,
        "size": size,
        "quality": "standard",
        "response_format": "b64_json",
    }

    try:
        _dalle_last_call = time.monotonic()
        resp = requests.post(url, json=payload, headers=headers, timeout=30)
        if resp.status_code != 200:
            logger.debug("OpenAI DALL-E returned %d: %s", resp.status_code, resp.text[:200])
            return False
        import base64
        data = resp.json()
        b64 = data.get("data", [{}])[0].get("b64_json", "")
        if not b64:
            logger.debug("OpenAI DALL-E returned no image data")
            return False
        img_bytes = base64.b64decode(b64)
        return _validate_and_save(img_bytes, save_path)
    except Exception as exc:
        logger.debug("OpenAI DALL-E failed: %s", exc)
        return False


def _try_together(
    prompt: str, save_path: Path, width: int, height: int, seed: int,
) -> bool:
    """Together.xyz — freemium, requires TOGETHER_API_KEY."""
    if not _TOGETHER_API_KEY:
        logger.debug("TOGETHER_API_KEY not set — skipping Together endpoint")
        return False
    import requests

    url = "https://api.together.xyz/v1/images/generations"
    headers = {
        "Authorization": f"Bearer {_TOGETHER_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "black-forest-labs/FLUX.1-schnell-Free",
        "prompt": prompt[:500],
        "n": 1,
        "steps": 4,
        "width": min(width, 1024),
        "height": min(height, 1024),
        "seed": seed,
        "response_format": "b64_json",
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=_HTTP_TIMEOUT_S)
        if resp.status_code != 200:
            logger.debug("Together returned %d: %s", resp.status_code, resp.text[:200])
            return False
        import base64
        data = resp.json()
        b64 = data.get("data", [{}])[0].get("b64_json", "")
        if not b64:
            logger.debug("Together returned no image data")
            return False
        img_bytes = base64.b64decode(b64)
        return _validate_and_save(img_bytes, save_path)
    except Exception as exc:
        logger.debug("Together failed: %s", exc)
        return False


def _try_picsum(
    prompt: str, save_path: Path, width: int, height: int, seed: int,
) -> bool:
    """Picsum.photos — free, no auth, real stock photographs.

    Not AI-generated from the prompt, but deterministic via a seed
    derived from the prompt hash.  Placed last in the chain because
    AI-generated images are preferred when available.
    """
    import hashlib
    import requests

    pic_seed = seed if seed else int(hashlib.md5(prompt.encode()).hexdigest(), 16) % 10_000_000
    w = min(width, 1920)
    h = min(height, 1920)
    url = f"https://picsum.photos/seed/{pic_seed}/{w}/{h}"

    try:
        resp = requests.get(
            url, timeout=_HTTP_TIMEOUT_S, allow_redirects=True,
            headers={"Accept": "image/*", "User-Agent": "Testimony/1.0"},
        )
        if resp.status_code != 200:
            logger.debug("Picsum returned %d", resp.status_code)
            return False
        if len(resp.content) < _MIN_IMAGE_BYTES:
            logger.debug("Picsum response too small (%d bytes)", len(resp.content))
            return False

        save_path.parent.mkdir(parents=True, exist_ok=True)
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(resp.content))
        if img.size != (width, height):
            img = img.resize((width, height), Image.LANCZOS)
        img.save(str(save_path), format="PNG")

        if save_path.stat().st_size < _MIN_IMAGE_BYTES:
            logger.debug("Picsum PNG too small after conversion")
            save_path.unlink(missing_ok=True)
            return False
        return True
    except Exception as exc:
        logger.debug("Picsum failed: %s", exc)
        return False


_HTTP_ENDPOINTS = [
    ("openai-dalle", _try_openai_dalle),
    ("pollinations", _try_pollinations),
    ("cloudflare", _try_cloudflare),
    ("huggingface", _try_huggingface),
    ("together", _try_together),
    ("limewire", _try_limewire),
    ("picsum", _try_picsum),
]


def _generate_via_http(
    prompt: str,
    save_path: Path,
    width: int,
    height: int,
    seed: int = 0,
) -> bool:
    """Try to generate an image via free/freemium HTTP text-to-image APIs.

    Iterates through available endpoints in order, returning True on the
    first success.  Each endpoint has a 15-second timeout.
    Returns False only if all endpoints fail.

    The prompt is simplified (bracket metadata stripped, truncated) before
    being sent to HTTP endpoints.  The original long prompt is preserved
    in the FilmSpec and used by the local SDXL pipeline.
    """
    short_prompt = _simplify_prompt(prompt)
    logger.debug("Simplified prompt (%d→%d chars): %s",
                 len(prompt), len(short_prompt), short_prompt[:120])

    for name, try_fn in _HTTP_ENDPOINTS:
        logger.debug("Trying HTTP image endpoint: %s", name)
        if try_fn(short_prompt, save_path, width, height, seed):
            logger.info("HTTP image generated via %s: %s (%d bytes)",
                        name, save_path, save_path.stat().st_size)
            return True
        logger.debug("Endpoint %s failed — trying next", name)

    logger.debug("All HTTP image endpoints failed")
    return False


def _apply_tone_grading(image_path: Path, tone: str) -> None:
    """Apply documentary-style colour grading to an image in-place.

    Manipulates saturation, brightness, contrast, and per-channel
    tinting to match the emotional tone of the scene.  Modifies the
    file at *image_path* directly.
    """
    from PIL import Image, ImageEnhance, ImageFilter

    img = Image.open(str(image_path)).convert("RGB")

    def _tint(img: Image.Image, r: int = 0, g: int = 0, b: int = 0) -> Image.Image:
        rc, gc, bc = img.split()
        if r:
            rc = rc.point(lambda v: max(0, min(255, v + r)))
        if g:
            gc = gc.point(lambda v: max(0, min(255, v + g)))
        if b:
            bc = bc.point(lambda v: max(0, min(255, v + b)))
        return Image.merge("RGB", (rc, gc, bc))

    def _vignette(img: Image.Image, strength: float = 0.4) -> Image.Image:
        from PIL import ImageDraw
        w, h = img.size
        vig = Image.new("L", (w, h), 255)
        draw = ImageDraw.Draw(vig)
        cx, cy = w // 2, h // 2
        max_r = int((cx ** 2 + cy ** 2) ** 0.5)
        for step in range(max_r, 0, -3):
            frac = step / max_r
            val = int(255 * (1.0 - strength * (1.0 - frac ** 0.7)))
            draw.ellipse([cx - step, cy - step, cx + step, cy + step], fill=val)
        return Image.merge("RGB", (vig, vig, vig))

    if tone == "neutral":
        img = ImageEnhance.Color(img).enhance(0.7)
        img = _tint(img, r=10)

    elif tone == "fear":
        img = ImageEnhance.Color(img).enhance(0.3)
        img = _tint(img, r=-20, b=20)
        img = ImageEnhance.Contrast(img).enhance(1.2)
        img = ImageEnhance.Brightness(img).enhance(0.85)

    elif tone == "grief":
        img = ImageEnhance.Color(img).enhance(0.2)
        img = _tint(img, r=-5, b=15)
        img = ImageEnhance.Brightness(img).enhance(0.80)
        from PIL import ImageChops
        img = ImageChops.multiply(img, _vignette(img, strength=0.5))

    elif tone in ("hope", "resilience"):
        if tone == "hope":
            img = _tint(img, r=25, g=15)
            img = ImageEnhance.Brightness(img).enhance(1.1)
            img = ImageEnhance.Color(img).enhance(1.1)
        else:
            img = ImageEnhance.Color(img).enhance(0.8)
            img = _tint(img, r=15, g=8, b=-5)
            img = ImageEnhance.Contrast(img).enhance(1.15)

    elif tone == "reflection":
        img = ImageEnhance.Color(img).enhance(0.6)
        img = _tint(img, r=5, b=18, g=-5)
        from PIL import ImageChops
        img = ImageChops.multiply(img, _vignette(img, strength=0.35))

    elif tone == "survival":
        img = ImageEnhance.Color(img).enhance(0.8)
        img = ImageEnhance.Contrast(img).enhance(1.3)
        img = _tint(img, r=-8, b=10)

    elif tone == "confusion":
        img = ImageEnhance.Color(img).enhance(0.6)
        img = _tint(img, r=10, b=15, g=-10)
        img = img.filter(ImageFilter.GaussianBlur(radius=1))

    elif tone == "despair":
        img = ImageEnhance.Color(img).enhance(0.25)
        img = _tint(img, r=-10, b=10, g=-5)
        img = ImageEnhance.Brightness(img).enhance(0.75)
        from PIL import ImageChops
        img = ImageChops.multiply(img, _vignette(img, strength=0.5))

    elif tone == "loss":
        img = ImageEnhance.Color(img).enhance(0.35)
        img = _tint(img, r=-5, b=12)
        img = ImageEnhance.Brightness(img).enhance(0.85)

    else:
        img = ImageEnhance.Color(img).enhance(0.7)

    img.save(str(image_path))
    logger.debug("Tone grading applied: %s → %s", tone, image_path)


_ARCHIVAL_ENABLED = _os.environ.get("ARCHIVAL_STYLE", "1") != "0"


def _apply_archival_treatment(image_path: Path) -> None:
    """Apply a documentary-archival visual treatment to an image in-place.

    Chains desaturation, sepia tinting, vignette, film grain, a soft
    dark border, and a contrast boost so that any photograph looks like
    a scanned archival document from a historical documentary.
    """
    import random as _rng

    from PIL import Image, ImageChops, ImageDraw, ImageEnhance

    img = Image.open(str(image_path)).convert("RGB")
    w, h = img.size

    img = ImageEnhance.Color(img).enhance(0.30)

    rc, gc, bc = img.split()
    rc = rc.point(lambda v: min(255, int(v * 1.05)))
    gc = gc.point(lambda v: min(255, int(v * 0.95)))
    bc = bc.point(lambda v: min(255, int(v * 0.82)))
    img = Image.merge("RGB", (rc, gc, bc))

    vig = Image.new("L", (w, h), 255)
    vdraw = ImageDraw.Draw(vig)
    cx, cy = w // 2, h // 2
    max_r = int((cx ** 2 + cy ** 2) ** 0.5)
    for step in range(max_r, 0, -3):
        frac = step / max_r
        val = int(255 * (1.0 - 0.30 * (1.0 - frac ** 0.7)))
        vdraw.ellipse([cx - step, cy - step, cx + step, cy + step], fill=val)
    vig_rgb = Image.merge("RGB", (vig, vig, vig))
    img = ImageChops.multiply(img, vig_rgb)

    seed = hash(str(image_path)) & 0xFFFFFFFF
    rng = _rng.Random(seed)
    noise = Image.new("RGB", (w, h))
    npx = noise.load()
    for ny in range(0, h, 2):
        for nx in range(0, w, 2):
            jitter = rng.randint(-8, 8)
            grey = 128 + jitter
            pix = (grey, grey, grey)
            npx[nx, ny] = pix
            if nx + 1 < w:
                npx[nx + 1, ny] = pix
            if ny + 1 < h:
                npx[nx, ny + 1] = pix
            if nx + 1 < w and ny + 1 < h:
                npx[nx + 1, ny + 1] = pix
    img = ImageChops.blend(img, ImageChops.multiply(img, noise), alpha=0.50)

    border = 20
    inner_radius = 5
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [0, 0, w - 1, h - 1],
        radius=inner_radius,
        outline=(20, 15, 10),
        width=border,
    )

    img = ImageEnhance.Contrast(img).enhance(1.15)

    img.save(str(image_path))
    logger.debug("Archival treatment applied: %s", image_path)


class ImageGenerator:
    """Wraps a Stable Diffusion pipeline for single-image generation.

    The pipeline is lazy-loaded on first ``generate()`` call so that
    importing this module stays fast even without a GPU.
    """

    def __init__(
        self,
        model_id: str = _DEFAULT_MODEL,
        device: str | None = None,
        dtype: Any | None = None,
        num_inference_steps: int = _DEFAULT_STEPS,
        guidance_scale: float = _DEFAULT_GUIDANCE,
    ) -> None:
        self.model_id = model_id
        self._use_placeholder: bool = False

        if _TORCH_AVAILABLE:
            self.device = device or _select_device()
            self.dtype = dtype or (torch.float16 if self.device != "cpu" else torch.float32)
        else:
            self.device = "cpu"
            self.dtype = None
            self._use_placeholder = True

        self.num_inference_steps = num_inference_steps
        self.guidance_scale = guidance_scale
        self._pipe: Any | None = None

    def _load_pipeline(self) -> Any:
        if self._use_placeholder:
            return None
        if self._pipe is not None:
            return self._pipe

        try:
            from diffusers import StableDiffusionXLPipeline

            logger.info(
                "Loading diffusion model %s on %s (%s)…",
                self.model_id, self.device, self.dtype,
            )
            t0 = time.perf_counter()
            self._pipe = StableDiffusionXLPipeline.from_pretrained(
                self.model_id,
                torch_dtype=self.dtype,
                use_safetensors=True,
            )
            self._pipe.to(self.device)

            if self.device == "cuda":
                try:
                    self._pipe.enable_xformers_memory_efficient_attention()
                except Exception:
                    logger.debug("xformers not available — using default attention")

            elapsed = (time.perf_counter() - t0) * 1000
            logger.info("Model loaded in %.0f ms", elapsed)
            return self._pipe
        except Exception as exc:
            logger.warning("Diffusion model unavailable (%s) — falling back to placeholders", exc)
            self._use_placeholder = True
            return None

    def generate(
        self,
        prompt: str,
        output_dir: str | Path,
        scene_index: int = 0,
        seed: int | None = None,
        negative_prompt: str = "blurry, low quality, text, watermark",
        width: int = _DEFAULT_WIDTH,
        height: int = _DEFAULT_HEIGHT,
        tone: str = "neutral",
    ) -> ImageResult:
        """Generate a single image and save it to disk.

        Args:
            prompt:          Visual prompt describing the scene.
            output_dir:      Directory to save the image into.
            scene_index:     Zero-based scene index for the filename.
            seed:            RNG seed for deterministic output.
            negative_prompt: Things to avoid in the image.
            width:           Output width in pixels.
            height:          Output height in pixels.
            tone:            Emotional tone for post-download colour
                             grading (applied to HTTP-sourced images
                             only, not placeholders).

        Returns:
            An ``ImageResult`` with the saved path, seed, and timing.
        """
        if not prompt or not prompt.strip():
            raise ValueError("Image prompt must not be empty.")

        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)

        filename = f"scene_{scene_index:02d}.png"
        save_path = out / filename
        use_seed = seed if seed is not None else 0

        if self._use_placeholder or not _TORCH_AVAILABLE:
            t0 = time.perf_counter()

            if _generate_via_http(prompt, save_path, width, height, seed=use_seed):
                _apply_tone_grading(save_path, tone)
                if _ARCHIVAL_ENABLED:
                    _apply_archival_treatment(save_path)
                elapsed_ms = (time.perf_counter() - t0) * 1000
                logger.info("HTTP image generated: %s (%.0f ms, tone=%s)", save_path, elapsed_ms, tone)
                return ImageResult(
                    image_path=str(save_path),
                    seed=use_seed,
                    generation_time_ms=round(elapsed_ms, 1),
                    width=width,
                    height=height,
                    model="http-fallback",
                )

            _generate_placeholder(prompt, save_path, width, height)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            logger.info("Placeholder image saved: %s (%.0f ms)", save_path, elapsed_ms)
            return ImageResult(
                image_path=str(save_path),
                seed=use_seed,
                generation_time_ms=round(elapsed_ms, 1),
                width=width,
                height=height,
                model="placeholder",
            )

        if seed is None:
            seed = torch.seed()
        else:
            seed = use_seed

        generator = torch.Generator(device="cpu").manual_seed(seed)

        pipe = self._load_pipeline()
        if pipe is None:
            t0 = time.perf_counter()

            if _generate_via_http(prompt, save_path, width, height, seed=seed):
                _apply_tone_grading(save_path, tone)
                if _ARCHIVAL_ENABLED:
                    _apply_archival_treatment(save_path)
                elapsed_ms = (time.perf_counter() - t0) * 1000
                logger.info("HTTP image generated (pipeline failed): %s (%.0f ms, tone=%s)", save_path, elapsed_ms, tone)
                return ImageResult(
                    image_path=str(save_path),
                    seed=seed,
                    generation_time_ms=round(elapsed_ms, 1),
                    width=width,
                    height=height,
                    model="http-fallback",
                )

            _generate_placeholder(prompt, save_path, width, height)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            logger.info("Placeholder image saved (pipeline failed): %s (%.0f ms)", save_path, elapsed_ms)
            return ImageResult(
                image_path=str(save_path),
                seed=seed,
                generation_time_ms=round(elapsed_ms, 1),
                width=width,
                height=height,
                model="placeholder",
            )

        logger.info(
            "Generating scene_%02d  seed=%d  steps=%d  device=%s",
            scene_index, seed, self.num_inference_steps, self.device,
        )
        t0 = time.perf_counter()

        result = pipe(
            prompt=prompt,
            negative_prompt=negative_prompt,
            generator=generator,
            num_inference_steps=self.num_inference_steps,
            guidance_scale=self.guidance_scale,
            width=width,
            height=height,
        )

        elapsed_ms = (time.perf_counter() - t0) * 1000

        image = result.images[0]
        image.save(str(save_path))
        logger.info("Saved %s (%.0f ms)", save_path, elapsed_ms)

        return ImageResult(
            image_path=str(save_path),
            seed=seed,
            generation_time_ms=round(elapsed_ms, 1),
            width=width,
            height=height,
            model="sdxl",
        )

    def generate_dalle(
        self,
        prompt: str,
        output_path: str | Path,
        size: str = "1024x1024",
    ) -> ImageResult:
        """Generate a single image via DALL-E 3 and save it.

        Falls back to the Pillow placeholder if DALL-E fails or no API
        key is configured.

        Args:
            prompt:      Visual prompt describing the scene.
            output_path: Full file path for the saved PNG.
            size:        DALL-E size string (``1024x1024``, ``1792x1024``,
                         or ``1024x1792``).

        Returns:
            An ``ImageResult`` with the saved path and timing.
        """
        save_path = Path(output_path)
        save_path.parent.mkdir(parents=True, exist_ok=True)

        w_str, h_str = size.split("x")
        width, height = int(w_str), int(h_str)
        scene_index = _extract_scene_index(save_path)

        t0 = time.perf_counter()
        if _try_openai_dalle(
            _simplify_prompt(prompt), save_path, width, height, seed=0,
        ):
            tone = _detect_tone_from_prompt(prompt)
            _apply_tone_grading(save_path, tone)
            if _ARCHIVAL_ENABLED:
                _apply_archival_treatment(save_path)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            logger.info("DALL-E image generated: %s (%.0f ms)", save_path, elapsed_ms)
            return ImageResult(
                image_path=str(save_path),
                seed=0,
                generation_time_ms=round(elapsed_ms, 1),
                width=width,
                height=height,
                model="dall-e-3",
            )

        logger.warning("DALL-E failed — falling back to placeholder for %s", save_path)
        _generate_placeholder(prompt, save_path, width, height)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        return ImageResult(
            image_path=str(save_path),
            seed=0,
            generation_time_ms=round(elapsed_ms, 1),
            width=width,
            height=height,
            model="placeholder",
        )

    def generate_from_filmspec(
        self,
        spec: dict[str, Any],
        output_dir: str | Path,
        base_seed: int = 42,
        max_retries: int = 2,
        transcript_hash: str | None = None,
        style_profile: dict[str, Any] | None = None,
    ) -> tuple[list[ImageResult | None], list[dict[str, Any]]]:
        """Generate images for every scene in a FilmSpec dict.

        Only generates images for scenes with ``scene_type`` in
        ``("animated", "composite")`` or scenes without a ``scene_type``
        field.  ``talking_head`` scenes are skipped (they use video clips).

        Uses ``DALLEImageGenerator`` as the primary backend when an
        OpenAI API key is available, falling back to
        DALL-E 3 → DALL-E 2 → HTTP endpoints → Pillow placeholder.

        Prompt-hash caching avoids regenerating identical prompts.
        Cost is tracked and logged at the end of the run.

        Args:
            spec:             A validated FilmSpec dict with a ``scenes`` key.
            output_dir:       Directory for the generated PNGs.
            base_seed:        Starting seed; each scene gets ``base_seed + index``.
            max_retries:      Number of retry attempts per scene (default 2).
            transcript_hash:  SHA-256 of the source transcript (for
                              deterministic content-derived seeds).
            style_profile:    Optional style profile for prompt engineering.

        Returns:
            A tuple of ``(results, failures)`` where *results* contains
            ``ImageResult`` for successful scenes and ``None`` for failed
            ones, and *failures* is a list of dicts with ``index``,
            ``error``, and ``attempts``.
        """
        from app.config import settings as _cfg

        scenes = spec.get("scenes", [])
        if not scenes:
            raise ValueError("FilmSpec contains no scenes.")

        use_content_seed = _cfg.deterministic_mode and transcript_hash is not None
        if use_content_seed:
            from app.utils.deterministic import deterministic_seed
            logger.info("Deterministic mode ON — seeds derived from scene_id + transcript_hash")

        dalle = DALLEImageGenerator()

        results: list[ImageResult | None] = []
        failures: list[dict[str, Any]] = []

        _SKIP_TYPES = {"talking_head"}

        for scene in scenes:
            idx = scene.get("index", len(results))

            scene_type = scene.get("scene_type", "animated")
            if scene_type in _SKIP_TYPES:
                logger.info("Skipping image for scene %d (type=%s)", idx, scene_type)
                results.append(None)
                continue

            prompt = build_testimony_prompt(scene, style_profile)

            raw_prompt = scene.get("visual_prompt_compiled") or scene.get("visual_prompt", "")
            if not raw_prompt or raw_prompt == scene.get("narration", ""):
                from app.image.prompt_engineer import craft_visual_prompt
                scene_tone = scene.get("tone", "neutral")
                raw_prompt = craft_visual_prompt(
                    narration=scene.get("narration", ""),
                    tone=scene_tone,
                    scene_index=idx,
                    total_scenes=len(scenes),
                )
                logger.debug("Prompt-engineered scene %d: %s", idx, raw_prompt[:80])

            final_prompt = prompt if len(prompt) > len(raw_prompt) else raw_prompt

            if use_content_seed:
                scene_id = scene.get("id", str(idx))
                seed = deterministic_seed(scene_id, transcript_hash)  # type: ignore[arg-type]
            else:
                seed = base_seed + idx

            last_err: Exception | None = None
            succeeded = False
            attempts = max_retries + 1

            scene_tone = scene.get("tone", "neutral")

            phash = _prompt_hash(final_prompt)
            out = Path(output_dir)
            cached = out / f".cache_{phash}.png"
            save_path = out / f"scene_{idx:02d}.png"
            if cached.exists() and cached.stat().st_size > _MIN_IMAGE_BYTES:
                import shutil
                out.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cached, save_path)
                logger.info("Cache hit for scene %d (hash=%s)", idx, phash)
                results.append(ImageResult(
                    image_path=str(save_path), seed=seed,
                    generation_time_ms=0.0, model="cached",
                ))
                continue

            from app.image.validator import validate_image, modify_prompt_for_retry

            current_prompt = final_prompt
            for attempt in range(1, attempts + 1):
                try:
                    if dalle.available and dalle.cost.budget_remaining > 0:
                        result = dalle.generate(
                            prompt=current_prompt,
                            output_dir=output_dir,
                            scene_index=idx,
                        )
                    else:
                        result = self.generate(
                            prompt=current_prompt,
                            output_dir=output_dir,
                            scene_index=idx,
                            seed=seed,
                            tone=scene_tone,
                        )

                    if result.model not in ("placeholder",):
                        validation = validate_image(result.image_path)
                        log_msg = validation.summary(scene_index=idx)
                        if validation.passed:
                            logger.info(log_msg)
                        else:
                            logger.warning("%s — retrying", log_msg)
                            if attempt < attempts:
                                current_prompt = modify_prompt_for_retry(
                                    current_prompt, validation,
                                )
                                seed = seed + 1000
                                continue

                    if result.model not in ("placeholder", "cached"):
                        DALLEImageGenerator._cache_image(
                            Path(result.image_path), cached,
                        )
                    results.append(result)
                    succeeded = True
                    break
                except Exception as exc:
                    last_err = exc
                    if attempt < attempts:
                        logger.warning(
                            "Scene %d image failed (attempt %d/%d): %s — retrying",
                            idx, attempt, attempts, exc,
                        )
                    else:
                        logger.error(
                            "Scene %d image FAILED after %d attempts: %s",
                            idx, attempts, exc,
                        )

            if not succeeded:
                results.append(None)
                failures.append({
                    "index": idx,
                    "stage": "image",
                    "error": str(last_err),
                    "attempts": attempts,
                })

        ok_count = sum(1 for r in results if r is not None)
        backend_counts = Counter(r.model for r in results if r is not None)
        backend_summary = ", ".join(f"{k}: {v}" for k, v in sorted(backend_counts.items()))
        logger.info(
            "Image generation: %d/%d succeeded, %d failed  [%s]",
            ok_count, len(scenes), len(failures), backend_summary,
        )
        if dalle.cost.images_generated > 0:
            logger.info("DALL-E cost: %s", dalle.cost.summary())

        return results, failures
