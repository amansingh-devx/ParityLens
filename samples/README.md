# Legacy sample: INTCALC

**Self-written for ParityLens. Not taken from any real system. MIT licence (see `LICENSE`).**
All customer IDs, balances and dates are synthetic.

`INTCALC.cbl` (~300 lines) is a month-end interest/fee batch. It reads 35-byte fixed-width
customer records and writes one result line per record plus a control-total trailer.

| Pitfall it contains | Where |
|---|---|
| `ROUNDED` arithmetic (half away from zero, incl. negatives) | interest, overdraft charge, loan fee |
| Truncation into a smaller field (no `ROUNDED`) | `WS-DAILY-RATE PIC S9V9(8)` |
| `PIC 9(n)V99`, implied decimals, `COMP-3` working fields | input record, `WS-*` amounts |
| Sign-leading-separate negative amounts | `CR-BALANCE` |
| Date field with leap-year / century rules, future-date check | `3200`–`3400` paragraphs |
| `ON SIZE ERROR` path | interest and new-balance `COMPUTE`s |
| Bad-record path driven by file status | status `04`/`06` → reason `LN`, field checks → `NM`/`AT`/`DT` |
| Edited output pictures `-(8)9.99` | detail and trailer lines |

## Input files
- `normal.dat`: 15 ordinary records across savings, checking and loan accounts.
- `edge_cases.dat`: 22 lines targeting ties at .005 (positive and negative), overflow,
  invalid / leap / century / future dates, bad account type, non-numeric and unsigned
  balances, a short record, an over-long record and an empty line.

Regenerate both with `python samples/make_samples.py`.

## GnuCOBOL behaviour worth knowing (observed with GnuCOBOL 3.2)
- An over-long LINE SEQUENTIAL record returns file status **06**, and the remainder of the line
  (`EXTRA`) is delivered as the **next record**. That is why 22 input lines produce 23 detail
  records. A faithful translation has to reproduce this.
- Trailing spaces are stripped on LINE SEQUENTIAL write, so the harness compares lines with
  trailing spaces removed.

`fixtures/naive_translation.py` is a deliberately naive hand-written translation (floats,
banker's rounding) used only to show that the stage-1 harness catches these pitfalls.
