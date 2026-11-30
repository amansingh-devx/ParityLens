"""Central configuration. Everything is overridable through environment variables / .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

# --- Gemini (server-side only; never returned to the frontend) ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
# USD per 1M tokens, used only for the *estimated* cost column in eval. Set to your price sheet.
PRICE_IN_PER_M = float(os.getenv("GEMINI_PRICE_IN_PER_M", "0.30"))
PRICE_OUT_PER_M = float(os.getenv("GEMINI_PRICE_OUT_PER_M", "2.50"))
GEMINI_MAX_RETRIES = int(os.getenv("GEMINI_MAX_RETRIES", "4"))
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
