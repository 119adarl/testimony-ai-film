"""
Multi-provider LLM client with retry, timeout, cost tracking, and JSON
enforcement.

Supports **OpenAI** and **Anthropic** backends.  The provider is
selected via ``settings.llm_provider`` (``"openai"`` or ``"anthropic"``).

All configuration is read from ``app.config.settings``.  The model
name, API base URL, timeout, retry count, and backoff factor are never
hardcoded — they come from environment variables or the Settings class.

Usage::

    from app.llm.client import LLMClient

    client = LLMClient()
    response = client.complete("Summarise this transcript …")
    print(response.raw_text)

    # Structured JSON output
    response = client.complete_json(
        prompt="Return a JSON object with keys: title, scenes.",
        system="You are a film planner.",
    )
    print(response.parsed_json)
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openai

from app.config import settings
from app.pipeline_logging.system_logger import syslog

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_CALLS_LOG_PATH = _PROJECT_ROOT / "logs" / "calls.jsonl"


# ---------------------------------------------------------------------------
# Structured exceptions
# ---------------------------------------------------------------------------

class LLMError(Exception):
    """Base exception for all LLM client failures."""

    def __init__(self, message: str, *, cause: Exception | None = None) -> None:
        self.cause = cause
        super().__init__(message)


class LLMAuthError(LLMError):
    """API key is missing, invalid, or revoked."""


class LLMTimeoutError(LLMError):
    """Request exceeded the configured timeout."""


class LLMRateLimitError(LLMError):
    """Provider rate-limit reached after all retries."""


class LLMResponseError(LLMError):
    """Response could not be parsed or was empty."""


class LLMConnectionError(LLMError):
    """Network-level failure reaching the API."""


class LLMContextLengthError(LLMError):
    """Input exceeded the model's context window."""


# ---------------------------------------------------------------------------
# Response dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TokenUsage:
    """Token counts returned by the API."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class LLMResponse:
    """Structured wrapper around a single LLM completion.

    Attributes:
        raw_text:       The raw string returned by the model.
        parsed_json:    Parsed dict when JSON mode was used, else ``None``.
        token_usage:    Prompt / completion / total token counts.
        model_version:  The model identifier that served the request.
        cost_usd:       Estimated cost of this call in USD.
        latency_ms:     Wall-clock latency in milliseconds.
    """

    raw_text: str
    parsed_json: dict[str, Any] | None
    token_usage: TokenUsage
    model_version: str
    cost_usd: float = 0.0
    latency_ms: float = 0.0


# ---------------------------------------------------------------------------
# Cost estimation (USD per 1M tokens)
# ---------------------------------------------------------------------------

_MODEL_PRICING: dict[str, tuple[float, float]] = {
    # (input_per_1M, output_per_1M)
    "gpt-4o":                   (2.50,  10.00),
    "gpt-4o-mini":              (0.15,   0.60),
    "gpt-4-turbo":              (10.00,  30.00),
    "gpt-4":                    (30.00,  60.00),
    "gpt-3.5-turbo":            (0.50,   1.50),
    "claude-sonnet-4-20250514":       (3.00,  15.00),
    "claude-3-5-sonnet-20241022": (3.00,  15.00),
    "claude-3-opus-20240229":   (15.00,  75.00),
    "claude-3-haiku-20240307":  (0.25,   1.25),
}


def _estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimate USD cost for a call based on token counts."""
    pricing = _MODEL_PRICING.get(model)
    if not pricing:
        for prefix, prices in _MODEL_PRICING.items():
            if model.startswith(prefix.split("-")[0]):
                pricing = prices
                break
    if not pricing:
        return 0.0

    input_cost = (prompt_tokens / 1_000_000) * pricing[0]
    output_cost = (completion_tokens / 1_000_000) * pricing[1]
    return round(input_cost + output_cost, 6)


# ---------------------------------------------------------------------------
# JSONL call logger
# ---------------------------------------------------------------------------

