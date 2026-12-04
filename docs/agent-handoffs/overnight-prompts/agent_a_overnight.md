# Agent A — Overnight Prompts (1–15)

Repo: `<repo-root>`

Run these prompts sequentially in Cursor (Claude opus-4.6-high-thinking).
Each prompt builds on the previous one. Commit after each.

---

## Prompt 1 — Wire Original Audio into the Pipeline (Replace TTS)

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
The pipeline accepts --audio <file> and stores source_audio_path on the
project model, but Stage 3 (audio generation) IGNORES it completely and
always generates synthetic TTS. The audio segmenter exists at
app/audio/segmenter.py and works (tested). We need to wire it in.

TASK:
1. Open app/orchestrator/sequential_orchestrator.py, find Stage 3
   (search for "Stage 3: Generate Audio").
2. At the TOP of Stage 3, add this logic:
   - If project.source_audio_path is set AND the file exists:
     a. Import segment_audio from app.audio.segmenter
     b. Call segment_audio(project.source_audio_path, scenes, audio_dir)
     c. Map each AudioSegment to a TTSResult-compatible object so the
        rest of the pipeline doesn't break. Create a simple adapter:
          TTSResult(audio_path=seg.output_path,
                    duration_s=seg.duration_s,
                    voice_profile="original-recording")
     d. Set tts_results from the segments
     e. Log: "Using original audio: {n} segments from {source}"
     f. Skip the TTS synthesis loop entirely
   - Else: run existing TTS as before (no change)
3. The key constraint: the rest of the pipeline (Stage 4 render)
   expects tts_results as a list with .audio_path and .duration_s
   attributes. Make sure the adapter satisfies this.
4. Test: run the pipeline with --audio and verify it uses the original
   audio segments instead of generating TTS.

   python3 app/main.py \
     --build app/data/transcripts/synthetic_testimony.txt \
     --audio app/data/audio/synthetic_testimony.wav \
     --consent --speaker "Sample Speaker" \
     --year 1942 --target-duration-seconds 560

   Verify: the build log shows "Using original audio" and the scene
   audio files are segments of the original, NOT synthetic TTS.

CONSTRAINTS:
- Do NOT change app/audio/segmenter.py or app/audio/tts.py
- The --audio flag is optional; without it, TTS must still work
- Commit with message: "feat: wire audio segmenter into pipeline for original recordings"
```

---

## Prompt 2 — Whisper Auto-Transcription from Audio/Video Input

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
Users often have ONLY a video/audio file, no transcript. The pipeline
currently requires a .txt transcript file. We need auto-transcription.

TASK:
1. Create app/audio/transcriber.py with:

   def transcribe(
       audio_path: str | Path,
       language: str = "en",
       model_size: str = "base",
   ) -> TranscriptResult:
       """Transcribe audio using Whisper.
       Returns TranscriptResult with full_text, segments (with timestamps),
       and detected_language."""

   @dataclass
   class TranscriptSegment:
       start: float
       end: float
       text: str

   @dataclass
   class TranscriptResult:
       full_text: str
       segments: list[TranscriptSegment]
       language: str
       duration_s: float

2. Handle import gracefully: if whisper is not installed, raise a clear
   error message telling the user to run: pip install openai-whisper

3. Add paragraph detection: group segments into paragraphs based on
   pauses (>1.5s gap between segments = paragraph break). Write a
   format_as_paragraphs() method on TranscriptResult.

4. In app/main.py, update the --build handler:
   - If the build path ends with .mp4/.wav/.mp3/.m4a/.flac:
     a. Auto-transcribe using transcribe()
     b. Save transcript to app/data/transcripts/{stem}.txt
     c. Extract audio (if video) to app/data/audio/{stem}.wav
     d. Pass both transcript_path and audio_path to run_project
     e. Print: "Auto-transcribed: {words} words, {paragraphs} paragraphs"
   - If it ends with .txt: existing behavior (unchanged)

5. Test:
   python3 app/main.py --build "tests/sample_testimony.mp4" \
     --consent --speaker "Sample Speaker" --year 1942

   Should auto-transcribe, then build the full film.

CONSTRAINTS:
- whisper is already installed (openai-whisper)
- ffmpeg is available for audio extraction from video
- Commit: "feat: auto-transcribe audio/video input via Whisper"
```

