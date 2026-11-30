"""Generate the synthetic fixed-width input files for INTCALC.cbl.

Record layout (35 bytes): id X(8) | type X | balance S9(7)V99 sign-leading-separate (10)
| rate 9V9999 (5) | open date YYYYMMDD (8) | days 9(3).

Run:  python samples/make_samples.py
"""
from pathlib import Path

HERE = Path(__file__).parent


def rec(cid, typ, cents, rate_bp4, date, days):
    """Build one valid-width record. cents = balance in cents, rate_bp4 = rate * 10000."""
    sign = "-" if cents < 0 else "+"
    return f"{cid:<8.8}{typ}{sign}{abs(cents):09d}{rate_bp4:05d}{date}{days:03d}"


NORMAL = [
    rec("C0000001", "S", 1_250_000, 350, "20180315", 30),
    rec("C0000002", "S", 7_500_000, 425, "20200101", 31),     # >= 50,000 -> bonus rate
    rec("C0000003", "C", 85_000, 100, "20190704", 30),        # < 1,000 -> 2.50 fee
    rec("C0000004", "C", 345_678, 150, "20210228", 30),
    rec("C0000005", "C", -12_345, 0, "20220510", 30),         # overdrawn
    rec("C0000006", "L", 2_500_000, 699, "20230901", 30),     # loan fee 0.5%
    rec("C0000007", "L", 15_000_050, 549, "20120120", 31),    # loyalty: fee waived
    rec("C0000008", "S", 0, 300, "20240229", 30),             # zero balance, leap day
    rec("C0000009", "S", 99_999, 275, "20151231", 365),
    rec("C0000010", "C", 100_000, 120, "20250815", 28),       # exactly 1,000.00
    rec("C0000011", "S", 4_999_999, 400, "20170606", 30),     # just under bonus tier
    rec("C0000012", "L", 123_456, 1_250, "20260101", 90),
    rec("C0000013", "C", 5_000_000, 75, "20160101", 30),      # loyalty
    rec("C0000014", "S", 33_333, 333, "20211111", 33),
    rec("C0000015", "L", 87_654_321, 425, "20191010", 30),
]

EDGE = [
    rec("E0000001", "L", 100_100, 0, "20200101", 0),          # fee 5.005 -> tie
    rec("E0000002", "C", -300, 0, "20200101", 30),            # overdraft -0.045 -> tie (neg)
    rec("E0000003", "L", 300_300, 0, "20200101", 0),          # fee 15.015 -> tie
    rec("E0000004", "S", 999_999_999, 9_999, "20200101", 999),  # interest overflow
    rec("E0000005", "S", 999_999_999, 100, "20200101", 30),   # new balance overflow
    rec("E0000006", "S", -50_000, 500, "20200101", 30),       # negative savings
    rec("E0000007", "S", 1_000_000, 350, "20230229", 30),     # invalid: not leap year
    rec("E0000008", "S", 1_000_000, 350, "19000229", 30),     # invalid: century rule
    rec("E0000009", "S", 1_000_000, 350, "20000229", 30),     # valid: 400-year rule
    rec("E0000010", "S", 1_000_000, 350, "20231301", 30),     # invalid month
    rec("E0000011", "S", 1_000_000, 350, "20230431", 30),     # invalid day
    rec("E0000012", "S", 1_000_000, 350, "20270101", 30),     # future date
    rec("E0000013", "X", 1_000_000, 350, "20200101", 30),     # bad account type
    "E0000014S+00ABC0000003502020010103",                     # non-numeric balance
    "E0000015S 000100000003502020010103",                     # missing sign
    "E0000016S+0001",                                         # short record
    rec("E0000017", "S", 1_000_000, 350, "20200101", 30) + "EXTRA",  # long record
    "",                                                        # empty line
    rec("E0000019", "S", 1_000_000, 350, "18991231", 30),     # year < 1900
    rec("E0000020", "C", 99_999, 100, "20161130", 30),        # loyalty boundary date
    rec("E0000021", "S", 5_000_000, 0, "20200101", 30),       # bonus at exactly 50,000
    rec("E0000022", "L", -100_100, 300, "20200101", 30),      # negative loan
]

if __name__ == "__main__":
    for name, rows in (("normal.dat", NORMAL), ("edge_cases.dat", EDGE)):
        (HERE / name).write_text("\n".join(rows) + "\n")
        print(f"wrote {name}: {len(rows)} records")