def _log_call_jsonl(
    *,
    model: str,
    provider: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: float,
    cost_usd: float,
    attempt: int,
    json_mode: bool,
    temperature: float,
    success: bool,
    error: str | None = None,
) -> None:
    """Append a single JSON line to the calls log file."""
    _CALLS_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "provider": provider,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency_ms": round(latency_ms, 1),
        "cost_usd": cost_usd,
        "attempt": attempt,
        "json_mode": json_mode,
        "temperature": temperature,
        "success": success,
    }
    if error:
        entry["error"] = error[:200]
    try:
        with open(_CALLS_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str) + "\n")
    except OSError:
        logger.debug("Could not write to %s", _CALLS_LOG_PATH)


# ---------------------------------------------------------------------------
# Context-length detection
# ---------------------------------------------------------------------------

_CONTEXT_LENGTH_MARKERS = (
    "maximum context length",
    "context_length_exceeded",
    "max_tokens",
    "too many tokens",
    "string too long",
    "content too large",
)


def _is_context_length_error(exc: Exception) -> bool:
    """Check whether an API error is a context-length overflow."""
    msg = str(exc).lower()
    return any(marker in msg for marker in _CONTEXT_LENGTH_MARKERS)


def _truncate_messages(
    messages: list[dict[str, str]],
    fraction: float = 0.75,
) -> list[dict[str, str]]:
    """Truncate the user message content to *fraction* of its length."""
    truncated: list[dict[str, str]] = []
    for msg in messages:
        if msg["role"] == "user":
            content = msg["content"]
            limit = int(len(content) * fraction)
            cut = content[:limit]
            last_space = cut.rfind(" ")
            if last_space > limit // 2:
                cut = cut[:last_space]
            truncated.append({"role": "user", "content": cut})
            logger.info(
                "Truncated user message from %d to %d chars (%.0f%%)",
                len(content), len(cut), fraction * 100,
            )
        else:
            truncated.append(msg)
    return truncated


# ---------------------------------------------------------------------------
# Anthropic backend
# ---------------------------------------------------------------------------

