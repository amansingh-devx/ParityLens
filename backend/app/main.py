"""FastAPI service. The Gemini key never leaves the server: no endpoint returns it."""
import ast
import csv
import hmac
import os
import json
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, diff, pipeline, runner

app = FastAPI(title="ParityLens")
JOBS: dict[str, dict] = {}


@app.get("/api/health")
def health():
    return {"ok": True, "model": config.GEMINI_MODEL, "fallback_models": config.GEMINI_FALLBACK_MODELS, "cobc": bool(shutil.which("cobc")),
            "gemini_key_configured": bool(config.GEMINI_API_KEY),
            "access_code_required": bool(config.ACCESS_CODE),
            "max_repair_attempts": config.MAX_REPAIR_ATTEMPTS}


@app.get("/api/samples")
def samples():
    files = sorted(p.name for p in config.SAMPLES_DIR.iterdir() if p.suffix.lower() in {".cbl", ".cob", ".dat"})
    return {"cobol": [f for f in files if not f.endswith(".dat")], "inputs": [f for f in files if f.endswith(".dat")]}


@app.get("/api/samples/{name}", response_class=PlainTextResponse)
def sample(name: str):
    p = config.SAMPLES_DIR / Path(name).name
    if not p.is_file():
        raise HTTPException(404, f"No sample named {name}")
    return p.read_text()


def _check_access(code: str):
    if config.ACCESS_CODE and not hmac.compare_digest(code.encode(), config.ACCESS_CODE.encode()):
        raise HTTPException(403, "Live runs need a valid access code. Saved runs are open to everyone.")


def _read_sample(name: str) -> bytes:
    p = config.SAMPLES_DIR / Path(name).name
    if not p.is_file():
        raise HTTPException(400, f"Unknown sample '{name}'.")
    return p.read_bytes()


