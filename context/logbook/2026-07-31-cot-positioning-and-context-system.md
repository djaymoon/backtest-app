# 2026-07-31 — COT positioning on the macro page; context/logbook system created

## Headline

Set up this `context/` system so the Claude chat project can be re-synced by
copy-paste instead of re-derived every time. Verified the whole repo state
against the actual files while doing it. Also: work in progress on the macro
page turning COT levels into week-over-week **change**.

## What changed

**1. `context/` created.**

- `context/PROJECT_CONTEXT.md` — the living full-project document. This is the
  one to copy into the Claude chat project. It supersedes the previous
  hand-maintained summary: planning decisions preserved, repo state re-verified,
  macro layer and Multifactor Machine sections added.
- `context/logbook/` — one dated file per working session, plus `INDEX.md`.
  Copy a single entry when you only want to tell the chat project *what
  changed*; copy `PROJECT_CONTEXT.md` when you want to re-sync it wholesale.
- CLAUDE.md updated so future sessions write a logbook entry without being asked.

**2. Repo state verified (not assumed).** Everything in `PROJECT_CONTEXT.md`
Part 5 was read off the actual files today:

- Tests: **127 passed**, ~60s. Green.
- Candles: XAUUSDm D1 only — 3,848 bars, 2014-01-14 → 2026-07-17.
- Macro: 133,593 events, 2014-01 → 2026-12; `mt5_calendar` 132,283 +
  `cftc_cot` 1,310; 10 scopes.
- Results: 2 `ma_cross` smoke runs.
- Dashboard: 5 core pages (run browser, run detail, comparison, trade inspector,
  macro).

**3. Corrections to the previous context document.** It was stale in three
places, all now fixed:

- It said "⚠️ Not a git repo" — the repo has been under git since 2026-07-28.
- It listed the economic calendar / news filter as deferred to v2 — it is built.
- It reported 66 tests — there are 127.

**4. Macro page: COT read as change, not level (uncommitted WIP).** Four files
are modified in the working tree — `dashboard/common.py`,
`dashboard/pages/macro.py`, `dashboard/theme.py`, `tests/test_dashboard_smoke.py`:

- A Commitments of Traders report is read as "what did traders do this week",
  but the store only holds position *levels*, so `cot_df()` in
  `dashboard/common.py` computes the week-over-week delta and gives each scope
  its own card.
- The deltas are computed over the **full series before any page filter**.
  Diffing a filtered view would invent a wrong number for the first row of every
  window, its true predecessor having just been filtered out.
- Series identity is the **scope, not the market name** — a renamed contract is
  one continuous series (NYMEX "CRUDE OIL, LIGHT SWEET" ends 2022-02-01,
  "WTI-PHYSICAL" begins 2022-02-08). Diffing per market name would drop the
  change across the rename week.
- `step_days` is kept so a delta spanning more than one week is flagged: holiday
  weeks legitimately shift a report by a day (6- and 8-day steps are normal),
  but a genuinely missing report would otherwise read as an ordinary weekly
  change that is really two weeks of activity.
- COT rows carry no actual/forecast/previous, so they render blank in the
  calendar table and would otherwise be invisible on the page entirely.
- Supporting UI: a month tab strip (without it, a newest-first cut of a filtered
  year shows December and nothing else) and a paginated events table.

## Open after this session

- The 4 modified files are **uncommitted**.
- `docs/definitions.md` — still empty. Still the critical path, still yours.
- `docs/kill_criteria.md` — still empty.
- `dashboard_streamlit_backup/` — still present, removable once NiceGUI is
  confirmed good.
- Only D1 data. Intraday concepts can be *defined* but not *tested* yet.