def _call_anthropic(
    *,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
    timeout: int,
    json_mode: bool,
) -> tuple[str, TokenUsage, str]:
    """Make a single Anthropic API call. Returns (text, usage, model_id)."""
    try:
        import anthropic
    except ImportError:
        raise LLMError(
            "The 'anthropic' package is required for provider=anthropic. "
            "Install it with: pip install anthropic"
        )

    client = anthropic.Anthropic(
        api_key=api_key,
        timeout=float(timeout),
    )

    system_text = ""
    user_messages: list[dict[str, str]] = []
    for msg in messages:
        if msg["role"] == "system":
            system_text = msg["content"]
        else:
            user_messages.append(msg)

    if json_mode and system_text:
        system_text += "\n\nYou MUST respond with a valid JSON object. No text outside the JSON."
    elif json_mode:
        system_text = "You MUST respond with a valid JSON object. No text outside the JSON."

    kwargs: dict[str, Any] = {
        "model": model,
        "messages": user_messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if system_text:
        kwargs["system"] = system_text

    try:
        resp = client.messages.create(**kwargs)
    except anthropic.AuthenticationError as exc:
        raise LLMAuthError(
            f"Anthropic authentication failed: {exc}",
            cause=exc,
        ) from exc
    except anthropic.RateLimitError as exc:
        raise LLMRateLimitError(
            f"Anthropic rate limit: {exc}",
            cause=exc,
        ) from exc
    except anthropic.APITimeoutError as exc:
        raise LLMTimeoutError(
            f"Anthropic timeout: {exc}",
            cause=exc,
        ) from exc
    except anthropic.APIConnectionError as exc:
        raise LLMConnectionError(
            f"Anthropic connection error: {exc}",
            cause=exc,
        ) from exc
    except anthropic.BadRequestError as exc:
        if _is_context_length_error(exc):
            raise LLMContextLengthError(
                f"Anthropic context length exceeded: {exc}",
                cause=exc,
            ) from exc
        raise LLMResponseError(
            f"Anthropic bad request: {exc}",
            cause=exc,
        ) from exc
    except anthropic.APIStatusError as exc:
        if exc.status_code >= 500:
            raise LLMConnectionError(
                f"Anthropic server error {exc.status_code}: {exc}",
                cause=exc,
            ) from exc
        raise LLMError(
            f"Anthropic API error {exc.status_code}: {exc}",
            cause=exc,
        ) from exc

    text = ""
    for block in resp.content:
        if hasattr(block, "text"):
            text += block.text

    if not text.strip():
        raise LLMResponseError("Anthropic returned an empty response.")

    usage = TokenUsage(
        prompt_tokens=resp.usage.input_tokens if resp.usage else 0,
        completion_tokens=resp.usage.output_tokens if resp.usage else 0,
        total_tokens=(
            (resp.usage.input_tokens + resp.usage.output_tokens)
            if resp.usage else 0
        ),
    )

    return text, usage, resp.model


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

class LLMClient:
    """Multi-provider LLM client with retry, cost tracking, and JSON
    enforcement.

    Supports OpenAI-compatible APIs and Anthropic Claude.  All tunables
    are read from ``settings`` at construction time.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        api_base: str | None = None,
        timeout: int | None = None,
        max_retries: int | None = None,
        provider: str | None = None,
    ) -> None:
        self.provider = provider or settings.llm_provider
        self.model = model or self._default_model()
        self.api_base = api_base or settings.llm_api_base
        self.timeout = timeout if timeout is not None else settings.llm_timeout
        self.max_retries = max_retries if max_retries is not None else settings.llm_max_retries
        self._backoff_base = settings.llm_retry_backoff_base

        self.api_key = api_key or self._resolve_api_key()
        if not self.api_key:
            raise LLMAuthError(
                f"API key is not set for provider '{self.provider}'.  "
                f"Set LLM_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY "
                f"in your environment or .env file."
            )

        self._openai_client: openai.OpenAI | None = None
        if self.provider == "openai":
            self._openai_client = openai.OpenAI(
                api_key=self.api_key,
                base_url=self.api_base,
                timeout=float(self.timeout),
                max_retries=0,
            )

    def _default_model(self) -> str:
        if self.provider == "anthropic":
            configured = settings.llm_model
            if configured.startswith("gpt") or configured == "gpt-4o":
                return "claude-sonnet-4-20250514"
            return configured
        return settings.llm_model

    def _resolve_api_key(self) -> str:
        if self.provider == "anthropic":
            return settings.anthropic_api_key or settings.llm_api_key
        return settings.llm_api_key

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Send a prompt and return the completion as plain text."""
        messages = self._build_messages(prompt, system)
        return self._call(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=False,
        )

    def complete_json(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Send a prompt and enforce a JSON object response."""
        messages = self._build_messages(prompt, system)
        return self._call(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
        )

    def complete_deterministic(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        """Convenience wrapper: temperature=0 for reproducible output."""
        messages = self._build_messages(prompt, system)
        return self._call(
            messages=messages,
            temperature=0,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )

    # Kept for backward compatibility
    generate = complete

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _build_messages(
        prompt: str,
        system: str | None,
    ) -> list[dict[str, str]]:
        msgs: list[dict[str, str]] = []
        if system:
            msgs.append({"role": "system", "content": system})
        msgs.append({"role": "user", "content": prompt})
        return msgs

    def _call(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float | None,
        max_tokens: int | None,
        json_mode: bool,
    ) -> LLMResponse:
        """Execute the API call with retry + exponential backoff.

        Retries on rate-limit (429), server errors (5xx), timeouts,
        context-length overflows (with truncation), and transient
        connection failures.  Auth errors are raised immediately.
        """
        temp = temperature if temperature is not None else settings.llm_temperature
        if settings.deterministic_mode:
            temp = 0
        tokens = max_tokens or settings.llm_max_tokens

        last_exc: Exception | None = None
        current_messages = messages

        for attempt in range(1, self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                logger.debug(
                    "LLM request attempt %d/%d  provider=%s  model=%s  "
                    "temp=%s  json=%s",
                    attempt, self.max_retries, self.provider,
                    self.model, temp, json_mode,
                )

                if self.provider == "anthropic":
                    text, usage, model_id = _call_anthropic(
                        api_key=self.api_key,
                        model=self.model,
                        messages=current_messages,
                        temperature=temp,
                        max_tokens=tokens,
                        timeout=self.timeout,
                        json_mode=json_mode,
                    )
                    resp = self._build_response(
                        text, usage, model_id, json_mode=json_mode,
                    )
                else:
                    resp = self._call_openai(
                        messages=current_messages,
                        temperature=temp,
                        max_tokens=tokens,
                        json_mode=json_mode,
                    )

                latency_ms = (time.perf_counter() - t0) * 1000
                cost = _estimate_cost(
                    resp.model_version,
                    resp.token_usage.prompt_tokens,
                    resp.token_usage.completion_tokens,
                )

                resp = LLMResponse(
                    raw_text=resp.raw_text,
                    parsed_json=resp.parsed_json,
                    token_usage=resp.token_usage,
                    model_version=resp.model_version,
                    cost_usd=cost,
                    latency_ms=round(latency_ms, 1),
                )

                logger.info(
                    "LLM call OK: model=%s  in=%d  out=%d  "
                    "cost=$%.4f  latency=%.0fms",
                    resp.model_version,
                    resp.token_usage.prompt_tokens,
                    resp.token_usage.completion_tokens,
                    cost, latency_ms,
                )

                syslog.log_llm_call(
                    model_version=resp.model_version,
                    duration_ms=latency_ms,
                    prompt_tokens=resp.token_usage.prompt_tokens,
                    completion_tokens=resp.token_usage.completion_tokens,
                    total_tokens=resp.token_usage.total_tokens,
                    temperature=temp,
                    json_mode=json_mode,
                    attempt=attempt,
                )

                _log_call_jsonl(
                    model=resp.model_version,
                    provider=self.provider,
                    input_tokens=resp.token_usage.prompt_tokens,
                    output_tokens=resp.token_usage.completion_tokens,
                    latency_ms=latency_ms,
                    cost_usd=cost,
                    attempt=attempt,
                    json_mode=json_mode,
                    temperature=temp,
                    success=True,
                )

                return resp

            except LLMAuthError:
                raise

            except LLMContextLengthError as exc:
                last_exc = exc
                logger.warning(
                    "Context too long on attempt %d/%d — truncating input",
                    attempt, self.max_retries,
                )
                current_messages = _truncate_messages(
                    current_messages, fraction=0.75,
                )

            except (LLMRateLimitError, LLMTimeoutError, LLMConnectionError) as exc:
                last_exc = exc
                logger.warning(
                    "%s on attempt %d/%d: %s",
                    type(exc).__name__, attempt, self.max_retries, exc,
                )

            except LLMResponseError as exc:
                raise

            except openai.AuthenticationError as exc:
                raise LLMAuthError(
                    f"Authentication failed: {exc.message}",
                    cause=exc,
                ) from exc

            except openai.BadRequestError as exc:
                if _is_context_length_error(exc):
                    last_exc = exc
                    logger.warning(
                        "Context too long on attempt %d/%d — truncating",
                        attempt, self.max_retries,
                    )
                    current_messages = _truncate_messages(
                        current_messages, fraction=0.75,
                    )
                else:
                    raise LLMResponseError(
                        f"Bad request: {exc.message}",
                        cause=exc,
                    ) from exc

            except openai.APITimeoutError as exc:
                last_exc = exc
                logger.warning(
                    "Timeout on attempt %d/%d: %s",
                    attempt, self.max_retries, exc,
                )

            except openai.RateLimitError as exc:
                last_exc = exc
                logger.warning(
                    "Rate-limited on attempt %d/%d: %s",
                    attempt, self.max_retries, exc,
                )

            except openai.APIConnectionError as exc:
                last_exc = exc
                logger.warning(
                    "Connection error on attempt %d/%d: %s",
                    attempt, self.max_retries, exc,
                )

            except openai.APIStatusError as exc:
                if exc.status_code >= 500:
                    last_exc = exc
                    logger.warning(
                        "Server error %d on attempt %d/%d: %s",
                        exc.status_code, attempt, self.max_retries, exc,
                    )
                else:
                    raise LLMError(
                        f"API error {exc.status_code}: {exc.message}",
                        cause=exc,
                    ) from exc

            if attempt < self.max_retries:
                delay = self._backoff_base ** (attempt - 1)
                if isinstance(last_exc, (LLMRateLimitError, openai.RateLimitError)):
                    delay *= 2
                logger.info("Retrying in %.1fs …", delay)
                syslog.log_retry(
                    attempt=attempt,
                    max_retries=self.max_retries,
                    reason=str(last_exc),
                    model_version=self.model,
                    delay_s=delay,
                )
                _log_call_jsonl(
                    model=self.model,
                    provider=self.provider,
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=(time.perf_counter() - t0) * 1000,
                    cost_usd=0.0,
                    attempt=attempt,
                    json_mode=json_mode,
                    temperature=temp,
                    success=False,
                    error=str(last_exc)[:200],
                )
                time.sleep(delay)

        if isinstance(last_exc, (LLMTimeoutError, openai.APITimeoutError)):
            raise LLMTimeoutError(
                f"Request timed out after {self.max_retries} attempts "
                f"(timeout={self.timeout}s)",
                cause=last_exc if isinstance(last_exc, Exception) else None,
            ) from last_exc

        if isinstance(last_exc, (LLMRateLimitError, openai.RateLimitError)):
            raise LLMRateLimitError(
                f"Rate-limited after {self.max_retries} attempts",
                cause=last_exc if isinstance(last_exc, Exception) else None,
            ) from last_exc

        if isinstance(last_exc, (LLMConnectionError, openai.APIConnectionError)):
            raise LLMConnectionError(
                f"Could not reach API after {self.max_retries} attempts",
                cause=last_exc if isinstance(last_exc, Exception) else None,
            ) from last_exc

        if isinstance(last_exc, (LLMContextLengthError,)):
            raise LLMContextLengthError(
                f"Context too long even after truncation "
                f"({self.max_retries} attempts)",
                cause=last_exc,
            ) from last_exc

        raise LLMError(
            f"LLM call failed after {self.max_retries} attempts",
            cause=last_exc,
        ) from last_exc

    def _call_openai(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> LLMResponse:
        """Make a single OpenAI API call (no retry at this level)."""
        if self._openai_client is None:
            raise LLMError("OpenAI client not initialised")

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        raw = self._openai_client.chat.completions.create(**kwargs)
        return self._parse_openai_response(raw, json_mode=json_mode)

    def _parse_openai_response(
        self,
        raw: Any,
        *,
        json_mode: bool,
    ) -> LLMResponse:
        """Extract text, JSON, usage, and model from the OpenAI response."""
        choice = raw.choices[0] if raw.choices else None
        if choice is None or choice.message is None:
            raise LLMResponseError("API returned an empty response (no choices).")

        text = choice.message.content or ""
        if not text.strip():
            raise LLMResponseError("API returned an empty completion text.")

        usage = raw.usage
        token_usage = TokenUsage(
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
            total_tokens=usage.total_tokens if usage else 0,
        )

        return self._build_response(
            text, token_usage, raw.model or self.model,
            json_mode=json_mode,
        )

    @staticmethod
    def _build_response(
        text: str,
        token_usage: TokenUsage,
        model_version: str,
        *,
        json_mode: bool,
    ) -> LLMResponse:
        """Build an LLMResponse, optionally parsing JSON."""
        parsed: dict[str, Any] | None = None
        if json_mode:
            clean = text.strip()
            if clean.startswith("```"):
                lines = clean.split("\n")
                lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                clean = "\n".join(lines).strip()

            try:
                parsed = json.loads(clean)
            except json.JSONDecodeError as exc:
                raise LLMResponseError(
                    f"JSON mode was requested but the response is not valid "
                    f"JSON: {text[:200]!r}",
                    cause=exc,
                ) from exc

            if not isinstance(parsed, dict):
                raise LLMResponseError(
                    f"JSON mode expected a JSON object, got "
                    f"{type(parsed).__name__}: {text[:200]!r}"
                )

        return LLMResponse(
            raw_text=text,
            parsed_json=parsed,
            token_usage=token_usage,
            model_version=model_version,
        )
