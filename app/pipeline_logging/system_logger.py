"""
JSON-structured logging for the testimony-to-film pipeline.

Writes one JSON object per line to ``logs/system.log``.
Never logs raw transcripts or full prompts — only hashes and metadata.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_LOG_PATH = _PROJECT_ROOT / "logs" / "system.log"


class LogType(str, Enum):
    LLM_CALL = "LLM_CALL"
    VALIDATION = "VALIDATION"
    GENERATION = "GENERATION"
    ERROR = "ERROR"
    RETRY = "RETRY"


class _JsonLineFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {}
        if hasattr(record, "json_payload"):
            payload = record.json_payload  # type: ignore[attr-defined]
        payload["level"] = record.levelname
        payload["logger"] = record.name
        if record.exc_info and record.exc_info[1]:
            payload["exception"] = str(record.exc_info[1])
        return json.dumps(payload, default=str)


class SystemLogger:
    """Structured event logger for the pipeline.

    Each ``log_*`` method writes a JSON-lines entry that includes
    a timestamp, log type, and relevant metadata.  Raw transcripts
    and full prompts are **never** included.
    """

    def __init__(self, log_path: Path | str | None = None) -> None:
        self._path = Path(log_path) if log_path else _DEFAULT_LOG_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)

        self._logger = logging.getLogger("testimony.system")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False

        if not self._logger.handlers:
            handler = logging.FileHandler(self._path, encoding="utf-8")
            handler.setFormatter(_JsonLineFormatter())
            self._logger.addHandler(handler)

    def _emit(
        self,
        log_type: LogType,
        *,
        level: int = logging.INFO,
        **fields: Any,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "log_type": log_type.value,
            **fields,
        }
        record = self._logger.makeRecord(
            name=self._logger.name,
            level=level,
            fn="",
            lno=0,
            msg="",
            args=(),
            exc_info=None,
        )
        record.json_payload = entry  # type: ignore[attr-defined]
        self._logger.handle(record)
        return entry

    # ----- Public log methods -----

    def log_llm_call(
        self,
        *,
        model_version: str,
        prompt_hash: str | None = None,
        project_id: str | None = None,
        duration_ms: float,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        temperature: float | None = None,
        json_mode: bool = False,
        attempt: int = 1,
    ) -> dict[str, Any]:
        return self._emit(
            LogType.LLM_CALL,
            model_version=model_version,
            prompt_hash=prompt_hash,
            project_id=project_id,
            duration_ms=round(duration_ms, 1),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            temperature=temperature,
            json_mode=json_mode,
            attempt=attempt,
        )

    def log_validation(
        self,
        *,
        valid: bool,
        error_count: int = 0,
        prompt_hash: str | None = None,
        project_id: str | None = None,
        duration_ms: float = 0,
        errors: list[str] | None = None,
    ) -> dict[str, Any]:
        return self._emit(
            LogType.VALIDATION,
            level=logging.INFO if valid else logging.WARNING,
            valid=valid,
            error_count=error_count,
            prompt_hash=prompt_hash,
            project_id=project_id,
            duration_ms=round(duration_ms, 1),
            errors=errors[:5] if errors else [],
        )

    def log_generation(
        self,
        *,
        mode: str,
        scene_count: int,
        model_version: str | None = None,
        prompt_hash: str | None = None,
        project_id: str | None = None,
        duration_ms: float,
    ) -> dict[str, Any]:
        return self._emit(
            LogType.GENERATION,
            mode=mode,
            scene_count=scene_count,
            model_version=model_version,
            prompt_hash=prompt_hash,
            project_id=project_id,
            duration_ms=round(duration_ms, 1),
        )

    def log_error(
        self,
        *,
        error_type: str,
        message: str,
        model_version: str | None = None,
        prompt_hash: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        return self._emit(
            LogType.ERROR,
            level=logging.ERROR,
            error_type=error_type,
            message=message,
            model_version=model_version,
            prompt_hash=prompt_hash,
            project_id=project_id,
        )

    def log_retry(
        self,
        *,
        attempt: int,
        max_retries: int,
        reason: str,
        model_version: str | None = None,
        prompt_hash: str | None = None,
        project_id: str | None = None,
        delay_s: float = 0,
    ) -> dict[str, Any]:
        return self._emit(
            LogType.RETRY,
            level=logging.WARNING,
            attempt=attempt,
            max_retries=max_retries,
            reason=reason,
            model_version=model_version,
            prompt_hash=prompt_hash,
            project_id=project_id,
            delay_s=round(delay_s, 2),
        )


    def log_hybrid_event(
        self,
        *,
        event: str,
        scene_index: int | None = None,
        scene_type: str | None = None,
        reason: str = "",
        project_id: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """Log a hybrid-specific pipeline event."""
        return self._emit(
            LogType.GENERATION,
            event=event,
            scene_index=scene_index,
            scene_type=scene_type,
            reason=reason,
            project_id=project_id,
            **extra,
        )

    def log_hybrid_summary(
        self,
        *,
        stage_times: dict[str, float],
        scene_types: dict[str, int],
        images_generated: int = 0,
        images_skipped: int = 0,
        audio_source: str = "original",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Log the end-of-pipeline hybrid build summary."""
        total = sum(stage_times.values())
        bottleneck = max(stage_times, key=stage_times.get) if stage_times else "none"
        bottleneck_time = stage_times.get(bottleneck, 0)
        bottleneck_pct = (bottleneck_time / total * 100) if total > 0 else 0

        return self._emit(
            LogType.GENERATION,
            event="hybrid_build_summary",
            total_seconds=round(total, 1),
            bottleneck=bottleneck,
            bottleneck_seconds=round(bottleneck_time, 1),
            bottleneck_percent=round(bottleneck_pct, 1),
            stage_times={k: round(v, 1) for k, v in stage_times.items()},
            scene_types=scene_types,
            images_generated=images_generated,
            images_skipped=images_skipped,
            audio_source=audio_source,
            project_id=project_id,
        )


class PipelineProfiler:
    """Context-manager-based profiler for pipeline stages.

    Usage::

        with PipelineProfiler(project_id="abc") as profiler:
            with profiler.stage("transcription"):
                result = transcribe(...)
            with profiler.stage("image_generation"):
                images = generate(...)
        profiler.print_summary()
    """

    def __init__(self, project_id: str = "") -> None:
        self.project_id = project_id
        self.stage_times: dict[str, float] = {}
        self._current_stage: str | None = None
        self._stage_start: float = 0.0

    def __enter__(self) -> "PipelineProfiler":
        return self

    def __exit__(self, *args: Any) -> None:
        pass

    class _StageContext:
        def __init__(self, profiler: "PipelineProfiler", name: str) -> None:
            self._profiler = profiler
            self._name = name
            self._start = 0.0

        def __enter__(self) -> "PipelineProfiler._StageContext":
            self._start = time.time()
            return self

        def __exit__(self, *args: Any) -> None:
            elapsed = time.time() - self._start
            self._profiler.stage_times[self._name] = round(elapsed, 2)

    def stage(self, name: str) -> "_StageContext":
        return self._StageContext(self, name)

    def print_summary(self) -> str:
        total = sum(self.stage_times.values())
        lines = [f"Pipeline Profile (total: {total:.1f}s)"]
        for name, elapsed in sorted(self.stage_times.items(), key=lambda x: -x[1]):
            pct = (elapsed / total * 100) if total > 0 else 0
            lines.append(f"  {name:30s} {elapsed:7.1f}s ({pct:5.1f}%)")

        summary = "\n".join(lines)
        logger.info(summary)
        return summary


syslog = SystemLogger()
