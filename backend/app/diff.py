"""Record-by-record comparison of COBOL output vs Python output.

A record is identical only if the whole line matches byte for byte. For differing records we
also report which named fields differ, so the pipeline can point at the functions involved.

Field columns come from the program itself (cobol_io reads the records it WRITEs). The bundled
INTCALC sample keeps its historical hand-written layout so committed saved runs stay consistent.
"""
import re

from . import cobol_io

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


def _legacy_fields(line: str) -> dict:
    if line.startswith("TRAILER"):
        return {TRAILER_NAMES[k]: v for k, v in TRAILER_RE.findall(line)}
    return {name: line[a:b] for name, (a, b) in DETAIL_FIELDS.items()}


def pick_record(line: str, records: list[dict]) -> dict | None:
    """The output record layout a line was written from: the one whose literal text (e.g. a
    "TOTAL RECORDS " label) all matches, preferring the most literal characters matched."""
    best, best_score = None, -1
    for rec in records:
        lits = rec.get("literals") or []
        if all(line[l["start"]:l["start"] + len(l["text"])].rstrip() == l["text"].rstrip() for l in lits):
            score = sum(len(l["text"].strip()) for l in lits)
            if score > best_score:
                best, best_score = rec, score
    return best


def _fields(line: str, layout: dict | None, rec: dict | None = None) -> dict:
    if layout is None or layout.get("kind") == "legacy":
        return _legacy_fields(line) if layout is not None else {"line": line}
    rec = rec or pick_record(line, layout["records"])
    if rec is None:
        return {"line": line}
    return {f["name"]: line[f["start"]:f["end"]] for f in rec["fields"]}


def differing_fields(expected: str | None, actual: str | None, layout: dict | None = None) -> list[str]:
    if expected is None or actual is None:
        return ["missing_record" if actual is None else "extra_record"]
    # Slice both lines with the record the COBOL line was written from, so a shifted Python line
    # is compared field by field against the same columns rather than against another record.
    rec = pick_record(expected, layout["records"]) if layout and layout.get("kind") == "records" else None
    fe, fa = _fields(expected, layout, rec), _fields(actual, layout, rec)
    names = sorted(set(fe) | set(fa))
    diff = [n for n in names if fe.get(n) != fa.get(n)]
    return diff or ["layout"]  # same field values but different bytes (spacing/width)


def _kind(line: str, layout: dict | None) -> str:
    if layout is None:
        return "line"
    if layout.get("kind") == "legacy":
        return "trailer" if line.startswith("TRAILER") else "detail"
    rec = pick_record(line, layout["records"])
    return rec["name"] if rec else "line"


_UNSET = object()


def compare(expected: list[str], actual: list[str], layout=_UNSET) -> dict:
    """expected = COBOL output lines, actual = Python output lines.

    layout: from layout_for(); None means whole-line comparison. Omitted: the INTCALC layout
    (what the CLI and eval scripts have always used)."""
    if layout is _UNSET:
        layout = LEGACY
    total = max(len(expected), len(actual))
    records, identical = [], 0
    for i in range(total):
        e = expected[i] if i < len(expected) else None
        a = actual[i] if i < len(actual) else None
        same = e == a
        identical += same
        records.append({
            "index": i + 1,
            "kind": _kind(e if e is not None else (a or ""), layout),
            "cobol": e,
            "python": a,
            "identical": same,
            "fields": [] if same else differing_fields(e, a, layout),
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
    """The historical INTCALC layout, exposed so a UI can align and label fields.

    Detail columns are 0-based, end-exclusive slices of the output line. Trailer fields have no
    fixed columns: they are found with `pattern` (group 1 = key, group 2 = value).
    """
    return {
        "kind": "legacy",
        "detail": [{"name": n, "start": a, "end": b} for n, (a, b) in DETAIL_FIELDS.items()],
        "trailer": {"prefix": "TRAILER", "pattern": TRAILER_RE.pattern, "names": dict(TRAILER_NAMES)},
    }


LEGACY = output_layout()

MONEY_LEGACY = {"interest", "fee", "new_balance", "trailer_interest", "trailer_fee"}
ERRORS_LEGACY = {"status", "reason", "trailer_ov", "trailer_rj"}


def layout_for(cobol: str) -> dict | None:
    """Field layout for this program's output, or None (whole-line comparison only).

    {"kind": "records", "records": [{name, fields: [{name, start, end, money}], literals, width}]}
    """
    facts = cobol_io.analyse(cobol)
    if facts.program_id == "INTCALC":
        return LEGACY
    if not facts.records:
        return None
    return {"kind": "records", "records": facts.records}


def field_names(layout: dict | None) -> list[str]:
    if layout is None:
        return ["line"]
    if layout.get("kind") == "legacy":
        return list(DETAIL_FIELDS) + list(TRAILER_NAMES.values())
    names = []
    for rec in layout["records"]:
        names += [f["name"] for f in rec["fields"] if f["name"] not in names]
    return names


def money_and_error_fields(layout: dict | None) -> tuple[set, set]:
    """Which fields carry amounts and which carry status/error codes (for review flags)."""
    if layout is None:
        return set(), set()
    if layout.get("kind") == "legacy":
        return MONEY_LEGACY, ERRORS_LEGACY
    money, errors = set(), set()
    for rec in layout["records"]:
        for f in rec["fields"]:
            if f.get("money"):
                money.add(f["name"])
            elif re.search(r"stat|code|err|reason|flag|msg", f["name"]):
                errors.add(f["name"])
    return money, errors
