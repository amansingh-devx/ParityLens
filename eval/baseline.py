"""Baseline: one Gemini call, "translate this COBOL to Python", no checks, no repair.

Same model as ParityLens (GEMINI_MODEL). The only addition to the bare prompt is the
command-line contract, which is needed so the harness can run the result at all.
"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import prompts  # noqa: E402
from app.gemini_client import Gemini, GeminiFailure, Usage  # noqa: E402


def extract_code(text: str) -> str:
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    return m.group(1) if m else text


def run_baseline(cobol: str, gemini: Gemini | None = None) -> dict:
    gemini = gemini or Gemini()
    usage, t0 = Usage(), time.perf_counter()
    try:
        text = gemini.generate(prompts.baseline(cobol), "baseline", usage, json_mode=False)
        code, error = extract_code(text), None
    except GeminiFailure as exc:
        code, error = "", exc.message
    return {"code": code, "error": error, "usage": usage.as_dict(), "attempts": 1 if code else 0,
            "wall_time_s": round(time.perf_counter() - t0, 2)}


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    res = run_baseline((root / "samples/INTCALC.cbl").read_text())
    print(res["error"] or res["code"])
    print(res["usage"])
