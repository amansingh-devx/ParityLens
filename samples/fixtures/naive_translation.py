"""TEST FIXTURE ONLY - a deliberately naive hand-written translation of INTCALC.cbl.

It uses float and Python's round() (banker's rounding), does not truncate the daily rate and
ignores file-status edge cases. It exists only to show that the parity harness catches these
classic COBOL-migration pitfalls. It is not used by the AI pipeline.
"""
import sys


def fmt(x, width=12):
    return f"{x:{width}.2f}"


def main(inp, out):
    lines = open(inp).read().splitlines()
    rows, tot_i, tot_f, cnt = [], 0.0, 0.0, {"OK": 0, "OV": 0, "RJ": 0}
    for ln in lines:
        cid, typ = ln[0:8].ljust(8), ln[8:9]
        status, reason, i, f, nb = "OK", "  ", 0.0, 0.0, 0.0
        try:
            bal = float(ln[9:19]) / 100
            rate = int(ln[19:24]) / 10000
            date, days = ln[24:32], int(ln[32:35])
            if typ not in "SCL" or not typ:
                status, reason = "RJ", "AT"
            elif not (1 <= int(date[4:6]) <= 12):
                status, reason = "RJ", "DT"
        except ValueError:
            status, reason = "RJ", "NM"
        if status == "OK":
            if typ == "S" and bal >= 50000:
                rate += 0.0025
            i = round(bal * 0.015, 2) if typ == "C" and bal < 0 else round(bal * rate / 365 * days, 2)
            if typ == "C":
                f = 25.0 if bal < 0 else (2.5 if bal < 1000 else 0.0)
            elif typ == "L":
                f = round(bal * 0.005, 2)
            if date <= "20161130":
                f = 0.0
            nb = bal + i + f if typ == "L" else bal + i - f
            tot_i, tot_f = tot_i + i, tot_f + f
        cnt[status] += 1
        rows.append(f"{cid} {status} {reason} {fmt(i)} {fmt(f)} {fmt(nb)}".rstrip())
    rows.append(f"TRAILER READ={len(lines):06d} OK={cnt['OK']:06d} OV={cnt['OV']:06d} "
                f"RJ={cnt['RJ']:06d} INT={tot_i:15.2f} FEE={tot_f:15.2f}")
    open(out, "w").write("\n".join(rows) + "\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
