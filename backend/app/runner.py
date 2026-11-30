"""Compile/run the original COBOL and the Python translation on identical input.

Isolation is deliberately simple: each run gets a fresh temp dir, a timeout, CPU/file-size
rlimits and a stripped environment (so generated code cannot read GEMINI_API_KEY). This is
NOT a security sandbox on its own; run the whole service in the provided Docker container.
"""
import hashlib
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config


class RunnerError(Exception):
    pass


@dataclass
class RunResult:
    lines: list[str] = field(default_factory=list)
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.timed_out and self.returncode == 0


def _safe_env(extra: dict | None = None) -> dict:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "HOME": "/tmp"}
    env.update(extra or {})
    return env


def _limits(timeout: int):
    def apply():
        for res, val in ((resource.RLIMIT_CPU, timeout + 1),
                         (resource.RLIMIT_FSIZE, 20 * 1024 * 1024)):
            try:
                resource.setrlimit(res, (val, val))
            except (ValueError, OSError):
                pass
    return apply


def _read_output(path: Path) -> list[str]:
    """Read a line-sequential file. Trailing spaces are dropped: GnuCOBOL strips them on write."""
    if not path.exists():
        return []
    return [ln.rstrip(" ") for ln in path.read_text(encoding="latin-1").splitlines()]


def _run(cmd: list[str], cwd: Path, env: dict, timeout: int, out_path: Path) -> RunResult:
    start = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                           timeout=timeout, preexec_fn=_limits(timeout))
        res = RunResult(returncode=p.returncode, stdout=p.stdout[-4000:], stderr=p.stderr[-4000:])
    except subprocess.TimeoutExpired:
        res = RunResult(timed_out=True, stderr=f"timed out after {timeout}s")
    res.seconds = round(time.perf_counter() - start, 3)
    res.lines = _read_output(out_path)
    return res


def compile_cobol(source: str) -> Path:
    """Compile with cobc (cached by source hash). Raises RunnerError with compiler output."""
    if not shutil.which("cobc"):
        raise RunnerError("cobc (GnuCOBOL) not found on PATH. Use the Docker image or install GnuCOBOL.")
    digest = hashlib.sha256(source.encode()).hexdigest()[:16]
    build = config.WORK_DIR / "cobol" / digest
    exe = build / "prog"
    if exe.exists():
        return exe
    build.mkdir(parents=True, exist_ok=True)
    (build / "prog.cbl").write_text(source)
    p = subprocess.run(["cobc", "-x", "-o", str(exe), "prog.cbl"], cwd=build,
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        shutil.rmtree(build, ignore_errors=True)
        raise RunnerError("COBOL compile failed:\n" + (p.stderr or p.stdout)[-3000:])
    return exe


def run_cobol(exe: Path, input_path: Path, timeout: int | None = None) -> RunResult:
    timeout = timeout or config.RUN_TIMEOUT_SECONDS
    with tempfile.TemporaryDirectory(prefix="pl-cob-") as tmp:
        tmp = Path(tmp)
        shutil.copy(input_path, tmp / "input.dat")
        env = _safe_env({"DD_CUSTIN": str(tmp / "input.dat"), "DD_RPTOUT": str(tmp / "output.dat")})
        return _run([str(exe)], tmp, env, timeout, tmp / "output.dat")


def run_python(code: str, input_path: Path, timeout: int | None = None) -> RunResult:
    """Contract for translations: `python prog.py <input_path> <output_path>`."""
    timeout = timeout or config.RUN_TIMEOUT_SECONDS
    with tempfile.TemporaryDirectory(prefix="pl-py-") as tmp:
        tmp = Path(tmp)
        (tmp / "prog.py").write_text(code)
        shutil.copy(input_path, tmp / "input.dat")
        cmd = [sys.executable, "-I", "prog.py", "input.dat", "output.dat"]
        return _run(cmd, tmp, _safe_env(), timeout, tmp / "output.dat")
