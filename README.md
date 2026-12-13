# ParityLens

**▶ Demo video (4 min):** https://youtu.be/KeWfBZoWGYA · **Live prototype:** https://paritylens.onrender.com
*(saved runs open for everyone; live runs need an access code)*

CODERED'26 · Niveus Solutions · PS 01 (Legacy batch translation) · Team Ledger Lock

Gemini translates a legacy COBOL batch program to Python, and ParityLens then **checks behavioural
parity with executable tests**: the original is compiled with GnuCOBOL, both programs run on
identical input, and their output is compared record by record.

> **Generated code is a proposal. Parity holds only for tested inputs.** A green result means
> "identical output on these records", never "certified equivalent".

- **User:** a modernisation engineer.
- **Bottleneck:** proving that a translated batch program matches the original.
- **Outcome metrics:** % identical output records, and time to parity.

## Setup

### Docker (recommended: includes GnuCOBOL 3.2)
```bash
cp .env.example .env
```
Add your `GEMINI_API_KEY` to `.env`, then:
```bash
docker compose up --build
```
Open http://localhost:8000.

### Local
Needs Python 3.11+, Node 18+ and GnuCOBOL 3.2 (`brew install gnucobol` or `apt install gnucobol3`).
```bash
make setup
```
```bash
make frontend
```
```bash
make dev
```
`make dev` serves the API and the built UI on :8000. For hot reload, also run `npm run dev` in `frontend/` (port 5173, which proxies `/api`).

### Useful targets
| Command | What it does | Needs key |
|---|---|---|
| `make stage1` | COBOL vs a naive hand-written fixture (no AI): shows the harness catching pitfalls | no |
| `make test` | Pipeline control-flow tests with a **stub** Gemini client (backoff, repair bound, failures) | no |
| `make run` | Full pipeline from the CLI on the sample, writes `.work/last_result.json` | yes |
| `make eval` | Baseline vs ParityLens, appends to `eval/results.csv` | yes |

## The legacy sample
`samples/INTCALC.cbl` is a ~300-line interest and fee batch **we wrote ourselves for this project (MIT licence, synthetic data)**.
It includes ROUNDED arithmetic, implied decimals, COMP-3, a date field, negative amounts,
ON SIZE ERROR, and a bad-record path driven by file status. See [samples/README.md](samples/README.md).

## Pipeline and where Gemini is used
All Gemini calls use **`GEMINI_MODEL`** (default `gemini-3.8-flash`, the model that answered reliably in live runs). If it is out of quota or unavailable, they fall back through **`GEMINI_FALLBACK_MODELS`** in order (default: `gemini-3.7-flash`, `gemini-3.6-flash`, `gemini-3.5-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-2.5-flash-lite`). Both are set in `.env`, with no code edits. Every result and every `results.csv` row records the models that actually answered, so a fallback is never hidden; the UI flags it in red. Note that lite models are weaker, so parity may drop when they answer. A per-minute 429 on a model first waits the delay Gemini asks for (up to `GEMINI_RATE_WAIT_SECONDS`, default 30) and retries that model once before falling back, so a brief rate limit does not hand a stage to a lite model.

| Step | Gemini? | What happens |
|---|---|---|
| 1. Validate | no | Rejects empty, oversized, binary or non-COBOL uploads, and programs that `CALL` other programs, use `COPY`/`REPLACE`, `EXEC SQL/CICS` or compiler directives (they would reach outside the run); compiles with `cobc` before any token is spent |
| 1b. Reference run | no | Runs the COBOL on your inputs **before any Gemini call**. The input is given the ways batch programs expect it: through the `ASSIGN` names (`DD_name` env), under the program's default file name (e.g. `VALUE "accounts.dat"`), and as argument 1 (output path as argument 2) if the program reads `ARGUMENT-VALUE`. If it writes no records, the run fails in seconds with the program's own console message instead of comparing 0/0 records |
| 2. Understand | **yes** (`GEMINI_MODEL`) | Business rules as JSON, each citing COBOL line numbers |
| 3. Translate | **yes** (`GEMINI_MODEL`) | Python using `Decimal` + explicit `ROUND_HALF_UP`/`ROUND_DOWN`; JSON with code and a function → COBOL lines / output fields map |
| 4. Edge cases | **yes** (`GEMINI_MODEL`) | Runs **in parallel with Translate**. Extra records targeting rounding, sign, overflow, dates and bad records. COBOL is the oracle, so no expected values come from the model |
| 5. Run | no | COBOL binary and Python in a temp dir with a timeout, CPU/memory/file-size rlimits, a stripped env and their own process group. Python runs under an audit-hook guard (`sandbox_guard.py`): no network, subprocesses, ctypes or files outside the temp dir |
| 6. Compare | no | Byte-for-byte per record. Field columns are read from the program's own output records (the 01 levels it `WRITE`s, sized from their PICs), so differing fields are named for any program, not only the sample |
| 7. Repair | **yes** (`GEMINI_MODEL`) | Failing records + diff sent back; **at most 3 repairs** (`MAX_REPAIR_ATTEMPTS`). Each repair starts from the best attempt so far, so a regression is not built on. Every attempt is stored with its code, diff and parity |
| 8. Retries + fallback | n/a | Transient errors (5xx, timeouts) are retried on the same model with exponential backoff, at most `GEMINI_MAX_RETRIES` times. Quota exhaustion (429), an unavailable model (404) or persistent 5xx moves to the next model in `GEMINI_FALLBACK_MODELS`, and the failed model is skipped for a cooldown. An invalid key or bad request (400/401/403) fails at once, since no other model would help. When every model fails, the run ends in a clear `failed` state listing each model's error |
| 9. Risk flags | no | A function is flagged "needs human review" if it is implicated in a diff, handles money, rounding, dates or errors, or has no attributed check (unverified) |

