"""
FilmSpec generator — turns a transcript into a structured FilmSpec dict.

Two execution paths:

  **LLM mode** (default when ``LLM_API_KEY`` is set):
    1. Load the planning prompt template.
    2. Inject the transcript and constraints.
    3. Call ``LLMClient.complete_json`` (forced JSON output).
    4. Post-process: add deterministic IDs, version metadata, language.
    5. Validate against schema.json.
    6. On validation failure: retry **once** with error feedback.
    7. On second failure: raise — no silent corrections.

  **Mock mode** (fallback when no API key is available):
    Deterministic sentence splitting with keyword-based tone inference.
    Useful for local development and CI without API credentials.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.filmspec.character_lock import compile_visual_prompts
from app.pipeline_logging.system_logger import syslog
from app.utils.prompt_hash import compute_prompt_hash

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Canonical enums (single source of truth — must match schema.json)
# ---------------------------------------------------------------------------

VALID_TONES = frozenset({
    "grief", "fear", "despair", "confusion", "survival",
    "resilience", "reflection", "loss", "neutral",
})

VALID_QA_STATUSES = frozenset({
    "draft", "under_review", "approved", "revisions_required", "rejected",
})

VALID_SCENE_QA = frozenset({"pending", "passed", "failed"})

VALID_SCENE_TYPES = frozenset({
    "talking_head",   # 100% original footage
    "animated",       # 100% AI illustration
    "composite",      # talking head → illustration crossfade
    "photo",          # extracted photo / archival image
})

VALID_TRANSITION_TYPES = frozenset({
    "fade", "fadeblack", "dissolve", "cut",
})

MAX_SCENES = 20
MIN_SCENES = 1
PREFERRED_MIN_SCENES = 8
PREFERRED_MAX_SCENES = 12

# ---------------------------------------------------------------------------
# Deterministic scene IDs
# ---------------------------------------------------------------------------

def _scene_id(index: int) -> str:
    """Deterministic scene ID: scene_01, scene_02, …"""
    return f"scene_{index + 1:02d}"


# ---------------------------------------------------------------------------
# Prompt template loading
# ---------------------------------------------------------------------------

def _load_prompt_template(path: Path | None = None) -> str:
    """Load the planning prompt template from disk.

    Raises ``FileNotFoundError`` if the template is missing —
    never silently falls back to a hardcoded string.
    """
    resolved = path or settings.planning_prompt_path
    if not resolved.exists():
        raise FileNotFoundError(
            f"Planning prompt template not found: {resolved}.  "
            f"Set PLANNING_PROMPT_PATH or create the file."
        )
    return resolved.read_text(encoding="utf-8")


def _build_prompt(transcript: str, language: str) -> str:
    """Load the template and inject transcript + constraints."""
    template = _load_prompt_template()
    tone_list = ", ".join(sorted(VALID_TONES))

    return template.format(
        transcript=transcript,
        language=language,
        tone_enum=tone_list,
        min_scenes=PREFERRED_MIN_SCENES,
        max_scenes=PREFERRED_MAX_SCENES,
        style_profile_id=settings.default_style,
    )


# ---------------------------------------------------------------------------
# LLM-based generation
# ---------------------------------------------------------------------------

class GenerationError(Exception):
    """Raised when the generator cannot produce a valid FilmSpec."""


class NarrationFidelityError(GenerationError):
    """Raised when scene narration is not verbatim from the transcript."""

    def __init__(self, violations: list[dict[str, Any]]) -> None:
        self.violations = violations
        details = "; ".join(
            f"scene {v['index']}: {v['reason']}"
            for v in violations[:5]
        )
        super().__init__(
            f"Narration fidelity check failed — {len(violations)} scene(s) "
            f"contain text not found verbatim in the transcript. {details}"
        )


# ---------------------------------------------------------------------------
# Narration fidelity gate
# ---------------------------------------------------------------------------

def _normalise_whitespace(text: str) -> str:
    """Collapse all whitespace runs to a single space and strip."""
    return " ".join(text.split())


def _validate_narration_fidelity(
    scenes: list[dict[str, Any]],
    transcript: str,
) -> list[dict[str, Any]]:
    """Verify every scene narration exists verbatim in the transcript.

    Returns a list of violation dicts (empty = all good).
    Each violation has: ``index``, ``narration`` (truncated), ``reason``.
    """
    norm_transcript = _normalise_whitespace(transcript).lower()
    violations: list[dict[str, Any]] = []
    for scene in scenes:
        narration = scene.get("narration", "")
        if not narration or not narration.strip():
            violations.append({
                "index": scene.get("index", -1),
                "narration": "",
                "reason": "empty narration",
            })
            continue

        norm_narration = _normalise_whitespace(narration).lower()
        if norm_narration not in norm_transcript:
            violations.append({
                "index": scene.get("index", -1),
                "narration": narration[:120],
                "reason": "not found verbatim in transcript",
            })

    return violations


def _post_process_llm_scenes(
    raw_scenes: list[dict[str, Any]],
    *,
    consent_granted: bool = False,
) -> list[dict[str, Any]]:
    """Add deterministic IDs and placeholder URIs to LLM-produced scenes.

    These fields are infrastructure concerns that the LLM is not asked
    to generate — they are not "silent corrections" of LLM output.
    The narration, visual_prompt, tone, and duration are passed through
    untouched.
    """
    default_scene_type = "composite" if consent_granted else "animated"

    processed: list[dict[str, Any]] = []
    for idx, scene in enumerate(raw_scenes):
        narration = scene.get("narration", "")
        scene_type = scene.get("scene_type", default_scene_type)
        duration = _hybrid_duration(
            scene.get("duration", 0), scene_type,
        )
        processed.append({
            "index": idx,
            "id": _scene_id(idx),
            "narration": narration,
            "visual_prompt": scene.get("visual_prompt", ""),
            "tone": scene.get("tone", ""),
            "duration": duration,
            "confidence": scene.get("confidence", 0.0),
            "image_uri": f"output/scene_{idx:02d}.png",
            "audio_uri": f"output/scene_{idx:02d}.wav",
            "qa_status": "pending",
            "scene_type": scene_type,
            "head_ratio": scene.get("head_ratio", 0.40),
            "transition_type": scene.get("transition_type", "fade"),
            "original_footage_start_s": scene.get("original_footage_start_s"),
            "original_footage_end_s": scene.get("original_footage_end_s"),
        })
    return processed


# ---------------------------------------------------------------------------
# Hybrid film mode helpers
# ---------------------------------------------------------------------------

_HYBRID_DURATION_EXTRA: dict[str, float] = {
    "talking_head": 0.0,
    "animated": 1.5,
    "composite": 0.5,
    "photo": 2.0,
}


def _hybrid_duration(base_duration: float, scene_type: str) -> float:
    """Adjust duration based on scene_type for hybrid films.

    - talking_head: exact audio duration (no extra)
    - animated: +1.5s (pause for the image to settle)
    - composite: +0.5s (transition time)
    - photo: +2.0s (time to absorb the photo)
    """
    extra = _HYBRID_DURATION_EXTRA.get(scene_type, 0.0)
    return round(max(base_duration + extra, 0.1), 2)


def _hybrid_visual_description(
    narration: str,
    tone: str,
    scene_type: str,
    base_prompt: str,
) -> str:
    """Vary the visual description/prompt based on scene_type.

    - animated: full visual prompt for DALL-E
    - composite: prompt for the B-roll portion only
    - talking_head: minimal description (reference only)
    - photo: description of what the photo shows
    """
    if scene_type == "talking_head":
        return f"[Reference only] Speaker on camera. Tone: {tone}."

    if scene_type == "photo":
        subject = narration[:100].rstrip(".,;:!? ")
        return f"Archival photograph: {subject}. Sepia or grayscale."

    if scene_type == "composite":
        return f"B-roll illustration (speaker visible in lower frame): {base_prompt}"

    return base_prompt


def build_hybrid_metadata(
    spec: dict[str, Any],
    *,
    video_path: str | None = None,
    video_duration_s: float | None = None,
    crossfade_s: float = 0.5,
) -> dict[str, Any]:
    """Build the hybrid_metadata section from a completed spec.

    Counts scene types, computes animation ratio, and logs the
    total duration accounting.
    """
    scenes = spec.get("scenes", [])
    counts: dict[str, int] = {
        "animated": 0, "talking_head": 0, "composite": 0, "photo": 0,
    }
    for s in scenes:
        st = s.get("scene_type", "animated")
        counts[st] = counts.get(st, 0) + 1

    total_scenes = max(len(scenes), 1)
    animation_ratio = round(
        (counts["animated"] + counts["composite"] * 0.5) / total_scenes,
        3,
    )

    total_duration = sum(s.get("duration", 0) for s in scenes)
    crossfade_loss = max(0, len(scenes) - 1) * crossfade_s
    effective_duration = round(total_duration - crossfade_loss, 2)

    logger.info(
        "Hybrid spec: %.0fs (%d scenes, crossfade_loss=%.1fs, "
        "effective=%.0fs, animated=%d, talking_head=%d, "
        "composite=%d, photo=%d, animation_ratio=%.2f)",
        total_duration, len(scenes), crossfade_loss,
        effective_duration,
        counts["animated"], counts["talking_head"],
        counts["composite"], counts["photo"],
        animation_ratio,
    )

    return {
        "mode": "hybrid" if video_path else "animation_only",
        "source_video": video_path,
        "source_video_duration_s": video_duration_s,
        "animation_scenes": counts["animated"],
        "talking_head_scenes": counts["talking_head"],
        "composite_scenes": counts["composite"],
        "photo_scenes": counts["photo"],
        "target_animation_ratio": animation_ratio,
        "total_duration_s": total_duration,
        "crossfade_loss_s": crossfade_loss,
        "effective_duration_s": effective_duration,
    }


_SPEAKER_PATTERNS = [
    re.compile(r"(?:my name is|i am|i'm|call me)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})", re.IGNORECASE),
]


def _derive_speaker_name(transcript: str) -> str:
    """Extract the speaker's name from the transcript opening.

    Looks for "My name is ...", "I am ...", "I'm ...", "call me ..."
    in the first 500 characters.  Returns "Unknown Speaker" if no
    match is found.
    """
    head = transcript[:500]
    for pat in _SPEAKER_PATTERNS:
        m = pat.search(head)
        if m:
            return m.group(1).strip()
    return "Unknown Speaker"


def _derive_year(transcript: str) -> int:
    """Extract the earliest plausible year from the transcript.

    Looks for "born in YYYY", "in YYYY", "recorded in YYYY" etc.
    Returns the first 4-digit year between 1800 and 2030, or 2024
    if none is found.
    """
    years = re.findall(r"\b(\d{4})\b", transcript)
    for y_str in years:
        y = int(y_str)
        if 1800 <= y <= 2030:
            return y
    return 2024


_TITLE_CANDIDATE_PATTERNS = [
    re.compile(r"they\s+(?:couldn't|could\s+not|never|didn't)\s+.{5,50}[.!]", re.IGNORECASE),
    re.compile(r"(?:I|we)\s+(?:never|always|still|will never)\s+.{5,40}[.!]", re.IGNORECASE),
    re.compile(r"(?:I|we)\s+(?:survived|endured|refused|remembered)\b.{0,30}[.!]", re.IGNORECASE),
    re.compile(r"(?:nobody|no one|nothing)\s+(?:could|can|will)\s+.{5,40}[.!]", re.IGNORECASE),
    re.compile(r"(?:that|this)\s+(?:is|was)\s+(?:how|what|when|why)\s+.{5,40}[.!]", re.IGNORECASE),
]


def _derive_title(transcript: str, speaker_name: str) -> str:
    """Derive an evocative title from a powerful quote in the testimony.

    Strategy:
    1. Search for defiant/memorable statements (e.g. "They couldn't
       remove my soul").
    2. Score candidate sentences by emotional weight.
    3. Clean and capitalize the best one.
    4. Fall back to ``speaker_name``'s Testimony only as a last resort.
    """
    from app.editor.analyzer import _EMOTION_WORDS, _score_lexicon

    for pat in _TITLE_CANDIDATE_PATTERNS:
        m = pat.search(transcript)
        if m:
            raw = m.group(0).strip().rstrip(".")
            if 10 <= len(raw) <= 60:
                return raw.capitalize() if not raw[0].isupper() else raw

    sentences = re.split(r"(?<=[.!?])\s+", transcript.strip())
    best_sentence = ""
    best_score = -1.0
    for s in sentences:
        words = s.split()
        if len(words) < 5 or len(words) > 15:
            continue
        score = _score_lexicon(s, _EMOTION_WORDS)
        if score > best_score:
            best_score = score
            best_sentence = s.strip().rstrip(".")

    if best_sentence and best_score > 0.2:
        if len(best_sentence) > 60:
            best_sentence = best_sentence[:57] + "..."
        return best_sentence

    if speaker_name and speaker_name not in ("Unknown Speaker", "unknown"):
        return f"{speaker_name}'s Testimony"

    return "Untitled Testimony"


def _derive_summary(transcript: str, max_chars: int = 300) -> str:
    """Extract the first 2-3 sentences as a summary, capped at max_chars."""
    sentences = re.split(r"(?<=[.!?])\s+", transcript.strip())
    summary = ""
    for s in sentences[:3]:
        candidate = (summary + " " + s).strip() if summary else s
        if len(candidate) > max_chars:
            if summary:
                break
            return candidate[:max_chars - 3] + "..."
        summary = candidate
    return summary or transcript[:max_chars].strip()


def _assemble_spec(
    scenes: list[dict[str, Any]],
    *,
    transcript: str,
    speaker_name: str,
    source_archive: str,
    year_recorded: int,
    language: str,
    prompt_hash: str | None = None,
    consent_granted: bool = False,
) -> dict[str, Any]:
    """Wrap processed scenes in a full FilmSpec envelope.

    Version metadata, timestamps, language, prompt hash, title,
    summary, and total_duration_seconds are injected automatically.
    """
    total_duration = sum(s.get("duration", 0) for s in scenes)

    return {
        "version": "v1",
        "title": _derive_title(transcript, speaker_name),
        "summary": _derive_summary(transcript),
        "total_duration_seconds": round(total_duration, 2),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": None,
        "source_archive": source_archive,
        "speaker_name": speaker_name,
        "year_recorded": year_recorded,
        "language": language,
        "style_profile_id": settings.default_style,
        "prompt_hash": prompt_hash,
        "consent": {"rights_granted": consent_granted},
        "ethical_flags": [],
        "qa_status": "draft",
        "scenes": scenes,
        "regeneration_history": [],
    }


def _validate_scene_count(
    scenes: list[dict[str, Any]],
    transcript: str,
) -> str | None:
    """Return an error message if scene count is outside acceptable range."""
    n = len(scenes)
    word_count = len(transcript.split())

    if n < MIN_SCENES:
        return f"Too few scenes: {n} (minimum {MIN_SCENES})"
    if n > MAX_SCENES:
        return f"Too many scenes: {n} (maximum {MAX_SCENES})"

    if word_count < 50 and n > 4:
        return (
            f"Transcript is very short ({word_count} words) but "
            f"{n} scenes were produced — reduce to 1–4"
        )

    if word_count >= 100 and n < PREFERRED_MIN_SCENES:
        return (
            f"Transcript is substantial ({word_count} words) but only "
            f"{n} scene(s) — prefer {PREFERRED_MIN_SCENES}–{PREFERRED_MAX_SCENES}"
        )

    return None


def _validate_chronological_order(
    scenes: list[dict[str, Any]],
    transcript: str,
) -> list[str]:
    """Check that scene narrations appear in transcript order.

    Returns a list of warning strings (empty = correct order).
    """
    warnings: list[str] = []
    norm_tx = _normalise_whitespace(transcript).lower()
    prev_pos = -1

    for scene in scenes:
        narration = scene.get("narration", "").strip()
        if not narration:
            continue
        norm_nar = _normalise_whitespace(narration).lower()
        pos = norm_tx.find(norm_nar)
        if pos < 0:
            continue
        if pos < prev_pos:
            warnings.append(
                f"scene {scene.get('index', '?')}: narration appears before "
                f"the previous scene's narration in the transcript — "
                f"chronological order violated"
            )
        prev_pos = pos

    return warnings


def _generate_via_llm(
    transcript: str,
    *,
    speaker_name: str,
    source_archive: str,
    year_recorded: int,
    language: str,
    llm_client: Any,
    consent_granted: bool = False,
) -> dict[str, Any]:
    """Call the LLM, validate, retry once on failure, or raise."""
    import time as _time
    from app.filmspec.validator import validate_film_spec

    gen_start = _time.perf_counter()
    prompt = _build_prompt(transcript, language)
    tone_list = ", ".join(sorted(VALID_TONES))
    system = (
        "You are a documentary film editor creating a scene breakdown "
        "from survivor testimony. Your job is to identify the natural "
        "narrative arc in the testimony and divide it into scenes.\n\n"

        "## ABSOLUTE RULES\n"
        "1. Every scene 'narration' field MUST be copied VERBATIM from "
        "the transcript — word for word, no paraphrasing, no rewriting.\n"
        "2. 'visual_prompt' MUST be an evocative image description, NOT "
        "the narration text. Describe settings, objects, atmosphere.\n"
        "3. 'tone' MUST be one of: " + tone_list + ".\n"
        "4. 'duration' is seconds (integer, 3-45).\n"
        "5. Produce 8-12 scenes. Preserve chronological order.\n"
        "6. No graphic violence. Preserve dignity. Use restraint.\n\n"

        "## STRUCTURE\n"
        "- Opening: hook the viewer with a compelling moment\n"
        "- Early scenes: context, background, setting\n"
        "- Middle scenes: build tension, deepen the story\n"
        "- Climax: the most intense/powerful moment\n"
        "- Late scenes: reflection, meaning, resolution\n"
        "- Closing: the speaker's lasting message\n\n"

        "## OUTPUT FORMAT\n"
        "Return ONLY a JSON object with this exact structure:\n"
        '{"scenes": [{"narration": "verbatim text...", '
        '"visual_prompt": "descriptive image prompt...", '
        '"tone": "grief", "duration": 15, '
        '"confidence": 0.9}, ...]}\n\n'

        "## FEW-SHOT EXAMPLES\n\n"
        "Example 1 (grief scene):\n"
        '{"narration": "I knew that our mother didn\'t come to the left. '
        'She went to the right.", '
        '"visual_prompt": "Empty railway platform at dawn, two diverging '
        'paths, muted charcoal tones, abandoned belongings on the ground", '
        '"tone": "grief", "duration": 12, "confidence": 0.9}\n\n'

        "Example 2 (resilience scene):\n"
        '{"narration": "Whatever could be removed from my body, they '
        'removed. But they couldn\'t remove my soul.", '
        '"visual_prompt": "Bare hands open toward soft light breaking '
        'through a narrow window, warm sepia tones, quiet strength", '
        '"tone": "resilience", "duration": 10, "confidence": 0.95}\n\n'

        "No markdown. No commentary. Only the JSON object."
    )

    model_name = getattr(llm_client, "model", "unknown")
    p_hash = compute_prompt_hash(prompt, transcript, model_name)
    logger.info("Prompt hash: %s", p_hash)

    # -- First attempt ------------------------------------------------------

    logger.info("LLM generation: first attempt")
    response = llm_client.complete_json(
        prompt,
        system=system,
        temperature=0,
    )

    llm_output = response.parsed_json
    if not llm_output or "scenes" not in llm_output:
        raise GenerationError(
            "LLM returned JSON without a 'scenes' key.  "
            f"Raw response: {response.raw_text[:300]!r}"
        )

    raw_scenes = llm_output["scenes"]
    if not isinstance(raw_scenes, list) or len(raw_scenes) == 0:
        raise GenerationError(
            f"LLM returned an empty or non-list 'scenes' value: "
            f"{type(raw_scenes).__name__}"
        )

    scenes = _post_process_llm_scenes(raw_scenes, consent_granted=consent_granted)

    fidelity_issues = _validate_narration_fidelity(scenes, transcript)
    if fidelity_issues:
        logger.warning(
            "Narration fidelity: %d violation(s) on first attempt",
            len(fidelity_issues),
        )
        for v in fidelity_issues:
            logger.warning(
                "  scene %d: %s — %r",
                v["index"], v["reason"], v["narration"][:80],
            )

    count_err = _validate_scene_count(scenes, transcript)
    if count_err:
        logger.warning("Scene count issue on first attempt: %s", count_err)

    chrono_warnings = _validate_chronological_order(scenes, transcript)
    if chrono_warnings:
        for cw in chrono_warnings:
            logger.warning("Chronological order: %s", cw)

    assemble_kwargs = dict(
        transcript=transcript,
        speaker_name=speaker_name,
        source_archive=source_archive,
        year_recorded=year_recorded,
        language=language,
        prompt_hash=p_hash,
        consent_granted=consent_granted,
    )
    spec = _assemble_spec(scenes, **assemble_kwargs)
    compile_visual_prompts(spec, transcript=transcript)

    result = validate_film_spec(spec)
    syslog.log_validation(
        valid=result.valid,
        error_count=len(result.errors),
        prompt_hash=p_hash,
        errors=[str(e) for e in result.errors] if result.errors else [],
    )
    first_pass_clean = (
        result.valid
        and not fidelity_issues
        and not count_err
        and not chrono_warnings
    )
    if first_pass_clean:
        duration_ms = (_time.perf_counter() - gen_start) * 1000
        syslog.log_generation(
            mode="llm",
            scene_count=len(scenes),
            model_version=response.model_version,
            prompt_hash=p_hash,
            duration_ms=duration_ms,
        )
        logger.info(
            "LLM generation succeeded on first attempt "
            "(model=%s, tokens=%d)",
            response.model_version,
            response.token_usage.total_tokens,
        )
        return spec

    # -- Retry (exactly once) -----------------------------------------------

    error_feedback = result.summary()

    count_feedback = ""
    if count_err:
        count_feedback = (
            f"\n\n## SCENE COUNT ISSUE\n\n{count_err}\n"
            f"Produce between {PREFERRED_MIN_SCENES} and "
            f"{PREFERRED_MAX_SCENES} scenes."
        )

    chrono_feedback = ""
    if chrono_warnings:
        chrono_feedback = (
            "\n\n## CHRONOLOGICAL ORDER VIOLATIONS\n\n"
            "Scenes must follow transcript order:\n"
            + "\n".join(f"  - {w}" for w in chrono_warnings)
        )

    fidelity_feedback = ""
    if fidelity_issues:
        fidelity_lines = [
            f"  - scene {v['index']}: {v['reason']}"
            for v in fidelity_issues[:10]
        ]
        fidelity_feedback = (
            "\n\n## NARRATION FIDELITY VIOLATIONS\n\n"
            "The following scenes contain narration NOT found verbatim "
            "in the transcript.  Every narration MUST be copied exactly "
            "from the transcript — no rewriting, no paraphrasing:\n\n"
            + "\n".join(fidelity_lines)
        )

    reason = "FilmSpec validation failed"
    if fidelity_issues:
        reason += f" + {len(fidelity_issues)} fidelity violation(s)"
    if count_err:
        reason += f" + scene count: {count_err}"
    if chrono_warnings:
        reason += f" + {len(chrono_warnings)} chronological order violation(s)"

    logger.warning(
        "First attempt failed:\n%s%s%s%s",
        error_feedback, fidelity_feedback, count_feedback, chrono_feedback,
    )
    syslog.log_retry(
        attempt=1,
        max_retries=2,
        reason=reason,
        model_version=model_name,
        prompt_hash=p_hash,
    )

    retry_prompt = (
        f"{prompt}\n\n"
        f"## IMPORTANT — Your previous output had errors:\n\n"
        f"{error_feedback}"
        f"{fidelity_feedback}"
        f"{count_feedback}"
        f"{chrono_feedback}\n\n"
        f"Fix ALL errors listed above and return corrected JSON.  "
        f"Every narration MUST be VERBATIM from the transcript.  "
        f"Preserve chronological order.  "
        f"Produce {PREFERRED_MIN_SCENES}–{PREFERRED_MAX_SCENES} scenes.  "
        f"Do NOT repeat the same mistakes."
    )

    logger.info("LLM generation: retry attempt")
    retry_response = llm_client.complete_json(
        retry_prompt,
        system=system,
        temperature=0,
    )

    retry_output = retry_response.parsed_json
    if not retry_output or "scenes" not in retry_output:
        raise GenerationError(
            "LLM retry returned JSON without a 'scenes' key.  "
            f"Raw: {retry_response.raw_text[:300]!r}"
        )

    retry_scenes = _post_process_llm_scenes(retry_output["scenes"], consent_granted=consent_granted)

    retry_fidelity = _validate_narration_fidelity(retry_scenes, transcript)
    if retry_fidelity:
        logger.warning(
            "Narration fidelity: %d violation(s) on retry",
            len(retry_fidelity),
        )

    retry_count_err = _validate_scene_count(retry_scenes, transcript)
    if retry_count_err:
        logger.warning("Scene count issue on retry: %s", retry_count_err)

    retry_chrono = _validate_chronological_order(retry_scenes, transcript)
    if retry_chrono:
        for cw in retry_chrono:
            logger.warning("Chronological order on retry: %s", cw)

    retry_spec = _assemble_spec(retry_scenes, **assemble_kwargs)
    compile_visual_prompts(retry_spec, transcript=transcript)

    retry_result = validate_film_spec(retry_spec)
    syslog.log_validation(
        valid=retry_result.valid,
        error_count=len(retry_result.errors),
        prompt_hash=p_hash,
        errors=[str(e) for e in retry_result.errors] if retry_result.errors else [],
    )
    retry_pass = (
        retry_result.valid
        and not retry_fidelity
        and not retry_count_err
        and not retry_chrono
    )
    if retry_pass:
        duration_ms = (_time.perf_counter() - gen_start) * 1000
        syslog.log_generation(
            mode="llm",
            scene_count=len(retry_scenes),
            model_version=retry_response.model_version,
            prompt_hash=p_hash,
            duration_ms=duration_ms,
        )
        logger.info(
            "LLM generation succeeded on retry "
            "(model=%s, tokens=%d)",
            retry_response.model_version,
            retry_response.token_usage.total_tokens,
        )
        return retry_spec

    # -- Both attempts failed — raise, never silently correct ---------------

    if retry_fidelity:
        syslog.log_error(
            error_type="NarrationFidelityError",
            message=f"{len(retry_fidelity)} narration(s) not verbatim after retry",
            model_version=model_name,
            prompt_hash=p_hash,
        )
        raise NarrationFidelityError(retry_fidelity)

    syslog.log_error(
        error_type="GenerationError",
        message="LLM produced invalid FilmSpec on both attempts",
        model_version=model_name,
        prompt_hash=p_hash,
    )
    raise GenerationError(
        "LLM produced an invalid FilmSpec on both attempts.  "
        "No silent corrections applied.\n\n"
        f"First attempt errors:\n{error_feedback}\n\n"
        f"Retry errors:\n{retry_result.summary()}"
    )


# ---------------------------------------------------------------------------
# Mock fallback (no LLM required)
# ---------------------------------------------------------------------------

_TONE_KEYWORDS: dict[str, list[str]] = {
    "grief":      ["death", "died", "killed", "mourned", "funeral", "wept",
                   "tears", "buried", "grave", "grief", "sorrow", "crying"],
    "fear":       ["afraid", "scared", "terrified", "panic", "hiding", "ran",
                   "flee", "fled", "danger", "soldiers", "shooting", "bomb",
                   "screamed", "raid", "chase", "trembling"],
    "despair":    ["hopeless", "nothing left", "abandoned", "alone", "starving",
                   "hunger", "darkness", "agony", "broken", "destroyed",
                   "unbearable", "endless", "hell"],
    "confusion":  ["confused", "didn't know", "why", "bewildered", "shock",
                   "stunned", "disbelief", "surreal", "chaos", "uncertain",
                   "unexpected", "strange"],
    "survival":   ["survived", "alive", "kept going", "endured", "escaped",
                   "managed", "shelter", "journey", "walked", "hid",
                   "protected", "saved", "crossed"],
    "resilience": ["strong", "courage", "determined", "persevere", "overcame",
                   "rebuilt", "rebuild", "recovered", "despite", "refused",
                   "never gave up", "spirit", "fought"],
    "reflection": ["remember", "memory", "looking back", "years later",
                   "think", "realize", "today", "grateful", "thankful",
                   "lesson", "meaning", "wonder", "never forget", "story",
                   "learned"],
    "loss":       ["lost", "gone", "missing", "taken", "never saw", "separated",
                   "left behind", "destroyed", "empty", "vanished", "no more",
                   "disappeared", "home", "village"],
}

_STYLE_PREFIXES: dict[str, str] = {
    "grief":      "Dark, muted charcoal sketch —",
    "fear":       "High-contrast, dynamic ink drawing —",
    "despair":    "Heavy shadow, smudged graphite —",
    "confusion":  "Fragmented, overlapping pencil lines —",
    "survival":   "Gritty, textured mixed-media rendering —",
    "resilience": "Bold, textured oil-pastel rendering —",
    "reflection": "Soft sepia-toned illustration —",
    "loss":       "Faded, washed-out watercolor —",
    "neutral":    "Clean pencil sketch —",
}

_WORDS_PER_SECOND = 2.5

# ---------------------------------------------------------------------------
# Image prompt generation
# ---------------------------------------------------------------------------

_IMAGE_STYLE_DIRECTIVES: dict[str, str] = {
    "grief":      "Muted charcoal sketch, soft shadows —",
    "loss":       "Muted charcoal sketch, soft shadows —",
    "fear":       "Dark documentary photograph, high contrast —",
    "survival":   "Dark documentary photograph, high contrast —",
    "despair":    "Heavy shadows, muted tones —",
    "hope":       "Warm sepia photograph, gentle light —",
    "resilience": "Warm sepia photograph, gentle light —",
    "reflection": "Soft pencil drawing, warm tones —",
    "confusion":  "Fragmented sketch, uneven light —",
    "neutral":    "Documentary photograph, natural light —",
}

_VISUAL_SUBJECT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(?:in|at|near|to|from|through)\s+((?:the\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})", re.UNICODE),
    re.compile(r"\b(a\s+(?:dark|small|old|large|tiny|cold|warm|empty)\s+\w+)", re.IGNORECASE),
    re.compile(r"\b(the\s+(?:\w+\s+){0,1}(?:room|house|street|forest|river|train|camp|village|city|door|window|wall|field|road|cellar|attic|yard|garden|church|school|station|bridge))\b", re.IGNORECASE),
    re.compile(r"\b(mother|father|child|children|family|brother|sister|grandmother|grandfather|soldiers|people|crowd|faces|hands|eyes)\b", re.IGNORECASE),
]

_ATMOSPHERE_CUES: dict[str, str] = {
    "grief":      "a solitary figure in dim light",
    "loss":       "an empty room, traces of absence",
    "fear":       "shadows and tense silence",
    "survival":   "a figure moving through harsh terrain",
    "despair":    "a lone figure in oppressive darkness",
    "hope":       "a figure walking toward warm light",
    "resilience": "a figure standing firm against wind",
    "reflection": "a face gazing into the distance",
    "confusion":  "blurred shapes in uncertain light",
    "neutral":    "a quiet interior, natural daylight",
}


def _generate_image_prompt(
    narration: str,
    tone: str,
    scene_index: int,
    total_scenes: int,
) -> str:
    """Build a concise, atmospheric image prompt from scene narration.

    Extracts one concrete visual subject from the narration and wraps
    it in a tone-appropriate style directive.  Falls back to a generic
    atmosphere cue if no subject can be extracted.  Always ≤ 120 chars.
    """
    directive = _IMAGE_STYLE_DIRECTIVES.get(tone, _IMAGE_STYLE_DIRECTIVES["neutral"])

    subject: str | None = None
    for pat in _VISUAL_SUBJECT_PATTERNS:
        m = pat.search(narration)
        if m:
            subject = m.group(1).strip().rstrip(".,;:!?")
            break

    if not subject or len(subject) < 4:
        subject = _ATMOSPHERE_CUES.get(tone, _ATMOSPHERE_CUES["neutral"])

    max_subject_len = 120 - len(directive) - 1
    if len(subject) > max_subject_len:
        cut = subject[:max_subject_len]
        last_space = cut.rfind(" ")
        if last_space > max_subject_len // 2:
            cut = cut[:last_space]
        subject = cut.rstrip(" ,;—-")

    prompt = f"{directive} {subject}"
    return prompt[:120]


def _infer_tone(narration: str) -> str:
    """Detect dominant emotional tone using keyword matching and analyzer
    lexicons.

    Blends the local ``_TONE_KEYWORDS`` with the richer lexicons from
    ``app.editor.analyzer`` (emotion, tension, resolution) for more
    accurate results.
    """
    from app.editor.analyzer import (
        _EMOTION_WORDS,
        _TENSION_WORDS,
        _RESOLUTION_WORDS,
        _score_lexicon,
    )

    lower = narration.lower()

    keyword_scores = {t: sum(1 for kw in kws if kw in lower)
                      for t, kws in _TONE_KEYWORDS.items()}

    emotion = _score_lexicon(narration, _EMOTION_WORDS)
    tension = _score_lexicon(narration, _TENSION_WORDS)
    resolution = _score_lexicon(narration, _RESOLUTION_WORDS)

    if tension > 0.5 and keyword_scores.get("fear", 0) > 0:
        keyword_scores["fear"] += 3
    if tension > 0.4 and keyword_scores.get("survival", 0) > 0:
        keyword_scores["survival"] += 2
    if resolution > 0.4:
        keyword_scores["reflection"] = keyword_scores.get("reflection", 0) + 2
        keyword_scores["resilience"] = keyword_scores.get("resilience", 0) + 1
    if emotion > 0.6 and keyword_scores.get("grief", 0) > 0:
        keyword_scores["grief"] += 2
    if emotion > 0.5 and keyword_scores.get("loss", 0) > 0:
        keyword_scores["loss"] += 2

    best = max(keyword_scores, key=keyword_scores.get)  # type: ignore[arg-type]
    return best if keyword_scores[best] > 0 else "neutral"


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [s.strip() for s in parts
            if s.strip() and re.search(r"[.!?]$", s.strip())]


def _split_paragraphs(text: str, min_scenes: int = 8, max_scenes: int = 12) -> list[str]:
    """Split transcript into paragraph-based scene chunks.

    Strategy:
    1. Split by double newlines (natural paragraph breaks).
    2. If too few paragraphs, split long paragraphs at sentence boundaries.
    3. If too many paragraphs, merge short adjacent paragraphs.
    4. Each chunk should have 20-60 words for natural pacing.

    For short transcripts (< min_scenes paragraphs and few words),
    splits aggressively on sentence boundaries to give the duration
    fitter more inter-scene gaps.
    """
    raw_paragraphs = [p.strip() for p in re.split(r'\n\s*\n', text.strip()) if p.strip()]

    if not raw_paragraphs:
        return _split_sentences(text)

    total_words = sum(len(p.split()) for p in raw_paragraphs)
    if total_words < 300 and len(raw_paragraphs) < min_scenes:
        sentences = _split_sentences(text)
        if len(sentences) >= min_scenes:
            return sentences[:max_scenes]
        if len(sentences) > len(raw_paragraphs):
            return sentences[:max_scenes]

    if len(raw_paragraphs) > max_scenes:
        merged: list[str] = []
        current = raw_paragraphs[0]
        for i, p in enumerate(raw_paragraphs[1:], start=1):
            combined_words = len(current.split()) + len(p.split())
            remaining = len(raw_paragraphs) - i - 1
            if combined_words <= 60 and len(merged) + 1 + remaining + 1 > max_scenes:
                current = current + " " + p
            else:
                merged.append(current)
                current = p
        merged.append(current)
        raw_paragraphs = merged

    if len(raw_paragraphs) < min_scenes:
        expanded: list[str] = []
        for i, p in enumerate(raw_paragraphs):
            words = len(p.split())
            remaining = len(raw_paragraphs) - i - 1
            if words > 50 and len(expanded) + remaining + 2 <= max_scenes:
                sents = _split_sentences(p)
                if len(sents) >= 2:
                    mid = len(sents) // 2
                    expanded.append(" ".join(sents[:mid]))
                    expanded.append(" ".join(sents[mid:]))
                    continue
            expanded.append(p)
        raw_paragraphs = expanded

    return raw_paragraphs[:max_scenes]


def _generate_mock(
    transcript: str,
    *,
    speaker_name: str,
    source_archive: str,
    year_recorded: int,
    language: str,
    consent_granted: bool = False,
) -> dict[str, Any]:
    """Deterministic mock generation — no LLM required."""
    import time as _time
    from app.filmspec.validator import validate_film_spec

    gen_start = _time.perf_counter()

    word_count = len(transcript.split())
    if word_count < 30:
        raise ValueError(
            f"Transcript has only {word_count} words — too short to "
            f"generate a meaningful film (minimum: 30 words)."
        )
    if word_count < 100:
        logger.warning(
            "Transcript too short (%d words) for target duration. "
            "Minimum recommended: 300 words for 3 minutes.",
            word_count,
        )

    if word_count < 300:
        paragraphs = _split_paragraphs(
            transcript, min_scenes=3, max_scenes=PREFERRED_MAX_SCENES,
        )
    else:
        paragraphs = _split_paragraphs(
            transcript, min_scenes=PREFERRED_MIN_SCENES,
            max_scenes=PREFERRED_MAX_SCENES,
        )
    if not paragraphs:
        paragraphs = _split_sentences(transcript)
    if not paragraphs:
        raise ValueError(
            "Transcript contains no recognisable sentences "
            "(expected at least one ending with . ! or ?)."
        )

    mock_prompt = "mock:keyword-tone-inference"
    p_hash = compute_prompt_hash(mock_prompt, transcript, "mock")
    logger.info("Mock prompt hash: %s", p_hash)

    total_scenes = len(paragraphs)
    default_scene_type = "composite" if consent_granted else "animated"
    scenes: list[dict[str, Any]] = []
    for idx, paragraph in enumerate(paragraphs):
        tone = _infer_tone(paragraph)
        word_count = len(paragraph.split())
        base_duration = max(3, min(45, math.ceil(word_count / _WORDS_PER_SECOND)))
        scene_type = default_scene_type
        duration = _hybrid_duration(base_duration, scene_type)

        base_prompt = _generate_image_prompt(paragraph, tone, idx, total_scenes)
        visual_prompt = _hybrid_visual_description(
            paragraph, tone, scene_type, base_prompt,
        )

        scenes.append({
            "index": idx,
            "id": _scene_id(idx),
            "narration": paragraph,
            "visual_prompt": visual_prompt,
            "tone": tone,
            "duration": duration,
            "confidence": 0.0,
            "image_uri": f"output/scene_{idx:02d}.png",
            "audio_uri": f"output/scene_{idx:02d}.wav",
            "qa_status": "pending",
            "scene_type": scene_type,
            "head_ratio": 0.40,
            "transition_type": "fade",
            "original_footage_start_s": None,
            "original_footage_end_s": None,
        })

    fidelity_issues = _validate_narration_fidelity(scenes, transcript)
    if fidelity_issues:
        syslog.log_error(
            error_type="NarrationFidelityError",
            message=f"Mock: {len(fidelity_issues)} narration(s) not verbatim",
            prompt_hash=p_hash,
        )
        raise NarrationFidelityError(fidelity_issues)

    if not speaker_name or speaker_name == "Unknown Speaker":
        speaker_name = _derive_speaker_name(transcript)
    if year_recorded == 2024:
        year_recorded = _derive_year(transcript)

    spec = _assemble_spec(
        scenes,
        transcript=transcript,
        speaker_name=speaker_name,
        source_archive=source_archive,
        year_recorded=year_recorded,
        language=language,
        prompt_hash=p_hash,
        consent_granted=consent_granted,
    )
    compile_visual_prompts(spec, transcript=transcript)

    result = validate_film_spec(spec)
    syslog.log_validation(
        valid=result.valid,
        error_count=len(result.errors),
        prompt_hash=p_hash,
    )
    if not result.valid:
        syslog.log_error(
            error_type="GenerationError",
            message="Mock generator produced an invalid FilmSpec",
            prompt_hash=p_hash,
        )
        raise GenerationError(
            "Mock generator produced an invalid FilmSpec — this is a bug.\n"
            + result.summary()
        )

    duration_ms = (_time.perf_counter() - gen_start) * 1000
    syslog.log_generation(
        mode="mock",
        scene_count=len(scenes),
        prompt_hash=p_hash,
        duration_ms=duration_ms,
    )
    return spec


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_film_spec(
    transcript: str,
    *,
    speaker_name: str = "Unknown Speaker",
    source_archive: str = "unknown",
    year_recorded: int = 2024,
    language: str = "en",
    llm_client: Any | None = None,
    consent_granted: bool = False,
) -> dict[str, Any]:
    """Turn raw transcript text into a schema-compliant FilmSpec dict.

    When ``llm_client`` is provided (an ``LLMClient`` instance), the
    generator loads the planning prompt template, injects the
    transcript, calls the LLM with forced JSON output, validates,
    and retries once on failure.  If both attempts fail the function
    raises ``GenerationError`` — **no silent corrections** are ever
    applied.

    When ``llm_client`` is ``None``, a deterministic mock path is
    used (keyword-based tones, style-prefixed visual prompts).

    In both paths:
      - Scene IDs are deterministic (SHA-256 of index + narration).
      - Version metadata (``v1``, ``created_at``) is auto-added.
      - Language metadata is auto-added.
      - The result is validated before returning.

    Args:
        transcript:        Raw transcript text.
        speaker_name:      Speaker name for metadata.
        source_archive:    Archive identifier for metadata.
        year_recorded:     Year recorded for metadata.
        language:          BCP 47 tag for metadata and prompt.
        llm_client:        An ``LLMClient`` instance, or ``None`` for
                           mock mode.
        consent_granted:   Whether rights have been granted for this
                           testimony.

    Returns:
        A dict that passes ``validate_film_spec()`` with zero errors.

    Raises:
        ValueError:       Transcript is empty or has no sentences.
        GenerationError:  LLM produced invalid output on both attempts.
        LLMError:         Network / auth / timeout failures from the
                          LLM client.
    """
    if not transcript or not transcript.strip():
        raise ValueError("Transcript is empty — cannot generate a FilmSpec.")

    kwargs = dict(
        speaker_name=speaker_name,
        source_archive=source_archive,
        year_recorded=year_recorded,
        language=language,
        consent_granted=consent_granted,
    )

    if llm_client is not None:
        logger.info("Using LLM mode (model=%s)", getattr(llm_client, "model", "?"))
        return _generate_via_llm(transcript, llm_client=llm_client, **kwargs)

    logger.info("Using mock mode (no LLM client provided)")
    return _generate_mock(transcript, **kwargs)


# ---------------------------------------------------------------------------
# Convenience wrapper (reads file, delegates to generate_film_spec)
# ---------------------------------------------------------------------------

def generate_filmspec(
    transcript_path: str,
    *,
    speaker_name: str = "Unknown Speaker",
    source_archive: str = "unknown",
    year_recorded: int = 2024,
    language: str = "en",
    llm_client: Any | None = None,
    consent_granted: bool = False,
) -> dict[str, Any]:
    """Read a transcript file and return a validated FilmSpec dict."""
    path = Path(transcript_path)
    if not path.exists():
        raise FileNotFoundError(f"Transcript not found: {path}")

    text = path.read_text(encoding="utf-8")
    return generate_film_spec(
        text,
        speaker_name=speaker_name,
        source_archive=source_archive,
        year_recorded=year_recorded,
        language=language,
        llm_client=llm_client,
        consent_granted=consent_granted,
    )
