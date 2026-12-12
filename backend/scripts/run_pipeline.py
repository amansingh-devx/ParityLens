"""Run the full ParityLens pipeline from the command line and print the outcome.

Usage: python backend/scripts/run_pipeline.py samples/INTCALC.cbl samples/normal.dat samples/edge_cases.dat
Writes the full JSON result to .work/last_result.json.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, pipeline  # noqa: E402


def main(cbl, *inputs):
    cobol = pipeline.validate_cobol(cbl, Path(cbl).read_bytes())
    ins = {Path(p).name: pipeline.validate_input(p, Path(p).read_bytes()) for p in inputs}
    res = pipeline.Pipeline(cobol, ins, on_event=lambda e: print(f"[{e['t']:>7}s] {e['stage']:<10} {e['message']}")).run()
    res["saved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")  # real run time for the saved-run list
    out = config.WORK_DIR / "last_result.json"
    out.write_text(json.dumps(res, indent=2, default=str))
    print("\nstatus:", res["status"], "| error:", res["error"])
    for a in res["attempts"]:
        print(f"attempt {a['n']} ({a['kind']}): {a['identical']}/{a['total']} = {a['parity_pct']}%")
    for f in res["functions"]:
        print(f"  {f['name']:<28} {f['status']:<10} review={f['needs_review']}")
    print("usage:", res["usage"], "| wall:", res["wall_time_s"], "s | time to parity:", res["time_to_parity_s"])
    for w in res["warnings"]:
        print("warning:", w)
    print("full result:", out)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
