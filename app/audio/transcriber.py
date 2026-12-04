"""Audio transcription via OpenAI Whisper.

Transcribes an audio or video file to text with timestamps, grouping
output into natural paragraphs based on silence gaps.

Usage::

    from app.audio.transcriber import transcribe

    result = transcribe("recording.wav", language="en", model_size="base")
    print(result.full_text)
    print(result.format_as_paragraphs())
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_PARAGRAPH_GAP_S = 1.5
_PHRASE_BREAK_RE = re.compile(r"[.!?,;:\-–—]$")
_PAUSE_GAP_S = 0.5
_MAX_BLOCK_WORDS = 10
_MAX_BLOCK_LINES = 2


@dataclass(frozen=True)
class WordTiming:
    """A single word with its Whisper-derived timestamp."""

    word: str
    start: float
    end: float


@dataclass(frozen=True)
class TranscriptSegment:
    """A single timestamped segment from Whisper."""

    start: float
    end: float
    text: str
    words: list[WordTiming] = field(default_factory=list)


@dataclass
class TranscriptResult:
    """Complete transcription output."""

    full_text: str
    segments: list[TranscriptSegment] = field(default_factory=list)
    language: str = "en"
    duration_s: float = 0.0

    def format_as_paragraphs(self) -> str:
        """Group segments into paragraphs separated by blank lines.

        A new paragraph starts when the gap between consecutive
        segments exceeds ``_PARAGRAPH_GAP_S`` seconds.
        """
        if not self.segments:
            return self.full_text

        paragraphs: list[list[str]] = [[]]
        prev_end = self.segments[0].start

        for seg in self.segments:
            gap = seg.start - prev_end
            if gap > _PARAGRAPH_GAP_S and paragraphs[-1]:
                paragraphs.append([])
            paragraphs[-1].append(seg.text.strip())
            prev_end = seg.end

        return "\n\n".join(
            " ".join(p) for p in paragraphs if p
        )

    @property
    def word_count(self) -> int:
        return len(self.full_text.split())

    @property
    def paragraph_count(self) -> int:
        return self.format_as_paragraphs().count("\n\n") + 1

    @property
    def all_words(self) -> list[WordTiming]:
        """Flatten all word-level timings across segments."""
        out: list[WordTiming] = []
        for seg in self.segments:
            out.extend(seg.words)
        return out


@dataclass(frozen=True)
class SubtitleBlock:
    """A single timed subtitle entry with Whisper-accurate timestamps."""

    index: int
    start_s: float
    end_s: float
    text: str
    is_interviewer: bool = False


def _should_break_after(word: str, next_word_start: float, word_end: float) -> bool:
    """Return True if a subtitle block boundary should fall after *word*."""
    if _PHRASE_BREAK_RE.search(word):
        return True
    gap = next_word_start - word_end
    if gap >= _PAUSE_GAP_S:
        return True
    return False


def generate_subtitle_blocks_from_words(
    words: list[WordTiming],
    max_words: int = _MAX_BLOCK_WORDS,
    max_lines: int = _MAX_BLOCK_LINES,
    max_duration: float = 7.0,
) -> list[SubtitleBlock]:
    """Build subtitle blocks from Whisper word-level timestamps.

    Groups words into blocks of at most *max_words* words or
    *max_lines* lines, splitting at natural phrase breaks
    (punctuation, pauses > 0.5 s).  Never splits mid-word.
    """
    if not words:
        return []

    blocks: list[SubtitleBlock] = []
    buf: list[WordTiming] = [words[0]]

    for i in range(1, len(words)):
        w = words[i]
        span = w.end - buf[0].start

        force_split = (
            len(buf) >= max_words
            or span > max_duration
        )
        natural_split = _should_break_after(
            buf[-1].word, w.start, buf[-1].end,
        )
        line_count = len(_wrap_subtitle_line(
            " ".join(bw.word for bw in buf), 42,
        ).split("\n"))

        if force_split or (natural_split and (len(buf) >= 3 or line_count >= max_lines)):
            blocks.append(SubtitleBlock(
                index=len(blocks),
                start_s=round(buf[0].start, 3),
                end_s=round(buf[-1].end, 3),
                text=" ".join(bw.word for bw in buf),
            ))
            buf = [w]
        else:
            buf.append(w)

    if buf:
        blocks.append(SubtitleBlock(
            index=len(blocks),
            start_s=round(buf[0].start, 3),
            end_s=round(buf[-1].end, 3),
            text=" ".join(bw.word for bw in buf),
        ))

    return blocks


def generate_subtitle_blocks(
    segments: list[TranscriptSegment],
    max_chars: int = 80,
    max_duration: float = 5.5,
) -> list[SubtitleBlock]:
    """Group transcript segments into readable subtitle blocks.

    If word-level timestamps are available, delegates to
    ``generate_subtitle_blocks_from_words`` for phrase-accurate
    splitting.  Otherwise falls back to segment-level grouping.
    """
    all_words: list[WordTiming] = []
    for seg in segments:
        all_words.extend(seg.words)

    if all_words:
        return generate_subtitle_blocks_from_words(all_words)

    if not segments:
        return []

    blocks: list[SubtitleBlock] = []
    buf_start = segments[0].start
    buf_end = segments[0].end
    buf_text = segments[0].text.strip()

    for seg in segments[1:]:
        candidate = f"{buf_text} {seg.text.strip()}".strip()
        span = seg.end - buf_start

        if len(candidate) > max_chars or span > max_duration:
            blocks.append(SubtitleBlock(
                index=len(blocks),
                start_s=round(buf_start, 3),
                end_s=round(buf_end, 3),
                text=buf_text,
            ))
            buf_start = seg.start
            buf_end = seg.end
            buf_text = seg.text.strip()
        else:
            buf_end = seg.end
            buf_text = candidate

    if buf_text:
        blocks.append(SubtitleBlock(
            index=len(blocks),
            start_s=round(buf_start, 3),
            end_s=round(buf_end, 3),
            text=buf_text,
        ))

    return blocks


# ── Speaker-labeled subtitles ─────────────────────────────────────

def label_subtitle_speakers(
    blocks: list[SubtitleBlock],
    speaker_segments: list | None = None,
) -> list[SubtitleBlock]:
    """Add Q:/A: labels and set ``is_interviewer`` on subtitle blocks.

    Uses overlap with *speaker_segments* (``SpeakerSegment`` objects
    from ``diarizer.py``) to identify interviewer blocks.  If no
    segments are provided, falls back to text heuristics via
    ``detect_interviewer``.
    """
    from app.audio.diarizer import detect_interviewer

    raw_flags: list[bool] = []
    for blk in blocks:
        if speaker_segments:
            best_overlap = -1.0
            best_primary = True
            for seg in speaker_segments:
                ov_start = max(seg.start_s, blk.start_s)
                ov_end = min(seg.end_s, blk.end_s)
                ov = max(0.0, ov_end - ov_start)
                if ov > best_overlap:
                    best_overlap = ov
                    best_primary = seg.is_primary
            raw_flags.append(not best_primary)
        else:
            raw_flags.append(detect_interviewer(blk.text))

    has_any_interviewer = any(raw_flags)

    labeled: list[SubtitleBlock] = []
    for blk, is_int in zip(blocks, raw_flags):
        text = blk.text
        if has_any_interviewer:
            if is_int and not text.startswith("Q:"):
                text = f"Q: {text}"
            elif not is_int and not text.startswith("A:"):
                text = f"A: {text}"

        labeled.append(SubtitleBlock(
            index=blk.index,
            start_s=blk.start_s,
            end_s=blk.end_s,
            text=text,
            is_interviewer=is_int,
        ))

    return labeled


# ── Subtitle validation ──────────────────────────────────────────

def validate_subtitles(
    blocks: list[SubtitleBlock],
    total_duration: float,
) -> list[str]:
    """Check subtitle quality and return a list of issue descriptions.

    Checks:
    - No overlapping blocks
    - No gaps > 5 seconds (probably missing content)
    - No blocks longer than 10 seconds
    - No blocks shorter than 0.3 seconds
    - Total subtitle coverage > 80% of audio
    """
    issues: list[str] = []
    if not blocks:
        issues.append("No subtitle blocks present")
        return issues

    for i, blk in enumerate(blocks):
        dur = blk.end_s - blk.start_s
        if dur > 10.0:
            issues.append(
                f"Block {blk.index} too long: {dur:.1f}s "
                f"({blk.text[:40]}…)"
            )
        if dur < 0.3:
            issues.append(
                f"Block {blk.index} too short: {dur:.3f}s "
                f"({blk.text[:40]}…)"
            )

    for i in range(1, len(blocks)):
        prev = blocks[i - 1]
        curr = blocks[i]
        if curr.start_s < prev.end_s - 0.01:
            overlap = prev.end_s - curr.start_s
            issues.append(
                f"Blocks {prev.index}–{curr.index} overlap "
                f"by {overlap:.3f}s"
            )
        gap = curr.start_s - prev.end_s
        if gap > 5.0:
            issues.append(
                f"Gap of {gap:.1f}s between blocks "
                f"{prev.index} and {curr.index} "
                f"(t={prev.end_s:.1f}–{curr.start_s:.1f})"
            )

    if total_duration > 0 and blocks:
        covered = sum(b.end_s - b.start_s for b in blocks)
        coverage = covered / total_duration
        if coverage < 0.80:
            issues.append(
                f"Low subtitle coverage: {coverage:.0%} "
                f"({covered:.1f}s of {total_duration:.1f}s)"
            )

    return issues


def _wrap_subtitle_line(text: str, max_chars: int = 42) -> str:
    """Word-wrap a subtitle into lines of at most *max_chars* characters."""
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
    return "\n".join(lines)


def export_srt(blocks: list[SubtitleBlock], output_path: str | Path) -> str:
    """Write subtitle blocks as an SRT file.  Returns the written path."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    for blk in blocks:
        lines.append(str(blk.index + 1))
        lines.append(
            f"{_fmt_srt(blk.start_s)} --> {_fmt_srt(blk.end_s)}"
        )
        lines.append(_wrap_subtitle_line(blk.text))
        lines.append("")

    out.write_text("\n".join(lines), encoding="utf-8")
    logger.info("SRT exported: %d blocks → %s", len(blocks), out)
    return str(out)


