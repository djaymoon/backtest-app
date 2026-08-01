# 2026-08-01 — COT coverage expanded; two macro-layer defects fixed

*(Second session on 2026-08-01, after the Dukascopy M1 import.)*

## Headline

COT positioning now covers **XAU, DXY, GBP, EUR, SPX, NDX and WTI** — 656
weekly reports each, 2014→2026, no gaps. Investigating why it had only ever
covered two contracts surfaced two defects that would have silently corrupted
any macro strategy built on it: an impact filter that deleted 100% of
positioning data, and a `MacroFeed` quadratic that made macro unusable below H1.

## What changed

**1. The COT gap was a config declaration, not a missing feature.**
`btlab/macro/providers/cot.py` already downloads the CFTC's *entire* legacy
futures file each year — 420 contracts in 2026 — and then keeps only the scopes
declared in `config/macro.yaml: cot_contracts`. Two were declared, so 418 were
fetched and thrown away. The store held 1,310 COT rows: 655 each for XAU and
WTI, and **zero** for every currency scope. Every AUD/CAD/CHF/EUR/GBP/JPY/NZD/USD
row was a calendar event.

Five of the six new contracts were **renamed by the CFTC on 2022-02-08** — the
same week the already-known WTI rename happens. Each new scope therefore lists
both historical names, which is what the exact-match rule (never substring)
requires and what makes the series honest:

| scope | ..2022-02-01 | 2022-02-08.. |
|---|---|---|
| GBP | BRITISH POUND STERLING | BRITISH POUND |
| DXY | U.S. DOLLAR INDEX | USD INDEX |
| SPX | E-MINI S&P 500 STOCK INDEX | E-MINI S&P 500 |
| NDX | NASDAQ-100 STOCK INDEX (MINI) | NASDAQ MINI |
| EUR | EURO FX (never renamed) | — |

**Why the "Consolidated" index series was rejected**, despite having a stable
name across the whole history and needing no rename handling at all: its units
are not continuous. Median open interest for `S&P 500 Consolidated` is 741k in
2014 against the E-mini's 2,947k (≈5:1, full-size-contract equivalents), but
1,987k against 1,967k in 2026 (≈1:1). Something changed in how that aggregate
is expressed, and the week-over-week delta the dashboard computes would render
that as an enormous fabricated position change. **A rename declared openly in
config beats a units shift hidden inside an aggregate** — the rename is visible,
the units change is not.

Verified after import: every scope has 656 reports with 52–53 per year and no
holes; the rename week's position change sits at or below each series' ordinary
weekly range (below p99, mostly near median); and open interest is continuous
across the boundary (ratios 0.90–1.10). The renames are genuinely one series.

**2. Scope stays merged; `kind` is the axis — and it was already built.**
The question was whether COT should live in its own scope (`GBP_COT`) since
positioning is instrument-specific while news is currency-wide. It should not:
GBP positioning genuinely *is* about GBP, and encoding the source in the scope
field turns `scope` into a source field. The right second dimension is `kind`,
declared like `timeframes` so the dependency is auditable on the run row —
and `macro_kinds` **already existed**, declared in `contract.py`, passed through
`runner.py`, recorded in `macro_spec`. No design work was needed.

What was *rejected* was changing its default to `["calendar"]`. That was
proposed on the grounds that existing declarations would keep their meaning, and
in this repo that is false: **XAU and WTI hold COT rows and no calendar rows**,
so `macro_scopes=["XAU"]` would have silently gone from 655 rows to zero.

**3. The impact filter was deleting all positioning data.**
`loader.py` applied `impact.isin(impacts)` to every row, and **every COT row has
a null impact** (1,310/1,310 before the import). So a strategy declaring
`macro_impacts=["high"]` alongside `macro_kinds=["calendar","cot"]` received
zero COT rows while believing it had asked for them. Impact is a *calendar*
concept; non-calendar kinds now bypass that filter. Unrated *calendar* rows
still fail it — the exemption is for kinds with no impact concept, not a general
"nulls pass" rule.

**4. An empty declared universe now raises.**
Rather than change the `macro_kinds` default, `_build_macro` refuses to run when
the declaration matches nothing. Same reasoning as `ctx.macro()` raising when
`uses_macro` was never set: a silently empty macro universe produces a strategy
that runs, trades, and looks unprofitable rather than broken. This catches the
XAU-plus-calendar case above and every other mis-declaration.

