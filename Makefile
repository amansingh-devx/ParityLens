PY ?= $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)
RUNS ?= 1

.PHONY: setup samples stage1 test run eval frontend dev docker-eval

setup:            ## local install (needs GnuCOBOL's cobc on PATH)
	python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
	cd frontend && npm install

samples:          ## regenerate the fixed-width input files
	$(PY) samples/make_samples.py

stage1:           ## no-AI harness check: COBOL vs the naive fixture translation
	-$(PY) backend/scripts/parity_check.py samples/INTCALC.cbl samples/fixtures/naive_translation.py samples/normal.dat samples/edge_cases.dat

test:             ## control-flow tests with a stub Gemini client
	$(PY) backend/tests/test_pipeline.py

run:              ## full pipeline from the CLI (needs GEMINI_API_KEY)
	$(PY) backend/scripts/run_pipeline.py samples/INTCALC.cbl samples/normal.dat samples/edge_cases.dat

eval:             ## baseline vs ParityLens, appends to eval/results.csv (needs GEMINI_API_KEY)
	$(PY) eval/evaluate.py --runs $(RUNS)

frontend:
	cd frontend && npm run build

dev:              ## API on :8000 (serves frontend/dist if built); run `npm run dev` in frontend for HMR
	cd backend && ../$(PY) -m uvicorn app.main:app --reload --port 8000

docker-eval:
	docker compose run --rm paritylens make eval RUNS=$(RUNS)
