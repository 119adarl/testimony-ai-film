"""Generate synthesised ambient audio underlays for testimony films.

Each tone variant blends a low-frequency sine carrier with filtered
noise and optional harmonic overtones, producing a barely perceptible
background warmth that supports — but never competes with — the
narrator's voice.

No external audio files are used.  Everything is generated
programmatically via ``math``/``struct``/``wave`` (stdlib only).

Usage::

    from app.audio.ambient import generate_ambient_track

    generate_ambient_track(
        duration_s=180.0,
        tone="grief",
        output_path=Path("/tmp/ambient.wav"),
    )
"""

from __future__ import annotations

import logging
import math
import random
import struct
import wave
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_SAMPLE_RATE = 24000


@dataclass(frozen=True)
class _ToneProfile:
    """Synthesis parameters for a single emotional tone."""

    base_freq: float
    harmonics: list[tuple[float, float]]  # (freq_multiplier, relative_amplitude)
    noise_level: float  # 0..1  fraction of noise mixed in
    mod_rate: float     # Hz — amplitude modulation speed
    mod_depth: float    # 0..1


_PROFILES: dict[str, _ToneProfile] = {
    "neutral": _ToneProfile(
        base_freq=60.0,
        harmonics=[(2.0, 0.15), (3.0, 0.05)],
        noise_level=0.25,
        mod_rate=0.15,
        mod_depth=0.35,
    ),
    "grief": _ToneProfile(
        base_freq=55.0,
        harmonics=[(2.0, 0.10)],
        noise_level=0.15,
        mod_rate=0.08,
        mod_depth=0.50,
    ),
    "loss": _ToneProfile(
        base_freq=55.0,
        harmonics=[(2.0, 0.10)],
        noise_level=0.15,
        mod_rate=0.08,
        mod_depth=0.50,
    ),
    "fear": _ToneProfile(
        base_freq=70.0,
        harmonics=[(1.5, 0.20), (2.5, 0.10), (3.5, 0.05)],
        noise_level=0.35,
        mod_rate=0.25,
        mod_depth=0.45,
    ),
    "hope": _ToneProfile(
        base_freq=110.0,
        harmonics=[(2.0, 0.20), (3.0, 0.12), (5.0, 0.04)],
        noise_level=0.10,
        mod_rate=0.12,
        mod_depth=0.25,
    ),
    "hopeful": _ToneProfile(
        base_freq=110.0,
        harmonics=[(2.0, 0.20), (3.0, 0.12), (5.0, 0.04)],
        noise_level=0.10,
        mod_rate=0.12,
        mod_depth=0.25,
    ),
    "reflective": _ToneProfile(
        base_freq=82.0,
        harmonics=[(2.0, 0.18), (3.0, 0.10), (4.0, 0.06), (5.0, 0.03)],
        noise_level=0.12,
        mod_rate=0.10,
        mod_depth=0.30,
    ),
    "reflection": _ToneProfile(
        base_freq=82.0,
        harmonics=[(2.0, 0.18), (3.0, 0.10), (4.0, 0.06), (5.0, 0.03)],
        noise_level=0.12,
        mod_rate=0.10,
        mod_depth=0.30,
    ),
    "survival": _ToneProfile(
        base_freq=70.0,
        harmonics=[(2.0, 0.12), (3.0, 0.06)],
        noise_level=0.20,
        mod_rate=0.12,
        mod_depth=0.35,
    ),
    "resilient": _ToneProfile(
        base_freq=75.0,
        harmonics=[(2.0, 0.15), (3.0, 0.08)],
        noise_level=0.18,
        mod_rate=0.14,
        mod_depth=0.30,
    ),
    "resilience": _ToneProfile(
        base_freq=75.0,
        harmonics=[(2.0, 0.15), (3.0, 0.08)],
        noise_level=0.18,
        mod_rate=0.14,
        mod_depth=0.30,
    ),
    "somber": _ToneProfile(
        base_freq=58.0,
        harmonics=[(2.0, 0.08)],
        noise_level=0.20,
        mod_rate=0.07,
        mod_depth=0.45,
    ),
    "traumatic": _ToneProfile(
        base_freq=50.0,
        harmonics=[(1.5, 0.15), (2.0, 0.08)],
        noise_level=0.30,
        mod_rate=0.06,
        mod_depth=0.55,
    ),
    "tender": _ToneProfile(
        base_freq=98.0,
        harmonics=[(2.0, 0.22), (3.0, 0.10), (4.0, 0.04)],
        noise_level=0.08,
        mod_rate=0.10,
        mod_depth=0.20,
    ),
    "defiant": _ToneProfile(
        base_freq=65.0,
        harmonics=[(2.0, 0.18), (3.0, 0.12), (5.0, 0.06)],
        noise_level=0.25,
        mod_rate=0.20,
        mod_depth=0.35,
    ),
    "nostalgic": _ToneProfile(
        base_freq=88.0,
        harmonics=[(2.0, 0.16), (3.0, 0.08), (5.0, 0.03)],
        noise_level=0.10,
        mod_rate=0.09,
        mod_depth=0.30,
    ),
    "mournful": _ToneProfile(
        base_freq=52.0,
        harmonics=[(2.0, 0.10), (3.0, 0.04)],
        noise_level=0.18,
        mod_rate=0.06,
        mod_depth=0.50,
    ),
    "joyful": _ToneProfile(
        base_freq=120.0,
        harmonics=[(2.0, 0.20), (3.0, 0.14), (4.0, 0.08), (5.0, 0.04)],
        noise_level=0.08,
        mod_rate=0.18,
        mod_depth=0.20,
    ),
    "angry": _ToneProfile(
        base_freq=62.0,
        harmonics=[(1.5, 0.20), (2.5, 0.15), (3.5, 0.10)],
        noise_level=0.35,
        mod_rate=0.30,
        mod_depth=0.40,
    ),
}

