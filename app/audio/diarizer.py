"""Heuristic speaker diarization for multi-speaker testimonies.

Identifies interviewer vs. survivor segments using text-based cues
(questions, short prompts, Q:/A: patterns) without heavy ML
dependencies like pyannote or speechbrain.

Usage::

    from app.audio.diarizer import diarize
    from app.audio.transcriber import TranscriptSegment

    segments = [...]  # from Whisper
    speaker_segs = diarize("recording.wav", segments, num_speakers=2)
    for s in speaker_segs:
        print(s.speaker_id, s.is_primary, s.text[:60])
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class SpeakerSegment:
    """A transcript segment annotated with speaker identity."""

    speaker_id: str
    start_s: float
    end_s: float
    text: str
    is_primary: bool


_QA_PREFIX = re.compile(r"^\s*(Q|QUESTION|INTERVIEWER)\s*:", re.IGNORECASE)
_ANSWER_PREFIX = re.compile(r"^\s*(A|ANSWER|SURVIVOR|WITNESS)\s*:", re.IGNORECASE)

_SHORT_SEGMENT_WORDS = 5
_INTERVIEWER_MAX_WORDS = 20
_QUESTION_WEIGHT = 2.0

_QUESTION_WORDS = re.compile(
    r"\b(what|when|where|how|why|who|which|can|could|do|did|does|"
    r"would|will|was|were|is|are|have|has|had|shall|should|tell)\b",
    re.IGNORECASE,
)

_PROMPT_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"^(tell me|can you|could you|do you|did you|how did|what was|"
        r"what happened|where were|when did|when was|who was)",
        r"^(and then|so what|what about|how about|and what)",
        r"^(please|go on|continue|describe|explain)",
    ]
]


def detect_interviewer(text: str) -> bool:
    """Return True if *text* looks like an interviewer question/prompt.

    Criteria (any two of these trigger True):
    - Short (< 20 words)
    - Contains '?' or question words
    - Starts with a prompt/question pattern
    - Has Q: prefix
    """
    stripped = text.strip()
    if not stripped:
        return False

    if _QA_PREFIX.search(stripped):
        return True
    if _ANSWER_PREFIX.search(stripped):
        return False

    wc = len(stripped.split())
    hits = 0

    if wc <= _INTERVIEWER_MAX_WORDS:
        hits += 1

    if "?" in stripped:
        hits += 1

    if _QUESTION_WORDS.search(stripped) and wc <= _INTERVIEWER_MAX_WORDS:
        hits += 1

    for pat in _PROMPT_PATTERNS:
        if pat.search(stripped):
            hits += 1
            break

    return hits >= 2


def _is_likely_interviewer(
    text: str,
    word_count: int,
    neighbours_long: bool,
    gap_before: float = 0.0,
) -> float:
    """Return a score (0..1) indicating how likely this segment is an interviewer.

    Higher = more likely interviewer. Uses multiple heuristic signals
    including word count, question marks, question words, prompt
    patterns, and pause-based context.
    """
    score = 0.0
    signals = 0

    if _QA_PREFIX.search(text):
        return 1.0

    if _ANSWER_PREFIX.search(text):
        return 0.0

    stripped = text.strip()

    if stripped.endswith("?"):
        score += _QUESTION_WEIGHT
        signals += 1

    q_count = stripped.count("?")
    if q_count >= 2:
        score += 0.5
        signals += 1

    if word_count <= _SHORT_SEGMENT_WORDS and neighbours_long:
        score += 1.0
        signals += 1

    if word_count <= _INTERVIEWER_MAX_WORDS and _QUESTION_WORDS.search(stripped):
        score += 0.6
        signals += 1

    for pat in _PROMPT_PATTERNS:
        if pat.search(stripped):
            score += 0.8
            signals += 1
            break

    if gap_before >= 1.0 and word_count <= _INTERVIEWER_MAX_WORDS:
        score += 0.4
        signals += 1

    if signals == 0:
        return 0.0

    return min(1.0, score / max(1, signals))


def diarize(
    audio_path: str | Path,
    transcript_segments: list,
    num_speakers: int = 2,
) -> list[SpeakerSegment]:
    """Identify speakers using text-based heuristics.

    Parameters
    ----------
    audio_path
        Path to the audio file (currently used only for logging;
        no audio analysis is performed).
    transcript_segments
        List of ``TranscriptSegment`` objects from Whisper.
    num_speakers
        Expected number of speakers (default 2). Values > 2 are
        accepted but the heuristic only distinguishes "interviewer"
        from "primary speaker".

    Returns
    -------
    list[SpeakerSegment]
        Segments annotated with ``speaker_id`` and ``is_primary``.
    """
    if not transcript_segments:
        return []

    src = Path(audio_path)
    logger.info(
        "Diarizing %d segments from %s (expected %d speakers)",
        len(transcript_segments), src.name, num_speakers,
    )

    word_counts = [len(seg.text.split()) for seg in transcript_segments]
    median_wc = sorted(word_counts)[len(word_counts) // 2] if word_counts else 10

    scores: list[float] = []
    for i, seg in enumerate(transcript_segments):
        wc = word_counts[i]

        has_long_neighbour = False
        if i > 0 and word_counts[i - 1] > median_wc:
            has_long_neighbour = True
        if i < len(transcript_segments) - 1 and word_counts[i + 1] > median_wc:
            has_long_neighbour = True

        gap_before = 0.0
        if i > 0:
            gap_before = seg.start - transcript_segments[i - 1].end

        score = _is_likely_interviewer(
            seg.text, wc, has_long_neighbour, gap_before=gap_before,
        )
        scores.append(score)

    threshold = 0.5

    primary_words = 0
    interviewer_words = 0
    for i, seg in enumerate(transcript_segments):
        if scores[i] >= threshold:
            interviewer_words += word_counts[i]
        else:
            primary_words += word_counts[i]

    primary_label = "SPEAKER_0"
    interviewer_label = "SPEAKER_1"

    if interviewer_words > primary_words:
        primary_label, interviewer_label = interviewer_label, primary_label
        logger.warning(
            "Interviewer has more words (%d) than primary (%d) — swapping labels",
            interviewer_words, primary_words,
        )

    results: list[SpeakerSegment] = []
    for i, seg in enumerate(transcript_segments):
        is_interviewer = scores[i] >= threshold
        results.append(SpeakerSegment(
            speaker_id=interviewer_label if is_interviewer else primary_label,
            start_s=seg.start,
            end_s=seg.end,
            text=seg.text,
            is_primary=not is_interviewer,
        ))

    int_count = sum(1 for r in results if not r.is_primary)
    pri_count = sum(1 for r in results if r.is_primary)
    logger.info(
        "Diarization complete: %d primary segments (%d words), "
        "%d interviewer segments (%d words)",
        pri_count, primary_words, int_count, interviewer_words,
    )

    return results


def apply_speaker_labels_to_blocks(
    speaker_segments: list[SpeakerSegment],
    subtitle_blocks: list[dict],
) -> list[dict]:
    """Annotate subtitle blocks with speaker info.

    For each subtitle block, finds the overlapping speaker segment
    and adds ``speaker_id`` and ``is_primary`` keys. Non-primary
    speaker text is wrapped in SRT italic tags ``<i>...</i>``.

    Modifies and returns the blocks list in place.
    """
    if not speaker_segments or not subtitle_blocks:
        return subtitle_blocks

    for blk in subtitle_blocks:
        blk_mid = (blk["start_s"] + blk["end_s"]) / 2

        best_seg = None
        best_overlap = -1.0
        for seg in speaker_segments:
            overlap_start = max(seg.start_s, blk["start_s"])
            overlap_end = min(seg.end_s, blk["end_s"])
            overlap = max(0.0, overlap_end - overlap_start)
            if overlap > best_overlap:
                best_overlap = overlap
                best_seg = seg

        if best_seg is None:
            for seg in speaker_segments:
                if seg.start_s <= blk_mid <= seg.end_s:
                    best_seg = seg
                    break

        if best_seg is not None:
            blk["speaker_id"] = best_seg.speaker_id
            blk["is_primary"] = best_seg.is_primary
            blk["is_interviewer"] = not best_seg.is_primary
            blk["is_question"] = detect_interviewer(blk.get("text", ""))
            if not best_seg.is_primary:
                raw_text = blk["text"]
                if not raw_text.startswith("<i>"):
                    blk["text"] = f"<i>{raw_text}</i>"
        else:
            blk["speaker_id"] = "SPEAKER_0"
            blk["is_primary"] = True
            blk["is_interviewer"] = False
            blk["is_question"] = False

    labeled_primary = sum(1 for b in subtitle_blocks if b.get("is_primary", True))
    labeled_other = len(subtitle_blocks) - labeled_primary
    logger.info(
        "Subtitle blocks labeled: %d primary, %d interviewer",
        labeled_primary, labeled_other,
    )

    return subtitle_blocks
