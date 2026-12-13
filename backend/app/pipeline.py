"""ParityLens pipeline: understand -> translate -> edge cases -> run both -> diff -> repair (bounded).

Every attempt is kept. Nothing here certifies equivalence: parity is measured only on the inputs
that were actually run.
"""
import ast
import difflib
import re
import threading
import time
import uuid
from pathlib import Path

from . import cobol_io, config, diff, prompts, runner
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
    # The original is compiled and executed on the server: refuse what would reach outside the run
    # (CALL "SYSTEM", other programs, copybooks read from the server's disk, embedded SQL/CICS).
    bad = cobol_io.analyse(text).unsupported
    if bad:
        raise InputError(f"'{name}' uses statements ParityLens does not run, for safety: "
                         + "; ".join(bad[:5]) + ("…" if len(bad) > 5 else ""))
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


def _clean_functions(raw, allowed: list[str] | None = None) -> list[dict]:
    allowed = set(allowed if allowed is not None else prompts.OUTPUT_FIELDS)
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
        fields = [x for x in (f.get("output_fields") or []) if x in allowed or x == "*"]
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


def assess_functions(functions: list[dict], code: str, reports: dict, implicated: dict,
                     layout=diff.LEGACY) -> list[dict]:
    """Build the per-function evidence panel. Flags are conservative by design."""
    MONEY, ERRORS = diff.money_and_error_fields(layout)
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
        self.facts = cobol_io.analyse(cobol)
        self.layout = diff.layout_for(cobol)
        self.fields = diff.field_names(self.layout)
        self.run_dir = config.WORK_DIR / "runs" / uuid.uuid4().hex[:12]
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.events, self.warnings = [], []
        self.t0 = time.perf_counter()

    def _run_cobol(self, exe, name: str, path: Path):
        res = runner.run_cobol(exe, path, facts=self.facts)
        if not res.ok:
            self.warnings.append(f"COBOL run on {name} ended rc={res.returncode} "
                                 f"timed_out={res.timed_out}: {res.stdout.strip()[-200:]}")
        return res

    def _vet_edge_cases(self, exe, recs: list[dict]) -> list[dict]:
        """Keep only Gemini records the original program handles to a normal end.

        A record longer than the input FD makes GnuCOBOL return file status 06 and programs that
        check status stop mid-file, so the reference would be cut short (seen live: READ ERROR,
        STATUS 06, rc=12). Over-long records are dropped, then each record is run on its own and
        dropped if the COBOL run does not end normally. Every drop is reported."""
        width, kept, dropped = self.facts.input_width, [], []
        for r in recs:
            rec = r["record"].rstrip(" ")
            if width and len(rec) > width:
                dropped.append(f"{rec[:12]!r}… is {len(rec)} chars, longer than the {width}-char input record")
                continue
            p = self.run_dir / "edge_probe.dat"
            p.write_text(rec + "\n")
            res = runner.run_cobol(exe, p, facts=self.facts)
            if not res.ok:
                dropped.append(f"{rec[:12]!r}… stops the COBOL program (rc={res.returncode}: "
                               f"{res.stdout.strip()[-80:]})")
                continue
            kept.append({**r, "record": rec})
        if dropped:
            self.warnings.append(f"Dropped {len(dropped)} of {len(recs)} Gemini edge-case record(s): "
                                 + "; ".join(dropped[:5]))
            self._event("edge_cases", f"Dropped {len(dropped)} record(s) the COBOL reference cannot run to a normal end")
        return kept

    def _merge_usage(self, other: Usage):
        u = self.usage
        u.input_tokens += other.input_tokens
        u.output_tokens += other.output_tokens
        u.calls += other.calls
        u.retries += other.retries
        u.fallbacks += other.fallbacks
        u.models_used += [m for m in other.models_used if m not in u.models_used]
        u.log += other.log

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
            reports[name] = diff.compare(cobol_out[name].lines, py_lines, self.layout)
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
                      output_layout=self.layout)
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

        # Run the original on the user's inputs before any Gemini call: its output is the
        # reference, and a program that produces nothing (e.g. it cannot find its input file)
        # must fail here in seconds, not after minutes of translation and repairs on 0/0 records.
        self._event("run", f"Running COBOL on {len(test_files)} input file(s)")
        cobol_out = {name: self._run_cobol(exe, name, path) for name, path in test_files.items()}
        if not any(r.lines for r in cobol_out.values()):
            detail = "; ".join(f"{n}: exit code {r.returncode}"
                               + (", timed out" if r.timed_out else "")
                               + (f", console: {r.stdout.strip()[-200:]}" if r.stdout.strip() else "")
                               for n, r in cobol_out.items())
            how = ", ".join(f"{f.select} ({f.mode or 'not opened'}, ASSIGN {f.assign})" for f in self.facts.files) or "none found"
            raise runner.RunnerError(
                "The COBOL program wrote no output records, so there is nothing to compare against. "
                f"{detail}. Files declared: {how}. ParityLens gives the program the test input through its "
                "ASSIGN names (DD_name/env), under its default file name, and as argument 1 if it reads "
                "ARGUMENT-VALUE; the report must be a LINE SEQUENTIAL file it opens OUTPUT.")

        # A. understand
        self._event("understand", "Gemini: extracting business rules")
        rules = self.gemini.generate_json(prompts.understand(self.cobol), "understand", self.usage)
        result["rules"] = rules.get("rules", []) if isinstance(rules, dict) else []

        # C. edge cases run in parallel with translation (independent calls; a failure here is
        # reported but does not stop the run). Own Usage object, merged after the join.
        edge = {"recs": [], "usage": Usage(), "error": None}
        worker = None
        if self.use_edge_cases:
            self._event("edge_cases", "Gemini: generating pitfall-targeting test records (in parallel)")
            sample = next(iter(self.inputs.values())).splitlines()

            def gen_edges():
                try:
                    ec = self.gemini.generate_json(prompts.edge_cases(self.cobol, sample, self.facts.input_width),
                                                   "edge_cases", edge["usage"])
                    recs = [r for r in (ec.get("records", []) if isinstance(ec, dict) else [])
                            if isinstance(r, dict) and isinstance(r.get("record"), str)]
                    edge["recs"] = [{**r, "record": r["record"].replace("\r", "").replace("\n", "")[:200]}
                                    for r in recs][:40]
                    self._event("edge_cases", f"ready: {len(edge['recs'])} record(s)")
                except GeminiFailure as exc:
                    edge["error"] = exc
            worker = threading.Thread(target=gen_edges, daemon=True)
            worker.start()

        # B. translate
        self._event("translate", "Gemini: translating to Python")
        try:
            tr = self.gemini.generate_json(prompts.translate(self.cobol, result["rules"], self.fields),
                                           "translate", self.usage)
        finally:
            if worker:
                worker.join()
                self._merge_usage(edge["usage"])
        tr = tr if isinstance(tr, dict) else {}
        code, functions = str(tr.get("code", "")), _clean_functions(tr.get("functions"), self.fields)
        if not code.strip():
            raise GeminiFailure("translate", "Gemini returned no code.")

        if edge["error"] is not None:
            self.warnings.append(f"Edge-case generation failed, continuing without it: {edge['error'].message}")
            self._event("edge_cases", "skipped: " + edge["error"].message)
        elif edge["recs"]:
            kept = self._vet_edge_cases(exe, edge["recs"])
            result["edge_cases"] = kept
            if kept:
                p = self.run_dir / "gemini_edge_cases.dat"
                p.write_text("\n".join(r["record"] for r in kept) + "\n")
                self._event("run", f"Running COBOL on {len(kept)} Gemini edge-case record(s)")
                res = self._run_cobol(exe, p.name, p)
                if res.ok and res.lines:
                    test_files[p.name] = p
                    cobol_out[p.name] = res
                else:  # never score against a reference that crashed or wrote nothing
                    self.warnings.append("Gemini edge cases were not scored: the COBOL reference run on them "
                                         f"ended rc={res.returncode}: {res.stdout.strip()[-200:]}")
                    self._event("run", "skipped: COBOL did not finish cleanly on the edge-case file")
        result["cobol_outputs"] = {n: r.lines for n, r in cobol_out.items()}

        # evaluate + bounded repair loop. Each repair starts from the best attempt so far, so a
        # repair that makes things worse is not built on.
        prev_code, kind, change, best_so_far, stale = "", "translate", "", None, 0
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
            if best_so_far is None or ev["parity_pct"] > best_so_far[0]["parity_pct"]:
                best_so_far, stale = (attempt, ev), 0
            elif kind == "repair":
                stale += 1
                self._event("repair", f"Attempt {n} did not improve on attempt {best_so_far[0]['n']}; "
                                      f"the next repair starts from attempt {best_so_far[0]['n']}")
            base, ev = best_so_far
            if stale >= 2 and ev["parity_pct"] < 100.0:
                self._event("repair", f"Repair limit: two repairs in a row did not improve on attempt {base['n']}")
                break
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
                fx = self.gemini.generate_json(prompts.repair(self.cobol, base["code"], failures[:25], ev["stderr"],
                                                              self.fields), f"repair_{n}", self.usage)
            except GeminiFailure as exc:
                self.warnings.append(f"Repair attempt {n} failed: {exc.message}")
                self._event("repair", f"FAILED: {exc.message}")
                break
            fx = fx if isinstance(fx, dict) else {}
            prev_code = base["code"]
            code = str(fx.get("code") or base["code"])
            functions = merge_functions(base["functions"], _clean_functions(fx.get("functions"), self.fields), code)
            change, kind = str(fx.get("change_summary", ""))[:1000], "repair"

        best = max(result["attempts"], key=lambda a: (a["parity_pct"], a["n"]))
        result["selected_attempt"] = best["n"]
        reports = best["reports"]
        result["functions"] = assess_functions(best["functions"], best["code"], reports, best["implicated"], self.layout)
        result["status"] = "parity" if best["parity_pct"] == 100.0 else "partial"
        result["code"] = best["code"]
