"""Record-by-record comparison of COBOL output vs Python output.

A record is identical only if the whole line matches byte for byte. For differing records we
also report which named fields differ, so the pipeline can point at the functions involved.
"""
import re

# Detail line layout produced by INTCALC (see WS-DETAIL-LINE): name -> (start, end)
DETAIL_FIELDS = {
    "cust_id": (0, 8),
    "status": (9, 11),
    "reason": (12, 14),
    "interest": (15, 27),
    "fee": (28, 40),
    "new_balance": (41, 53),
}
TRAILER_RE = re.compile(r"(READ|OK|OV|RJ|INT|FEE)=\s*(\S+)")
TRAILER_NAMES = {"READ": "trailer_read", "OK": "trailer_ok", "OV": "trailer_ov",
                 "RJ": "trailer_rj", "INT": "trailer_interest", "FEE": "trailer_fee"}


def _fields(line: str) -> dict:
    if line.startswith("TRAILER"):
        return {TRAILER_NAMES[k]: v for k, v in TRAILER_RE.findall(line)}
    return {name: line[a:b] for name, (a, b) in DETAIL_FIELDS.items()}


def differing_fields(expected: str | None, actual: str | None) -> list[str]:
    if expected is None or actual is None:
        return ["missing_record" if actual is None else "extra_record"]
    fe, fa = _fields(expected), _fields(actual)
    names = sorted(set(fe) | set(fa))
    diff = [n for n in names if fe.get(n) != fa.get(n)]
    return diff or ["layout"]  # same field values but different bytes (spacing/width)


def compare(expected: list[str], actual: list[str]) -> dict:
    """expected = COBOL output lines, actual = Python output lines."""
    total = max(len(expected), len(actual))
    records, identical = [], 0
    for i in range(total):
        e = expected[i] if i < len(expected) else None
        a = actual[i] if i < len(actual) else None
        same = e == a
        identical += same
        records.append({
            "index": i + 1,
            "kind": "trailer" if (e or a or "").startswith("TRAILER") else "detail",
            "cobol": e,
            "python": a,
            "identical": same,
            "fields": [] if same else differing_fields(e, a),
        })
    return {
        "total": total,
        "identical": identical,
        "parity_pct": round(100.0 * identical / total, 2) if total else 0.0,
        "records": records,
        "differing": [r for r in records if not r["identical"]],
    }


def implicate(report: dict, functions: list[dict]) -> dict:
    """Map differing fields to translated functions via their declared `output_fields`.

    Returns {function_name: [record indexes]}. If no function claims a field, the record is
    attributed to "<unmapped>" so it is never silently dropped.
    """
    hits: dict[str, list[int]] = {}
    for rec in report["differing"]:
        claimed = False
        for fn in functions:
            fields = set(fn.get("output_fields") or [])
            if fields & set(rec["fields"]) or "*" in fields:
                hits.setdefault(fn["name"], []).append(rec["index"])
                claimed = True
        if not claimed:
            hits.setdefault("<unmapped>", []).append(rec["index"])
    return hits


def output_layout() -> dict:
    """The field layout used by `differing_fields`, exposed so a UI can align and label fields.

    Detail columns are 0-based, end-exclusive slices of the output line. Trailer fields have no
    fixed columns: they are found with `pattern` (group 1 = key, group 2 = value).
    """
    return {
        "detail": [{"name": n, "start": a, "end": b} for n, (a, b) in DETAIL_FIELDS.items()],
        "trailer": {"prefix": "TRAILER", "pattern": TRAILER_RE.pattern, "names": dict(TRAILER_NAMES)},
    }
