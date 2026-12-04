"""
Text-to-speech integration using OpenAI TTS (or compatible).

Voice parameters are resolved by the ``ToneMappingAgent`` and stored
on each scene as ``tone_parameters``.  If pre-resolved parameters
are available the engine uses them directly; otherwise it falls back
to the ``ToneMappingAgent`` at synthesis time.

Usage::

    from app.audio.tts import TTSEngine

    engine = TTSEngine()
    result = engine.synthesize(
        text="I remember the day everything changed.",
        tone="somber",
        output_dir="data/output/project_123/audio",
        scene_index=0,
    )
    print(result.audio_path, result.duration_s, result.voice_profile)
"""

from __future__ import annotations

import io
import logging
import struct
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

_DEFAULT_TTS_MODEL = "tts-1-hd"


@dataclass(frozen=True)
class TTSResult:
    """Outcome of a single TTS synthesis."""

    audio_path: str
    duration_s: float
    voice_profile: str
    tone: str
    model: str
    emotional_intensity: float = 0.5


def _wav_duration(path: Path) -> float:
    """Read the duration of a WAV file in seconds."""
    try:
        with wave.open(str(path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate == 0:
                return 0.0
            return frames / rate
    except Exception:
        return 0.0


def _mp3_to_wav(
    mp3_bytes: bytes,
    wav_path: Path,
    sample_rate: int | None = None,
    channels: int | None = None,
) -> None:
    """Convert MP3 bytes to WAV using pydub (ffmpeg backend).

    When *sample_rate* or *channels* are given the audio is resampled /
    remixed before export so the resulting WAV matches the target format.
    """
    from pydub import AudioSegment

    segment = AudioSegment.from_mp3(io.BytesIO(mp3_bytes))
    if sample_rate is not None:
        segment = segment.set_frame_rate(sample_rate)
    if channels is not None:
        segment = segment.set_channels(channels)
    segment.export(str(wav_path), format="wav")


def _generate_silent_wav(path: Path, duration_s: float, sample_rate: int = 44100) -> None:
    """Generate a silent WAV file with the given duration."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = int(duration_s * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)


_SLOW_TONES = frozenset({"grief", "reflection", "despair", "loss"})
_FAST_TONES = frozenset({"fear", "survival"})


def _add_speech_pauses(text: str) -> str:
    """Insert SSML-like breath pauses to make gTTS output more natural.

    Commas get a brief pause ("..."), sentence-ending punctuation gets a
    longer pause ("... ...").  Existing ellipses are left untouched.
    """
    import re as _re

    result = _re.sub(r"(?<!\.)\.(?!\.)", "... ...", text)
    result = _re.sub(r",\s*", ",... ", result)
    result = _re.sub(r"!\s*", "!... ... ", result)
    result = _re.sub(r"\?\s*", "?... ... ", result)
    return result


def _synthesize_gtts(
    text: str,
    wav_path: Path,
    lang: str = "en",
    tone: str = "neutral",
) -> float:
    """Generate speech using Google Translate TTS (free, no API key).

    *tone* controls pacing: deliberate/slow for reflective and grieving
    tones, normal speed for urgent tones like fear and survival.
    The output is always 24 kHz mono WAV to match the OpenAI TTS format.

    Returns the duration in seconds of the generated WAV.
    """
    from gtts import gTTS
    import tempfile

    use_slow = tone in _SLOW_TONES or (tone not in _FAST_TONES and tone != "neutral")
    processed_text = _add_speech_pauses(text)

    tts = gTTS(text=processed_text, lang=lang, slow=use_slow)

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        tmp_mp3 = tmp.name

    try:
        tts.save(tmp_mp3)
        mp3_bytes = Path(tmp_mp3).read_bytes()
        _mp3_to_wav(mp3_bytes, wav_path, sample_rate=24000, channels=1)
    finally:
        Path(tmp_mp3).unlink(missing_ok=True)

    return _wav_duration(wav_path)


class TTSEngine:
    """OpenAI TTS wrapper with tone-based voice selection.

    The engine maps each scene's emotional tone to a specific
    OpenAI voice and speed, then saves the output as ``.wav``.
    """

    def __init__(
        self,
        model: str = _DEFAULT_TTS_MODEL,
        api_key: str | None = None,
        api_base: str | None = None,
    ) -> None:
        self.model = model
        self._api_key = api_key or settings.llm_api_key
        self._api_base = api_base or settings.llm_api_base
        self._client: Any | None = None

    def _api_key_valid(self) -> bool:
        if not self._api_key:
            return False
        lowered = self._api_key.lower()
        invalid_markers = ["paste", "placeholder", "your-", "your_", "xxx", "test-key", "change-me"]
        return not any(marker in lowered for marker in invalid_markers)

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client

        import openai

        self._client = openai.OpenAI(
            api_key=self._api_key,
            base_url=self._api_base,
        )
        return self._client

    def synthesize(
        self,
        text: str,
        tone: str = "neutral",
        output_dir: str | Path = ".",
        scene_index: int = 0,
        voice_override: str | None = None,
        speed_override: float | None = None,
        tone_parameters: dict[str, Any] | None = None,
    ) -> TTSResult:
        """Generate speech audio for a single scene.

        Args:
            text:            The narration text to speak.
            tone:            Emotional tone label.
            output_dir:      Directory to save the ``.wav`` file.
            scene_index:     Zero-based scene index for filename.
            voice_override:  Override the resolved voice selection.
            speed_override:  Override the resolved speed.
            tone_parameters: Pre-resolved parameters from the
                             ``ToneMappingAgent``.  When provided the
                             engine skips its own tone resolution.

        Returns:
            A ``TTSResult`` with path, duration, voice, model, and
            emotional_intensity.
        """
        if not text or not text.strip():
            raise ValueError("TTS text must not be empty.")

        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)

        wav_path = out / f"scene_{scene_index:02d}.wav"
        word_count = len(text.split())
        fallback_duration = max(2.0, (word_count / 150.0) * 60.0)

        if not self._api_key_valid():
            logger.info("No valid OpenAI API key — trying gTTS fallback")
            try:
                gtts_duration = _synthesize_gtts(text, wav_path, tone=tone)
                logger.info(
                    "gTTS fallback succeeded: %s (%.1fs for %d words)",
                    wav_path, gtts_duration, word_count,
                )
                return TTSResult(
                    audio_path=str(wav_path),
                    duration_s=round(gtts_duration, 2),
                    voice_profile="gtts-default",
                    tone=tone,
                    model="gtts",
                    emotional_intensity=0.3,
                )
            except Exception as gtts_exc:
                logger.warning(
                    "gTTS fallback also failed (%s) — generating silent audio (%.1fs)",
                    gtts_exc, fallback_duration,
                )
                _generate_silent_wav(wav_path, fallback_duration)
                return TTSResult(
                    audio_path=str(wav_path),
                    duration_s=round(fallback_duration, 2),
                    voice_profile="silent-placeholder",
                    tone=tone,
                    model="silent-fallback",
                    emotional_intensity=0.0,
                )

        if tone_parameters:
            voice = voice_override or tone_parameters.get("voice", "alloy")
            speed = speed_override if speed_override is not None else float(
                tone_parameters.get("speech_rate",
                    tone_parameters.get("voice_speed", 1.0))
            )
            int_scale = tone_parameters.get("intensity_scale")
            if isinstance(int_scale, dict):
                intensity = float(int_scale.get("baseline", 0.5))
            else:
                intensity = float(
                    tone_parameters.get("emotional_intensity", 0.5)
                )
        else:
            from app.agents.tone_mapper import ToneMappingAgent
            resolved = ToneMappingAgent().map_tone(tone)
            voice = voice_override or resolved.voice
            speed = speed_override if speed_override is not None else resolved.voice_speed
            intensity = resolved.emotional_intensity

        if settings.deterministic_mode:
            speed = 1.0

        logger.info(
            "TTS scene_%02d  voice=%s  speed=%.2f  tone=%s  intensity=%.2f  chars=%d",
            scene_index, voice, speed, tone, intensity, len(text),
        )

        try:
            t0 = time.perf_counter()
            client = self._get_client()
            response = client.audio.speech.create(
                model=self.model,
                voice=voice,
                input=text,
                speed=speed,
                response_format="mp3",
            )
            mp3_bytes = response.read()
            elapsed_ms = (time.perf_counter() - t0) * 1000
            _mp3_to_wav(mp3_bytes, wav_path)
        except Exception as exc:
            logger.warning("OpenAI TTS failed (%s) — trying gTTS fallback", exc)
            try:
                gtts_duration = _synthesize_gtts(text, wav_path, tone=tone)
                logger.info("gTTS fallback succeeded after OpenAI failure: %.1fs", gtts_duration)
                return TTSResult(
                    audio_path=str(wav_path),
                    duration_s=round(gtts_duration, 2),
                    voice_profile="gtts-default",
                    tone=tone,
                    model="gtts",
                    emotional_intensity=0.3,
                )
            except Exception as gtts_exc:
                logger.warning(
                    "gTTS also failed (%s) — generating silent fallback (%.1fs)",
                    gtts_exc, fallback_duration,
                )
                _generate_silent_wav(wav_path, fallback_duration)
                return TTSResult(
                    audio_path=str(wav_path),
                    duration_s=round(fallback_duration, 2),
                    voice_profile="silent-placeholder",
                    tone=tone,
                    model="silent-fallback",
                    emotional_intensity=0.0,
                )

        duration = _wav_duration(wav_path)

        logger.info(
            "Saved %s (%.1fs, %.0f ms generation)",
            wav_path, duration, elapsed_ms,
        )

        return TTSResult(
            audio_path=str(wav_path),
            duration_s=round(duration, 2),
            voice_profile=voice,
            tone=tone,
            model=self.model,
            emotional_intensity=intensity,
        )

    def synthesize_from_filmspec(
        self,
        spec: dict[str, Any],
        output_dir: str | Path,
        max_retries: int = 2,
    ) -> tuple[list[TTSResult | None], list[dict[str, Any]]]:
        """Generate TTS audio for every scene in a FilmSpec dict.

        For each scene:
          - Reads ``narration`` as the text to speak.
          - Maps ``tone`` to voice config via ``config/tone_mapping.yaml``.
          - Saves as ``scene_01.wav``, ``scene_02.wav``, etc.
          - Captures duration per clip.

        Each scene is retried up to ``max_retries`` times on failure.
        Failed scenes get ``None`` in the results list so the pipeline
        can continue with the remaining scenes.  No background music.

        Args:
            spec:         A validated FilmSpec dict with a ``scenes`` key.
            output_dir:   Directory for the generated WAV files.
            max_retries:  Number of retry attempts per scene (default 2).

        Returns:
            A tuple of ``(results, failures)`` where *results* contains
            ``TTSResult`` for successful scenes and ``None`` for failed
            ones, and *failures* is a list of dicts with ``index``,
            ``error``, and ``attempts``.
        """
        scenes = spec.get("scenes", [])
        if not scenes:
            raise ValueError("FilmSpec contains no scenes.")

        results: list[TTSResult | None] = []
        failures: list[dict[str, Any]] = []

        for scene in scenes:
            idx = scene.get("index", len(results))
            last_err: Exception | None = None
            succeeded = False
            attempts = max_retries + 1

            narration = scene.get("narration", "")
            if not narration or not narration.strip():
                logger.warning("Scene %d has empty narration — generating 3s silent audio", idx)
                out_dir = Path(output_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                wav_path = out_dir / f"scene_{idx:02d}.wav"
                _generate_silent_wav(wav_path, 3.0)
                results.append(TTSResult(
                    audio_path=str(wav_path), duration_s=3.0,
                    voice_profile="silent-placeholder", tone="neutral",
                    model="silent-fallback", emotional_intensity=0.0,
                ))
                continue

            for attempt in range(1, attempts + 1):
                try:
                    result = self.synthesize(
                        text=narration,
                        tone=scene.get("tone", "neutral"),
                        output_dir=output_dir,
                        scene_index=idx,
                        tone_parameters=scene.get("tone_parameters"),
                    )
                    results.append(result)
                    succeeded = True
                    break
                except Exception as exc:
                    last_err = exc
                    if attempt < attempts:
                        logger.warning(
                            "Scene %d TTS failed (attempt %d/%d): %s — retrying",
                            idx, attempt, attempts, exc,
                        )
                    else:
                        logger.error(
                            "Scene %d TTS FAILED after %d attempts: %s",
                            idx, attempts, exc,
                        )

            if not succeeded:
                results.append(None)
                failures.append({
                    "index": idx,
                    "stage": "audio",
                    "error": str(last_err),
                    "attempts": attempts,
                })

        ok_results = [r for r in results if r is not None]
        total_dur = sum(r.duration_s for r in ok_results)
        logger.info(
            "TTS synthesis: %d/%d succeeded (total %.1fs), %d failed",
            len(ok_results), len(scenes), total_dur, len(failures),
        )
        return results, failures
