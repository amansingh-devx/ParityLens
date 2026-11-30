"""Stage-1 tool (no AI): run COBOL and a Python file on the same input and print a parity report.

Usage: python backend/scripts/parity_check.py <program.cbl> <translation.py> <input.dat> [...]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import diff, runner  # noqa: E402


def main(cbl: str, py: str, *inputs: str) -> int:
    exe = runner.compile_cobol(Path(cbl).read_text())
    code = Path(py).read_text()
    worst = 100.0
    for inp in inputs:
        cob = runner.run_cobol(exe, Path(inp))
        pyr = runner.run_python(code, Path(inp))
        rep = diff.compare(cob.lines, pyr.lines)
        worst = min(worst, rep["parity_pct"])
        print(f"\n=== {Path(inp).name}: {rep['identical']}/{rep['total']} identical "
              f"({rep['parity_pct']}%)  cobol rc={cob.returncode} python rc={pyr.returncode}")
        if pyr.stderr.strip():
            print("python stderr:", pyr.stderr.strip().splitlines()[-1])
        for r in rep["differing"]:
            print(f"  #{r['index']:<3} fields={','.join(r['fields'])}")
            print(f"       cobol : {r['cobol']!r}")
            print(f"       python: {r['python']!r}")
    return 0 if worst == 100.0 else 1


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
