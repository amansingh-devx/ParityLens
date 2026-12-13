"""Thin wrapper over google-genai with bounded exponential backoff and token accounting."""
import json
import random
import re
import threading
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
    fallbacks: int = 0  # times a model was abandoned for the next one in the chain
    models_used: list = field(default_factory=list)
    log: list = field(default_factory=list)  # one entry per HTTP attempt

    @property
    def est_cost_usd(self) -> float:
        return round(self.input_tokens / 1e6 * config.PRICE_IN_PER_M
                     + self.output_tokens / 1e6 * config.PRICE_OUT_PER_M, 6)

    def as_dict(self) -> dict:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "calls": self.calls, "retries": self.retries, "fallbacks": self.fallbacks,
                "models_used": self.models_used, "est_cost_usd": self.est_cost_usd}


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


def _status_of_from(failures: list[str]) -> int | None:
    m = re.search(r": (\d{3})", failures[-1]) if failures else None
    return int(m.group(1)) if m else None


def _extract_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    return json.loads(text)


# model -> (monotonic time until which it is skipped, reason). Shared by all calls in this process.
_COOLDOWN: dict[str, tuple[float, str]] = {}


def reset_cooldowns():
    _COOLDOWN.clear()


def _retry_delay(exc: Exception) -> float | None:
    """Seconds a 429 asks us to wait (RetryInfo retryDelay, e.g. '17s' or 'retry in 17.2s'), or None."""
    m = re.search(r"retry(?:_?delay['\"]?\s*[:=]\s*['\"]?| in )(\d+(?:\.\d+)?)s", str(exc), re.I)
    return float(m.group(1)) if m else None


def _classify(exc: Exception) -> str:
    """'next_model' (quota / model unavailable), 'retry' (transient) or 'fatal' (key/request problem)."""
    status, msg = _status_of(exc), str(exc).lower()
    if status == 429 or "resource_exhausted" in msg or "quota" in msg:
        return "next_model"
    if status == 404 or "no longer available" in msg or "not found" in msg:
        return "next_model"
    if _is_retryable(exc) or "client has been closed" in msg:
        return "retry"
    return "fatal"


class Gemini:
    """Calls Gemini with a fallback chain: primary model first, then GEMINI_FALLBACK_MODELS in order.

    Quota exhaustion (429) and unavailable models (404) move straight to the next model and put the
    failed one on a cooldown. Transient errors (5xx, timeouts) are retried on the same model with
    backoff first. Invalid key / bad request errors fail immediately: another model will not help.
    """

    def __init__(self, model: str | None = None, client=None, sleep=time.sleep, fallbacks: list[str] | None = None):
        if model and fallbacks is None:
            fallbacks = []  # an explicitly pinned model gets no fallbacks unless asked
        chain = [model or config.GEMINI_MODEL] + list(config.GEMINI_FALLBACK_MODELS if fallbacks is None else fallbacks)
        self.models = list(dict.fromkeys(m for m in chain if m))
        self.model = self.models[0]
        self._client = client
        self._client_lock = threading.Lock()  # pipeline stages call Gemini from several threads
        self._sleep = sleep

    @property
    def client(self):
        # One client shared by all threads. Without the lock, parallel stages each built their
        # own client and the ones that were replaced got garbage-collected and closed under a
        # call in flight ("Cannot send a request, as the client has been closed").
        with self._client_lock:
            return self._make_client()

    def _make_client(self):
        if self._client is None:
            if not config.GEMINI_API_KEY:
                raise GeminiFailure("config", "GEMINI_API_KEY is not set. Add it to .env (see .env.example).")
            from google import genai
            from google.genai import types
            # Per-request HTTP timeout so a hung call surfaces as a (retryable) error instead of blocking.
            self._client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=types.HttpOptions(
                timeout=int(config.GEMINI_TIMEOUT_SECONDS * 1000)))
        return self._client

    def _ordered_models(self) -> list[str]:
        now = time.monotonic()
        ready = [m for m in self.models if _COOLDOWN.get(m, (0, ""))[0] <= now]
        return ready or list(self.models)  # everything cooling down: try them all anyway

    def generate(self, prompt: str, stage: str, usage: Usage, json_mode: bool = True) -> str:
        """One logical call across the model chain, with bounded per-model retries."""
        from google.genai import types
        cfg = types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json" if json_mode else "text/plain")
        failures = []
        for model in self._ordered_models():
            attempt, waited = 0, False
            while True:
                t0 = time.perf_counter()
                try:
                    resp = self.client.models.generate_content(model=model, contents=prompt, config=cfg)
                except GeminiFailure:
                    raise
                except Exception as exc:  # noqa: BLE001 - classified below
                    status, kind = _status_of(exc), _classify(exc)
                    usage.log.append({"stage": stage, "model": model, "attempt": attempt + 1, "status": status,
                                      "error": str(exc)[:300], "seconds": round(time.perf_counter() - t0, 2)})
                    if kind == "fatal":
                        raise GeminiFailure(stage, f"Gemini call failed on {model} (non-retryable error): "
                                                   f"{str(exc)[:300]}", status) from exc
                    if kind == "retry" and attempt < config.GEMINI_MAX_RETRIES:
                        delay = config.GEMINI_BACKOFF_BASE ** attempt + random.uniform(0, 0.5)
                        attempt += 1
                        usage.retries += 1
                        self._sleep(delay)
                        continue
                    daily = "perday" in str(exc).lower().replace("_", "")
                    wait = _retry_delay(exc) if status == 429 and not daily else None
                    if not waited and wait is not None and wait <= config.GEMINI_RATE_WAIT_SECONDS:
                        # per-minute limit with a short retry delay: wait it out once on this model
                        # rather than handing the stage to a weaker fallback (seen live: lite models).
                        waited = True
                        usage.retries += 1
                        self._sleep(wait + random.uniform(0.5, 1.5))
                        continue
                    cool = config.GEMINI_COOLDOWN_SECONDS * (12 if daily or status == 404 else 1)
                    _COOLDOWN[model] = (time.monotonic() + cool, f"{status}")
                    failures.append(f"{model}: {status or type(exc).__name__}"
                                    f"{' quota exhausted' if kind == 'next_model' and status != 404 else ''}"
                                    f"{' unavailable' if status == 404 else ''}")
                    usage.fallbacks += 1
                    break  # next model
                else:
                    um = getattr(resp, "usage_metadata", None)
                    if um is not None:
                        usage.input_tokens += um.prompt_token_count or 0
                        usage.output_tokens += (um.candidates_token_count or 0) + (um.thoughts_token_count or 0)
                    usage.calls += 1
                    if model not in usage.models_used:
                        usage.models_used.append(model)
                    usage.log.append({"stage": stage, "model": model, "attempt": attempt + 1, "status": 200,
                                      "seconds": round(time.perf_counter() - t0, 2)})
                    text = resp.text or ""
                    if not text.strip():
                        raise GeminiFailure(stage, f"{model} returned an empty response (possibly blocked).")
                    return text
        last = _status_of_from(failures)
        raise GeminiFailure(stage, f"All {len(failures)} Gemini model(s) failed: " + "; ".join(failures), last)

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
