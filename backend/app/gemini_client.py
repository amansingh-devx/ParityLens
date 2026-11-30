"""Thin wrapper over google-genai with bounded exponential backoff and token accounting."""
import json
import random
import re
import time
from dataclasses import dataclass, field

from . import config


class GeminiFailure(Exception):
    """Raised when a Gemini call cannot be completed. Carries a user-safe message."""

    def __init__(self, stage: str, message: str, status: int | None = None):
        super().__init__(f"[{stage}] {message}")
        self.stage, self.message, self.status = stage, message, status


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    retries: int = 0
    log: list = field(default_factory=list)  # one entry per HTTP attempt

    @property
    def est_cost_usd(self) -> float:
        return round(self.input_tokens / 1e6 * config.PRICE_IN_PER_M
                     + self.output_tokens / 1e6 * config.PRICE_OUT_PER_M, 6)

    def as_dict(self) -> dict:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "calls": self.calls, "retries": self.retries, "est_cost_usd": self.est_cost_usd}


def _status_of(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def _is_retryable(exc: Exception) -> bool:
    status = _status_of(exc)
    if status is not None:
        return status == 429 or status >= 500
    # network-level failures (connection reset, timeouts) have no status code
    return type(exc).__name__ in {"ConnectError", "ReadTimeout", "ConnectTimeout",
                                  "RemoteProtocolError", "ReadError", "TimeoutException",
                                  "WriteTimeout", "PoolTimeout", "Timeout"}


def _extract_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    return json.loads(text)


class Gemini:
    def __init__(self, model: str | None = None, client=None, sleep=time.sleep):
        self.model = model or config.GEMINI_MODEL
        self._client = client
        self._sleep = sleep

    @property
    def client(self):
        if self._client is None:
            if not config.GEMINI_API_KEY:
                raise GeminiFailure("config", "GEMINI_API_KEY is not set. Add it to .env (see .env.example).")
            from google import genai
            from google.genai import types
            # Per-request HTTP timeout so a hung call surfaces as a (retryable) error instead of blocking.
            self._client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=types.HttpOptions(
                timeout=int(config.GEMINI_TIMEOUT_SECONDS * 1000)))
        return self._client

    def generate(self, prompt: str, stage: str, usage: Usage, json_mode: bool = True) -> str:
        """One logical call, retried on 429/5xx with exponential backoff + jitter."""
        from google.genai import types
        cfg = types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json" if json_mode else "text/plain")
        attempt = 0
        while True:
            t0 = time.perf_counter()
            try:
                resp = self.client.models.generate_content(model=self.model, contents=prompt, config=cfg)
            except GeminiFailure:
                raise
            except Exception as exc:  # noqa: BLE001 - classify below
                status = _status_of(exc)
                usage.log.append({"stage": stage, "attempt": attempt + 1, "status": status,
                                  "error": str(exc)[:300], "seconds": round(time.perf_counter() - t0, 2)})
                if _is_retryable(exc) and attempt < config.GEMINI_MAX_RETRIES:
                    delay = config.GEMINI_BACKOFF_BASE ** attempt + random.uniform(0, 0.5)
                    attempt += 1
                    usage.retries += 1
                    self._sleep(delay)
                    continue
                why = "retry limit reached" if _is_retryable(exc) else "non-retryable error"
                raise GeminiFailure(stage, f"Gemini call failed ({why}): {str(exc)[:300]}", status) from exc
            um = getattr(resp, "usage_metadata", None)
            if um is not None:
                usage.input_tokens += um.prompt_token_count or 0
                usage.output_tokens += (um.candidates_token_count or 0) + (um.thoughts_token_count or 0)
            usage.calls += 1
            usage.log.append({"stage": stage, "attempt": attempt + 1, "status": 200,
                              "seconds": round(time.perf_counter() - t0, 2)})
            text = resp.text or ""
            if not text.strip():
                raise GeminiFailure(stage, "Gemini returned an empty response (possibly blocked).")
            return text

    def generate_json(self, prompt: str, stage: str, usage: Usage):
        text = self.generate(prompt, stage, usage, json_mode=True)
        try:
            return _extract_json(text)
        except json.JSONDecodeError:
            # one re-ask; malformed JSON is common enough to deserve a single retry
            text = self.generate(prompt + "\n\nYour previous reply was not valid JSON. Reply with JSON only.",
                                 stage, usage, json_mode=True)
            try:
                return _extract_json(text)
            except json.JSONDecodeError as exc:
                raise GeminiFailure(stage, f"Gemini returned invalid JSON twice: {exc}") from exc
