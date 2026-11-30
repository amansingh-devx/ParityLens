"""Control-flow tests with a STUB Gemini client. They check plumbing (validation, backoff, repair
loop bounds, failure states), not translation quality. No metrics come from here.

Run: .venv/bin/python -m pytest backend/tests -q   (or python backend/tests/test_pipeline.py)
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, pipeline  # noqa: E402
from app.gemini_client import Gemini  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
COBOL = (ROOT / "samples/INTCALC.cbl").read_text()
NAIVE = (ROOT / "samples/fixtures/naive_translation.py").read_text()
NORMAL = (ROOT / "samples/normal.dat").read_text()


class HTTPError(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


class Resp:
    def __init__(self, obj):
        self.text = json.dumps(obj)
        self.usage_metadata = type("U", (), {"prompt_token_count": 10, "candidates_token_count": 5,
                                             "thoughts_token_count": 0})()


class StubModels:
    """Replies by stage keyword in the prompt; `script` lets a test inject HTTP errors first."""

    def __init__(self, script=None):
        self.script = list(script or [])
        self.calls = 0

    def generate_content(self, model, contents, config):
        self.calls += 1
        if self.script:
            err = self.script.pop(0)
            if err:
                raise HTTPError(err)
        if contents.startswith("You are a COBOL modernisation analyst"):
            return Resp({"rules": [{"id": "R1", "title": "t", "cobol_lines": [[1, 2]]}]})
        if contents.startswith("Generate extra input records"):
            return Resp({"records": [{"record": "X0000001S+0000100000035020200101030", "targets": "date"}]})
        return Resp({"code": NAIVE, "functions": [{"name": "main", "cobol_lines": [[100, 120]],
                                                   "output_fields": ["interest"]}],
                     "change_summary": "stub: unchanged"})


def gem(script=None):
    stub = type("C", (), {})()
    stub.models = StubModels(script)
    return Gemini(model="stub", client=stub, sleep=lambda s: None), stub.models


def test_validation_errors():
    for name, data, cobol in (("a.cbl", b"", True), ("a.cbl", b"hello world", True),
                              ("a.dat", b"\x00\x01", False), ("a.dat", b"x" * (config.MAX_INPUT_BYTES + 1), False)):
        try:
            (pipeline.validate_cobol if cobol else pipeline.validate_input)(name, data)
        except pipeline.InputError as e:
            print("  rejected as expected:", e)
        else:
            raise AssertionError(f"{name} should be rejected")


def test_repair_loop_is_bounded_and_history_kept():
    g, models = gem()
    res = pipeline.Pipeline(COBOL, {"normal.dat": NORMAL}, gemini=g).run()
    assert res["status"] == "partial", res["status"]
    assert len(res["attempts"]) == config.MAX_REPAIR_ATTEMPTS + 1
    print("  attempts:", [(a["n"], a["kind"], a["parity_pct"]) for a in res["attempts"]])
    print("  flagged functions:", [(f["name"], f["status"], f["needs_review"]) for f in res["functions"]])


def test_backoff_then_success():
    g, models = gem(script=[429, 503])
    res = pipeline.Pipeline(COBOL, {"normal.dat": NORMAL}, gemini=g, max_repairs=0).run()
    assert res["error"] is None and res["usage"]["retries"] == 2
    print("  retries:", res["usage"]["retries"], "status:", res["status"])


def test_retry_limit_gives_clear_failure():
    g, _ = gem(script=[500] * (config.GEMINI_MAX_RETRIES + 1))
    res = pipeline.Pipeline(COBOL, {"normal.dat": NORMAL}, gemini=g).run()
    assert res["status"] == "failed" and res["error"]["stage"] == "understand"
    print("  error:", res["error"]["message"][:90])


def test_non_retryable_fails_fast():
    g, models = gem(script=[400])
    res = pipeline.Pipeline(COBOL, {"normal.dat": NORMAL}, gemini=g).run()
    assert res["status"] == "failed" and models.calls == 1
    print("  error:", res["error"]["message"][:90])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            print(name)
            fn()
    print("all stub tests passed")