def export_vtt(blocks: list[SubtitleBlock], output_path: str | Path) -> str:
    """Write subtitle blocks as a WebVTT file with speaker color cues.

    Interviewer blocks are styled with light-blue text; survivor
    blocks use white.  Returns the written path.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    has_speakers = any(getattr(b, "is_interviewer", False) for b in blocks)

    lines: list[str] = ["WEBVTT", ""]
    if has_speakers:
        lines.append("STYLE")
        lines.append("::cue(.interviewer) { color: #B4DCFF; }")
        lines.append("::cue(.survivor) { color: #FFFFFF; }")
        lines.append("")

    for blk in blocks:
        is_int = getattr(blk, "is_interviewer", False)
        cue_class = "interviewer" if is_int else "survivor"
        if has_speakers:
            lines.append(
                f"{_fmt_vtt(blk.start_s)} --> {_fmt_vtt(blk.end_s)}"
            )
            lines.append(
                f"<c.{cue_class}>{_wrap_subtitle_line(blk.text)}</c>"
            )
        else:
            lines.append(
                f"{_fmt_vtt(blk.start_s)} --> {_fmt_vtt(blk.end_s)}"
            )
            lines.append(_wrap_subtitle_line(blk.text))
        lines.append("")

    out.write_text("\n".join(lines), encoding="utf-8")
    logger.info("VTT exported: %d blocks → %s", len(blocks), out)
    return str(out)


def _fmt_srt(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_vtt(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _extract_audio_from_video(video_path: Path, output_dir: Path) -> Path:
    """Extract audio track from a video file as WAV."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found — required for audio extraction")

    output_dir.mkdir(parents=True, exist_ok=True)
    wav_path = output_dir / f"{video_path.stem}.wav"

    cmd = [
        ffmpeg, "-y",
        "-i", str(video_path),
        "-vn",
        "-ar", "16000",
        "-ac", "1",
        "-acodec", "pcm_s16le",
        str(wav_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Audio extraction failed (rc={proc.returncode}):\n"
            f"{proc.stderr[-500:]}"
        )

    if not wav_path.exists() or wav_path.stat().st_size == 0:
        raise RuntimeError(f"Extracted audio is missing or empty: {wav_path}")

    logger.info("Extracted audio from %s → %s", video_path.name, wav_path.name)
    return wav_path


def transcribe(
    audio_path: str | Path,
    language: str = "en",
    model_size: str = "base",
) -> TranscriptResult:
    """Transcribe an audio file using OpenAI Whisper.

    Parameters
    ----------
    audio_path:
        Path to an audio file (.wav, .mp3, .m4a, .flac) or video
        file (.mp4, .mov, .mkv, .avi, .webm).  Video files have
        their audio extracted automatically via ffmpeg.
    language:
        BCP 47 language hint passed to Whisper.
    model_size:
        Whisper model size (``tiny``, ``base``, ``small``,
        ``medium``, ``large``).

    Returns
    -------
    TranscriptResult
        Transcription with full text, timestamped segments, detected
        language, and audio duration.
    """
    try:
        import whisper
    except ImportError:
        raise ImportError(
            "openai-whisper is not installed. "
            "Install it with:  pip install openai-whisper"
        )

    src = Path(audio_path)
    if not src.exists():
        raise FileNotFoundError(f"Audio/video file not found: {src}")

    video_exts = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
    if src.suffix.lower() in video_exts:
        src = _extract_audio_from_video(src, src.parent / "_whisper_tmp")

    logger.info(
        "Loading Whisper model %r for transcription of %s",
        model_size, src.name,
    )
    model = whisper.load_model(model_size)

    result = model.transcribe(
        str(src),
        language=language,
        verbose=False,
        word_timestamps=True,
    )

    from app.audio.transcript_cleaner import clean_transcript

    segments: list[TranscriptSegment] = []
    for seg in result.get("segments", []):
        word_timings: list[WordTiming] = []
        for w in seg.get("words", []):
            word_timings.append(WordTiming(
                word=w.get("word", "").strip(),
                start=w.get("start", seg["start"]),
                end=w.get("end", seg["end"]),
            ))
        segments.append(TranscriptSegment(
            start=seg["start"],
            end=seg["end"],
            text=clean_transcript(seg["text"]),
            words=word_timings,
        ))

    detected_lang = result.get("language", language)
    full_text = clean_transcript(result.get("text", "").strip())
    duration = segments[-1].end if segments else 0.0

    logger.info(
        "Transcription complete: %d words, %d segments, lang=%s, %.1fs",
        len(full_text.split()), len(segments), detected_lang, duration,
    )

    return TranscriptResult(
        full_text=full_text,
        segments=segments,
        language=detected_lang,
        duration_s=duration,
    )