---

## Prompt 3 — Source Video Rendering Mode (Use Original Footage)

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
When a source VIDEO (not just audio) is provided, the pipeline should
use the original video footage with subtitle overlay, NOT generated
placeholder images. Currently it ignores the video entirely.

The project model already has source_video_path (from --video flag).
The CLI already accepts --video.

TASK:
1. Open app/render/film_renderer.py.
2. Add a new method to FilmRenderer:

   def render_from_source_video(
       self, source_video: str, scenes: list[dict],
       output_dir: str, title: str | None = None,
       speaker_name: str = "", year: int | str = "",
   ) -> FilmResult:
       """Render final video from original footage with subtitles.

       Uses PyAV to iterate frames, burns subtitles using Pillow,
       muxes with original audio, and prepends a title card."""

   Implementation:
   a. Use Whisper timestamps (stored in scenes as start_s/end_s or
      computed from word-count proportional timing) to time subtitles.
   b. Process each video frame:
      - Convert to PIL Image
      - Find matching subtitle text for current timestamp
      - Draw subtitle with semi-transparent dark band at bottom
      - Pipe frame bytes to ffmpeg for encoding
   c. Prepend a 5-second title card (dark background, speaker name,
      archive info, year).
   d. Mux the subtitle-burned video with the original audio track
      (offset by title card duration).
   e. Return FilmResult with the final path.

3. In app/orchestrator/sequential_orchestrator.py, at Stage 4 (Render):
   - If project.source_video_path is set:
     a. Use render_from_source_video instead of render_film
     b. Pass the scenes, source video path, output dir, spec metadata
     c. Skip image-based rendering entirely

4. PyAV is already installed. Use it for frame iteration.

5. Test with: python3 app/main.py \
     --build app/data/transcripts/synthetic_testimony.txt \
     --video "tests/sample_testimony.mp4" \
     --audio app/data/audio/synthetic_testimony.wav \
     --consent --speaker "Sample Speaker" --year 1942

CONSTRAINTS:
- Keep the existing image-based render_film() untouched
- The source video path is passed via render_from_source_video
- Commit: "feat: render from source video with burned subtitles"
```

---

## Prompt 4 — Subtitle Timing from Whisper Segments

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
The subtitle overlay in render_from_source_video (Prompt 3) uses
word-count-proportional timing, which is imprecise. We have Whisper
available and can get exact word-level timestamps.

TASK:
1. Open app/audio/transcriber.py (created in Prompt 2).
2. Add a function:

   def generate_subtitle_blocks(
       segments: list[TranscriptSegment],
       max_chars: int = 80,
       max_duration: float = 5.5,
   ) -> list[SubtitleBlock]:
       """Group transcript segments into readable subtitle blocks.
       Each block has start_s, end_s, text (≤ max_chars, ≤ max_duration).
       """

   @dataclass
   class SubtitleBlock:
       index: int
       start_s: float
       end_s: float
       text: str

3. Add an SRT export function:

   def export_srt(blocks: list[SubtitleBlock], output_path: str) -> str:
       """Write subtitle blocks as an SRT file. Returns the path."""

4. Store subtitle timing on the project model:
   - Add subtitle_blocks: list[dict] | None = None to Project
   - In the orchestrator, after transcription, store the blocks

5. Update render_from_source_video to use SubtitleBlock timing instead
   of proportional estimation when available.

6. Test: verify subtitles are precisely synced to speech.

CONSTRAINTS:
- Commit: "feat: Whisper-timed subtitles with SRT export"
```

---

## Prompt 5 — SRT Subtitle File Output Alongside Video

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
Users may want the subtitle file separately (for accessibility, editing,
or embedding in a video player). We should output an .srt file alongside
the final .mp4.

TASK:
1. In the orchestrator, after Stage 4 (Render):
   - If subtitle_blocks exist on the project:
     a. Call export_srt() to write {project_dir}/subtitles.srt
     b. Log: "Subtitles exported: {n} blocks → subtitles.srt"
   - If no subtitle_blocks but scenes have narration:
     a. Generate subtitle blocks from scene narrations using
        proportional timing
     b. Export those as the SRT file

2. Also export a VTT file (WebVTT format) for web players:
   def export_vtt(blocks: list[SubtitleBlock], output_path: str) -> str