The UI shows COBOL and Python side by side; clicking a Python function highlights its COBOL lines.
It also has a per-function evidence panel (what the check proves and where uncertainty remains),
the attempt history with code diffs, and Accept / Edit / Reject per function. "Edit" can re-run
parity on the edited program. Export includes only accepted or edited functions; the others
become stubs that raise. Exporting anything flagged or edited requires explicit confirmation,
enforced in both the UI and the API.

## Evaluation
```bash
make eval
```
For several runs per method:
```bash
make eval RUNS=3
```
- `eval/baseline.py`: one Gemini call, "translate this COBOL to Python", with the same model, module and inputs, and no checks or repair. The prompt adds only the command-line contract, so the result can be run at all.
- `eval/evaluate.py`: runs both methods and scores each final program **the same way**, on `normal.dat` + `edge_cases.dat` against the compiled COBOL. ParityLens's own Gemini edge cases are not used for scoring.
- Every run is **appended** to `eval/results.csv`, failures included. Columns: run id, method, model, status, identical records, total records, parity %, attempts, wall time, input/output tokens, estimated cost, manual fixes needed, and error. Code and raw results for each run go to `eval/runs/<run_id>/`.
- `manual_fixes_needed` cannot be measured automatically, so it is left blank for a reviewer to fill in.
- The estimated cost uses `GEMINI_PRICE_IN_PER_M` / `GEMINI_PRICE_OUT_PER_M` from `.env`. Thinking tokens are counted as output. Check current pricing before quoting figures.

No results are included in this repo until `make eval` is run with a real key.


## Deploy on Render
The repo includes a `render.yaml` Blueprint (Docker, free plan).
1. In Render: **New → Blueprint**, then pick this repo.
2. When asked, set **`GEMINI_API_KEY`** and **`ACCESS_CODE`** in the Render dashboard. They are never committed.
3. Deploy. The first build compiles GnuCOBOL from source and takes several minutes.

On the public site, **saved runs** (real runs committed in `demo_runs/`) open for everyone without calling Gemini.
**Live runs** spend Gemini credit and execute generated code, so they require the access code.
Free Render instances sleep when idle; the first request after that is slow.

## Known limitations
- **One small module, synthetic input.** Results say nothing about large or real codebases.
- **Simplified file I/O.** LINE SEQUENTIAL text files only; no VSAM, no indexed files, no binary COMP-3 on disk, no JCL.
- **Parity only on tested inputs.** Untested paths can still differ.
- **Positional comparison.** Output record *N* is compared with output record *N*. One missing or extra record shifts everything after it, which is reported honestly but makes the diff noisy.
- **Function attribution is model-declared.** Which output fields a function affects comes from Gemini's mapping, not from tracing.
- **Runner isolation is layered, not a hardened sandbox.** Temp dir, timeout with process-group kill, CPU/memory/file-size rlimits, a stripped environment, a non-root user in Docker, and an audit-hook guard on the Python side. Audit hooks are defence in depth; a determined attacker with the access code could look for a bypass. For untrusted users, run each job in a separate container (gVisor / Cloud Run jobs) with no network.
- **One input file, one report file.** Programs that read several input files or write several reports get the test input on every INPUT file and are compared on the first report only.
- **GnuCOBOL version matters.** Reference output comes from GnuCOBOL 3.2; other versions (e.g. 3.1) differ on over-long records.
- **The Docker image was not built locally** (no Docker on the development machine). Its first real build is on Render.

## Security
- `GEMINI_API_KEY` is read from `.env` by the backend only. `.env` is git- and docker-ignored, no endpoint returns the key, and translated code runs with an environment that does not contain it.
- Live runs, re-verify and anything that executes code need `ACCESS_CODE`. Wrong codes are rate limited (10 per client and 100 overall per 10 minutes), at most `MAX_RUNNING_JOBS` (2) live runs run at once, uploads are read only up to their size limit, and responses carry CSP / nosniff / frame-deny headers.
- **A Gemini key was committed in early history** (since removed from the tree). Rotating it in Google AI Studio is the fix; rewriting history alone does not revoke it.
- **Only the synthetic sample is sent to Gemini.** Do not upload confidential or proprietary code unless your Gemini terms (e.g. an enterprise / Vertex AI agreement) allow it.

## Layout
```
samples/        INTCALC.cbl, normal.dat, edge_cases.dat, make_samples.py, fixtures/, LICENSE
backend/app/    config, runner, sandbox_guard, cobol_io, diff, gemini_client, prompts, pipeline, main (FastAPI)
backend/scripts parity_check.py (stage 1), run_pipeline.py (CLI)
backend/tests/  stub-client control-flow tests; harness tests (need cobc, no key)
eval/           baseline.py, evaluate.py, results.csv (created by runs)
frontend/       React + Vite UI
```
