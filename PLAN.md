# ParityLens — build plan

Goal: translate one legacy COBOL batch program to Python with Gemini, then *prove* (only on
tested inputs) that the Python produces the same output records as the compiled COBOL.

## Stages (built and run in this order)
1. **Sample + runner + diff (no AI)** — synthetic `INTCALC.cbl`, `normal.dat`, `edge_cases.dat`;
   `runner.py` compiles with `cobc` and runs COBOL / Python in a subprocess with a timeout;
   `diff.py` compares output record by record. Smoke-tested with a deliberately naive
   hand-written Python fixture (float + `round()`) to show the diff catches real pitfalls.
2. **Gemini pipeline** — understand → translate → edge cases → run both → diff → repair (≤3)
   with bounded exponential backoff on 429/5xx, attempt history, risk flags.
3. **Eval** — `eval/baseline.py` (single-shot, no checks) vs ParityLens, `eval/evaluate.py`
   appends every run to `eval/results.csv`. `make eval`.
4. **Frontend** — React + Vite: upload/select, side-by-side COBOL ↔ Python with line
   highlighting, evidence panel, attempt history, Accept/Edit/Reject, export accepted only.
5. **Docs + Docker** — README, Dockerfile (GnuCOBOL + Python), docker-compose.

## Folder structure
```
samples/            INTCALC.cbl, normal.dat, edge_cases.dat, make_samples.py, fixtures/
backend/app/        config, runner, diff, gemini_client, prompts, pipeline, risk, main (FastAPI)
backend/tests/      stage-1 smoke test
eval/               baseline.py, evaluate.py, results.csv (generated)
frontend/           React + Vite UI
Dockerfile, docker-compose.yml, Makefile, .env.example, .gitignore, README.md
```

## Ground rules
- Generated code is a proposal; parity holds only for tested inputs.
- No numbers are written by hand: every metric comes from a real run.
- GEMINI_API_KEY lives in `.env`, server-side only; the Python under test runs with a stripped
  environment so it cannot read the key.