3. Add subtitle_srt_path and subtitle_vtt_path to the Project model.

4. In the build summary (_print_build_summary in main.py), add:
     Subtitles .......... {srt_path}

5. Test: after a build, verify subtitles.srt and subtitles.vtt exist
   in the project directory and contain valid, timed content.

CONSTRAINTS:
- Both SRT and VTT must handle multi-line wrapping (lines > 42 chars)
- Commit: "feat: export SRT and VTT subtitle files alongside video"
```

---

## Prompt 6 — Transcript Cleaning and Formatting

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
Whisper transcripts have quality issues: no capitalization at the start
of sentences after periods, inconsistent spacing, occasional repeated
words, and proper nouns aren't capitalized. The raw Whisper output
looks unpolished when shown as subtitles.

TASK:
1. Create app/audio/transcript_cleaner.py with:

   def clean_transcript(text: str) -> str:
       """Post-process Whisper output for readability."""

   The function should:
   a. Capitalize first letter after sentence-ending punctuation (. ! ?)
   b. Fix common Whisper artifacts:
      - Remove duplicate consecutive words ("the the" → "the")
      - Fix spacing around punctuation ("word .next" → "word. Next")
      - Remove filler words in brackets: "[inaudible]", "(unintelligible)"
   c. Capitalize "I" when standalone
   d. Do NOT change proper nouns or names (we don't know which words
      are names — only fix structural issues)
   e. Preserve paragraph breaks (double newlines)

2. Apply clean_transcript() in the transcriber right after Whisper
   returns, before saving the transcript to disk.

3. Test with the sample transcript:
   python3 -c "
   from app.audio.transcript_cleaner import clean_transcript
   raw = open('app/data/transcripts/synthetic_testimony.txt').read()
   cleaned = clean_transcript(raw)
   print(cleaned[:500])
   print(f'Changes: {sum(a!=b for a,b in zip(raw, cleaned))} chars differ')
   "

CONSTRAINTS:
- Never alter the semantic content — only fix formatting
- Commit: "feat: post-process Whisper transcripts for readability"
```

---

## Prompt 7 — ffmpeg Subtitle Filter Installation Check + Fallback

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
The current ffmpeg on this machine lacks libass (no subtitles filter)
and libfreetype (no drawtext filter). We use Pillow frame-by-frame
as fallback, but it's slow (~2 min for 14k frames). We should:
1. Try to install ffmpeg with subtitle support
2. If available, use the fast native subtitle burn
3. If not, keep the Pillow fallback but optimize it

TASK:
1. Check if homebrew can upgrade ffmpeg with libass:
   brew install ffmpeg --with-libass   (or the correct modern formula)
   If this works, we get 100x faster subtitle burning.

2. In app/render/film_renderer.py, add a function:
   def _has_subtitles_filter() -> bool:
       """Check if ffmpeg has the subtitles filter (requires libass)."""

3. In render_from_source_video, implement a two-path strategy:
   - If _has_subtitles_filter(): use ffmpeg subtitles filter (fast path)
     ffmpeg -i merged.mp4 -vf "subtitles=subs.srt:force_style='...'" out.mp4
   - Else: use the Pillow frame-by-frame approach (slow path)

4. Optimize the Pillow slow path:
   - Process every Nth frame and copy unchanged frames (skip if same subtitle)
   - Cache the rendered subtitle band image and reuse for same text
   - Use multiprocessing for frame batches if possible

5. Test both paths and report which one is active on this system.

