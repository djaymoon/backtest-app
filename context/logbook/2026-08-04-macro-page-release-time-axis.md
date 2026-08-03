# 2026-08-04 — The macro page now cuts on release time, and the LAG column is gone

**Headline:** yesterday's re-keying of calendar `event_ts` to the MT5 `period`
was correct in the store but left the macro *page* reading the wrong axis. Its
Year/Month filters, its month tabs and its coverage grid all bucketed rows by
the period a figure describes rather than the date it was published — which is
the one thing the engine never does. The per-row LAG column went the same way:
it was a rare, meaningful chip while calendar rows carried the release instant
as their event time, and re-keying turned it into a badge on 84% of the store
saying "a monthly figure prints the month after". Column dropped, gap
summarised once in the hero, filters moved onto `release_time`, and the signed
formatter fixed — the 647 forecast rows were rendering as `+-338.5h`
(336 tests green, was 333).

## What changed

### 1. Release time is now the page's axis

`dashboard/pages/macro.py` filtered and bucketed on `event_time` in four
places: the Year select's options, the year filter, the month filter, and the
month-tab counts — plus the coverage pivot underneath them. Invariant 1 says a
split boundary is a **knowledge** boundary, and `load_macro()` accordingly
filters on release time; the page disagreed with it.

The consequence was not subtle once the store was re-keyed. A May-period
payroll published 4 June filed under **May** on this page and under **June**
everywhere in the engine. With a median calendar gap of 36 days, that is most
of the store off by a month, and the coverage grid — whose entire job is to
stop a strategy being "quietly backtested across a span where macro context is
missing" — was answering about the wrong year at both ends of its range.

The `SPAN` hero tile had the sharper version of the same bug: on event time it
read `2013–2027`, and the 2027 is not data. It is a GfK forecast published in
December 2026 about a 2027 period. The store makes nothing knowable in 2027.
It now reads the release span, `2014–2026`.

The COT cards are deliberately untouched. There, `REPORT` and `RELEASED` are a
labelled pair shown side by side and the report date is the meaningful one —
that is a display of both facts, not a filter that has to pick one.

### 2. The LAG column is gone, because re-keying emptied it of information

The gap column was added when calendar `event_ts` **was** the release instant.
Under that keying it was zero for essentially every calendar row and fired only
on COT's constant 3-day delay, so a chip on a row genuinely said something.

Measured against the current store, that is no longer true:

| gap | rows |
|---|---|
| zero | 27,737 |
| 1–7d | 20,304 |
| 7–35d | 32,790 |
| 35–120d | 83,751 |
| >120d | 9,045 |
| negative (forecasts) | 647 |

151,442 of 179,826 rows — 84% — carried a chip, median 36 days. That is not a
per-row risk flag, it is the ordinary fact that June's payrolls print in July:
a property of the **series**, not of the row. And the `DELAYED` hero tile
counting those rows was reporting that most rows are normal, which is not a
statistic.

So: column dropped, tile replaced by `REPORTING LAG` (median 36d, max 455d,
647 lead). Both timestamps stay in the table — `RELEASED` first because it is
the sort key, the filter key and the only one the engine gates on, `PERIOD`
second. Nothing about look-ahead protection lived in the column; it lives in
`macro/loader.py` and `MacroFeed`, and is guarded by
`tests/test_macro_feed_partition.py`.

What the column *did* still catch is worth keeping visible, which is why the
hero states max and lead count rather than just a median: the 455-day rows are
real (`PCE Price Index Annual`, 2016 period, released 30 Mar 2017), and so are
the 647 rows where release precedes period.

### 3. The signed-gap bug — `+-338.5h`

`_lag_cell` prefixed a bare `+` and chose its day/hour unit by testing the
**signed** value against 24. A forecast's gap is negative, so all 647 lead rows
rendered as `+-338.5h`: wrong sign, wrong unit, and a claim of delay for rows
that lead. The replacement `_lag_text` takes the magnitude for the unit choice
and uses `theme.MINUS` for the sign, so the same value now reads `−14d`.

Worth being precise about why this is a display bug and not a data bug: a
negative gap costs nothing in look-ahead terms because **nothing gates on event
time**. A forecast published 30 January is visible on 30 January and not
before. `event_ts` answers "which period is this about" and nothing more.

`_period_cell` is new alongside it: 86% of calendar `event_ts` values are bare
period markers stamped at midnight, and printing `00:00` after every one of
them is precisely the noise the column was dropped to avoid. The 14% carrying a
genuine intraday stamp keep it.

## Tests

333 → **336**, all green. Three new, in `tests/test_dashboard_smoke.py`, on a
new `straddling_macro` fixture. The fixture exists because every other macro
fixture in that file sets `event_ts_utc == release_ts_utc`, which is exactly
the arrangement under which this whole class of bug is invisible — it is the
same blind spot that let `macro_ahead()` read the wrong timestamp for months.
It now carries one row whose period precedes its release across a month
boundary, and one forecast that leads.

- `test_macro_filters_cut_on_release_not_period` — the May-period/June-release
  payroll and the July-period/June-release forecast must **both** appear under
  June, and May and July must be dim. Verified to fail against the old
  behaviour before being committed (`May has rows only under period
  filtering`), not merely to pass against the new one.
- `test_macro_table_drops_the_lag_column`
- `test_macro_hero_lag_signs_a_lead_rather_than_printing_plus_minus` — asserts
  `+-` appears nowhere and that the lead is counted rather than swallowed.

## Open after this session

- Unchanged and still the top three: alpha scoring, risk model, portfolio
  construction. Nothing here moves the Multifactor Machine — this is
  performance-analysis-layer hygiene.
- `docs/definitions.md` still spec-only, so `btlab/concepts/` still does not
  exist; `docs/kill_criteria.md` still an empty table. Both user-authored.
- `dashboard_streamlit_backup/` **deleted this session** (by hand, deliberately)
  — the NiceGUI dashboard has been the only one for several syncs and the
  Streamlit copy was dead weight. It stays recoverable from git history; the
  deletion is unstaged at the time of writing. That closes a thread that has
  been on this list since the migration.
- Worth a look later: the coverage grid now buckets by release year, so the
  first year of any series shows a partial count where the period-year view
  showed a full one. That is the honest number, but it may deserve a note on
  the card.