**5. `MacroFeed` had the same quadratic that `Broker.closed_equity` had.**
`released()` ended in `self._by_release.take(selected)` — rebuilding a DataFrame
every bar — and the selection grows monotonically through a run. Measured
against the real train split (30,049 USD calendar events): 5.7 ms per bar at
k≈15k, which is **~5 hours over an M1 train split**. `next_release()` re-filtered
the entire forward schedule per call, the same shape and worse at the start of a
run. The release *gate* was always O(1); it was the materialisation that wasn't.

Both now answer from a per-filter cached sub-frame and return an `.iloc` slice.
This is not a new pattern — `Feed.visible()` has always sliced its cached frame
exactly this way, so the returned frame is read-only by the same convention the
candle side already had.

| entry TF | before (projected) | after (measured) |
|---|---|---|
| M15, 211,701 bars | 20 min | **5.0s** |
| M5, 635,000 bars | 61 min | **14.0s** |

Unbounded `ctx.macro()` now costs the same as `ctx.macro(n=1)`, which is the
proof the quadratic term is gone rather than merely reduced.

**The generalisable lesson:** this and the `closed_equity` bug were both written
against D1, where ~3,800 bars hid them completely, and both were exposed only by
M1. Anything read once per bar must be O(1) in *what it returns*, not just in
how it finds it. And the cost is set by the **entry** timeframe — a top-down
strategy that reads D1/H4 bias but enters on M5 pays the M5 price.

**6. The dashboard's Macro page was rebuilt for seven scopes.**
It had been written when COT meant two contracts, and three things broke down:

- **It rendered one full 26-row history per scope.** Seven of those is ~180 rows
  of dense table, and it makes the only genuinely new question unanswerable:
  *what is positioning doing across instruments at once?* There is now a single
  **COT · LATEST POSITIONING BY SCOPE** card — one row per scope, latest report
  each — and the per-scope histories render only once the filter narrows to two
  scopes or fewer. On the real store that card reads: long gold (+182k, 47% of
  open interest) and long the dollar, short EUR and GBP. One coherent long-USD
  picture, invisible when it was seven separate tables.
  `AS OF` is per row rather than in the card header, because the scopes need not
  share a latest report and a stale one must not be compared silently.
- **A scope no longer identifies a row.** GBP and EUR now carry both calendar
  releases and positioning. So `kind` — the same dimension a strategy declares
  via `macro_kinds` — is now a filter and a column in the events table.
- **Coverage blended the two kinds into one count per scope.** ~1,000 calendar
  events a year and exactly 52 weekly COT reports are different shapes; blended,
  a kind that stops early hides behind the one that continues, which is the
  exact failure that card exists to prevent. It is now indexed on (scope, kind)
  — 15 rows where there were 13, with EUR and GBP correctly appearing twice.
- The hero gained a **POSITIONING** tile, because COT rows have no
  actual/forecast/previous and therefore look like empty rows in the calendar
  table below.

## Tests

165 → **183 passing**. New coverage: `released()` and `next_release()` checked
against naive reference implementations at every bar across eight filter
combinations (so the optimisation cannot drift from the meaning); the cached
frame proven uncorrupted after a full run sweep; the impact/kind interaction
both ways; and the empty-universe raise. Plus four dashboard tests: the
summary card renders across scopes, histories suppress above the threshold and
still render below it, and coverage separates kinds within one scope.

## Open after this session

- Working tree is **uncommitted** — this session's macro changes plus the
  earlier dashboard/COT and Dukascopy work.
- **Price data still only exists for gold.** GBP, EUR, SPX and NDX positioning
  now loads, but there are no candles to test it against. Importing GBPUSD /
  EURUSD is what makes those scopes usable.
- Scope-name ↔ instrument-name convention is unsettled: macro uses `SPX`/`NDX`,
  but Exness will call those something else (`US500`/`USTEC`) when their CSVs
  land. Nothing ties the two automatically; a strategy declares both.
- COT is weekly — ~656 observations per contract across the full span. That
  supports a regime filter or a weighted bias input, which is the plan. It will
  not support a per-signal edge at M1/M5. Worth deciding which timeframe the
  scoring layer runs on before building it.
- `docs/definitions.md` and `docs/kill_criteria.md` — still empty, still yours.