CONSTRAINTS:
- Do not break the pipeline if libass isn't available
- Commit: "feat: fast ffmpeg subtitle burn with Pillow fallback"
```

---

## Prompt 8 — Speaker Diarization for Multi-Speaker Testimonies

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
Some testimony recordings have an interviewer + survivor speaking.
Currently the pipeline treats all speech as one speaker. We need basic
speaker detection to:
1. Identify which segments are the survivor vs interviewer
2. Style interviewer questions differently in subtitles (italics/color)
3. Potentially filter out interviewer segments from the narration

TASK:
1. Create app/audio/diarizer.py with:

   @dataclass
   class SpeakerSegment:
       speaker_id: str      # "SPEAKER_0", "SPEAKER_1", etc.
       start_s: float
       end_s: float
       text: str
       is_primary: bool     # True for the main speaker (most talk time)

   def diarize(
       audio_path: str | Path,
       transcript_segments: list[TranscriptSegment],
       num_speakers: int = 2,
   ) -> list[SpeakerSegment]:
       """Identify speakers using simple energy/pause heuristics.

       Without pyannote (heavy dependency), use these heuristics:
       a. Detect question marks — likely interviewer
       b. Short segments (<5 words) between long ones — likely prompts
       c. The speaker with the most total words = primary speaker
       d. Segments starting with "Q:" or similar patterns
       """

2. The function should work WITHOUT pyannote-audio (too heavy).
   Use heuristic-based detection only.

3. Add a --speakers flag to the CLI (default: 1). When >1, run
   diarization and label segments.

4. In subtitle rendering, style non-primary speakers differently:
   - Interviewer text in italics (SRT supports <i>...</i>)
   - Different subtitle color if rendering via Pillow

5. Test with a mock two-speaker transcript.

CONSTRAINTS:
- No heavy ML dependencies (no pyannote, no speechbrain)
- Heuristic-only approach is fine for MVP
- Commit: "feat: basic speaker diarization for multi-speaker testimonies"
```

---

## Prompt 9 — Scene-Aware Chapter Markers

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
The filmspec already breaks the testimony into scenes with tones and
narration. These scenes should become chapter markers in the output
video so viewers can navigate the testimony. MP4 supports chapter
metadata via ffmpeg.

TASK:
1. Create app/render/chapters.py with:

   @dataclass
   class Chapter:
       title: str
       start_s: float
       end_s: float

   def generate_chapters(
       scenes: list[dict],
       scene_timings: list[dict],
       title_card_duration: float = 5.0,
   ) -> list[Chapter]:
       """Generate chapter markers from scene metadata.
       Title = first 6 words of narration + tone emoji."""

   def write_ffmetadata(
       chapters: list[Chapter],
       output_path: str,
   ) -> str:
       """Write an FFMETADATA1 file for ffmpeg chapter embedding."""

2. In the renderer (both render_film and render_from_source_video):
   - Generate chapters from scenes
   - Write FFMETADATA1 file
   - Add -i metadata.txt -map_metadata 1 to the final ffmpeg command
   - This embeds chapter markers into the MP4

3. Also generate a chapters.json file in the project directory for
   programmatic access.

4. Test: after build, verify chapters appear:
   ffprobe -v quiet -show_chapters final.mp4

CONSTRAINTS:
- Chapter titles should be meaningful (not "Scene 1", "Scene 2")
- Use the first meaningful phrase from each scene's narration
- Commit: "feat: embed chapter markers in output video"
```

---

## Prompt 10 — Build Summary HTML Report

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
After a build, the user gets a text dump in the terminal. We should
also generate a rich HTML report in the project directory that includes:
- Speaker info, archive, year
- Scene breakdown with tones and durations
- Trust index and compliance info
- Thumbnail images (or placeholder colors) per scene
- Audio waveform visualization (simple)
- Links to all output files

TASK:
1. Open app/report/build_report.py (exists already).
2. Add a function:

   def generate_html_report(
       project: Project,
       spec: dict,
       output_dir: str,
   ) -> str:
       """Generate a self-contained HTML report for the build.
       Returns the path to the generated HTML file."""

3. The HTML should be SELF-CONTAINED (inline CSS, no external deps):
   - Modern, clean design with the testimony color palette
   - Header: title, speaker, archive, year, trust tier badge
   - Timeline: horizontal bar showing scenes with tone colors
   - Scene cards: narration excerpt, tone, duration, image thumbnail
   - Stats: word count, scene count, total duration, build time
   - Trust section: index, tier, fidelity, ethics scores
   - Footer: watermark hash, build timestamp

4. In the orchestrator, after the build report stage, call
   generate_html_report() and save to {project_dir}/report.html

5. In _print_build_summary, add: Report ......... {html_path}

6. Test: build a project, open report.html in browser, verify it
   renders correctly.

CONSTRAINTS:
- HTML must be fully self-contained (no CDN links, no JS frameworks)
- Use inline CSS only
- Commit: "feat: generate HTML build report with scene timeline"
```

---

