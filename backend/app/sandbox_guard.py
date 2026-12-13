"""Runs a generated Python translation under a Python audit hook.

Usage: python -I -S sandbox_guard.py prog.py <input> <output>

The hook is installed before any generated code runs and cannot be removed from Python. It
refuses network access, starting processes, ctypes/native loading and any file access outside
the current (per-run temp) directory, except reading the Python standard library.

Audit hooks are defence in depth against a buggy or prompt-injected translation, not a hard
security boundary: the service must still run inside the container as an unprivileged user.
"""
import os
import sys

ROOT = os.path.realpath(os.getcwd())
READ_ONLY = tuple(sorted({os.path.realpath(p) for p in (
    sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix, os.path.dirname(os.__file__))}))

BLOCKED_PREFIXES = ("socket.", "subprocess.", "ctypes.", "os.exec", "os.spawn", "os.posix_spawn",
                    "os.fork", "os.system", "os.kill", "os.putenv", "os.unsetenv", "pty.", "webbrowser.",
                    "urllib.", "http.", "ftplib.", "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.")
BLOCKED_IMPORTS = {"ctypes", "_ctypes", "_posixsubprocess", "socket", "_socket", "ssl", "_ssl",
                   "multiprocessing", "_multiprocessing", "mmap", "resource", "pty", "fcntl"}
PATH_EVENTS = {"os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.chmod", "os.chown", "os.link",
               "os.symlink", "os.truncate", "os.utime", "os.listdir", "os.scandir", "os.chdir",
               "shutil.rmtree", "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.move",
               "shutil.chown", "glob.glob", "tempfile.mkstemp", "tempfile.mkdtemp"}
READ_EVENTS = {"os.listdir", "os.scandir", "glob.glob"}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _inside(path, roots) -> bool:
    p = os.path.realpath(os.path.join(ROOT, os.fsdecode(path)))
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def _deny(event, detail=""):
    raise PermissionError(f"ParityLens sandbox: '{event}' is not allowed for translated code{detail}")


def _hook(event, args):
    if event == "import":
        top = (args[0] or "").split(".")[0]
        if top in BLOCKED_IMPORTS:
            _deny(event, f" (module {args[0]})")
        return
    if event.startswith(BLOCKED_PREFIXES):
        _deny(event)
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if path is None or isinstance(path, int):
            return
        if isinstance(flags, int):
            writing = bool(flags & WRITE_FLAGS)
        else:
            writing = any(c in (mode or "r") for c in "wax+")
        if _inside(path, (ROOT,)) or (not writing and _inside(path, READ_ONLY)):
            return
        _deny(event, f" ({os.fsdecode(path)})")
    if event in PATH_EVENTS:
        # the import system lists stdlib directories; reading those is fine, changing them is not
        roots = (ROOT,) + READ_ONLY if event in READ_EVENTS else (ROOT,)
        for a in args:
            if isinstance(a, (str, bytes, os.PathLike)) and not _inside(a, roots):
                _deny(event, f" ({os.fsdecode(a)})")


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: sandbox_guard.py prog.py [args...]")
    prog = sys.argv[1]
    import runpy  # imported before the hook so its own setup is not affected
    sys.argv = sys.argv[1:]
    sys.addaudithook(_hook)
    runpy.run_path(prog, run_name="__main__")


if __name__ == "__main__":
    main()