_AMPLITUDE = 0.05 * 32767
_FADE_S = 3.0


def _resolve_profile(tone: str) -> _ToneProfile:
    key = tone.strip().lower()
    return _PROFILES.get(key, _PROFILES["neutral"])


def _simple_noise(rng: random.Random) -> float:
    """Low-pass filtered white noise using a single-pole IIR."""
    return rng.uniform(-1.0, 1.0)


def generate_ambient_track(
    *,
    duration_s: float,
    tone: str = "neutral",
    output_path: Path | str,
    volume: float = 0.05,
    sample_rate: int = _SAMPLE_RATE,
) -> Path:
    """Generate a subtle ambient background audio track.

    Combines a low-frequency sine carrier with harmonic overtones
    and gently filtered noise, shaped by an amplitude envelope and
    slow modulation.  The result is barely audible under speech.

    Parameters
    ----------
    duration_s
        Total duration in seconds.
    tone
        Emotional tone key — determines frequency, harmonic content,
        and noise level.
    output_path
        Destination WAV file (mono, 16-bit PCM).
    volume
        Master volume as a fraction of full scale (default 0.05 = 5%).
    sample_rate
        Sample rate in Hz (default 24 000).

    Returns
    -------
    Path
        The resolved output path.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    profile = _resolve_profile(tone)
    amp = volume * 32767
    n_samples = int(duration_s * sample_rate)
    two_pi = 2.0 * math.pi

    rng = random.Random(42)

    noise_state = 0.0
    noise_alpha = 0.002

    samples = bytearray(n_samples * 2)

    for i in range(n_samples):
        t = i / sample_rate

        carrier = math.sin(two_pi * profile.base_freq * t)

        harmonic_sum = 0.0
        for mult, rel_amp in profile.harmonics:
            harmonic_sum += rel_amp * math.sin(two_pi * profile.base_freq * mult * t)

        raw_noise = _simple_noise(rng)
        noise_state += noise_alpha * (raw_noise - noise_state)
        noise_component = noise_state * profile.noise_level

        signal = carrier + harmonic_sum + noise_component

        mod = 1.0 - profile.mod_depth * (
            0.5 + 0.5 * math.sin(two_pi * profile.mod_rate * t)
        )

        envelope = 1.0
        if t < _FADE_S:
            envelope = t / _FADE_S
        elif t > duration_s - _FADE_S:
            envelope = max(0.0, (duration_s - t) / _FADE_S)

        value = signal * mod * envelope * amp
        clamped = max(-32768, min(32767, int(value)))
        struct.pack_into("<h", samples, i * 2, clamped)

    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(samples))

    logger.info(
        "Ambient track: tone=%s, freq=%.0fHz, %.1fs → %s",
        tone, profile.base_freq, duration_s, out.name,
    )
    return out
