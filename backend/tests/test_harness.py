"""Harness tests that need GnuCOBOL (cobc) but no Gemini key: file wiring, output layouts,
the fail-fast path, the COBOL safety check and the Python sandbox. Skipped when cobc is missing."""
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import cobol_io, diff, pipeline, runner  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
INTCALC = (ROOT / "samples/INTCALC.cbl").read_text()
needs_cobc = pytest.mark.skipif(not shutil.which("cobc"), reason="GnuCOBOL (cobc) not installed")

# A program that takes its files from the command line (ARGUMENT-VALUE) with VALUE defaults,
# which the original harness could not feed: it ran with no arguments and got 0 records.
ARGV_PROG = """       IDENTIFICATION DIVISION.
       PROGRAM-ID. ARGPROG.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT IN-FILE ASSIGN TO WS-IN-NAME
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT OUT-FILE ASSIGN TO WS-OUT-NAME
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD  IN-FILE.
       01  IN-REC              PIC X(10).
       FD  OUT-FILE.
       01  OUT-LINE            PIC X(40).
       WORKING-STORAGE SECTION.
       01  WS-IN-NAME          PIC X(100) VALUE "accounts.dat".
       01  WS-OUT-NAME         PIC X(100) VALUE "report.txt".
       01  WS-ARGC             PIC 9(2).
       01  WS-EOF              PIC X VALUE "N".
       01  WS-N                PIC 9(5) VALUE 0.
       01  OUT-REC.
           05 OUT-ID           PIC X(10).
           05 FILLER           PIC X VALUE SPACE.
           05 OUT-AMT          PIC -9(5).99.
       01  SUM-LINE.
           05 FILLER           PIC X(6) VALUE "COUNT ".
           05 SUM-N            PIC Z(4)9.
       PROCEDURE DIVISION.
           ACCEPT WS-ARGC FROM ARGUMENT-NUMBER
           IF WS-ARGC >= 1 ACCEPT WS-IN-NAME FROM ARGUMENT-VALUE END-IF
           IF WS-ARGC >= 2 ACCEPT WS-OUT-NAME FROM ARGUMENT-VALUE END-IF
           OPEN INPUT IN-FILE
           OPEN OUTPUT OUT-FILE
           PERFORM UNTIL WS-EOF = "Y"
               READ IN-FILE AT END MOVE "Y" TO WS-EOF
               NOT AT END
                   ADD 1 TO WS-N
                   MOVE IN-REC TO OUT-ID
                   MOVE -12.5 TO OUT-AMT
                   WRITE OUT-LINE FROM OUT-REC
               END-READ
           END-PERFORM
           MOVE WS-N TO SUM-N
           WRITE OUT-LINE FROM SUM-LINE
           CLOSE IN-FILE OUT-FILE
           STOP RUN.
"""


def _tmpfile(text: str) -> Path:
    d = Path(tempfile.mkdtemp())
    (d / "in.dat").write_text(text)
    return d / "in.dat"


def test_analyse_reads_files_and_layouts():
    f = cobol_io.analyse(ARGV_PROG)
    assert f.program_id == "ARGPROG" and f.uses_arguments
    assert [(x.select, x.mode, x.default) for x in f.files] == [("IN-FILE", "INPUT", "accounts.dat"),
                                                                ("OUT-FILE", "OUTPUT", "report.txt")]
    rec = {r["name"]: r for r in f.records}
    assert [(x["name"], x["start"], x["end"]) for x in rec["out_rec"]["fields"]] == [("out_id", 0, 10), ("out_amt", 11, 20)]
    assert rec["sum_line"]["literals"] == [{"start": 0, "text": "COUNT "}]


def test_pic_sizes():
    for pic, n in (("X(8)", 8), ("-9(7).99", 11), ("Z(4)9", 5), ("S9(7)V99", 9), ("9(2)V9(3)", 5), ("-(8)9.99", 12)):
        assert cobol_io.pic_size(pic) == n, pic


@needs_cobc
def test_argument_program_gets_its_input():
    exe = runner.compile_cobol(ARGV_PROG)
    res = runner.run_cobol(exe, _tmpfile("AAAA\nBBBB\n"), facts=cobol_io.analyse(ARGV_PROG))
    assert res.lines == ["AAAA       -00012.50", "BBBB       -00012.50", "COUNT     2"], res.lines


