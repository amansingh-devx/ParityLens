"""Run baseline and ParityLens on the same module and inputs; append every run to results.csv.

Both methods are scored the same way: their final Python is run on exactly the fixed input files
(normal.dat + edge_cases.dat) and compared record by record with the compiled COBOL. ParityLens
also tests on its own Gemini-generated edge cases internally, but those are NOT used for scoring,
so the comparison stays apples to apples. Failed runs are logged too; nothing is filtered.

Usage: python eval/evaluate.py [--runs N] [--methods baseline,paritylens]
"""
import argparse
import os
import csv
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "eval"))
from app import config, diff, pipeline, runner  # noqa: E402
from baseline import run_baseline  # noqa: E402

COBOL_FILE = ROOT / "samples/INTCALC.cbl"
INPUTS = [ROOT / "samples/normal.dat", ROOT / "samples/edge_cases.dat"]
CSV_PATH = Path(os.getenv("EVAL_CSV", ROOT / "eval/results.csv"))
COLUMNS = ["run_id", "timestamp_utc", "method", "model", "status", "identical_records", "total_records",
           "parity_pct", "attempts", "wall_time_s", "input_tokens", "output_tokens", "est_cost_usd",
           "manual_fixes_needed", "error"]


def score(code: str, exe: Path) -> dict:
    """Run code on the fixed inputs and compare to COBOL. Returns totals and per-file detail."""
    total = same = 0
    per_file = {}
    for inp in INPUTS:
        cob = runner.run_cobol(exe, inp)
        py = runner.run_python(code, inp) if code.strip() else runner.RunResult()
        rep = diff.compare(cob.lines, py.lines)
        total += rep["total"]
        same += rep["identical"]
        per_file[inp.name] = {"identical": rep["identical"], "total": rep["total"],
                              "python_rc": py.returncode, "stderr": py.stderr[-500:],
                              "differing": rep["differing"]}
    return {"total": total, "identical": same,
            "parity_pct": round(100.0 * same / total, 2) if total else 0.0, "per_file": per_file}


def append_row(row: dict):
    new = not CSV_PATH.exists()
    with CSV_PATH.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in COLUMNS})


def run_one(method: str, cobol: str, exe: Path) -> dict:
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{method}-{uuid.uuid4().hex[:6]}"
    t0 = time.perf_counter()
    if method == "baseline":
        res = run_baseline(cobol)
        code, attempts, usage, error = res["code"], res["attempts"], res["usage"], res["error"]
        status = "failed" if error else "completed"
    else:
        inputs = {p.name: p.read_text() for p in INPUTS}
        res = pipeline.Pipeline(cobol, inputs).run()
        code, attempts, usage = res.get("code", ""), len(res["attempts"]), res["usage"]
        error = (res["error"] or {}).get("message")
        status = res["status"]
    wall = round(time.perf_counter() - t0, 2)
    sc = score(code or "", exe)
    row = {"run_id": run_id, "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "method": method,
           # models that actually answered (fallbacks included); configured primary if none answered
           "model": "+".join(usage.get("models_used") or []) or config.GEMINI_MODEL, "status": status,
           "identical_records": sc["identical"], "total_records": sc["total"], "parity_pct": sc["parity_pct"],
           "attempts": attempts, "wall_time_s": wall, "input_tokens": usage["input_tokens"],
           "output_tokens": usage["output_tokens"], "est_cost_usd": usage["est_cost_usd"],
           # Not measurable automatically: filled in by a human reviewer after inspecting the code.
           "manual_fixes_needed": "", "error": (error or "")[:300]}
    append_row(row)
    art = ROOT / "eval/runs" / run_id
    art.mkdir(parents=True, exist_ok=True)
    (art / "translation.py").write_text(code or "")
    (art / "score.json").write_text(json.dumps(sc, indent=2, default=str))
    res["saved_at"] = row["timestamp_utc"]  # real run time for the saved-run list
    (art / "raw_result.json").write_text(json.dumps(res, indent=2, default=str))
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1, help="runs per method")
    ap.add_argument("--methods", default="baseline,paritylens")
    args = ap.parse_args()
    cobol = COBOL_FILE.read_text()
    exe = runner.compile_cobol(cobol)
    print(f"model={config.GEMINI_MODEL} inputs={[p.name for p in INPUTS]} runs/method={args.runs}")
    for i in range(args.runs):
        for method in args.methods.split(","):
            row = run_one(method.strip(), cobol, exe)
            print(f"[{i + 1}] {row['method']:<10} status={row['status']:<9} "
                  f"{row['identical_records']}/{row['total_records']} = {row['parity_pct']}%  "
                  f"attempts={row['attempts']} wall={row['wall_time_s']}s "
                  f"tokens={row['input_tokens']}/{row['output_tokens']} cost≈${row['est_cost_usd']}"
                  + (f"  error={row['error'][:80]}" if row["error"] else ""))
    print(f"appended to {CSV_PATH}; artefacts in eval/runs/")


if __name__ == "__main__":
    main()