## Prompt 11 — Ambient Audio Underlay (Subtle Background)

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
The app/audio/ambient.py file exists but may be incomplete. Testimony
films benefit from a subtle ambient audio underlay — a gentle, barely
perceptible background tone that gives the audio depth without
distracting from the speaker's voice.

TASK:
1. Open app/audio/ambient.py. If incomplete, implement:

   def generate_ambient(
       duration_s: float,
       output_path: str | Path,
       tone: str = "neutral",
       volume: float = 0.05,     # 5% of full volume
       sample_rate: int = 24000,
   ) -> str:
       """Generate a subtle ambient background audio track.

       Uses synthesized tones (NOT external files):
       - neutral: soft warm hum (low-frequency sine + noise)
       - grief: slow, deep drone
       - fear: slightly unsettling low rumble
       - hope: gentle high-register warmth
       - reflection: soft harmonic overtones

       Returns path to the generated WAV file."""

   Implementation:
   - Use numpy (or pure math + struct) to generate audio samples
   - Combine a low-frequency sine wave (60-120 Hz) with filtered noise
   - Apply a slow amplitude envelope (fade in 3s, fade out 3s)
   - Very subtle — should be barely audible under speech

2. In the orchestrator, after Stage 3 (audio):
   - Generate a full-length ambient track matching total duration
   - Use the predominant tone from the filmspec scenes

3. In the renderer, mix the ambient track under the speech audio:
   - Use ffmpeg's amix or amerge filter
   - Ambient volume should be -30dB relative to speech

4. Test: build a project and listen — the ambient should be barely
   perceptible, adding warmth without distraction.

CONSTRAINTS:
- No external audio files — generate everything programmatically
- Volume must be very low (barely perceptible)
- Must not affect speech intelligibility
- Commit: "feat: subtle ambient audio underlay for testimony films"
```

---

## Prompt 12 — Progress Bar and ETA for Long Builds

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
A 9-minute testimony takes ~2 minutes to build. During that time the
user sees nothing except eventual output. We need real-time progress
feedback.

TASK:
1. Create app/pipeline_logging/progress.py with:

   class ProgressTracker:
       """Tracks and displays build progress in the terminal."""

       def __init__(self, total_stages: int, project_id: str):
           ...

       def start_stage(self, name: str, detail: str = ""):
           """Mark a stage as started. Prints progress bar."""

       def complete_stage(self, name: str):
           """Mark a stage as complete. Updates progress bar."""

       def update_substep(self, message: str):
           """Update the current substep (e.g., "Scene 3/12")."""

       def finish(self, success: bool = True):
           """Print final summary with total elapsed time."""

2. The display should use simple Unicode characters:
   ████████░░░░░░░░ 50% | Stage 3/6: Generating audio (scene 5/12)
   Elapsed: 45s | ETA: ~45s

3. Wire ProgressTracker into _execute_pipeline:
   - Create tracker at the start
   - Call start_stage/complete_stage at each stage boundary
   - Call update_substep for per-scene operations (images, audio)
   - Call finish at the end

4. The progress output should:
   - Use \r (carriage return) to update in-place
   - NOT interfere with logging (detect if stdout is a TTY)
   - Degrade gracefully in non-TTY (just print stage names)

5. Test: run a build and verify progress updates appear.

CONSTRAINTS:
- No external dependencies (no tqdm, no rich)
- Must work on macOS Terminal and iTerm2
- Commit: "feat: real-time progress bar with ETA for builds"
```

---

## Prompt 13 — Watch Mode for Development (Auto-Rebuild on Change)

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
During development, we want to modify a transcript and have the film
auto-rebuild. The scripts/watch_inbox.sh exists but is heavyweight.
We need a simple Python-native watch mode.

TASK:
1. Add a --watch flag to the CLI (app/main.py):
   parser.add_argument("--watch", action="store_true",
     help="Watch the transcript file and rebuild on changes.")

2. When --watch is set with --build:
   - Build the film once
   - Watch the transcript file for modifications (mtime check)
   - On change, rebuild automatically
   - Print: "Watching {path} for changes... (Ctrl+C to stop)"
   - After rebuild: "Rebuilt in {elapsed}s — {video_path}"

3. Implementation:
   - Simple polling loop (check mtime every 2 seconds)
   - No external dependencies (no watchdog)
   - Handle Ctrl+C gracefully (print summary, exit 0)
   - Clear the screen between rebuilds for cleanliness
   - Skip rebuild if file is being written (size changing)

