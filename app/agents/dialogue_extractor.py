"""
Dialogue Extraction Engine — extracts exact quoted speech from transcript
and detects interviewer questions in testimony recordings.

A dialogue integrity extractor.  Only verbatim quoted speech is returned.
No paraphrasing, no inferred dialogue, no reconstruction, no emotional
rewriting.  Punctuation is preserved exactly as it appears in the source.

If a scene contains no direct speech, the ``direct_quotes`` array is
empty — the engine never fabricates dialogue.

Extraction patterns (in priority order):

  1. **Double-quoted**:  ``"He said, 'run!'"``
  2. **Single-quoted**:  ``'We must go now.'``
  3. **Typographic quotes**: ``\u201cthey told us\u201d`` / ``\u2018run\u2019``
  4. **Dash-introduced**: ``— Run! he shouted.``
  5. **Speech-verb attribution**: ``I said, ... / she told me, ...``
  6. **Unquoted speech-verb**: ``my mother said run, don't look back.``

Interview detection:

  - Explicit markers: ``Q:``, ``Interviewer:``, ``Question:``
  - Short sentences ending with ``?``
  - Sentences starting with question words
  - Length-ratio heuristic (interviewer: 5–15 words vs answer: 20–100+)
  - Speaker tracking: survivor vs interviewer word counts

Features:

  - Speaker tracking: ``speaker_map`` linking speakers to scenes and counts.
  - Quote emotion: keyword-detected emotion for each quote.
  - Dialogue density: ``dialogue_ratio`` measuring how much narration is speech.
  - Script export: ``export_dialogue_script()`` for formatted screenplay output.
  - Interview detection: ``extract_dialogue()`` for question/answer segmentation.
  - Scene-type wiring: scenes with questions → ``talking_head``.

Usage::

    from app.agents.dialogue_extractor import DialogueExtractor

    extractor = DialogueExtractor()

    # Quote extraction (existing)
    result = extractor.extract(scenes=scenes, transcript=transcript)

    # Interview detection (new)
    dialogue = extractor.extract_dialogue(transcript=transcript)
    print(dialogue["question_count"], dialogue["speakers"])
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Quote extraction patterns ─────────────────────────────────────

_DOUBLE_QUOTE_PATTERN = re.compile(
    r'(?:"([^"]+)"|'              # straight double quotes
    r'\u201c([^\u201d]+)\u201d)',  # left/right double quotes
)

_SINGLE_QUOTE_PATTERN = re.compile(
    r"(?:(?<![a-zA-Z])'([^']{8,})'(?![a-zA-Z])|"       # not contraction
    r"(?<![a-zA-Z])\u2018([^\u2019]{8,})\u2019(?![a-zA-Z]))",
)

_DASH_DIALOGUE_PATTERN = re.compile(
    r'(?:^|\n)\s*[\u2014\u2013]\s*([^.\n!?]+[.!?])',
    re.MULTILINE,
)

# Speech-verb list shared across patterns
_SPEECH_VERBS = (
    r"(?:said|told|asked|whispered|shouted|cried|screamed|yelled|"
    r"called|answered|replied|begged|pleaded|demanded|exclaimed|"
    r"murmured|muttered|insisted|declared|announced|spoke|repeated)"
)

# Attributed with explicit quotes: 'He said, "run!"'
_ATTRIBUTED_PATTERN = re.compile(
    rf'(?:I|[Hh]e|[Ss]he|[Tt]hey|[Ww]e|[Mm]y\s+\w+)\s+'
    rf'{_SPEECH_VERBS}'
    rf'(?:\s+to\s+\w+)?'
    rf'[,:]\s*'
    rf'["\u201c]([^"\u201d]+)["\u201d]',
)

# Unquoted speech starting with capital letter (original pattern)
_SAID_UNQUOTED_PATTERN = re.compile(
    rf'(?:I|[Hh]e|[Ss]he|[Tt]hey|[Ww]e)\s+'
    rf'{_SPEECH_VERBS}'
    rf'[,:]\s+'
    rf'([A-Z][^.!?\n]{{5,}}[.!?])',
)

# ── New unquoted speech patterns ──────────────────────────────────

# "my mother/father/... said/told [content until sentence end]"
_RELATION_SPEECH_PATTERN = re.compile(
    rf'\b(?P<speaker>[Mm]y\s+\w+)\s+'
    rf'{_SPEECH_VERBS}'
    rf'(?:\s+to\s+(?:me|us|him|her|them|\w+))?'
    rf'(?:\s+(?:me|us|him|her|them))?'
    rf'[,:\s]\s*'
    rf'(?P<speech>[^.!?\n]{{3,}}[.!?])',
)

# "they/he/she told us/me [content]" (no comma required)
_TOLD_INDIRECT_PATTERN = re.compile(
    rf'\b(?P<speaker>(?:I|[Hh]e|[Ss]he|[Tt]hey|[Ww]e|[Ss]omebody|'
    rf'[Ss]omeone|[Pp]eople))\b'
    rf'(?:\s+(?!and\b|but\b|or\b|then\b|so\b|if\b|when\b|where\b)\w+){{0,8}}\s+'
    rf'{_SPEECH_VERBS}'
    rf'\s+(?:us|me|him|her|them)\s+'
    rf'(?P<speech>[^.!?\n]{{5,}}[.!?])',
)

# "I said to [name/relation], [content]"
_SAID_TO_PATTERN = re.compile(
    rf'\b(?P<speaker>I)\s+'
    rf'{_SPEECH_VERBS}'
    rf'\s+to\s+(?P<addressee>(?:my\s+)?\w+)'
    rf'[,:]\s*'
    rf'(?P<speech>[^.!?\n]{{3,}}[.!?])',
)

# ── Attribution extraction ────────────────────────────────────────

_ATTRIBUTION_PATTERN = re.compile(
    rf'(\w[\w\s]{{0,30}}?)\s+{_SPEECH_VERBS}',
    re.IGNORECASE,
)

# ── Quote emotion keywords ───────────────────────────────────────

_QUOTE_EMOTION_KEYWORDS: dict[str, list[str]] = {
    "urgency": [
        "run", "hurry", "quick", "fast", "go now", "come on",
        "hide", "get out", "leave", "move", "escape", "flee",
    ],
    "fear": [
        "afraid", "scared", "terrified", "help", "please",
        "don't hurt", "don't kill", "mercy", "spare",
    ],
    "reassurance": [
        "don't worry", "it's okay", "it'll be fine", "calm down",
        "safe", "alright", "be strong", "it's alright", "be brave",
    ],
    "love": [
        "love you", "i love", "dear", "darling", "miss you",
        "my child", "my darling", "sweetheart",
    ],
    "anger": [
        "how dare", "damn", "hate", "enough", "shut up",
        "curse", "bastard",
    ],
    "despair": [
        "can't go on", "hopeless", "it's over", "no use",
        "what's the point", "give up", "finished",
    ],
    "command": [
        "must", "have to", "need to", "do it", "listen to me",
        "you will", "obey", "silence",
    ],
    "grief": [
        "gone", "dead", "never see", "lost forever",
        "no more", "passed away",
    ],
    "defiance": [
        "never", "refuse", "won't", "i'm not", "over my dead body",
        "you can't make me",
    ],
    "gratitude": [
        "thank", "bless", "grateful", "saved",
    ],
}

# ── Interview question detection patterns ─────────────────────────

_EXPLICIT_QUESTION_MARKER = re.compile(
    r"^\s*(?:Q|Interviewer|Question|Int)\s*[:.]\s*(.+)",
    re.MULTILINE | re.IGNORECASE,
)

_EXPLICIT_ANSWER_MARKER = re.compile(
    r"^\s*(?:A|Answer|Ans|Survivor|Speaker)\s*[:.]\s*(.+)",
    re.MULTILINE | re.IGNORECASE,
)

_QUESTION_WORDS = frozenset({
    "what", "when", "where", "who", "whom", "whose", "which",
    "why", "how", "can", "could", "would", "do", "did", "does",
    "is", "are", "was", "were", "will", "have", "has", "had",
    "tell", "describe", "explain",
})

_MAX_QUESTION_WORDS = 20
_MIN_ANSWER_WORDS = 15

_STOP_WORDS = frozenset({
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to",
    "for", "of", "with", "by", "from", "is", "was", "were", "are",
    "be", "been", "being", "have", "has", "had", "do", "does", "did",
    "will", "would", "could", "should", "may", "might", "shall",
    "can", "not", "no", "so", "if", "this", "that", "it", "its",
})


class DialogueExtractor:
    """Extracts exact quoted speech from transcript segments."""

    def extract(
        self,
        *,
        scenes: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, Any]:
        """Extract direct quotes from each scene.

        Args:
            scenes: List of scene dicts, each with ``scene_id``/``id``
                    and ``narration``/``scene_summary`` containing text
                    to scan for quoted speech.
            transcript: Full raw transcript for validation — every
                        extracted quote must exist verbatim here.

        Returns dict with ``scene_quotes``, ``total_quotes``,
        ``scenes_with_dialogue``, ``speaker_map``, ``dialogue_ratio``.
        """
        scene_quotes: list[dict[str, Any]] = []
        total = 0
        scenes_with = 0
        total_narration_words = 0
        total_quote_words = 0

        for scene in scenes:
            scene_id = scene.get("scene_id", scene.get("id", "unknown"))
            text = (
                scene.get("narration", "")
                or scene.get("scene_summary", "")
                or ""
            )

            quotes = self._extract_from_text(text, transcript)
            total += len(quotes)
            if quotes:
                scenes_with += 1

            narration_words = len(text.split()) if text else 0
            quote_words = sum(len(q["text"].split()) for q in quotes)
            total_narration_words += narration_words
            total_quote_words += quote_words

            scene_dialogue_ratio = (
                quote_words / narration_words
                if narration_words > 0 else 0.0
            )

            scene_quotes.append({
                "scene_id": scene_id,
                "direct_quotes": quotes,
                "narration_text": text,
                "dialogue_ratio": round(scene_dialogue_ratio, 3),
            })

        speaker_map = self._build_speaker_map(scene_quotes)

        overall_dialogue_ratio = (
            total_quote_words / total_narration_words
            if total_narration_words > 0 else 0.0
        )

        logger.info(
            "DialogueExtractor: %d scenes scanned, %d quotes found "
            "across %d scenes, dialogue_ratio=%.2f",
            len(scene_quotes), total, scenes_with, overall_dialogue_ratio,
        )

        return {
            "scene_quotes": scene_quotes,
            "total_quotes": total,
            "scenes_with_dialogue": scenes_with,
            "speaker_map": speaker_map,
            "dialogue_ratio": round(overall_dialogue_ratio, 3),
        }

    # ── Interview dialogue extraction ──────────────────────────────

    def extract_dialogue(
        self,
        *,
        transcript: str,
        whisper_segments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Identify dialogue patterns (interviewer questions vs survivor answers).

        Uses multiple heuristics in priority order:
          1. Explicit markers (``Q:``, ``Interviewer:``)
          2. Short sentences ending with ``?``
          3. Question-word starters
          4. Length-ratio (short = question, long = answer)

        Returns::

            {
                "segments": [
                    {"type": "question", "text": "...",
                     "start_s": 10.5, "end_s": 13.2},
                    {"type": "answer", "text": "...",
                     "start_s": 13.5, "end_s": 45.8},
                ],
                "question_count": 12,
                "dialogue_ratio": 0.15,
                "speakers": {
                    "survivor": {"word_count": 4500, "estimated_name": None},
                    "interviewer": {"word_count": 120, "role": "interviewer"},
                },
            }
        """
        segments = self._segment_dialogue(transcript, whisper_segments)

        question_count = sum(1 for s in segments if s["type"] == "question")
        total_words = sum(len(s["text"].split()) for s in segments)
        question_words = sum(
            len(s["text"].split()) for s in segments if s["type"] == "question"
        )
        dialogue_ratio = (
            question_words / total_words if total_words > 0 else 0.0
        )

        speakers = self._track_speakers(segments, transcript)

        logger.info(
            "DialogueExtractor.extract_dialogue: %d segments, "
            "%d questions, dialogue_ratio=%.3f",
            len(segments), question_count, dialogue_ratio,
        )

        return {
            "segments": segments,
            "question_count": question_count,
            "dialogue_ratio": round(dialogue_ratio, 3),
            "speakers": speakers,
        }

    def _segment_dialogue(
        self,
        transcript: str,
        whisper_segments: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """Segment transcript into question/answer blocks."""
        if not transcript or not transcript.strip():
            return []

        explicit = self._try_explicit_markers(transcript)
        if explicit:
            return self._align_timestamps(explicit, whisper_segments)

        sentences = self._split_into_sentences(transcript)
        segments: list[dict[str, Any]] = []
        pending_answer_parts: list[str] = []

        for sent in sentences:
            seg_type = self._classify_sentence(sent, sentences)
            if seg_type == "question":
                if pending_answer_parts:
                    segments.append({
                        "type": "answer",
                        "text": " ".join(pending_answer_parts),
                    })
                    pending_answer_parts = []
                segments.append({"type": "question", "text": sent})
            else:
                pending_answer_parts.append(sent)

        if pending_answer_parts:
            segments.append({
                "type": "answer",
                "text": " ".join(pending_answer_parts),
            })

        return self._align_timestamps(segments, whisper_segments)

    @staticmethod
    def _try_explicit_markers(transcript: str) -> list[dict[str, Any]]:
        """Try to parse transcript using explicit Q:/A: markers."""
        q_matches = list(_EXPLICIT_QUESTION_MARKER.finditer(transcript))
        a_matches = list(_EXPLICIT_ANSWER_MARKER.finditer(transcript))

        if len(q_matches) < 2:
            return []

        all_markers: list[tuple[int, str, str]] = []
        for m in q_matches:
            all_markers.append((m.start(), "question", m.group(1).strip()))
        for m in a_matches:
            all_markers.append((m.start(), "answer", m.group(1).strip()))

        all_markers.sort(key=lambda x: x[0])

        segments: list[dict[str, Any]] = []
        for i, (pos, seg_type, text) in enumerate(all_markers):
            if i + 1 < len(all_markers):
                next_pos = all_markers[i + 1][0]
                full_text = transcript[pos:next_pos].strip()
                marker_end = transcript.find(text, pos)
                if marker_end >= 0:
                    full_text = transcript[marker_end:next_pos].strip()
                    if full_text.startswith(text):
                        full_text = text
            else:
                full_text = text

            segments.append({"type": seg_type, "text": full_text})

        return segments

    def _classify_sentence(
        self,
        sentence: str,
        all_sentences: list[str],
    ) -> str:
        """Classify a sentence as question or answer."""
        stripped = sentence.strip()
        words = stripped.split()
        word_count = len(words)

        if stripped.endswith("?"):
            if word_count <= _MAX_QUESTION_WORDS:
                return "question"

        first_word = words[0].lower().rstrip(",:") if words else ""
        if first_word in _QUESTION_WORDS and word_count <= _MAX_QUESTION_WORDS:
            return "question"

        if word_count <= _MAX_QUESTION_WORDS:
            avg_len = (
                sum(len(s.split()) for s in all_sentences) / len(all_sentences)
                if all_sentences else 20
            )
            if word_count < avg_len * 0.35 and stripped.endswith("?"):
                return "question"

        return "answer"

    @staticmethod
    def _split_into_sentences(text: str) -> list[str]:
        """Split text into sentences preserving question marks."""
        parts = re.split(r'(?<=[.!?])\s+', text.strip())
        return [p.strip() for p in parts if p.strip()]

    @staticmethod
    def _align_timestamps(
        segments: list[dict[str, Any]],
        whisper_segments: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        """Align dialogue segments with Whisper timestamps when available."""
        if not whisper_segments:
            return segments

        norm_whisper = [
            {
                "start": ws.get("start", 0.0),
                "end": ws.get("end", 0.0),
                "text_lower": " ".join(ws.get("text", "").lower().split()),
            }
            for ws in whisper_segments
        ]

        for seg in segments:
            seg_lower = " ".join(seg["text"].lower().split())
            seg_words = set(seg_lower.split())

            best_start: float | None = None
            best_end: float | None = None
            best_overlap = 0

            for ws in norm_whisper:
                ws_words = set(ws["text_lower"].split())
                overlap = len(seg_words & ws_words)
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_start = ws["start"]
                    best_end = ws["end"]

                if seg_lower in ws["text_lower"] or ws["text_lower"] in seg_lower:
                    best_start = ws["start"]
                    best_end = ws["end"]
                    break

            if best_start is not None:
                seg["start_s"] = best_start
            if best_end is not None:
                seg["end_s"] = best_end

        return segments

    # ── Speaker tracking ─────────────────────────────────────────

    @staticmethod
    def _track_speakers(
        segments: list[dict[str, Any]],
        transcript: str,
    ) -> dict[str, dict[str, Any]]:
        """Track survivor vs interviewer word counts and estimate names."""
        survivor_words = 0
        interviewer_words = 0

        for seg in segments:
            wc = len(seg["text"].split())
            if seg["type"] == "question":
                interviewer_words += wc
            else:
                survivor_words += wc

        estimated_name = _estimate_survivor_name(transcript)

        return {
            "survivor": {
                "word_count": survivor_words,
                "estimated_name": estimated_name,
            },
            "interviewer": {
                "word_count": interviewer_words,
                "role": "interviewer",
            },
        }

    # ── Scene-type wiring ─────────────────────────────────────────

    def apply_to_scenes(
        self,
        *,
        scenes: list[dict[str, Any]],
        dialogue_result: dict[str, Any],
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Mark scenes containing questions as ``talking_head``.

        Also stores question locations for subtitle styling.
        """
        question_texts = [
            s["text"].lower()
            for s in dialogue_result.get("segments", [])
            if s["type"] == "question"
        ]

        for scene in scenes:
            narration = (
                scene.get("narration", "")
                or scene.get("scene_summary", "")
                or ""
            ).lower()

            scene_questions: list[dict[str, Any]] = []
            for qt in question_texts:
                qt_norm = " ".join(qt.split())
                narr_norm = " ".join(narration.split())
                if qt_norm in narr_norm:
                    seg = next(
                        (s for s in dialogue_result["segments"]
                         if s["text"].lower() == qt and s["type"] == "question"),
                        None,
                    )
                    scene_questions.append({
                        "text": qt,
                        "start_s": seg.get("start_s") if seg else None,
                        "end_s": seg.get("end_s") if seg else None,
                    })

            if scene_questions:
                scene["scene_type"] = "talking_head"
                scene["scene_type_reason"] = (
                    f"Contains {len(scene_questions)} interviewer question(s) — "
                    f"show speaker interaction"
                )
                scene["interview_questions"] = scene_questions
                scene["subtitle_style"] = "interview"

        return scenes

    # ── Script export ─────────────────────────────────────────────

    @staticmethod
    def export_dialogue_script(result: dict[str, Any]) -> str:
        """Export a formatted screenplay-style script from extraction results.

        Output format::

            SCENE 1
              NARRATOR: We arrived at the camp...
              MOTHER (fearful): Run! Don't look back!
              NARRATOR: And so we ran...
        """
        lines: list[str] = []

        for i, sq in enumerate(result.get("scene_quotes", []), start=1):
            scene_id = sq.get("scene_id", f"scene_{i}")
            narration = sq.get("narration_text", "")
            quotes = sq.get("direct_quotes", [])

            lines.append(f"SCENE {i} [{scene_id}]")

            if not narration:
                lines.append("  (no narration)")
                lines.append("")
                continue

            positioned: list[tuple[int, int, dict[str, Any]]] = []
            for q in quotes:
                idx = narration.find(q["text"])
                if idx >= 0:
                    positioned.append((idx, idx + len(q["text"]), q))

            positioned.sort(key=lambda p: p[0])

            pos = 0
            for start, end, q in positioned:
                if start > pos:
                    narrator_text = narration[pos:start].strip()
                    if narrator_text:
                        lines.append(f"  NARRATOR: {narrator_text}")

                speaker = (q.get("attribution") or "VOICE").upper()
                emotion = q.get("quote_emotion")
                emotion_tag = f" ({emotion})" if emotion else ""
                lines.append(f"  {speaker}{emotion_tag}: {q['text']}")
                pos = end

            if pos < len(narration):
                remaining = narration[pos:].strip()
                if remaining:
                    lines.append(f"  NARRATOR: {remaining}")

            lines.append("")

        return "\n".join(lines)

    # ── Core extraction ───────────────────────────────────────────

    def _extract_from_text(
        self,
        text: str,
        transcript: str,
    ) -> list[dict[str, Any]]:
        """Extract all direct quotes from a text segment."""
        if not text or not text.strip():
            return []

        raw_quotes: list[dict[str, Any]] = []
        seen_texts: set[str] = set()

        # 1. Standard pattern extraction (quoted speech)
        for pattern, label in [
            (_DOUBLE_QUOTE_PATTERN, "double_quote"),
            (_ATTRIBUTED_PATTERN, "attributed"),
            (_SINGLE_QUOTE_PATTERN, "single_quote"),
            (_DASH_DIALOGUE_PATTERN, "dash"),
            (_SAID_UNQUOTED_PATTERN, "said_unquoted"),
        ]:
            for m in pattern.finditer(text):
                quote_text = _first_non_none_group(m)
                if not quote_text:
                    continue

                quote_text = quote_text.strip()

                if len(quote_text) < 2:
                    continue

                if quote_text in seen_texts:
                    continue

                if not self._validate_against_transcript(quote_text, transcript):
                    continue

                seen_texts.add(quote_text)

                attribution = self._find_attribution(text, m.start())
                offset = self._find_transcript_offset(quote_text, transcript)
                emotion = self._detect_quote_emotion(quote_text)

                raw_quotes.append({
                    "text": quote_text,
                    "attribution": attribution,
                    "transcript_offset": offset,
                    "quote_emotion": emotion,
                })

        # 2. Unquoted speech-verb patterns (new)
        self._extract_unquoted_speech(
            text, transcript, raw_quotes, seen_texts,
        )

        return raw_quotes

    # ── Unquoted speech-verb extraction ───────────────────────────

    def _extract_unquoted_speech(
        self,
        text: str,
        transcript: str,
        quotes: list[dict[str, Any]],
        seen: set[str],
    ) -> None:
        """Extract speech from verb-triggered patterns without quote marks."""

        patterns: list[tuple[re.Pattern[str], str]] = [
            (_RELATION_SPEECH_PATTERN, "relation"),
            (_TOLD_INDIRECT_PATTERN, "told"),
            (_SAID_TO_PATTERN, "said_to"),
        ]

        for pattern, label in patterns:
            for m in pattern.finditer(text):
                speech = m.group("speech")
                if not speech:
                    continue

                speech = speech.strip()
                if len(speech) < 3 or speech in seen:
                    continue

                if not self._validate_against_transcript(speech, transcript):
                    continue

                seen.add(speech)

                speaker = m.group("speaker").strip()
                offset = self._find_transcript_offset(speech, transcript)
                emotion = self._detect_quote_emotion(speech)

                quotes.append({
                    "text": speech,
                    "attribution": speaker,
                    "transcript_offset": offset,
                    "quote_emotion": emotion,
                })

    # ── Speaker tracking ──────────────────────────────────────────

    @staticmethod
    def _build_speaker_map(
        scene_quotes: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Build a registry of all speakers across scenes."""
        speaker_map: dict[str, dict[str, Any]] = {}

        for sq in scene_quotes:
            scene_id = sq["scene_id"]

            if "narrator" not in speaker_map:
                speaker_map["narrator"] = {"scene_ids": [], "quote_count": 0}
            if scene_id not in speaker_map["narrator"]["scene_ids"]:
                speaker_map["narrator"]["scene_ids"].append(scene_id)

            for q in sq.get("direct_quotes", []):
                attr = (q.get("attribution") or "unknown").lower().strip()
                if attr not in speaker_map:
                    speaker_map[attr] = {"scene_ids": [], "quote_count": 0}
                if scene_id not in speaker_map[attr]["scene_ids"]:
                    speaker_map[attr]["scene_ids"].append(scene_id)
                speaker_map[attr]["quote_count"] += 1

        return speaker_map

    # ── Quote emotion detection ───────────────────────────────────

    @staticmethod
    def _detect_quote_emotion(quote_text: str) -> str | None:
        """Detect the dominant emotion of quoted speech via keywords."""
        lower = quote_text.lower()
        scores: dict[str, int] = {}

        for emotion, keywords in _QUOTE_EMOTION_KEYWORDS.items():
            count = 0
            for kw in keywords:
                if kw in lower:
                    count += 1
            if count > 0:
                scores[emotion] = count

        if not scores:
            return None

        return max(scores, key=lambda e: scores[e])

    # ── Transcript validation ─────────────────────────────────────

    @staticmethod
    def _validate_against_transcript(
        quote_text: str,
        transcript: str,
    ) -> bool:
        """Verify the quote exists verbatim in the transcript."""
        normalised_quote = " ".join(quote_text.split())
        normalised_tx = " ".join(transcript.split())
        return normalised_quote in normalised_tx

    # ── Attribution detection ─────────────────────────────────────

    @staticmethod
    def _find_attribution(text: str, quote_start: int) -> str | None:
        """Look backward from the quote to find who said it."""
        window_start = max(0, quote_start - 80)
        before = text[window_start:quote_start]

        m = _ATTRIBUTION_PATTERN.search(before)
        if m:
            speaker = m.group(1).strip()
            speaker = re.sub(r'^(?:and|but|then|so)\s+', '', speaker, flags=re.I)
            speaker = speaker.strip()
            if speaker and len(speaker) > 1:
                return speaker

        return None

    # ── Transcript offset ─────────────────────────────────────────

    @staticmethod
    def _find_transcript_offset(
        quote_text: str,
        transcript: str,
    ) -> int:
        """Find the character offset of the quote in the full transcript."""
        normalised_quote = " ".join(quote_text.split())
        normalised_tx = " ".join(transcript.split())

        idx = normalised_tx.find(normalised_quote)
        if idx >= 0:
            return idx

        return transcript.find(quote_text)

    # ── Verification ──────────────────────────────────────────────

    @staticmethod
    def verify(
        result: dict[str, Any],
        transcript: str,
    ) -> list[str]:
        """Validate extraction output. Returns list of issues (empty = ok)."""
        issues: list[str] = []
        scene_quotes = result.get("scene_quotes", [])

        if not scene_quotes:
            return issues

        normalised_tx = " ".join(transcript.split())

        for sq in scene_quotes:
            sid = sq.get("scene_id", "unknown")
            for quote in sq.get("direct_quotes", []):
                text = quote.get("text", "")

                if not text:
                    issues.append(f"EMPTY_QUOTE: {sid} has an empty quote")
                    continue

                normalised = " ".join(text.split())
                if normalised not in normalised_tx:
                    issues.append(
                        f"NOT_IN_TRANSCRIPT: {sid} quote "
                        f"'{text[:50]}...' not found verbatim"
                    )

                offset = quote.get("transcript_offset", -1)
                if offset < 0:
                    issues.append(
                        f"NO_OFFSET: {sid} quote "
                        f"'{text[:30]}...' has no transcript offset"
                    )

        return issues


# ── Helpers ───────────────────────────────────────────────────────

def _first_non_none_group(match: re.Match[str]) -> str | None:
    """Return the first non-None group from a regex match."""
    for g in match.groups():
        if g is not None:
            return g
    return None


_NAME_INTRO_PATTERNS = [
    re.compile(r"(?:my name is|i am|i'm|they call me)\s+([A-Z][a-z]+)", re.I),
    re.compile(r"^(?:A\s*[:.]\s*)?(?:My name is|I am)\s+([A-Z][a-z]+)", re.M | re.I),
]


def _estimate_survivor_name(transcript: str) -> str | None:
    """Try to extract the survivor's first name from the transcript."""
    for pattern in _NAME_INTRO_PATTERNS:
        m = pattern.search(transcript[:500])
        if m:
            return m.group(1)
    return None
