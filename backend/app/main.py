"""FastAPI service. The Gemini key never leaves the server: no endpoint returns it."""
import ast
import csv
import hmac
import os
import json
import re
import shutil
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, diff, pipeline, runner

app = FastAPI(title="ParityLens", docs_url=None, redoc_url=None, openapi_url=None)
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
MAX_JOBS_KEPT = int(os.getenv("MAX_JOBS_KEPT", "100"))        # finished jobs kept in memory
MAX_RUNNING_JOBS = int(os.getenv("MAX_RUNNING_JOBS", "2"))     # live runs at once (Gemini cost, CPU)
MAX_INPUT_FILES = int(os.getenv("MAX_INPUT_FILES", "10"))
MAX_CODE_BYTES = int(os.getenv("MAX_CODE_BYTES", "300000"))    # edited code sent to verify/export
AUTH_FAIL_LIMIT = int(os.getenv("AUTH_FAIL_LIMIT", "10"))      # wrong access codes per client per window
AUTH_FAIL_GLOBAL = int(os.getenv("AUTH_FAIL_GLOBAL", "100"))   # across all clients per window
AUTH_WINDOW_S = 600
_auth_fails: dict[str, deque] = {}
_auth_lock = threading.Lock()

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
                                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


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


def _client_key(request: Request | None) -> str:
    if request is None:
        return "local"
    # Render and most hosts put the caller first in X-Forwarded-For. It can be spoofed, which is
    # why a global failure budget backs up the per-client one.
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


def _check_access(code: str, request: Request | None = None):
    """Access code for anything that spends Gemini credit or executes code, with a brute-force limit."""
    if not config.ACCESS_CODE:
        return
    key, now = _client_key(request), time.monotonic()
    with _auth_lock:
        for q in list(_auth_fails.values()):
            while q and now - q[0] > AUTH_WINDOW_S:
                q.popleft()
        total = sum(len(q) for q in _auth_fails.values())
        mine = _auth_fails.setdefault(key, deque())
        if len(mine) >= AUTH_FAIL_LIMIT or total >= AUTH_FAIL_GLOBAL:
            raise HTTPException(429, "Too many wrong access codes. Try again in a few minutes.")
        if hmac.compare_digest((code or "").encode(), config.ACCESS_CODE.encode()):
            return
        mine.append(now)
    raise HTTPException(403, "Live runs need a valid access code. Saved runs are open to everyone.")


async def _read_limited(f: UploadFile, limit: int, kind: str) -> bytes:
    """Read at most limit+1 bytes, so an oversized upload is rejected without loading it whole."""
    data = await f.read(limit + 1)
    if len(data) > limit:
        raise pipeline.InputError(f"{kind} '{f.filename}' is larger than the {limit:,}-byte limit.")
    return data


def _store_job(job: dict):
    with JOBS_LOCK:
        JOBS[job["id"]] = job
        done = [k for k, j in JOBS.items() if j["state"] == "done"]
        for k in done[:max(0, len(JOBS) - MAX_JOBS_KEPT)]:
            JOBS.pop(k, None)


def _read_sample(name: str) -> bytes:
    p = config.SAMPLES_DIR / Path(name).name
    if not p.is_file():
        raise HTTPException(400, f"Unknown sample '{name}'.")
    return p.read_bytes()


@app.post("/api/jobs")
async def create_job(request: Request, cobol_file: UploadFile | None = File(None), cobol_sample: str = Form(""),
                     input_files: list[UploadFile] = File(default=[]), input_samples: str = Form(""),
                     use_edge_cases: bool = Form(True), access_code: str = Form("")):
    _check_access(access_code, request)
    with JOBS_LOCK:
        running = sum(1 for j in JOBS.values() if j["state"] == "running")
    if running >= MAX_RUNNING_JOBS:
        raise HTTPException(429, f"{running} live run(s) are already in progress. Try again when one finishes.")
    try:
        if len(input_files) > MAX_INPUT_FILES:
            raise pipeline.InputError(f"At most {MAX_INPUT_FILES} input files per run.")
        if cobol_file is not None and cobol_file.filename:
            cobol_name = cobol_file.filename
            cobol_bytes = await _read_limited(cobol_file, config.MAX_COBOL_BYTES, "COBOL module")
        elif cobol_sample:
            cobol_name, cobol_bytes = cobol_sample, _read_sample(cobol_sample)
        else:
            raise pipeline.InputError("Choose a COBOL module (upload or sample).")
        cobol = pipeline.validate_cobol(cobol_name, cobol_bytes)

        inputs = {}
        for f in input_files:
            if f.filename:
                inputs[Path(f.filename).name] = pipeline.validate_input(
                    f.filename, await _read_limited(f, config.MAX_INPUT_BYTES, "Input file"))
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
    _store_job(job)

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
    if "output_layout" not in result:  # older saved runs predate this field
        result["output_layout"] = diff.layout_for(result.get("cobol_source") or "") if result.get("cobol_source") else diff.output_layout()
    result["saved_run"] = {"id": run_id, "saved_at": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                           "run_time": _run_time(run_id, result)}
    job_id = uuid.uuid4().hex[:12]
    _store_job({"id": job_id, "state": "done", "events": result.get("events", []), "result": result, "pipeline": None})
    return {"job_id": job_id}


@app.get("/api/eval")
def eval_results():
    """Read-only: the rows of eval/results.csv (same path eval/evaluate.py writes). [] if missing."""
    rows = _eval_csv_rows()
    secrets = [s for s in (config.GEMINI_API_KEY, config.ACCESS_CODE) if s]
    # Defensive: never echo a configured secret even if one ended up in an error message.
    return [{k: ("[redacted]" if any(x in (v or "") for x in secrets) else v) for k, v in row.items() if k} for row in rows]


class VerifyBody(BaseModel):
    code: str = Field(max_length=MAX_CODE_BYTES)
    access_code: str = Field("", max_length=200)


@app.post("/api/jobs/{job_id}/verify")
def verify(job_id: str, body: VerifyBody, request: Request):
    """Re-run edited code on the same inputs against the stored COBOL reference output."""
    _check_access(body.access_code, request)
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
    name: str = Field(max_length=200)
    decision: str = Field(pattern="^(accept|reject|edit)$")
    code: str | None = Field(None, max_length=MAX_CODE_BYTES)  # replacement source when decision == "edit"
    flagged: bool = False


class ExportBody(BaseModel):
    code: str = Field(max_length=MAX_CODE_BYTES)
    decisions: list[Decision] = Field(max_length=500)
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
        # keep the whole signature, which may span several lines (body starts after it)
        sig = lines[node.lineno - 1:node.body[0].lineno - 1] or [f"def {node.name}(*args, **kwargs):"]
        reason = "rejected in review" if d and d.decision == "reject" else "not accepted in review"
        lines[start:end] = sig + [f'    raise NotImplementedError("{node.name}: {reason}")']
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