@needs_cobc
def test_intcalc_still_wired_through_dd_names():
    exe = runner.compile_cobol(INTCALC)
    res = runner.run_cobol(exe, ROOT / "samples/normal.dat", facts=cobol_io.analyse(INTCALC))
    assert res.ok and len(res.lines) > 1 and res.lines[-1].startswith("TRAILER")


def test_layout_picks_record_by_literals():
    lay = diff.layout_for(ARGV_PROG)
    rep = diff.compare(["AAAA       -00012.50", "COUNT     2"], ["AAAA       -00012.51", "COUNT     3"], lay)
    assert [r["fields"] for r in rep["differing"]] == [["out_amt"], ["sum_n"]]
    assert diff.layout_for(INTCALC)["kind"] == "legacy"


@needs_cobc
def test_no_output_fails_fast_without_gemini():
    broken = ARGV_PROG.replace('VALUE "accounts.dat"', 'VALUE "../x/missing.dat"').replace(
        "           ACCEPT WS-ARGC FROM ARGUMENT-NUMBER\n", "").replace(
        "           IF WS-ARGC >= 1 ACCEPT WS-IN-NAME FROM ARGUMENT-VALUE END-IF\n", "")

    class NoGemini:
        model, models = "none", ["none"]

        def generate_json(self, *a, **k):
            raise AssertionError("Gemini must not be called when COBOL writes nothing")
    res = pipeline.Pipeline(broken, {"in.dat": "AAAA\n"}, gemini=NoGemini()).run()
    assert res["status"] == "failed" and res["error"]["stage"] == "runner"
    assert "wrote no output records" in res["error"]["message"]


def test_unsafe_cobol_is_refused():
    for stmt in ('CALL "SYSTEM" USING "id"', "COPY CUSTREC.", "EXEC SQL SELECT 1 END-EXEC"):
        src = ARGV_PROG.replace("           OPEN INPUT IN-FILE\n", f"           {stmt}\n           OPEN INPUT IN-FILE\n")
        with pytest.raises(pipeline.InputError):
            pipeline.validate_cobol("x.cbl", src.encode())
    pipeline.validate_cobol("x.cbl", ARGV_PROG.replace("WS-N ", "WS-COPY-CALL-N ").encode())  # names are fine


def test_python_sandbox_blocks_escape_and_allows_normal_code():
    inp = _tmpfile("x\n")
    ok = runner.run_python("import sys, decimal, re, json, datetime, collections\n"
                           "open(sys.argv[2], 'w').write(open(sys.argv[1]).read().upper())\n", inp)
    assert ok.ok and ok.lines == ["X"], ok.stderr
    for bad in ("open('/etc/passwd').read()", "import socket", "import os; os.system('id')",
                "import subprocess", "import ctypes", "open('/tmp/pl-escape', 'w')"):
        res = runner.run_python(bad + "\n", inp)
        assert res.returncode != 0 and "sandbox" in res.stderr, (bad, res.stderr[-300:])


def test_timeout_kills_process_group():
    res = runner.run_python("while True:\n    pass\n", _tmpfile("x\n"), timeout=1)
    assert res.timed_out and not res.ok


def test_input_width_counts_separate_sign():
    assert cobol_io.analyse(ARGV_PROG).input_width == 10
    assert cobol_io.analyse(INTCALC).input_width == 35  # SIGN LEADING SEPARATE adds one character


@needs_cobc
def test_bad_edge_records_are_dropped_before_scoring():
    """Seen live: one over-long Gemini record gave READ ERROR, STATUS 06, rc=12 and a cut-short
    reference that was then scored. Such records are now dropped, each one is test-run on its own,
    and the edge file is only scored when the COBOL run on it ends normally."""
    prog = ARGV_PROG.replace("                   ADD 1 TO WS-N\n",
                             "                   IF IN-REC = \"BOOM\"\n"
                             "                       MOVE 12 TO RETURN-CODE STOP RUN\n"
                             "                   END-IF\n"
                             "                   ADD 1 TO WS-N\n")
    p = pipeline.Pipeline(prog, {"in.dat": "AAAA\n"}, gemini=None)
    exe = runner.compile_cobol(prog)
    kept = p._vet_edge_cases(exe, [{"record": "OK1"}, {"record": "X" * 11}, {"record": "BOOM"},
                                   {"record": "OK2   "}])
    assert [r["record"] for r in kept] == ["OK1", "OK2"], kept
    assert "Dropped 2 of 4" in p.warnings[-1], p.warnings
