"""Control-flow tests with a STUB Gemini client. They check plumbing (validation, backoff, repair
loop bounds, failure states), not translation quality. No metrics come from here.

Run: .venv/bin/python -m pytest backend/tests -q   (or python backend/tests/test_pipeline.py)
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, pipeline  # noqa: E402
from app.gemini_client import Gemini, GeminiFailure, Usage, reset_cooldowns  # noqa: E402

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

    def __init__(self, script=None, by_model=None):
        self.script = list(script or [])
        self.by_model = {k: list(v) for k, v in (by_model or {}).items()}
        self.calls, self.seen = 0, []

    def generate_content(self, model, contents, config):
        self.calls += 1
        self.seen.append(model)
        per_model = self.by_model.get(model)
        if per_model:
            err = per_model.pop(0)
            if err:
                raise HTTPError(err)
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


def gem(script=None, chain=None, by_model=None):
    reset_cooldowns()
    stub = type("C", (), {})()
    stub.models = StubModels(script, by_model)
    if chain:
        return Gemini(model=chain[0], fallbacks=chain[1:], client=stub, sleep=lambda s: None), stub.models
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
    # the stub never improves, so the run stops after two flat repairs instead of using all of them
    assert len(res["attempts"]) == min(config.MAX_REPAIR_ATTEMPTS + 1, 3)
    assert any(e["message"].startswith("Repair limit: two repairs in a row") for e in res["events"]), res["events"]
    print("  attempts:", [(a["n"], a["kind"], a["parity_pct"]) for a in res["attempts"]])
    print("  flagged functions:", [(f["name"], f["status"], f["needs_review"]) for f in res["functions"]])


def test_parallel_stages_share_one_client():
    """Regression: parallel stages each built a client; replaced ones were closed mid-call."""
    import threading
    from app import gemini_client
    old = config.GEMINI_API_KEY
    config.GEMINI_API_KEY = "test-key-not-real"
    try:
        g = Gemini(model="stub")
        seen, barrier = [], threading.Barrier(8)

        def grab():
            barrier.wait()
            seen.append(id(g.client))
        ts = [threading.Thread(target=grab) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert len(set(seen)) == 1, seen
    finally:
        config.GEMINI_API_KEY = old
    assert gemini_client._classify(RuntimeError("Cannot send a request, as the client has been closed.")) == "retry"


def test_backoff_then_success():
    g, models = gem(script=[503, 503])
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


def test_fallback_quota_then_unavailable_then_ok():
    g, m = gem(chain=["a", "b", "c"], by_model={"a": [429], "b": [404]})
    u = Usage()
    g.generate_json("You are a COBOL modernisation analyst", "understand", u)
    assert m.seen == ["a", "b", "c"] and u.models_used == ["c"] and u.fallbacks == 2, (m.seen, u.as_dict())
    print("  tried:", m.seen, "| answered:", u.models_used)
    g.generate_json("You are a COBOL modernisation analyst", "understand", u)  # a, b now cooling down
    assert m.seen[-1] == "c" and m.seen.count("a") == 1
    print("  next call skipped cooled-down models:", m.seen[3:])


def test_short_rate_limit_waits_on_same_model():
    """A per-minute 429 with a short retryDelay is waited out once instead of falling back to lite."""
    class RateLimited(Exception):
        code = 429

    slept = []
    reset_cooldowns()
    stub = type("C", (), {})()
    stub.models = StubModels()
    errors = [RateLimited("429 RESOURCE_EXHAUSTED {'retryDelay': '7s'}"), RateLimited("429 again, retry in 50s")]

    def flaky(model, contents, config, _orig=stub.models.generate_content):
        if model == "main" and errors:
            stub.models.seen.append(model)
            raise errors.pop(0)
        return _orig(model, contents, config)
    stub.models.generate_content = flaky
    g = Gemini(model="main", fallbacks=["lite"], client=stub, sleep=slept.append)
    u = Usage()
    g.generate_json("You are a COBOL modernisation analyst", "understand", u)
    assert u.models_used == ["lite"] and stub.models.seen == ["main", "main", "lite"], stub.models.seen
    assert len(slept) == 1 and 7 < slept[0] < 9, slept  # waited once; the 50 s delay was not waited
    errors.append(RateLimited("429 {'retryDelay': '3s'}"))
    reset_cooldowns()
    g.generate_json("You are a COBOL modernisation analyst", "understand", u)
    assert u.models_used == ["lite", "main"], u.models_used


def test_transient_error_retries_same_model_first():
    g, m = gem(chain=["a", "b"], by_model={"a": [503]})
    u = Usage()
    g.generate_json("You are a COBOL modernisation analyst", "understand", u)
    assert m.seen == ["a", "a"] and u.models_used == ["a"], m.seen
    print("  tried:", m.seen)


def test_all_models_exhausted_is_clear_failure():
    g, m = gem(chain=["a", "b", "c"], by_model={"a": [429], "b": [429], "c": [429]})
    try:
        g.generate_json("x", "translate", Usage())
    except GeminiFailure as e:
        assert "All 3" in e.message, e.message
        print("  error:", e.message)
    else:
        raise AssertionError("should fail")


def test_bad_key_does_not_fall_back():
    g, m = gem(chain=["a", "b"], by_model={"a": [403]})
    try:
        g.generate_json("x", "translate", Usage())
    except GeminiFailure as e:
        assert m.seen == ["a"], m.seen
        print("  error:", e.message[:80])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            print(name)
            fn()
    print("all stub tests passed")
