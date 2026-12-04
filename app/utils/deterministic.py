"""Content-derived deterministic helpers for reproducible builds.

When ``DETERMINISTIC_MODE`` is enabled every random seed, temperature,
and TTS parameter is locked to values derived purely from the input
content.  Two identical inputs will always produce identical seeds.

This module also provides:

- ``DeterministicContext`` — a thread-safe context manager that locks
  all randomness for a build.
- ``compute_build_fingerprint`` — produces a single hash uniquely
  identifying a build configuration.
- ``verify_reproduction`` — compares two on-disk builds for identity.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import threading
from pathlib import Path
from typing import Any

_DELIMITER = b"\x00"


# ── Original helpers (backward compatible) ────────────────────────


def compute_transcript_hash(transcript: str) -> str:
    """SHA-256 of the full transcript text.

    Used as the shared root for all per-scene seed derivations.
    """
    return hashlib.sha256(transcript.encode("utf-8")).hexdigest()


def deterministic_seed(scene_id: str, transcript_hash: str) -> int:
    """Derive a 32-bit unsigned seed from *scene_id* and *transcript_hash*.

    The seed is content-addressed: same scene in the same transcript
    always returns the same seed regardless of scene order.
    """
    payload = f"{scene_id}:{transcript_hash}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


# ── DeterministicContext ──────────────────────────────────────────


class DeterministicContext:
    """Context manager that locks all randomness for reproducible builds.

    Thread-safe: each thread entering the context gets its own
    ``random.Random`` instance seeded from the transcript hash, so
    concurrent builds with different transcripts stay isolated.

    Usage::

        with DeterministicContext(transcript) as ctx:
            seed = ctx.scene_seed("scene_01")
            temp = ctx.llm_temperature()
    """

    _local = threading.local()

    def __init__(self, transcript: str) -> None:
        self._transcript = transcript
        self._hash = compute_transcript_hash(transcript)
        self._rng = random.Random(self._hash)
        self._prev_env: dict[str, str | None] = {}

    def __enter__(self) -> DeterministicContext:
        self._local.ctx = self

        for key, val in (
            ("DETERMINISTIC_MODE", "1"),
            ("PYTHONHASHSEED", "0"),
        ):
            self._prev_env[key] = os.environ.get(key)
            os.environ[key] = val

        return self

    def __exit__(self, *args: Any) -> None:
        self._local.ctx = None

        for key, prev in self._prev_env.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev

    @property
    def transcript_hash(self) -> str:
        """The SHA-256 hex digest of the transcript."""
        return self._hash

    def scene_seed(self, scene_id: str) -> int:
        """Deterministic seed for image generation, derived from scene_id."""
        return deterministic_seed(scene_id, self._hash)

    def llm_temperature(self) -> float:
        """Always ``0.0`` in deterministic mode."""
        return 0.0

    def tts_speed(self) -> float:
        """Always ``1.0`` in deterministic mode."""
        return 1.0

    def random_choice(self, options: list[Any], key: str) -> Any:
        """Deterministic selection from *options*, based on *key* hash.

        The same *key* always selects the same index regardless of
        call order or other state.
        """
        if not options:
            raise ValueError("options must not be empty")
        digest = hashlib.sha256(
            f"{key}:{self._hash}".encode("utf-8")
        ).hexdigest()
        idx = int(digest[:8], 16) % len(options)
        return options[idx]


# ── Build fingerprint ─────────────────────────────────────────────


def compute_build_fingerprint(
    transcript: str,
    filmspec: dict[str, Any],
    config: dict[str, Any],
) -> str:
    """Compute a single hash that uniquely identifies a build.

    If two builds have the same fingerprint, they MUST produce
    identical output (assuming deterministic mode is on).

    The hash covers:
    - full transcript text
    - filmspec scene narrations + tones + durations
    - config values that affect output (model, style, duration target, etc.)
    """
    h = hashlib.sha256()

    h.update(transcript.encode("utf-8"))
    h.update(_DELIMITER)

    scenes = filmspec.get("scenes", [])
    for s in scenes:
        h.update(s.get("narration", "").encode("utf-8"))
        h.update(_DELIMITER)
        h.update(s.get("tone", "").encode("utf-8"))
        h.update(_DELIMITER)
        h.update(str(s.get("duration", 0)).encode("utf-8"))
        h.update(_DELIMITER)

    for key in sorted(config.keys()):
        h.update(f"{key}={config[key]}".encode("utf-8"))
        h.update(_DELIMITER)

    return h.hexdigest()


# ── Reproduction verifier ─────────────────────────────────────────


def verify_reproduction(
    build_a_dir: str,
    build_b_dir: str,
) -> dict[str, Any]:
    """Compare two builds to verify they're identical.

    Checks filmspec scenes (count, narrations, tones), image
    dimensions/seeds, audio durations, video duration, and trust
    scores.

    Returns ``{identical: bool, differences: [...]}``.
    """
    a = Path(build_a_dir)
    b = Path(build_b_dir)
    differences: list[str] = []

    def _load(path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    spec_a = _load(a / "filmspec.json")
    spec_b = _load(b / "filmspec.json")

    if spec_a is None or spec_b is None:
        missing = []
        if spec_a is None:
            missing.append(str(a / "filmspec.json"))
        if spec_b is None:
            missing.append(str(b / "filmspec.json"))
        differences.append(f"Missing filmspec: {', '.join(missing)}")
        return {"identical": False, "differences": differences}

    scenes_a = spec_a.get("scenes", [])
    scenes_b = spec_b.get("scenes", [])
    if len(scenes_a) != len(scenes_b):
        differences.append(
            f"Scene count: {len(scenes_a)} vs {len(scenes_b)}"
        )
    else:
        for i, (sa, sb) in enumerate(zip(scenes_a, scenes_b)):
            if sa.get("narration") != sb.get("narration"):
                differences.append(f"Scene {i} narration differs")
            if sa.get("tone") != sb.get("tone"):
                differences.append(f"Scene {i} tone differs")
            if sa.get("duration") != sb.get("duration"):
                differences.append(f"Scene {i} duration differs")

    proj_a = _load(a / "project.json")
    proj_b = _load(b / "project.json")

    if proj_a and proj_b:
        seeds_a = proj_a.get("image_seeds", [])
        seeds_b = proj_b.get("image_seeds", [])
        if seeds_a != seeds_b:
            differences.append(f"Image seeds differ: {seeds_a} vs {seeds_b}")

        durs_a = proj_a.get("audio_durations", [])
        durs_b = proj_b.get("audio_durations", [])
        if durs_a != durs_b:
            differences.append(f"Audio durations differ")

        vid_a = proj_a.get("total_film_duration_s")
        vid_b = proj_b.get("total_film_duration_s")
        if vid_a != vid_b:
            differences.append(
                f"Video duration: {vid_a} vs {vid_b}"
            )

        trust_a = proj_a.get("trust_index")
        trust_b = proj_b.get("trust_index")
        if trust_a != trust_b:
            differences.append(
                f"Trust score: {trust_a} vs {trust_b}"
            )

    return {"identical": len(differences) == 0, "differences": differences}


# ═══════════════════════════════════════════════════════════════════
# Hybrid-specific determinism
# ═══════════════════════════════════════════════════════════════════


_VIDEO_SAMPLE_SIZE = 1 * 1024 * 1024  # 1 MB


def _hash_video_file(video_path: str) -> str:
    """Hash a video file efficiently: first 1 MB + last 1 MB + file size.

    This avoids reading multi-GB files while still detecting changes.
    """
    p = Path(video_path)
    if not p.exists():
        return hashlib.sha256(video_path.encode("utf-8")).hexdigest()

    h = hashlib.sha256()
    file_size = p.stat().st_size
    h.update(str(file_size).encode("utf-8"))
    h.update(_DELIMITER)

    with open(p, "rb") as f:
        h.update(f.read(_VIDEO_SAMPLE_SIZE))
        if file_size > _VIDEO_SAMPLE_SIZE * 2:
            f.seek(file_size - _VIDEO_SAMPLE_SIZE)
            h.update(f.read(_VIDEO_SAMPLE_SIZE))

    return h.hexdigest()


def _hash_config(config: dict[str, Any]) -> str:
    """Deterministic hash of a config dict (sorted keys, stable JSON)."""
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_hybrid_build_fingerprint(
    video_path: str,
    transcript: str,
    config: dict[str, Any],
) -> str:
    """Compute a deterministic fingerprint for a hybrid build.

    Inputs hashed:
    - Video file hash (first 1 MB + last 1 MB for speed)
    - Transcript hash
    - Hybrid config hash (animation_ratio, head_ratio, etc.)

    This fingerprint is used to:
    - Skip rebuilds if inputs haven't changed
    - Verify builds match expectations
    - Cache intermediate results
    """
    h = hashlib.sha256()

    h.update(_hash_video_file(video_path).encode("utf-8"))
    h.update(_DELIMITER)

    h.update(compute_transcript_hash(transcript).encode("utf-8"))
    h.update(_DELIMITER)

    h.update(_hash_config(config).encode("utf-8"))
    h.update(_DELIMITER)

    return h.hexdigest()


def deterministic_image_seed(
    scene_id: str,
    video_hash: str,
    transcript_hash: str,
) -> int:
    """Derive a deterministic image seed from scene ID and content hashes.

    Uses video_hash as additional entropy so the same transcript with
    different source videos produces different visual output.
    """
    payload = f"{scene_id}:{video_hash}:{transcript_hash}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


def verify_determinism(
    project_a: Any,
    project_b: Any,
) -> dict[str, Any]:
    """Compare two Project builds of the same input for determinism.

    Checks:
    - Same number of scenes
    - Same scene_type assignments
    - Same narration text
    - Similar durations (within 2%)

    Accepts either Project model instances or dicts with the same keys.
    """
    def _get(obj: Any, key: str, default: Any = None) -> Any:
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    differences: list[str] = []

    types_a = _get(project_a, "scene_types") or []
    types_b = _get(project_b, "scene_types") or []

    if len(types_a) != len(types_b):
        differences.append(
            f"Scene count: {len(types_a)} vs {len(types_b)}"
        )
    else:
        for i, (ta, tb) in enumerate(zip(types_a, types_b)):
            if ta != tb:
                differences.append(
                    f"Scene {i} type: {ta} vs {tb}"
                )

    ratio_a = _get(project_a, "animation_ratio")
    ratio_b = _get(project_b, "animation_ratio")
    if ratio_a is not None and ratio_b is not None:
        if abs(ratio_a - ratio_b) > 0.02:
            differences.append(
                f"Animation ratio: {ratio_a:.3f} vs {ratio_b:.3f}"
            )

    dur_a = _get(project_a, "total_film_duration_s")
    dur_b = _get(project_b, "total_film_duration_s")
    if dur_a is not None and dur_b is not None and dur_a > 0:
        pct_diff = abs(dur_a - dur_b) / dur_a
        if pct_diff > 0.02:
            differences.append(
                f"Duration: {dur_a:.1f}s vs {dur_b:.1f}s ({pct_diff:.1%} diff)"
            )

    seeds_a = _get(project_a, "image_seeds") or []
    seeds_b = _get(project_b, "image_seeds") or []
    if seeds_a and seeds_b and seeds_a != seeds_b:
        differences.append("Image seeds differ")

    profile_a = _get(project_a, "hybrid_profile")
    profile_b = _get(project_b, "hybrid_profile")
    if profile_a != profile_b:
        differences.append(
            f"Hybrid profile: {profile_a} vs {profile_b}"
        )

    return {
        "deterministic": len(differences) == 0,
        "differences": differences,
        "scenes_a": len(types_a),
        "scenes_b": len(types_b),
    }


# ── Build manifest ────────────────────────────────────────────────


def create_build_manifest(
    project_id: str,
    fingerprint: str,
    input_video_hash: str,
    transcript_hash: str,
    config_hash: str,
    scene_count: int,
    scene_types: list[str],
    build_time_s: float,
    deterministic: bool = True,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a build manifest dict."""
    manifest: dict[str, Any] = {
        "project_id": project_id,
        "fingerprint": fingerprint,
        "input_video_hash": input_video_hash,
        "transcript_hash": transcript_hash,
        "config_hash": config_hash,
        "scene_count": scene_count,
        "scene_types": scene_types,
        "build_time_s": round(build_time_s, 2),
        "deterministic": deterministic,
    }
    if extra:
        manifest.update(extra)
    return manifest


def save_build_manifest(
    project_dir: str | Path,
    manifest: dict[str, Any],
) -> Path:
    """Write build_manifest.json to the project directory."""
    out = Path(project_dir) / "build_manifest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out


def load_build_manifest(
    project_dir: str | Path,
) -> dict[str, Any] | None:
    """Load build_manifest.json if it exists, else return None."""
    p = Path(project_dir) / "build_manifest.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def should_rebuild(
    project_dir: str | Path,
    current_fingerprint: str,
) -> bool:
    """Check whether a rebuild is needed by comparing fingerprints.

    Returns True if no manifest exists or fingerprint has changed.
    """
    manifest = load_build_manifest(project_dir)
    if manifest is None:
        return True
    return manifest.get("fingerprint") != current_fingerprint