@app.post("/api/jobs")
async def create_job(cobol_file: UploadFile | None = File(None), cobol_sample: str = Form(""),
                     input_files: list[UploadFile] = File(default=[]), input_samples: str = Form(""),
                     use_edge_cases: bool = Form(True), access_code: str = Form("")):
    _check_access(access_code)
    try:
        if cobol_file is not None and cobol_file.filename:
            cobol_name, cobol_bytes = cobol_file.filename, await cobol_file.read()
        elif cobol_sample:
            cobol_name, cobol_bytes = cobol_sample, _read_sample(cobol_sample)
        else:
            raise pipeline.InputError("Choose a COBOL module (upload or sample).")
        cobol = pipeline.validate_cobol(cobol_name, cobol_bytes)

        inputs = {}
        for f in input_files:
            if f.filename:
                inputs[Path(f.filename).name] = pipeline.validate_input(f.filename, await f.read())
        for name in filter(None, (s.strip() for s in input_samples.split(","))):
            inputs[Path(name).name] = pipeline.validate_input(name, _read_sample(name))
        if not inputs:
            raise pipeline.InputError("Choose at least one input file.")
        runner.compile_cobol(cobol)  # fail fast on code cobc rejects, before any Gemini call
    except pipeline.InputError as exc:
        raise HTTPException(400, str(exc))
    except runner.RunnerError as exc:
        raise HTTPException(400, str(exc))

    job_id = uuid.uuid4().hex[:12]
    job = {"id": job_id, "state": "running", "events": [], "result": None}
    pipe = pipeline.Pipeline(cobol, inputs, on_event=job["events"].append, use_edge_cases=use_edge_cases)
    job["pipeline"] = pipe
    JOBS[job_id] = job

    def work():
        try:
            job["result"] = pipe.run()
        except Exception as exc:  # last-resort guard: report, never crash the server
            job["result"] = {"status": "failed", "error": {"stage": "internal", "kind": "internal",
                                                           "message": f"{type(exc).__name__}: {exc}"}}
        job["state"] = "done"

    threading.Thread(target=work, daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    return {"id": job_id, "state": job["state"], "events": job["events"], "result": job["result"]}


def _saved_runs() -> dict:
    """Real, previously completed runs on disk: the last CLI run and every ParityLens eval run."""
    runs = {p.stem: p for p in sorted((config.ROOT / "demo_runs").glob("*.json"))}
    last = config.WORK_DIR / "last_result.json"
    if last.exists():
        runs["cli-last"] = last
    for d in sorted((config.ROOT / "eval" / "runs").glob("*-paritylens-*"), reverse=True):
        if (d / "raw_result.json").exists():
            runs[d.name] = d / "raw_result.json"
    return runs


EVAL_RUN_ID = re.compile(r"^(\d{8}T\d{6})-")


def _eval_csv_rows() -> list[dict]:
    path = Path(os.getenv("EVAL_CSV", config.ROOT / "eval" / "results.csv"))
    if not path.is_file():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def _run_time(run_id: str, result: dict) -> dict | None:
    """When a saved run actually ran, from recorded data only; None if nothing records it.

    The file's mtime is not used: for committed runs it is just when the repo was checked out."""
    if result.get("saved_at"):
        return {"at": result["saved_at"], "source": "recorded when the run was saved"}
    finished = {r.get("run_id"): r.get("timestamp_utc") for r in _eval_csv_rows()}.get(run_id)
    if finished:
        return {"at": finished, "source": "finish time in eval/results.csv"}
    m = EVAL_RUN_ID.match(run_id)
    if m:
        started = datetime.strptime(m[1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        return {"at": started.isoformat(), "source": "start time in the eval run id"}
    return None


@app.get("/api/runs")
def list_runs():
    out = []
    for rid, path in _saved_runs().items():
        try:
            r = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        best = next((a for a in r.get("attempts", []) if a["n"] == r.get("selected_attempt")), None)
        saved = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        out.append({"id": rid, "saved_at": saved, "model": r.get("model"), "status": r.get("status"),
                    "attempts": len(r.get("attempts", [])), "run_time": _run_time(rid, r),
                    "parity": f"{best['identical']}/{best['total']}" if best else "-",
                    "source": {"cli-last": "make run (CLI)"}.get(rid, "committed demo run" if path.parent.name == "demo_runs" else "make eval")})
    return out


@app.post("/api/runs/{run_id}/open")
def open_run(run_id: str):
    path = _saved_runs().get(run_id)
    if not path:
        raise HTTPException(404, "Unknown saved run")
    result = json.loads(path.read_text())
    result.setdefault("output_layout", diff.output_layout())  # older saved runs predate this field
    result["saved_run"] = {"id": run_id, "saved_at": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                           "run_time": _run_time(run_id, result)}
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"id": job_id, "state": "done", "events": result.get("events", []), "result": result, "pipeline": None}
    return {"job_id": job_id}


@app.get("/api/eval")
def eval_results():
    """Read-only: the rows of eval/results.csv (same path eval/evaluate.py writes). [] if missing."""
    rows = _eval_csv_rows()
    secrets = [s for s in (config.GEMINI_API_KEY, config.ACCESS_CODE) if s]
    # Defensive: never echo a configured secret even if one ended up in an error message.
    return [{k: ("[redacted]" if any(x in (v or "") for x in secrets) else v) for k, v in row.items() if k} for row in rows]


class VerifyBody(BaseModel):
    code: str
    access_code: str = ""


@app.post("/api/jobs/{job_id}/verify")
def verify(job_id: str, body: VerifyBody):
    """Re-run edited code on the same inputs against the stored COBOL reference output."""
    _check_access(body.access_code)
    job = JOBS.get(job_id)
    if not job or job["state"] != "done" or not (job["result"] or {}).get("attempts"):
        raise HTTPException(400, "Job has no completed run to verify against.")
    pipe = job["pipeline"]
    if pipe is None:
        raise HTTPException(400, "Re-running parity is only available for live runs, not saved ones.")
    cobol_out = {n: runner.RunResult(lines=l) for n, l in job["result"]["cobol_outputs"].items()}
    files = {n: pipe.run_dir / n for n in cobol_out}
    ev = pipe._evaluate(body.code, files, cobol_out)
    return {"total": ev["total"], "identical": ev["identical"], "parity_pct": ev["parity_pct"],
            "stderr": ev["stderr"], "differing": [r for rep in ev["reports"].values() for r in rep["differing"]][:50]}


class Decision(BaseModel):
    name: str
    decision: str  # accept | reject | edit
    code: str | None = None  # replacement source for this function when decision == "edit"
    flagged: bool = False


class ExportBody(BaseModel):
    code: str
    decisions: list[Decision]
    confirm_flagged: bool = False


@app.post("/api/export", response_class=PlainTextResponse)
def export(body: ExportBody):
    """Export accepted (and edited) functions only. Rejected/undecided ones become stubs that raise."""
    flagged = [d.name for d in body.decisions if d.decision in ("accept", "edit") and (d.flagged or d.decision == "edit")]
    if flagged and not body.confirm_flagged:
        raise HTTPException(409, "Flagged, unverified or edited functions selected: " + ", ".join(flagged)
                            + ". Confirm explicitly to export them.")
    try:
        tree = ast.parse(body.code)
    except SyntaxError as exc:
        raise HTTPException(400, f"Code does not parse: {exc}")
    lines = body.code.splitlines()
    by_name = {d.name: d for d in body.decisions}
    # replace top-level functions bottom-up so line numbers stay valid
    for node in sorted((n for n in tree.body if isinstance(n, ast.FunctionDef)), key=lambda n: -n.lineno):
        d = by_name.get(node.name)
        start, end = node.lineno - 1 - len(node.decorator_list), node.end_lineno
        if d and d.decision == "accept":
            continue
        if d and d.decision == "edit" and d.code:
            lines[start:end] = d.code.rstrip("\n").splitlines()
            continue
        sig = lines[node.lineno - 1]
        reason = "rejected in review" if d and d.decision == "reject" else "not accepted in review"
        lines[start:end] = [sig, f'    raise NotImplementedError("{node.name}: {reason}")']
    accepted = [d.name for d in body.decisions if d.decision == "accept"]
    edited = [d.name for d in body.decisions if d.decision == "edit"]
    header = ["# Exported by ParityLens. GENERATED CODE IS A PROPOSAL, NOT CERTIFIED EQUIVALENT.",
              "# Parity holds only for the inputs that were tested.",
              f"# Accepted: {', '.join(accepted) or '-'}",
              f"# Edited by reviewer (re-verify before use): {', '.join(edited) or '-'}",
              f"# Flagged but explicitly confirmed: {', '.join(flagged) or '-'}", ""]
    return "\n".join(header + lines) + "\n"


DIST = config.ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/")
    def index():
        return FileResponse(DIST / "index.html")
