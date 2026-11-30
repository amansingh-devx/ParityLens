# ParityLens demo script (target 2:15, hard limit 2:30)

About 300 spoken words, roughly 140 words per minute. Every number below comes from the real runs
on 2026-11-30 (`gemini-3.6-flash`). If you re-run, update the numbers to match.

## Before you record (5 minutes)
1. Start the app: `make dev`, then open http://localhost:8000 in a browser window about 1400 px wide.
2. In the **Saved run** dropdown, pick the `make run (CLI) · 55/55 · 4 attempt(s)` entry. **Don't open it yet.**
3. Have `eval/results.csv` open in a second tab or editor (or the table at the end of this file).
4. Record with Cmd+Shift+5 → "Record Selected Portion" with the microphone on. Close notifications.
5. Rehearse once with a timer. If you run long, cut the lines marked *(optional)*.

## Script

**0:00–0:15 · Problem** (screen: app home page, banner visible)
> "Banks still run COBOL batch jobs. AI can translate them to Python in seconds, but nobody can
> ship that until they *prove* it behaves the same. ParityLens turns that proof into executable checks."

**0:15–0:35 · The legacy program** (screen: scroll the COBOL pane briefly, or show `edge_cases.dat`)
> "Here's a 300-line interest and fee batch we wrote ourselves, with the classic traps: ROUNDED
> versus truncation, negative amounts, overflow, leap-year dates and malformed records."

**0:35–1:00 · Pipeline** (screen: click **Open saved run**; the progress list appears)
> "Gemini runs four steps: it extracts the business rules, translates to Python with Decimal,
> generates extra edge-case records, and repairs failures. The original is compiled with GnuCOBOL,
> both programs run on identical input, and we compare every output record. This is a real saved
> run, so you don't have to wait eleven minutes."

**1:00–1:30 · Evidence** (screen: click `calc_interest` in Functions; COBOL lines 214–233 light up; scroll to the evidence panel)
> "Click a Python function and the COBOL it came from lights up. The evidence panel says what the
> check proves, where uncertainty remains, and flags anything touching money, rounding or dates for
> human review."

**1:30–1:50 · Honest repair history** (screen: **attempts** tab)
> "The first translation matched 82% of records. Repairs went to 96, then *down* to 87, then to
> 100% on attempt four. We keep every attempt, including the one that got worse."

**1:50–2:05 · Human in control** (screen: click **Accept** on `calc_interest`; the export confirmation box appears)
> "Engineers accept, edit or reject each function. Flagged code can't be exported without explicit
> confirmation."

**2:05–2:25 · Result** (screen: `results.csv`)
> "Against a one-shot Gemini baseline on the same inputs, the baseline matched 30 of 40 records and
> ParityLens matched all 40. *(optional: The baseline missed how GnuCOBOL splits an over-long record.)*
> And remember: generated code is a proposal. Parity holds only for tested inputs."

## Numbers used (from `eval/results.csv` and `.work/last_result.json`)
| run | identical / total | parity | attempts | wall time |
|---|---|---|---|---|
| eval: baseline, single shot | 30 / 40 | 75.0% | 1 | 249.6 s |
| eval: ParityLens | 40 / 40 | 100.0% | 2 | 205.7 s |
| CLI run shown in the demo | 55 / 55 (incl. 14 Gemini edge cases) | 100.0% | 4 | 683.0 s |

Caveat to keep if a judge asks: this is one eval run per method on one synthetic module.
