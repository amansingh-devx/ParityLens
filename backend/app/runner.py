"""Compile/run the original COBOL and the Python translation on identical input.

Isolation, in layers (none of them is a full sandbox on its own; also run the service in the
provided Docker container as an unprivileged user):
- each run gets a fresh temp dir, a stripped environment (no GEMINI_API_KEY / ACCESS_CODE),
  CPU, memory and file-size rlimits, its own process group (killed whole on timeout) and
  stdout/stderr written to size-limited files rather than unbounded pipes;
- generated Python runs under an audit-hook guard (sandbox_guard.py) that refuses network
  access, subprocesses, ctypes and file access outside the run's temp dir;
- COBOL sources that CALL external programs, use COPY or EXEC are refused before compiling
  (see cobol_io.analyse / pipeline.validate_cobol).
"""
import hashlib
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config

GUARD = Path(__file__).with_name("sandbox_guard.py")
MEMORY_LIMIT = int(os.getenv("RUN_MEMORY_BYTES", str(1024 * 1024 * 1024)))
_RESERVED_ENV = {"PATH", "HOME", "LANG", "LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH"}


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
                         (resource.RLIMIT_FSIZE, 20 * 1024 * 1024),
                         (resource.RLIMIT_AS, MEMORY_LIMIT),
                         (resource.RLIMIT_CORE, 0)):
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


def _tail(path: Path, limit: int = 4000) -> str:
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - limit))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _run(cmd: list[str], cwd: Path, env: dict, timeout: int, out_paths: list[Path]) -> RunResult:
    """Run in its own session; on timeout kill the whole process group, not just the child."""
    start = time.perf_counter()
    logs = Path(tempfile.mkdtemp(prefix="pl-log-"))  # outside cwd: the program cannot rewrite them
    try:
        with (logs / "out").open("wb") as fo, (logs / "err").open("wb") as fe:
            p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=fo, stderr=fe,
                                 start_new_session=True, preexec_fn=_limits(timeout))
            try:
                p.wait(timeout=timeout)
                res = RunResult(returncode=p.returncode)
            except subprocess.TimeoutExpired:
                res = RunResult(timed_out=True)
            finally:
                try:
                    os.killpg(p.pid, signal.SIGKILL)  # also reaps anything it left running
                except (ProcessLookupError, PermissionError):
                    pass
                p.wait()
        res.stdout, res.stderr = _tail(logs / "out"), _tail(logs / "err")
        if res.timed_out:
            res.stderr = (res.stderr + f"\ntimed out after {timeout}s").strip()
    finally:
        shutil.rmtree(logs, ignore_errors=True)
    res.seconds = round(time.perf_counter() - start, 3)
    out = next((p for p in out_paths if p.exists()), out_paths[0])
    res.lines = _read_output(out)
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


_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def _wire_files(tmp: Path, facts) -> tuple[dict, list[Path]]:
    """Make the test input reachable however the program names its files.

    GnuCOBOL resolves an ASSIGN name through the environment (DD_name, dd_name, name) and
    otherwise uses it as a path relative to the working directory. A data-name ASSIGN (e.g.
    WS-IN-NAME VALUE "accounts.dat") uses the variable's runtime value. So for every file the
    program opens for INPUT we set those variables to input.dat and also place a copy under its
    default name; OUTPUT files point at output.dat, with their default names as fall-backs.
    """
    inp, out = tmp / "input.dat", tmp / "output.dat"
    env, outputs = {}, [out]
    # Historical default for the bundled sample, kept so older callers behave the same.
    env.update({"DD_CUSTIN": str(inp), "DD_RPTOUT": str(out)})
    for f in (facts.files if facts else []):
        target = inp if f.mode == "INPUT" else out if f.mode in ("OUTPUT", "EXTEND") else None
        if target is None:
            continue
        for n in filter(None, {f.assign if f.literal else None, f.default}):
            if _SAFE_NAME.match(n) and n not in _RESERVED_ENV:
                env[f"DD_{n}"] = env[f"dd_{n}"] = str(target)
                if "." not in n:
                    env[n] = str(target)
        if f.default and _SAFE_NAME.match(f.default) and f.default not in ("input.dat", "output.dat"):
            if f.mode == "INPUT":
                shutil.copy(inp, tmp / f.default)
            else:
                outputs.append(tmp / f.default)
    return env, outputs


def run_cobol(exe: Path, input_path: Path, timeout: int | None = None, facts=None) -> RunResult:
    """Run the compiled original on one input file.

    The input is passed the ways batch programs commonly receive it: as argument 1 (output path
    as argument 2) when the program reads ARGUMENT-VALUE, and through its ASSIGN names."""
    timeout = timeout or config.RUN_TIMEOUT_SECONDS
    with tempfile.TemporaryDirectory(prefix="pl-cob-") as tmp:
        tmp = Path(tmp)
        shutil.copy(input_path, tmp / "input.dat")
        extra, outputs = _wire_files(tmp, facts)
        cmd = [str(exe)] + (["input.dat", "output.dat"] if facts and facts.uses_arguments else [])
        return _run(cmd, tmp, _safe_env(extra), timeout, outputs)


def run_python(code: str, input_path: Path, timeout: int | None = None) -> RunResult:
    """Contract for translations: `python prog.py <input_path> <output_path>`.

    Runs under sandbox_guard.py: no network, no subprocesses, no files outside the temp dir."""
    timeout = timeout or config.RUN_TIMEOUT_SECONDS
    with tempfile.TemporaryDirectory(prefix="pl-py-") as tmp:
        tmp = Path(tmp)
        (tmp / "prog.py").write_text(code)
        shutil.copy(input_path, tmp / "input.dat")
        cmd = [sys.executable, "-I", "-S", "-B", str(GUARD), "prog.py", "input.dat", "output.dat"]
        return _run(cmd, tmp, _safe_env(), timeout, [tmp / "output.dat"])
