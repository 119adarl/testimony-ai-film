"""Real-time terminal progress display for pipeline builds.

Renders an in-place progress bar with stage names, elapsed time,
and ETA using simple Unicode block characters.  Degrades gracefully
when stdout is not a TTY (CI, piped output) by printing one line
per stage transition instead of overwriting.

Supports per-scene sub-progress within stages (e.g. "scene 3/8
(animated)") and computes ETAs from per-scene timing history.

No external dependencies — stdlib only.

Usage::

    tracker = ProgressTracker(total_stages=9, project_id="abc-123")
    tracker.start_stage("Images", "Generating scene images")
    for i in range(8):
        tracker.scene_progress("Images", i + 1, 8, "animated")
        # ... work ...
    tracker.complete_stage("Images")
    tracker.finish()
"""

from __future__ import annotations

import sys
import time


_BAR_FILLED = "\u2593"   # ▓
_BAR_EMPTY = "\u2591"    # ░
_BAR_WIDTH = 20

STAGES_STANDARD = [
    "Planning",
    "Images",
    "Audio",
    "Render",
    "Trust",
    "Report",
]

STAGES_HYBRID = [
    "Transcription",
    "Structuring",
    "Hybrid Timeline",
    "Photo Detection",
    "Images",
    "Audio",
    "Render",
    "Post-Processing",
    "Report",
]


class ProgressTracker:
    """Tracks and displays build progress in the terminal."""

    def __init__(
        self,
        total_stages: int,
        project_id: str,
        *,
        hybrid: bool = False,
    ) -> None:
        self._total = max(1, total_stages)
        self._project_id = project_id[:8]
        self._completed = 0
        self._current_stage: str | None = None
        self._current_detail: str = ""
        self._stage_start: float = 0.0
        self._start_time: float = time.monotonic()
        self._stage_durations: list[float] = []
        self._is_tty = hasattr(sys.stderr, "isatty") and sys.stderr.isatty()
        self._hybrid = hybrid

        self._scene_current = 0
        self._scene_total = 0
        self._scene_type: str = ""
        self._scene_times: list[float] = []
        self._scene_start: float = 0.0

    # ── Time helpers ──────────────────────────────────────────────

    def _elapsed(self) -> float:
        return time.monotonic() - self._start_time

    def _eta(self) -> float | None:
        if self._scene_total > 0 and self._scene_current > 0:
            return self._scene_eta()
        if self._completed == 0:
            return None
        avg = sum(self._stage_durations) / len(self._stage_durations)
        remaining = self._total - self._completed
        if self._current_stage:
            stage_elapsed = time.monotonic() - self._stage_start
            remaining_current = max(0, avg - stage_elapsed)
            return remaining_current + max(0, remaining - 1) * avg
        return remaining * avg

    def _scene_eta(self) -> float | None:
        """ETA based on per-scene timing within the current stage."""
        if not self._scene_times:
            return None
        avg_scene = sum(self._scene_times) / len(self._scene_times)
        remaining_scenes = max(0, self._scene_total - self._scene_current)
        scene_eta = remaining_scenes * avg_scene

        if self._completed > 0:
            avg_stage = sum(self._stage_durations) / len(self._stage_durations)
            remaining_stages = max(0, self._total - self._completed - 1)
            return scene_eta + remaining_stages * avg_stage

        return scene_eta

    @staticmethod
    def _format_time(seconds: float) -> str:
        if seconds < 60:
            return f"{int(seconds)}s"
        m, s = divmod(int(seconds), 60)
        return f"{m}m {s}s"

    # ── Display ───────────────────────────────────────────────────

    def _render(self) -> None:
        pct = self._completed / self._total
        if self._scene_total > 0 and self._current_stage:
            stage_frac = self._scene_current / max(1, self._scene_total)
            pct = (self._completed + stage_frac) / self._total
        filled = int(pct * _BAR_WIDTH)
        bar = _BAR_FILLED * filled + _BAR_EMPTY * (_BAR_WIDTH - filled)
        pct_str = f"{pct * 100:.0f}%"

        stage_label = ""
        if self._current_stage:
            if self._scene_total > 0:
                type_hint = f" ({self._scene_type})" if self._scene_type else ""
                stage_label = (
                    f"{self._current_stage}: "
                    f"{self._scene_current}/{self._scene_total}"
                    f"{type_hint}"
                )
            else:
                stage_label = self._current_stage
                if self._current_detail:
                    stage_label += f" ({self._current_detail})"

        elapsed_str = self._format_time(self._elapsed())
        eta = self._eta()
        eta_str = f"~{self._format_time(eta)}" if eta is not None else "..."

        line = f"[{bar}] {pct_str} | {stage_label} | ETA: {eta_str}"

        if self._is_tty:
            sys.stderr.write(f"\r\033[K{line}")
            sys.stderr.flush()
        else:
            if self._current_stage:
                sys.stderr.write(f"[{pct_str}] {stage_label}\n")
                sys.stderr.flush()

    # ── Public API ────────────────────────────────────────────────

    def start_stage(self, name: str, detail: str = "") -> None:
        """Mark a stage as started and refresh the display."""
        self._current_stage = name
        self._current_detail = detail
        self._stage_start = time.monotonic()
        self._scene_current = 0
        self._scene_total = 0
        self._scene_type = ""
        self._scene_times = []
        self._render()

    def complete_stage(self, name: str) -> None:
        """Mark a stage as complete and refresh the display."""
        dur = time.monotonic() - self._stage_start
        self._stage_durations.append(dur)
        self._completed += 1
        self._current_stage = None
        self._current_detail = ""
        self._scene_current = 0
        self._scene_total = 0
        self._scene_type = ""
        self._render()

    def scene_progress(
        self,
        stage_name: str,
        current: int,
        total: int,
        scene_type: str = "",
    ) -> None:
        """Update per-scene progress within a stage.

        Call this as each scene completes, e.g.::

            tracker.scene_progress("Images", 3, 8, "animated")
        """
        now = time.monotonic()
        if self._scene_current > 0 and self._scene_start > 0:
            self._scene_times.append(now - self._scene_start)

        self._scene_current = current
        self._scene_total = total
        self._scene_type = scene_type
        self._scene_start = now
        self._render()

    def update_substep(self, message: str) -> None:
        """Update the current sub-step detail (e.g. 'segmenting')."""
        self._current_detail = message
        self._render()

    def finish(self, success: bool = True) -> None:
        """Print final summary with total elapsed time."""
        elapsed = self._elapsed()
        status = "COMPLETE" if success else "FAILED"
        mode = " (hybrid)" if self._hybrid else ""

        if self._is_tty:
            bar = _BAR_FILLED * _BAR_WIDTH
            sys.stderr.write(
                f"\r\033[K[{bar}] 100% | {status}{mode}\n"
                f"Total: {self._format_time(elapsed)} "
                f"| {self._completed} stages"
                f" | Project {self._project_id}\n"
            )
        else:
            sys.stderr.write(
                f"[{status}] Total: {self._format_time(elapsed)} "
                f"| {self._completed} stages{mode}\n"
            )
        sys.stderr.flush()
