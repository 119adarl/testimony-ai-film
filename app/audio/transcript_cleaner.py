"""Post-process Whisper transcripts for readability.

Fixes structural formatting issues without altering semantic content:
sentence capitalization, duplicate words, spacing around punctuation,
filler-word artifacts, and standalone "I" capitalization.

Usage::

    from app.audio.transcript_cleaner import clean_transcript

    cleaned = clean_transcript(raw_whisper_text)
"""

from __future__ import annotations

import re


def strip_comment_header(text: str) -> str:
    """Drop leading ``#`` comment lines (and blank lines) from a transcript.

    Sample transcripts carry a first-line label such as
    ``# FICTIONAL TEST TRANSCRIPT - Not a real testimony``.  The label is
    metadata for people reading the repository; it must never be narrated
    or counted as testimony text.  Only the header block is removed —
    ``#`` characters later in the transcript are left untouched.
    """
    lines = text.splitlines(keepends=True)
    i = 0
    while i < len(lines) and (not lines[i].strip() or lines[i].lstrip().startswith("#")):
        i += 1
    return "".join(lines[i:])


_FILLER_PATTERN = re.compile(
    r"\s*[\[\(]"
    r"(?:inaudible|unintelligible|music|laughter|applause|silence|crosstalk)"
    r"[\]\)]",
    re.IGNORECASE,
)

_DUPLICATE_WORD = re.compile(r"\b(\w+)(\s+\1)+\b", re.IGNORECASE)

_SPACE_BEFORE_PUNCT = re.compile(r"\s+([.!?,;:])")

_MISSING_SPACE_AFTER_PUNCT = re.compile(r"([.!?])([A-Za-z])")

_SENTENCE_END = re.compile(r"([.!?])\s+([a-z])")

_STANDALONE_I = re.compile(r"(?<!\w)i(?!\w)")


def clean_transcript(text: str) -> str:
    """Post-process Whisper output for readability.

    Applies only structural formatting fixes — semantic content is
    never altered.

    Fixes applied:
    - Capitalize first letter after sentence-ending punctuation
    - Remove duplicate consecutive words (``the the`` → ``the``)
    - Fix spacing around punctuation (``word .next`` → ``word. Next``)
    - Remove bracketed filler words (``[inaudible]``, etc.)
    - Capitalize standalone ``i`` → ``I``
    - Preserve paragraph breaks (double newlines)
    """
    if not text:
        return text

    paragraphs = text.split("\n\n")
    cleaned_paragraphs: list[str] = []

    for para in paragraphs:
        p = para

        p = _FILLER_PATTERN.sub("", p)

        p = _DUPLICATE_WORD.sub(r"\1", p)

        p = _SPACE_BEFORE_PUNCT.sub(r"\1", p)

        p = _MISSING_SPACE_AFTER_PUNCT.sub(r"\1 \2", p)

        p = _SENTENCE_END.sub(lambda m: f"{m.group(1)} {m.group(2).upper()}", p)

        p = _STANDALONE_I.sub("I", p)

        p = p.strip()
        if p and p[0].islower():
            p = p[0].upper() + p[1:]

        p = re.sub(r"  +", " ", p)

        cleaned_paragraphs.append(p)

    return "\n\n".join(cleaned_paragraphs)
