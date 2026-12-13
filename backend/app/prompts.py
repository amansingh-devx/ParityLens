"""Prompt templates for the three pipeline calls, the repair loop and the eval baseline."""
from .diff import DETAIL_FIELDS, TRAILER_NAMES

OUTPUT_FIELDS = list(DETAIL_FIELDS) + list(TRAILER_NAMES.values())

RUN_CONTRACT = """Runtime contract for the Python program:
- It is run as: python prog.py <input_path> <output_path>   (standard library only, Python 3.11+)
- It must read the input file exactly as the COBOL program reads its LINE SEQUENTIAL input file,
  and write the output file byte-for-byte as the COBOL program writes it (one line per record,
  '\\n' line endings, trailing spaces stripped as GnuCOBOL does for LINE SEQUENTIAL output).
- The original is compiled and run with GnuCOBOL 3.2 (cobc -x, default dialect). Match GnuCOBOL's
  runtime behaviour, including file-status codes and how over-long or short lines are read."""


def numbered(source: str) -> str:
    return "\n".join(f"{i:04d}| {line}" for i, line in enumerate(source.splitlines(), 1))


def understand(cobol: str) -> str:
    return f"""You are a COBOL modernisation analyst. Extract the business rules of this program.
Each line is prefixed with its line number (NNNN|).

Return JSON: {{"rules": [{{"id": "R1", "title": "...", "description": "...",
  "category": "money|rounding|date|validation|error|io|control",
  "cobol_lines": [[start, end], ...]}}]}}
Cite only line numbers that exist. Be precise about ROUNDED vs truncation, PIC sizes, signs,
ON SIZE ERROR and file-status handling.

COBOL:
{numbered(cobol)}"""


def translate(cobol: str, rules: list, fields: list[str] | None = None) -> str:
    fields = fields or OUTPUT_FIELDS
    return f"""Translate this COBOL batch program to Python with identical observable behaviour.
Each COBOL line is prefixed with its line number (NNNN|).

{RUN_CONTRACT}

Requirements:
- Use decimal.Decimal for every numeric value; never float. Use explicit ROUND_HALF_UP where COBOL
  says ROUNDED, and ROUND_DOWN (truncation) where COBOL stores into a field without ROUNDED.
- Emulate PIC sizes: a result that does not fit its receiving field triggers the ON SIZE ERROR path.
- Fixed-width record parsing by byte position; reproduce numeric-class tests (IS NUMERIC) faithfully.
- One Python function per COBOL paragraph where sensible. Put a comment on the line above each
  `def` citing the COBOL source lines, e.g. `# COBOL 120-135: 4000-CALC-INTEREST`.

Business rules already extracted (for reference):
{rules}

Return JSON: {{"code": "<full python program>",
  "functions": [{{"name": "<python function name>", "cobol_lines": [[start, end], ...],
                  "output_fields": ["<subset of {fields}>"],
                  "summary": "one sentence"}}]}}
`output_fields` lists which output fields the function's logic determines (directly or not).

COBOL:
{numbered(cobol)}"""


def edge_cases(cobol: str, sample_records: list[str], width: int | None = None) -> str:
    sample = "\n".join(sample_records[:5])
    limit = (f" Every record must be at most {width} characters long (the input record length); "
             "records longer than that make the original stop with file status 06." if width else "")
    return f"""Generate extra input records for this COBOL program that target known COBOL-to-Python
migration pitfalls: rounding ties (.005) and truncation, negative amounts and sign handling,
field overflow / ON SIZE ERROR, invalid and leap-year dates, and malformed records (non-numeric
fields, wrong length, bad codes). Use the exact fixed-width layout shown in the program and the
sample records. Produce 12 to 20 records.{limit}

Return JSON: {{"records": [{{"record": "<one input line, no newline>",
  "targets": "rounding|truncation|sign|overflow|date|bad_record", "why": "short reason"}}]}}

Sample input records:
{sample}

COBOL:
{numbered(cobol)}"""


def repair(cobol: str, code: str, failures: list[dict], stderr: str, fields: list[str] | None = None) -> str:
    fields = fields or OUTPUT_FIELDS
    lines = []
    for f in failures:
        lines.append(f"- input file {f['input']}, output record #{f['index']}"
                     f" (input line at same position: {f.get('input_line')!r})\n"
                     f"  fields differing: {', '.join(f['fields'])}\n"
                     f"  COBOL : {f['cobol']!r}\n  Python: {f['python']!r}")
    failures_txt = "\n".join(lines)
    return f"""Your Python translation of the COBOL program below does not match the COBOL output.
Fix the Python so its output matches COBOL byte-for-byte. Change only what is needed.

{RUN_CONTRACT}

Differing output records (COBOL is the reference):
{failures_txt}

Python stderr (if any):
{stderr[-1500:] or '(none)'}

Current Python:
```python
{code}
```

Return JSON in the same shape as before: {{"code": "...", "functions": [{{"name", "cobol_lines",
"output_fields" (subset of {fields}), "summary"}}], "change_summary": "what you changed and why"}}

COBOL:
{numbered(cobol)}"""


def baseline(cobol: str) -> str:
    # Intentionally minimal: this is the "no checks, no repair" comparison point.
    return f"""Translate this COBOL to Python. The program will be run as
`python prog.py <input_path> <output_path>`. Reply with only the Python code in one ```python block.

{cobol}"""