4. Test:
   - Start: python3 app/main.py --build transcript.txt --watch --consent
   - Modify transcript.txt in another terminal
   - Verify rebuild triggers automatically

CONSTRAINTS:
- No external file-watching libraries
- Polling interval: 2 seconds (configurable via env var WATCH_INTERVAL)
- Commit: "feat: --watch mode for auto-rebuild on transcript changes"
```

---

## Prompt 14 — Project Gallery (List and Browse Past Builds)

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
The app/data/projects/ directory accumulates project folders over time.
There's no way to list, browse, or compare past builds from the CLI.

TASK:
1. Add a --list-projects CLI command to app/main.py:
   - Scan app/data/projects/*/project.json
   - Print a table:
     ID (short) | Status | Speaker | Duration | Created | Video
     3f76d68a   | RENDERED | Eva Goldstein | 180s | 2025-02-28 | ✓
     b3890cd0   | RENDERED | Sample Speaker | 574s | 2025-03-01 | ✓
   - Sort by created_at (newest first)
   - Show total count and disk usage

2. Add a --show-project <id> CLI command:
   - Load the project.json
   - Print detailed info: all fields, scene list, file paths
   - Check which output files actually exist on disk
   - Print warnings for missing files

3. Add a --clean-projects CLI command:
   - List all projects with status != RENDERED
   - Ask for confirmation (or use --force)
   - Delete failed/incomplete project directories
   - Print: "Cleaned {n} projects, freed {size} MB"

4. Test all three commands.

CONSTRAINTS:
- Use simple text formatting (no external table libraries)
- --clean-projects with --force skips confirmation
- Commit: "feat: project gallery — list, show, and clean past builds"
```

---

## Prompt 15 — End-to-End Integration Test with Real Testimony

```
You are Agent A working on the Testimony project at:
<repo-root>

CONTEXT:
We need a comprehensive integration test that exercises the FULL
pipeline end-to-end: video input → transcription → filmspec →
images → audio segmentation → rendering with subtitles → output
verification. This test should run as part of CI.

TASK:
1. Create tests/test_full_video_pipeline.py with:

   def test_video_to_film_pipeline():
       """Full end-to-end: MP4 video → rendered film with subtitles."""

   The test should:
   a. Use "tests/sample_testimony.mp4" as input
   b. Run the complete pipeline (auto-transcribe, segment, render)
   c. Verify:
      - final.mp4 exists and has duration > 0
      - subtitles.srt exists and has > 10 entries
      - filmspec.json exists and has 8-14 scenes
      - All scene audio files exist
      - Project status == RENDERED
      - Speaker name was auto-detected
      - Trust index is computed
      - HTML report exists (if Prompt 10 was done)
      - Chapter markers exist (if Prompt 9 was done)
   d. Clean up the test project directory afterward

2. Create tests/test_transcript_only_pipeline.py:
   def test_transcript_to_film():
       """Transcript-only input → rendered film with TTS."""
   Uses app/data/transcripts/test1.txt (Eva Goldstein).

3. Create a test runner script: scripts/run_tests.sh
   - Runs both integration tests
   - Reports pass/fail with timing
   - Exits non-zero on any failure

4. Both tests should complete in < 5 minutes each.

5. Run the tests and fix any failures.

CONSTRAINTS:
- Tests must be deterministic (use fixed seeds where possible)
- Tests must clean up after themselves
- Skip tests gracefully if dependencies are missing (whisper, ffmpeg)
- Commit: "test: end-to-end integration tests for full pipeline"
```

---

## Sequencing Notes

- **Prompts 1–3** are the critical path: wire original audio, auto-transcribe, source video rendering. These fix the "stupid video" problem.
- **Prompts 4–5** refine subtitles with precise timing and file export.
- **Prompt 6** cleans up transcript quality.
- **Prompt 7** optimizes subtitle rendering performance.
- **Prompts 8–9** add depth (speaker detection, chapters).
- **Prompts 10–11** add polish (HTML report, ambient audio).
- **Prompts 12–14** improve developer experience.
- **Prompt 15** locks everything down with integration tests.

Each prompt is self-contained and commits independently. If a prompt fails, the agent should fix the issue and commit before moving to the next one.
