"""Central configuration. Everything is overridable through environment variables / .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

# --- Gemini (server-side only; never returned to the frontend) ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
# Tried in order when the primary model is out of quota (429), unavailable (404) or keeps failing (5xx).
GEMINI_FALLBACK_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_FALLBACK_MODELS",
    "gemini-3.7-flash,gemini-3.6-flash,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-2.5-flash-lite",
).split(",") if m.strip()]
# A model that hit a per-minute limit is skipped for this long (x12 for daily quota or 404).
GEMINI_COOLDOWN_SECONDS = float(os.getenv("GEMINI_COOLDOWN_SECONDS", "300"))
# A per-minute 429 that asks for a retry within this many seconds is waited out once on the same model.
GEMINI_RATE_WAIT_SECONDS = float(os.getenv("GEMINI_RATE_WAIT_SECONDS", "30"))
# USD per 1M tokens, used only for the *estimated* cost column in eval. Set to your price sheet.
PRICE_IN_PER_M = float(os.getenv("GEMINI_PRICE_IN_PER_M", "0.30"))
PRICE_OUT_PER_M = float(os.getenv("GEMINI_PRICE_OUT_PER_M", "2.50"))
# Transient-error retries per model before falling back to the next one.
GEMINI_MAX_RETRIES = int(os.getenv("GEMINI_MAX_RETRIES", "2"))
GEMINI_BACKOFF_BASE = float(os.getenv("GEMINI_BACKOFF_BASE", "2.0"))
GEMINI_TIMEOUT_SECONDS = float(os.getenv("GEMINI_TIMEOUT_SECONDS", "300"))

# --- Pipeline limits ---
# If set, live runs (which spend Gemini credit and execute generated code) require this code.
ACCESS_CODE = os.getenv("ACCESS_CODE", "")
MAX_REPAIR_ATTEMPTS = int(os.getenv("MAX_REPAIR_ATTEMPTS", "3"))
RUN_TIMEOUT_SECONDS = int(os.getenv("RUN_TIMEOUT_SECONDS", "10"))
MAX_COBOL_BYTES = int(os.getenv("MAX_COBOL_BYTES", "200000"))
MAX_INPUT_BYTES = int(os.getenv("MAX_INPUT_BYTES", "1000000"))

SAMPLES_DIR = ROOT / "samples"
WORK_DIR = Path(os.getenv("PARITYLENS_WORK_DIR", ROOT / ".work"))
WORK_DIR.mkdir(parents=True, exist_ok=True)
