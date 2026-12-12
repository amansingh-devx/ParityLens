"""ParityLens pipeline: understand -> translate -> edge cases -> run both -> diff -> repair (bounded).

Every attempt is kept. Nothing here certifies equivalence: parity is measured only on the inputs
that were actually run.
"""
import ast
import difflib
import re
import time
import uuid
from pathlib import Path

from . import config, diff, prompts, runner
from .gemini_client import Gemini, GeminiFailure, Usage


class InputError(Exception):
    pass


# ---------------------------------------------------------------- validation
def _decode(name: str, data: bytes, limit: int, kind: str) -> str:
    if not data or not data.strip():
        raise InputError(f"{kind} '{name}' is empty.")
    if len(data) > limit:
        raise InputError(f"{kind} '{name}' is {len(data):,} bytes; the limit is {limit:,}.")
    if b"\x00" in data:
        raise InputError(f"{kind} '{name}' looks binary (NUL bytes). Only text files are supported.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def validate_cobol(name: str, data: bytes) -> str:
    text = _decode(name, data, config.MAX_COBOL_BYTES, "COBOL module")
    upper = text.upper()
    if not re.search(r"\b(IDENTIFICATION|ID)\s+DIVISION\b", upper) or "PROCEDURE DIVISION" not in upper:
        raise InputError(f"'{name}' does not look like COBOL (needs IDENTIFICATION and PROCEDURE DIVISION).")
    return text


def validate_input(name: str, data: bytes) -> str:
    return _decode(name, data, config.MAX_INPUT_BYTES, "Input file")


# ---------------------------------------------------------------- helpers
def python_function_lines(code: str) -> dict:
    """name -> [start, end] in the Python source (start includes the comment line above a def)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return {}
    src = code.splitlines()
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = node.lineno
            while start > 1 and src[start - 2].lstrip().startswith("#"):
                start -= 1
            out[node.name] = [start, node.end_lineno]
    return out


def _clean_functions(raw) -> list[dict]:
    fns = []
    for f in raw or []:
        if not isinstance(f, dict) or not f.get("name"):
            continue
        ranges = []
        for r in f.get("cobol_lines") or []:
            if isinstance(r, int):
                r = [r, r]
            if isinstance(r, (list, tuple)) and len(r) == 2 and all(isinstance(x, int) for x in r):
                ranges.append([min(r), max(r)])
        fields = [x for x in (f.get("output_fields") or []) if x in prompts.OUTPUT_FIELDS or x == "*"]
        fns.append({"name": str(f["name"]), "cobol_lines": ranges, "output_fields": fields,
                    "summary": str(f.get("summary", ""))[:400]})
    return fns


def merge_functions(old: list[dict], new: list[dict], code: str) -> list[dict]:
    """Repairs often return mappings only for the functions they changed: merge by name, keep the
    rest, let a new entry inherit fields it leaves empty, and drop functions no longer in the code."""
    merged = {f["name"]: f for f in old}
    for f in new:
        prev = merged.get(f["name"], {})
        merged[f["name"]] = {**f, "cobol_lines": f["cobol_lines"] or prev.get("cobol_lines", []),
                             "output_fields": f["output_fields"] or prev.get("output_fields", []),
                             "summary": f["summary"] or prev.get("summary", "")}
    present = python_function_lines(code)
    return [f for f in merged.values() if f["name"] in present] if present else list(merged.values())


MONEY = {"interest", "fee", "new_balance", "trailer_interest", "trailer_fee"}
ERRORS = {"status", "reason", "trailer_ov", "trailer_rj"}


def assess_functions(functions: list[dict], code: str, reports: dict, implicated: dict) -> list[dict]:
    """Build the per-function evidence panel. Flags are conservative by design."""
    py_lines = python_function_lines(code)
    src_lines = code.splitlines()
    total = sum(r["total"] for r in reports.values())
    names = ", ".join(reports)
    out = []
    for fn in functions:
        rng = py_lines.get(fn["name"])
        body = "\n".join(src_lines[rng[0] - 1:rng[1]]) if rng else ""
        text = (fn["name"] + " " + fn["summary"] + " " + body).lower()
        fields = set(fn["output_fields"])
        k = len(implicated.get(fn["name"], []))
        domains = []
        if fields & MONEY:
            domains.append("money")
        if "round" in text or "quantize" in text:
            domains.append("rounding")
        if "date" in text or "leap" in text:
            domains.append("dates")
        if fields & ERRORS or "status" in text or "error" in text:
            domains.append("errors")

        reasons = []
        if not rng:
            reasons.append("function not found in the Python code")
        if k:
            reasons.append(f"{k} differing record(s) involve fields this function determines")
        if not fields:
            reasons.append("unverified: no output field is attributed to it, so no check covers it")
        reasons += [f"handles {d}" for d in domains]

        status = "fail" if k else ("unverified" if not fields or not rng else "pass")
        if status == "pass":
            proves = (f"On {total} output records ({names}), every record whose fields "
                      f"{sorted(fields)} depend on this function matched COBOL byte-for-byte.")
        elif status == "fail":
            proves = f"{k} of {total} output records differ in fields this function determines."
        else:
            proves = "Nothing: no executed check can be attributed to this function."
        uncertainty = [f"Only the {total} tested records are covered; other inputs may behave differently.",
                       "Field-to-function attribution comes from Gemini's mapping and is not verified by tracing."]
        if "money" in domains or "rounding" in domains:
            uncertainty.append("Tests may not reach every rounding tie, truncation or overflow boundary.")
        if "dates" in domains:
            uncertainty.append("Dates outside the tested set (e.g. other centuries) are not exercised.")
        out.append({**fn, "python_lines": rng, "status": status,
                    "parity_pct": round(100.0 * (total - k) / total, 2) if total else 0.0,
                    "needs_review": bool(reasons), "reasons": reasons,
                    "proves": proves, "uncertainty": uncertainty})
    return out


# ---------------------------------------------------------------- pipeline
class Pipeline:
    def __init__(self, cobol: str, inputs: dict[str, str], gemini: Gemini | None = None,
                 on_event=None, max_repairs: int | None = None, use_edge_cases: bool = True):
        self.cobol, self.inputs = cobol, inputs
        self.gemini = gemini or Gemini()
        self.usage = Usage()
        self.on_event = on_event or (lambda e: None)
        self.max_repairs = config.MAX_REPAIR_ATTEMPTS if max_repairs is None else max_repairs
        self.use_edge_cases = use_edge_cases
        self.run_dir = config.WORK_DIR / "runs" / uuid.uuid4().hex[:12]
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.events, self.warnings = [], []
        self.t0 = time.perf_counter()

    def _event(self, stage: str, msg: str):
        e = {"t": round(time.perf_counter() - self.t0, 2), "stage": stage, "message": msg}
        self.events.append(e)
        self.on_event(e)

    def _evaluate(self, code: str, test_files: dict, cobol_out: dict) -> dict:
        try:
            ast.parse(code)
            syntax_error = None
        except SyntaxError as exc:
            syntax_error = f"SyntaxError: {exc}"
        reports, stderr = {}, []
        for name, path in test_files.items():
            if syntax_error:
                py_lines = []
                stderr.append(syntax_error)
            else:
                res = runner.run_python(code, path)
                py_lines = res.lines
                if not res.ok:
                    stderr.append(f"[{name}] rc={res.returncode} timed_out={res.timed_out}\n{res.stderr}")
            reports[name] = diff.compare(cobol_out[name].lines, py_lines)
        total = sum(r["total"] for r in reports.values())
        same = sum(r["identical"] for r in reports.values())
        return {"reports": reports, "total": total, "identical": same,
                "parity_pct": round(100.0 * same / total, 2) if total else 0.0,
                "stderr": "\n".join(stderr)[-4000:]}

    def run(self) -> dict:
        result = {"status": "failed", "error": None, "model": self.gemini.model, "model_chain": self.gemini.models, "rules": [],
                  "edge_cases": [], "attempts": [], "selected_attempt": None, "functions": [],
                  "cobol_source": self.cobol, "inputs": list(self.inputs), "time_to_parity_s": None}
        try:
            self._run(result)
        except GeminiFailure as exc:
            result["error"] = {"stage": exc.stage, "kind": "gemini", "message": exc.message, "status": exc.status}
            self._event(exc.stage, f"FAILED: {exc.message}")
        except runner.RunnerError as exc:
            result["error"] = {"stage": "runner", "kind": "runner", "message": str(exc)}
            self._event("runner", f"FAILED: {exc}")
        result.update(usage=self.usage.as_dict(), gemini_log=self.usage.log, events=self.events,
                      warnings=self.warnings, wall_time_s=round(time.perf_counter() - self.t0, 2),
                      output_layout=diff.output_layout())
        return result

    def _run(self, result: dict):
        # 0. compile original first: fail fast before spending tokens
        self._event("compile", "Compiling COBOL with cobc")
        exe = runner.compile_cobol(self.cobol)

        test_files = {}
        for name, text in self.inputs.items():
            p = self.run_dir / Path(name).name
            p.write_text(text)
            test_files[p.name] = p

        # A. understand
        self._event("understand", "Gemini: extracting business rules")
        rules = self.gemini.generate_json(prompts.understand(self.cobol), "understand", self.usage)
        result["rules"] = rules.get("rules", []) if isinstance(rules, dict) else []

        # B. translate
        self._event("translate", "Gemini: translating to Python")
        tr = self.gemini.generate_json(prompts.translate(self.cobol, result["rules"]), "translate", self.usage)
        code, functions = str(tr.get("code", "")), _clean_functions(tr.get("functions"))
        if not code.strip():
            raise GeminiFailure("translate", "Gemini returned no code.")

        # C. edge cases (additive; a failure here is reported but does not stop the run)
        if self.use_edge_cases:
            self._event("edge_cases", "Gemini: generating pitfall-targeting test records")
            try:
                sample = next(iter(self.inputs.values())).splitlines()
                ec = self.gemini.generate_json(prompts.edge_cases(self.cobol, sample), "edge_cases", self.usage)
                recs = [r for r in ec.get("records", []) if isinstance(r, dict) and isinstance(r.get("record"), str)]
                recs = [{**r, "record": r["record"].replace("\r", "").replace("\n", "")[:200]} for r in recs][:40]
                if recs:
                    p = self.run_dir / "gemini_edge_cases.dat"
                    p.write_text("\n".join(r["record"] for r in recs) + "\n")
                    test_files[p.name] = p
                    result["edge_cases"] = recs
            except GeminiFailure as exc:
                self.warnings.append(f"Edge-case generation failed, continuing without it: {exc.message}")
                self._event("edge_cases", "skipped: " + exc.message)

        # run original on every input once: COBOL output is the reference
        self._event("run", f"Running COBOL on {len(test_files)} input file(s)")
        cobol_out = {}
        for name, path in test_files.items():
            res = runner.run_cobol(exe, path)
            if not res.ok:
                self.warnings.append(f"COBOL run on {name} ended rc={res.returncode} "
                                     f"timed_out={res.timed_out}: {res.stdout.strip()[-200:]}")
            cobol_out[name] = res
        result["cobol_outputs"] = {n: r.lines for n, r in cobol_out.items()}

        # evaluate + bounded repair loop
        prev_code, kind, change = "", "translate", ""
        for n in range(1, self.max_repairs + 2):
            self._event("verify", f"Attempt {n}: running Python and comparing records")
            ev = self._evaluate(code, test_files, cobol_out)
            implicated = {}
            for fname, rep in ev["reports"].items():
                for fn, idx in diff.implicate(rep, functions).items():
                    implicated.setdefault(fn, []).extend(f"{fname}#{i}" for i in idx)
            attempt = {
                "n": n, "kind": kind, "code": code, "functions": functions, "change_summary": change,
                "total": ev["total"], "identical": ev["identical"], "parity_pct": ev["parity_pct"],
                "reports": ev["reports"], "implicated": implicated, "stderr": ev["stderr"],
                "code_diff": "".join(difflib.unified_diff(prev_code.splitlines(True), code.splitlines(True),
                                                          f"attempt_{n - 1}.py", f"attempt_{n}.py")) if prev_code else "",
                "t": round(time.perf_counter() - self.t0, 2),
            }
            result["attempts"].append(attempt)
            self._event("verify", f"Attempt {n}: {ev['identical']}/{ev['total']} identical ({ev['parity_pct']}%)")
            if ev["parity_pct"] == 100.0:
                result["time_to_parity_s"] = attempt["t"]
                break
            if n > self.max_repairs:
                self._event("repair", f"Repair limit ({self.max_repairs}) reached without full parity")
                break

            failures = []
            for name, rep in ev["reports"].items():
                in_lines = test_files[name].read_text().splitlines()
                for r in rep["differing"]:
                    i = r["index"] - 1
                    failures.append({**r, "input": name, "input_line": in_lines[i] if i < len(in_lines) else None})
            self._event("repair", f"Gemini: repair attempt {n} with {len(failures)} differing record(s)")
            try:
                fx = self.gemini.generate_json(prompts.repair(self.cobol, code, failures[:25], ev["stderr"]),
                                               f"repair_{n}", self.usage)
            except GeminiFailure as exc:
                self.warnings.append(f"Repair attempt {n} failed: {exc.message}")
                self._event("repair", f"FAILED: {exc.message}")
                break
            prev_code = code
            code = str(fx.get("code") or code)
            functions = merge_functions(functions, _clean_functions(fx.get("functions")), code)
            change, kind = str(fx.get("change_summary", ""))[:1000], "repair"

        best = max(result["attempts"], key=lambda a: (a["parity_pct"], a["n"]))
        result["selected_attempt"] = best["n"]
        reports = best["reports"]
        result["functions"] = assess_functions(best["functions"], best["code"], reports, best["implicated"])
        result["status"] = "parity" if best["parity_pct"] == 100.0 else "partial"
        result["code"] = best["code"]
