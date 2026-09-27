# Backtest Lab — Project Context

**Last updated: 2026-09-27**

The living record of this project: what was decided, what exists, and what is
next. Copy this whole file into the Claude chat project to re-sync it.
Change history lives in `context/logbook/`.

---

## Part 1 — What we decided during planning

### Scope

A local, headless backtesting lab for MT5/Exness strategies. Forex-focused,
starting with gold (XAUUSDm) and intended to extend to GBPJPY and GBPUSD.
**EURUSD landed first, on 2026-08-07** — it is the second fully-costed
instrument, and the one that turned "the pair" into "a pair" in the code.
Roughly 5–6 nuanced (SMC/ICT-style) strategies planned, tested across
timeframes. Everything in-house and free: no paid data, no MT5 dependency for
results.

### The core architectural decision

The system is **strictly separated modules**, not one blob:

- **Data layer** — imports Exness MT5 CSVs, validates them (timestamp
  continuity, no duplicates, no bad prices), quarantines bad files, and exposes
  one canonical format. Strategies never touch raw CSVs.
- **Macro layer** *(added since planning — see Part 3)* — the same shape as the
  data layer, for economic-calendar and positioning data.
- **Engine** — consumes candles, emits fills. It owns fills, costs, and position
  tracking so strategies stay portable between backtest and live.
- **Dashboard** — read-only. It only displays results the engine has already
  written to disk; it never computes results or triggers runs.

This separation is what makes batch runs, isolated testing, and safe iteration
possible.

### Data segregation

Four data roles, defined by config and by date in one place, with the engine
physically unable to read the wrong split during a training run:

- **Training / in-sample** — where strategies are developed and tuned.
- **Validation / out-of-sample** — the one-shot test. If a strategy fails here,
  it is dead; you do not re-tune, because tuning on this data contaminates it.
- **Holdout** — untouched until the very end, ideally the most recent year.
- **Fixture set** — a tiny hand-checked slice with every FVG/zone manually
  marked, used to verify the indicator code detects what it should.

### The central risk: "nuanced, not 100% mechanical" strategies

A backtest can only test rules. Any discretionary component ("valid" FVG,
"strong" zone) means you are testing an approximation of the strategy, not the
strategy itself. The consequences:

- **The definitions doc must contain mathematical, code-ready definitions**, not
  a glossary. Every concept gets one exact, parameterized, *serializable*
  definition shared across all strategies. If a concept can't be written as
  code-ready logic, any strategy relying on it gets shelved.
- **Expect several strategies to fail**, and treat that as success. Kill
  strategies rather than tweak definitions until they pass — with concepts this
  flexible, a passing parameter set can always be found.
- The indicator/term library is implemented **once** from the definitions doc
  and imported everywhere, or the "unify key terms" goal dies on arrival.

### Overfitting defenses

In-sample/out-of-sample split, with the out-of-sample run used exactly once.
Optionally walk-forward testing. Count parameters — every threshold is a knob,
and many knobs fitted to a few years of data means nothing. A parameter registry
makes the knob count visible and auditable.

### Statistics bar (the acceptance criteria)

Minimum ~100 trades per strategy per pair. Profit factor above ~1.3 *after
costs*. Max drawdown you'd psychologically tolerate live. Strip the best 3
trades and confirm the strategy survives. Run each pair separately so a strategy
that only works on one instrument is exposed. These live in a **kill-criteria
doc written before testing**.

### Costs (where retail strategies die)

Spread (session-dependent, not flat — XAUUSD especially widens around news and
rollover), commission, swap on held positions, and slippage. Never default to
zero. Fills happen at bid/ask, not mid; a signal on a closed candle executes on
the next candle at worst; when a candle hits both SL and TP, assume worst case
(SL first).

### Execution model

Backtest → demo/paper forward test → small live → full size. Strategy code takes
"candles in, signals out" agnostic of source, so the same code runs in backtest
and live.

### The trade inspector requirement

Plotting "the zone that triggered this trade" means the engine must record *why*
it entered — which zone/FVG, at what coordinates — not just when. This is in the
strategy interface contract from day one, and it's why every concept must be
serializable, not just detectable.

### Deferred to v2

Parameter optimization and live trading. **The economic calendar / news filter
is no longer deferred — it was built (Part 3).** CPI-forecast strategies remain
constrained by historical consensus data, which is fragile and not free.

---

## Part 2 — Dashboard design direction ("Paper Terminal")

A vintage-financial-terminal look: warm cream paper, deep forest-green ink,
dot-matrix hero numerals, dense monospace data, hairline-bordered cards. Two
deliberate departures from the reference: an **honesty clause** (no celebratory
styling; losing strategies render as legibly as winners) and a rule that
status/pipeline displays are shown only when backed by real state, never faked.
Tokens are centralized in `dashboard/theme.py` and charts are themed from one
shared plotly template, so the restyle stays consistent and reversible.
Components reference tokens, never raw hex. Full spec: `docs/design-doc.md`.

---

## Part 3 — The macro layer (built since the last sync)

The economic calendar was planned as v2 and has been **built**, deliberately as
a mirror of the data layer rather than as a bolt-on:

```
tools/export_calendar.mq5 (inside MT5)
                      ->  data/macro/raw/*.tsv
                      ->  btlab/macro/importer.py (+ providers/)
                      ->  data/macro/events.parquet   (one canonical store)
                      ->  btlab/macro/loader.py       (split-aware)
                      ->  btlab/engine/macro_feed.py  (release-time gate)

btlab/macro/positioning.py  (read side: payload -> numbers, + weekly deltas)
```

Stage one lives in the repo because it once did not, and that cost data: the
export wrote no reference period, so the calendar had to assume
`event_ts == release_ts`, and fixing it meant changing a file under nobody's
version control. See "the calendar's two timestamps" below.

**Providers run at import time only.** A backtest reads a frozen parquet and
never touches the network. Two providers exist: `mt5_calendar` (offline TSV
parse) and `cftc_cot` (CFTC Commitments of Traders, network).

**The key idea: two timestamps.** Every record carries `event_ts_utc` (what it
refers to) and `release_ts_utc` (when it became public). The gap between them is
exactly where look-ahead bias lives. Consequences baked into the code:

- The split filter is on **release time, not event time**. A split boundary is a
  *knowledge* boundary — a COT report dated inside the training window but
  published after it is correctly withheld from training.
- `MacroFeed.released(i)` returns only events released **strictly before** the
  current candle's close (strict, because the engine fills at the next candle's
  open, whose timestamp equals that close).
- `MacroFeed.upcoming()` may see the *schedule* ahead — genuinely public — but
  **masks `actual` AND the measured half of `payload`**. Without that, "avoid
  trading into NFP" silently becomes "trade on NFP before it prints". Fixed
  2026-08-05: masking `actual` alone was a **complete no-op for COT**, whose
  `actual` is null on all 4,592 rows because the three trader legs live in
  `payload` — so `macro_ahead(kind="cot")` returned the entire unpublished
  positioning report, three days early, every week. Payload masking is a
  fail-closed whitelist (`SCHEDULE_SAFE_PAYLOAD_KEYS`): calendar keeps
  `time_mode` and `event_id`, a kind with no entry keeps nothing, so a new
  provider cannot leak a measured field by nobody having thought about it.
  Both frames are now masked once at construction and sliced per bar, so the
  forward view costs what the backward one does.
- **Both views index `release_time`, never `event_time`**, and cut the same
  ordering at the same cursor, so they partition the universe with no gap. Fixed
  2026-08-03: the forward view used to index `event_time`, which is identical
  for calendar rows and three days wrong for COT — a GBP news blackout fired
  Monday evening (the report's Tuesday date) and slept through the actual Friday
  20:30 publication, while the report itself was invisible in *both* views for
  the three days in between.

**One timezone bridge.** Candles are tz-naive broker time; macro is tz-aware
UTC; `btlab/macro/loader.py` is the only place they meet. `broker_timezone` in
`config/macro.yaml` is `Etc/UTC` — *verified, not assumed*: the D1 store has a
Sunday bar most weeks (only possible at UTC+0), and `python -m btlab.macro.verify`
puts 1395/1397 US releases on their exact expected New York wall-clock time
across every DST boundary. If this value is ever wrong, nothing raises — every
event just lands on the wrong candle.

**Strategies opt in by declaring their universe**, exactly like `timeframes`:

```python
class MyStrategy(Strategy):
    timeframes = ["H1"]
    uses_macro = True
    macro_scopes = ["USD"]      # narrow these — an over-broad universe is both
    macro_impacts = ["high"]    # slow and dishonest about what you depend on

    def on_bar(self, ctx):
        if len(ctx.macro_ahead(pd.Timedelta(hours=4))):
            return None                       # don't open into a scheduled release
        last = ctx.macro(scope="USD", n=1)    # already-published figures only
```

`ctx.macro()` on a strategy that didn't set `uses_macro` **raises** rather than
returning an empty frame — a silent empty would make a broken strategy merely
look unprofitable. The runner records the declared universe plus the macro
store's sha256 as `macro_spec` on the run row, so a macro-aware run stays
reproducible.

**CFTC contracts are matched exactly, never by substring.** Substring matching
catches "MICRO GOLD" under "GOLD" and the ICE contract under NYMEX WTI; those
collide on the dedup key and silently overwrite each other. A renamed contract
therefore lists all its historical names (NYMEX light sweet crude → WTI-PHYSICAL,
Feb 2022) — otherwise the series just stops.

**COT records all three trader categories, and the identity checks the parse.**
`noncommercial_net + commercial_net + nonreportable_net == 0` (spreading is long
and short in equal size, so it drops out). The small-trader leg is read from the
file when present and derived from the identity otherwise, flagged either way.
The check exists because every way of grabbing the wrong series — commercial
matched under noncommercial, or an `(Old)`/`(Other)` crop-year column matched
under `(All)` — yields numbers that are individually plausible and correctly
dated, and breaks nothing except this identity. Real CFTC files miss zero by at
most 2 contracts (their own rounding); a mis-picked column misses by thousands.

**The calendar's two timestamps are both real.** `event_ts_utc` is MT5's
`period` — the interval the figure describes — and `release_ts_utc` is when it
printed. The provider used to set them equal, reasoning that a scheduled release
refers to the moment it publishes. That is false whenever an agency publishes
two reference periods at once: the BEA released February *and* March 2019 PCE
together at 2019-04-29 12:30 after the shutdown, and Japan's MOF publishes two
holiday weeks at once. Those rows then shared a dedup key and one was destroyed
— 94 rows, on every import, silently. Identified because in 61 of the 90
colliding pairs one row's `previous` was literally the other's `actual`.

**A datum is identified by WHAT IT DESCRIBES and WHEN IT WAS PUBLISHED**, so
`DEDUP_KEYS` carries both timestamps. Each alone is a trap, in opposite
directions: release alone cannot separate two reference periods published at one
instant (94 rows lost); *period* alone cannot separate the FLASH from the FINAL
estimate of one period, and 10,158 reference periods carry more than one release
— Spain's December HICP prints on 3 and again on 15 January — so it would have
destroyed 10,573 rows, a hundred times the loss it was fixing. Both together
take differing collisions from 10,162 to 4. A new release stage is genuinely new
data and becomes its own row rather than overwriting the estimate a strategy
could actually have traded on earlier.

**`event_ts_utc` may be AFTER `release_ts_utc`.** A forecast describes a period
that has not happened yet — Germany's GfK, Japan's 2-month-ahead IP forecast:
647 rows across six series, max lead 14 days. Costless in look-ahead terms
because nothing gates on event time. A lead beyond `MAX_FORECAST_LEAD` (92 days)
still raises: that is a misread date column, not a long-range forecast.

**Filters that apply at two layers must agree at both.** `impact` is a calendar
concept and COT rows carry a null one, so it needs
`(kind != "calendar") | impact.isin(...)` in `macro/loader.py` **and** in
`engine/macro_feed.py: _view()`. Fixing only the loader (2026-08-01) left
`ctx.macro(impact="high")` returning zero positioning rows to a strategy that
had declared and loaded them correctly — 685 calendar + 469 COT loaded, 262 + 0
returned.

**The merge sorts with `kind="stable"`, and that is load-bearing.** A revision
shares its dedup key with the row it replaces, so it shares `release_ts_utc` —
every revision is a sort tie, and `drop_duplicates(keep="last")` only picks the
newer row if concat order survives the sort. pandas defaults to quicksort, which
does not preserve ties: measured 2026-08-03, that resolved revisions at random
(197 stale survivors out of 200 in a direct repro) for the whole life of the
layer. It hid because numpy uses insertion sort below 16 elements, so every
small test passed.

**The importer aborts rather than lose rows quietly — three guards.** All three
cases previously looked like a successful import:

- **a requested source collected nothing** (`--allow-skipped-sources`).
  Providers warn-and-skip rather than raise, and the merge is a union with the
  store on disk, so an all-skips run rewrote the old store unchanged and printed
  a success summary whose per-source counts came from the *merged* store, not
  from what was fetched.
- **rows share a dedup key but carry different values** (`--allow-collisions`).
  One gets destroyed. Byte-identical duplicates stay silent — they lose nothing,
  and re-importing the same export produces them by design.
- **the calendar's `event_ts_utc` has been re-keyed** by an export that gained
  `period`. Every calendar dedup key changes, so a merge ADDS ~132k rows rather
  than updating them and the only symptom is a doubled store. Detected from the
  data itself (old rows all satisfy `event_ts == release_ts`, new ones do not)
  rather than left to `--replace` being remembered.

**`verify.py` runs six checks**, two of them new. Check 5, series chain
integrity, asserts `previous[N] == actual[N-1]` within each series — a collapsed
dedup key breaks that chain and leaves no other trace, and unlike check 3 it
needs only the STORE, not a raw TSV that may no longer exist. Check 6 asserts
COT rows carry a *reported* nonreportable leg, because a derived one means the
CFTC columns were not found, which silently disables the zero-sum check in the
same instant it introduces the mis-parse that check exists to catch.

**A COT release instant is DERIVED, and a derivation cannot see an outage.**
The CFTC's files record the report's as-of date and nothing about publication,
so `release_ts_utc` is computed: the Friday of the following week. Two things
were wrong with that (both fixed 2026-08-05). It was written as `report + 3
days`, which assumes every report is dated Tuesday — 42 are dated **Monday**,
because the CFTC moves the snapshot back when a holiday falls in the reporting
week, and `+3` put those releases on a **Thursday**, a day early. And no rule
can know about a week the agency was shut: both federal lapses in range
(2018-12-22..2019-01-25 and 2025-10-01..2025-11-12) suspended COT and released
the backlog weeks later. The 2018-12-24 report was stamped public on 2018-12-27
and actually printed **2019-02-01** — 36 days of look-ahead in the *training*
split; the 2025-09-30 report was 47 days early, in *holdout*.
`cot_release_overrides` in `config/macro.yaml` now carries all 23 corrected
dates, sourced from CFTC press releases 7864-19 (2019, Tue/Fri cadence pinned
at both ends) and 9147-25 (2025, the CFTC's own table). Both chains close on a
*derived* row at exactly 3 days, i.e. the corrections end precisely where the
normal schedule resumes. Every row records `release_derived`; 161 declared,
4,431 derived. Correcting a release **re-keys the row** (`release_ts_utc` is in
`DEDUP_KEYS`), so `check_rekeyed_cot` refuses a merge that would leave one
report with two releases — the identical failure `check_rekeyed_calendar`
already guarded from the other timestamp. Scoped to COT deliberately: a calendar
period legitimately carries several releases, so the same signature there is
data.

**`verify.py` now runs seven checks.** Check 7 is the COT release schedule, and
the split inside it is the point: only **derived** releases are held to the
Friday rule, because a declared release is by definition one the CFTC did not
publish on schedule — the backlogs came out on Mondays, Tuesdays and Wednesdays.
The first version asserted "always Friday" and flagged 98 correct rows.

**A recurring failure mode, named.** Five bugs now share one shape: a
representation too coarse to hold a distinction the data actually makes. A test
fixture where `event_time == release_time` (so it could not express the thing it
guarded); a substring match that could not separate `(All)` from
`(Old)`/`(Other)`; a sort key that revisions tie on; a dedup key holding only the
release instant; and — 2026-08-05 — a forward view that masked `actual` when the
data it was protecting lives in `payload`, backed by a fixture that set every
payload to `"{}"`. Nothing raises in any of them, because every individual row is
perfect. Worth checking for deliberately when adding anything to this layer — and
it applies directly to hand-marked fixtures for `docs/definitions.md`.

---

## Part 4 — The Multifactor Machine (the frame this repo is building toward)

The reference model is Grinold & Kahn, *Active Portfolio Management* — "active
management = forecasting the market's errors." This is the map to locate any new
request on, and it is not to be quietly re-planned.

```
DATA + SIGNALS ─┬─> ALPHA FORECASTS ─┬─> PORTFOLIO    ─> IMPLEMENTATION ─> PERFORMANCE
   (define the  │      (α = vol ×    │   CONSTRUCTION     + TRADING         ANALYSIS
    universe)   └─> RISK MODEL ──────┘  (max return −    (subtract as      (skill vs luck)
                                         risk − cost)     little as             │
                                                          possible)             │
        └────────────── factors decay → the research loop never ends ───────────┘
```

| Stage | In this repo | Status |
|---|---|---|
| **Data + signals** | `btlab/data/`, `btlab/macro/`, `btlab/concepts/` | data + macro **built**; concepts **blocked** on `docs/definitions.md` |
| **Alpha forecasts** | `strategies/<name>/` | **partial** — binary entry signals, not scored/vol-scaled alphas. No `α = volatility × skill × score` layer |
| **Risk model** | — | **not built**. Risk today is per-trade only (mandatory stop). No factor exposures, no covariance |
| **Portfolio construction** | `btlab/engine/broker.py` | **not built**. One position, one pair, fixed size. No sizing optimizer, no allocation |
| **Implementation + trading** | `btlab/engine/costs.py`, `broker.py` | **the most developed stage** — session-aware spreads, commission, swap, always-adverse slippage, worst-case fills |
| **Performance analysis** | `btlab/engine/metrics.py`, `results/`, `dashboard/` | **partial** — PF, win rate, RR, drawdown, `pf_strip_best3`. No information ratio, no significance testing |
| **The feedback loop** | `config/splits.yaml`, `docs/kill_criteria.md` | **partial** — split discipline enforced in code, and the three splits now carry their PURPOSES (training / performance / finalization) plus a `warmup` escape for their cold left edges; kill criteria still an empty doc |

**Practical consequence:** this is currently a **single-asset signal-testing lab
on a strong implementation model**, not yet a multifactor portfolio machine. The
three genuinely missing stages are alpha scoring, the risk model, and portfolio
construction — in that order.

---

## Part 5 — Current repository state (verified 2026-08-19)

| Layer | Path | Status |
|---|---|---|
| Data | `btlab/data/` | ✅ two providers (MT5 `importer.py`, Dukascopy `dukascopy.py`) → canonical parquet, `resample.py` for M1→higher TFs, validation/quarantine, split-aware `loader.py` (the only data API), `btlab/instruments.py` for per-instrument quote conventions. **New 2026-08-19:** `session_store.py` builds `D1NY` (17:00→17:00 America/New_York, DST-aware) as a SECOND daily grid beside `D1` — EURUSD 3,248 bars, XAUUSD 3,227, both from the store's M1 so `D1` is provably untouched; `fixtures.py` makes `load_fixture()` real |
| Macro | `btlab/macro/` | ✅ importer + 2 providers + canonical store + split-aware loader + `positioning.py` (shared read side) + `verify.py` (7 checks) |
| Engine | `btlab/engine/` | ✅ event loop, multi-TF feed, macro feed, broker (fills/SL/TP/MAE/MFE), cash cost model, metrics, registry |
| Results | `btlab/results/` | ✅ `runs.sqlite` (full metadata incl. `macro_spec`) + per-run trades/equity parquet; `runner.py` is the only writer |
| Strategies | `strategies/` | ⚠️ only `ma_cross` (the engine self-test — not a trading idea) |
| Dashboard | `dashboard/` | ✅ NiceGUI native window, 5 core pages + strategy plugin pages, "Paper Terminal" theme |
| Concepts | `btlab/concepts/` | 🚫 still unbuilt — but no longer blocked on the DOCUMENT: six D1NY terms (swing point, inside bar, outside bar, sandwich, umbrella, liquidity pool) were drafted 2026-08-19 and sit at the author's review gate with six `[BRIEF SILENT]` questions. Nothing may be implemented from a draft, and the gate is deliberate — the blind fixtures are marked against this text and record its git sha |

**Tests:** ✅ **557 passed** as of 2026-09-27 (`python -m pytest tests -q`); the history below is kept as it was written. Earlier: **429 passed** (`python -m pytest tests -q`). Was 127 eight
syncs ago; `test_resample.py` and `test_dukascopy.py` took it to 165, the macro
COT/perf/dashboard work to 183, the measured-spread cost model and its
follow-ups to 336, the COT causality audit 30 more
(`test_macro_cot_release.py`, `test_macro_positioning.py`, plus the payload-leak
regressions), the EURUSD integration 22 more (`test_instruments.py`,
plus per-instrument point and feed-exclusion coverage in `test_dukascopy.py`
and `test_costs.py`), the data-layer hardening 20 more — the density
guard, the exclusion-by-density rule, point derivation, and the two tests that
exist purely to prove a guard silent on all real data can still fire — and the
split-sector/warmup work the last 20, most of them asserting the one property
the warmup feature rests on: that history loaded before a boundary is visible
and never tradable, including when a run config narrows the window with
`start=`.
Dashboard tests use
`nicegui.testing.User`, which actually executes `dashboard/app.py` per test —
real render/exception coverage, not an HTTP-200 check.

**What exists right now:**

- **Candles — `XAUUSD` (Dukascopy, mid):** ✅ imported 2026-08-01 from paired
  bid+ask M1 exports. 2014-01-14 → 2026-07-17, all eight timeframes:

  | TF | bars | | TF | bars |
  |---|---|---|---|---|
  | M1 | 4,427,203 | | H1 | 73,886 |
  | M5 | 885,937 | | H4 | 19,998 |
  | M15 | 295,353 | | D1 | 3,888 |
  | M30 | 147,707 | | W1 | 652 |

  Split populations: **H1 train 52,960 / validation 11,828**; D1 train 2,786 /
  validation 622. Store is 177 MB.
- **Candles — `EURUSD` (Dukascopy, mid):** ✅ imported 2026-08-07 from paired
  bid+ask M1 exports. 2014-01-14 → 2026-07-17, all eight timeframes:

  | TF | bars | | TF | bars |
  |---|---|---|---|---|
  | M1 | 4,651,945 | | H1 | 77,824 |
  | M5 | 933,688 | | H4 | 20,115 |
  | M15 | 311,278 | | D1 | 3,904 |
  | M30 | 155,645 | | W1 | 651 |

  Split populations: **H1 train 55,905 / validation 12,330**; D1 train 2,803 /
  validation 619. Measured spread median 3 points, mean 3.99, max 331.

  **Two declared `FEED_EXCLUSIONS` windows**, both in the validation split, both
  defects in Dukascopy's own archive rather than in the download:
  - `2024-10-09 23:00 → 2024-10-11` (1,492 M1 rows) — 213 minutes with
    open/close outside [low, high]. Zero-volume rate 8× baseline; 155 of the
    export's 156 ask<bid minutes fall here; a fresh re-download is
    byte-identical, so re-pulling does not help.
  - `2024-12-01 22:00 → 2024-12-07` (124 M1 rows) — a whole trading week where
    the feed published only a frozen last price. 7,195 of 7,200 minutes were
    flat-OHLC + zero-volume and `drop_closure_bars` removed them correctly; the
    five survivors would each have become a D1 candle built from one minute. It
    starts at the **Sunday 22:00 reopen**, which costs 119 genuinely live
    minutes on purpose: the W1 bin is Sunday-anchored, so a Monday start left
    one weekly bar built from that Sunday evening alone — 119 source minutes
    against a store median of 7,183 (gold's thinnest week is 5,279, so it was
    not a holiday shape). Two hours presented as a week is the same defect as
    one minute presented as a day. Gold is unaffected over the same window, so
    it is EURUSD-specific.

  A declared window is cut *before* validation and its count and reason go into
  the import summary and every `.meta.json` — a gap nobody declared is
  indistinguishable from missing history. Undeclared broken OHLC still
  quarantines the whole export; that guarantee is deliberately not weakened.

  **Exclusions drop derived bins by DENSITY, not by intersection** (2026-08-08).
  A window is applied to M1, so which bins it damages depends on the resample
  grid, which is not fixed forever. Measured on the October window at four daily
  anchors, it always leaves one degenerate bin *and* one healthy one — so
  "drop every bin the window touches" would delete a 95.8%-dense daily bar and a
  79.1%-dense weekly bar on the current grid, and at W1 a future five-minute
  exclusion would take out a whole week. Density is anchor-independent by
  construction. A bin thinned by a declared window is dropped silently; anything
  thin for another reason goes through the normal warn/abort path.
- **Data quality:** `docs/data_quality.md`, regenerated by
  `python tools/data_quality_audit.py`. Every thin bar in every store,
  classified against a **computed** US holiday calendar (the floating ones —
  MLK, Presidents', Memorial, Labor, Thanksgiving, Good Friday — are rules, not
  a date list, which a first pass got wrong). Of ~196,000 derived bars, **3
  survive classification**, two of them at the same instant in *both*
  instruments: independent markets do not go quiet together, so those are
  provider collection gaps. `2015-07-01 00:00` is the UTC leap second.
- **Candles — `XAUUSDm` (Exness, bid):** D1 only, 3,848 bars. **Keep it.** The
  original plan was to drop it, but it is the only independent price feed in the
  repo and it is what validated the Dukascopy import (see below). 172 KB, not
  referenced by any run config.
- **Cross-validation between the two feeds:** ask-side median offset vs Exness
  was +0.359; after mid construction it is **+0.145** (the predicted
  half-spread), correlation **0.999999895**, and the independently measured
  spread median is 0.327. Three separate measurements agreeing. H1 rebuilt from
  the stored M1 matches the stored H1 to 0.0000000000.
- **Macro:** 179,826 events, 2013-07 → 2027-01 (verified 2026-08-05, sha256
  `47b2870e…`). `mt5_calendar` 175,234 (kind `calendar`) · `cftc_cot` 4,592
  (kind `cot`).
  - Calendar scopes: AUD CAD CHF EUR GBP JPY NZD USD.
  - **COT scopes (expanded 2026-08-01): XAU · DXY · GBP · EUR · SPX · NDX · WTI**
    — 656 weekly reports each, 2014-01-07 → 2026-07-28, no gaps in any year.
    Was XAU + WTI only; the other 418 contracts in the CFTC file were being
    downloaded and discarded because `cot_contracts` declared only two.
  - Note the scopes overlap on purpose: `GBP` and `EUR` now hold BOTH calendar
    releases and positioning. They are told apart by `kind`, which a strategy
    declares via `macro_kinds` exactly as it declares scopes. CFTC FX contracts
    are USD-quoted, so scope `GBP` + kind `cot` *is* GBPUSD positioning.
    `DXY`/`SPX`/`NDX` are separate scopes, not folded into `USD`.
- **Runs:** 6 sample `ma_cross` runs, verified against `runs.sqlite` on
  2026-08-16 — **XAUUSDm ×2 and XAUUSD ×2** from `config/runs/smoke.yaml`, plus
  **XAUUSD ×2** from `smoke_warmup.yaml` (one cold, one `warmup=400D`).
  **There is no EURUSD run**: `smoke_eurusd.yaml` exists but has not been run
  since the 2026-08-09 split redraw, so the pair has never been rendered in the
  dashboard either. All six are `mode=train` and all six are flagged
  `bankrupt` — see the note under Costs. None is a trading idea; they prove the
  pipeline. XAUUSD had no run config at all until 2026-08-08, which quietly broke
  the rule that makes `results/` safe to gitignore.
- ⚠️ **Every run so far goes bust, and that is a modelling gap, not a bug.**
  `ma_cross` sizes at a fixed 1.0 lot — 100,000 EUR or 100 oz against a $10,000
  account, i.e. ~10-20× leverage — and `Broker` has no margin model or equity
  floor, so a run trades on from an account that reached zero. EURUSD hit
  −$15,022 and gold −$55,503. `min_equity` and `bankrupt` are now on the run row
  and surfaced in the dashboard, because a drawdown over 100% is not a large
  number but a **degenerate** one: the peak it divides by was never real. The fix
  is position sizing plus a margin model — the portfolio-construction stage,
  deliberately not built. This must be settled before `docs/kill_criteria.md`
  can carry a meaningful max-drawdown threshold.
- **Splits:** three sectors, contiguous and chronological, named for purpose —
  **training** (`train`, < 2022-01-01, fit freely) · **performance**
  (`validation`, 2022→2025, improve and build on a strategy: a SECOND FITTING
  STAGE, contaminated after the first look, never evidence of generalization) ·
  **finalization** (`holdout`, ≥ 2025-01-01, one look then forward-test;
  requires `--allow-holdout`).
  Redrawn 2026-08-09 from the old 2023/2025 boundaries — legitimate only because
  all 6 recorded runs were `mode=train`, so no out-of-sample result had been
  seen. **That is now a one-way door**: the first validation run closes it.
  An interleaved training sector (2014–16 plus 2022–24, validating on 2017–21)
  was designed and rejected — a five-year seam cannot be spliced, because
  `rollovers_between()` derives swap from wall-clock timestamps and charges a
  position spanning it five years of swap. Full reasoning in the 2026-08-09
  logbook entry and in `config/splits.yaml` itself.
- **Warmup:** `warmup: 90D` on a run config loads history from BEFORE the
  sector's left edge to prime indicators and macro state; `Feed.start_index`
  keeps those bars visible but untradeable. Backward-only and therefore causally
  legitimate, recorded on the run row, anchored to the EFFECTIVE start
  (`split_start(mode, start)`). Opt-in per run — a strategy still cannot
  *declare* the history it needs the way it declares `timeframes`.
- **Costs:** essentially real now.
  - *Spread* — XAUUSD and EURUSD both use `mode: measured`: each fill charged
    the spread its own bar recorded, × a `scale` calibrating the provider's
    quotes to Exness's, measured against Exness's own `<SPREAD>` column.
    **XAUUSD 0.56** (2,817 overlapping days) · **EURUSD 2.667** (2,850 days).
    Note the directions differ: Exness's gold is *tighter* than Dukascopy's,
    its mini EURUSD is ~2.7× *wider*. That is the argument for measuring per
    pair rather than assuming one number. EURUSD's scale is the less precisely
    pinned of the two — both series quantise to a few integer points, so the
    00:00-minute cross-check gives 2.00 against 2.667, where gold's two
    estimates agreed to 1%. XAUUSDm stays on session bands as a reconciliation
    reference.
  - *Swap* — from the Exness spec, quoted **in points** and converted by
    `points × point_size × contract_size`: XAUUSD/XAUUSDm **−$48.25/lot/rollover
    long, $0.00 short** (−482.5 × 0.001 × 100 oz); EURUSD **−$5.90 long, $0.00
    short** (−5.9 × 0.00001 × 100,000 EUR). Rollovers are weighted by weekday
    (Wed ×3, Sat/Sun ×0, summing to 7 per week), not counted as calendar days.
    Shorts earn nothing on either instrument.
  - *Point size* — the store's `spread` column is integer points, and one point
    is **per instrument**, declared in **`config/instruments.yaml`** (moved out
    of code 2026-08-08, so adding NQ/SPY is a config line): 0.001 for gold's
    3-decimal quote, 0.00001 for a 5-decimal FX pair. It was a hardcoded `0.001`
    in both `dukascopy.py` and `costs.py` until 2026-08-07 — correct for the only
    instrument the lab had, and on EURUSD it rounded the measured spread to zero
    on **99.78% of bars** with nothing raising anywhere: import succeeds, parquet
    validates, backtests run, `measured` mode silently degrades to a flat
    constant. So: `point_size()` raises for an undeclared instrument, the
    importer independently **derives** the point from the export's own decimal
    text and **raises on mismatch**, and the point that wrote a store is stamped
    into its `.meta.json` as `spread_point`. Derivation is a cross-check, never a
    fallback — a sample can quote coarsely and lie. The observed **tick** is
    reported when it differs from the point (NQ ticks 0.25 on a 2-decimal quote)
    but never enforced; that divergence is a property of the instrument.
  - **Swap dominates**: on a 28-day-average-hold strategy it is **97% of all
    costs and 61× the spread**. Worth remembering before optimising cost
    modelling anywhere else.
  - *Commission* — deliberately **0**: the target account is **Exness Standard**,
    which is spread-only, so the dealing cost already sits inside the spread.
    Asserted in tests so the zero always reads as a decision, per invariant 5.
    This corroborates the spread work too — $0.200 median *is* Standard pricing
    (Raw Spread quotes about half and bills the rest as commission), so
    `scale: 0.56` and `commission: 0` describe the same account rather than being
    two independent guesses.
  - The old placeholders understated long swap by 62% and paid a **+$15/night
    credit to hold shorts that does not exist** — a fabricated financing income
    no out-of-sample test would have caught, because the bias sat in the
    accounting rather than the signal.

  **Target account: Exness Standard.** Cost parameters are meant to resemble that
  account's real trading conditions; revisit spread `scale`, commission and swap
  together if the account type ever changes, since they are calibrated as a set.
- **Dashboard pages:** run browser, run detail, comparison, trade inspector, macro.
  The macro page carries a cross-scope **COT positioning** card (one row per
  scope, latest report each), per-scope weekly histories once the filter narrows
  to ≤2 scopes, a `kind` filter and column, and coverage indexed on
  (scope, kind) so a dual-kind scope like GBP shows both series separately.
  The per-scope history is **paged one year (52 reports) at a time**, with the
  same "Load N older" control the events table uses. It was a fixed newest-26
  cut until 2026-08-05, which hid half of any year-filtered view — XAU + 2025
  is 52 reports and showed 26 — with nothing on screen saying the rest existed.
  Note the events table still renders COT rows as "—" under
  ACTUAL/FORECAST/PREVIOUS: those are calendar concepts and no COT row carries
  any of them, which is why the positioning cards exist above it.
  There is deliberately **no Source filter** — source and kind partition the
  store identically (`mt5_calendar`↔`calendar`, `cftc_cot`↔`cot`), and kind is
  the one that survives because it is what a strategy declares via
  `macro_kinds`. Source is a computed provenance line under COVERAGE, so it
  starts carrying information again the day a kind gains a second feed.

  **The macro page's axis is `release_time`, everywhere** — Year filter, Month
  tabs, coverage grid, table sort and the SPAN tile. It has to be, because a
  split boundary is a knowledge boundary (invariant 1) and `load_macro()`
  filters the same way; while the page cut on `event_time` it filed a
  May-period payroll published 4 June under May and the engine filed it under
  June, which with a 36-day median gap is most of the store off by a month.
  SPAN on event time also claimed to reach 2027 — a GfK *forecast* published in
  2026, not data the store holds.

  There is deliberately **no per-row LAG column**. The period→release gap was a
  meaningful chip only while calendar `event_ts` held the release instant
  (zero for ~every calendar row, firing only on COT's 3 days). Re-keyed to the
  reference period, it fires on 84% of rows with a 36-day median and says only
  that a monthly figure prints the month after — a property of the series, not
  a flag on the row. It is summarised once in the `REPORTING LAG` hero tile
  (median, max, and the count of forecast rows whose release *leads* their
  period). Both timestamps remain in the table, RELEASED first. None of the
  look-ahead protection ever lived in that column; it lives in
  `macro/loader.py` and `MacroFeed`.
- **Version control:** ✅ git initialized — `7dfcc6c "Initial commit: backtest
  lab with macro layer"`.

**Open threads / not built:**

- 📝 `docs/definitions.md` and `docs/kill_criteria.md` — still format spec only,
  no content. Yours to write; both are gatekeepers.
- ✅ `dashboard_streamlit_backup/` **removed 2026-08-04.** The NiceGUI dashboard
  had been the only live one for several syncs; the pre-migration Streamlit copy
  was dead weight and stays recoverable from git history.
- ✅ Costs are settled. Every input is measured or read off the specification
  except `slippage: 0.10`, a modelling assumption by nature. Note **data source is
  not execution venue**: the candles are Dukascopy, the fills would be Exness, and
  `scale` is the bridge.
- ⚖️ Known accepted limitation: spread is one crossing charged at the **entry**
  bar's spread, so a trade entered calm and stopped out in a news spike pays the
  calm spread. Splitting entry/exit is more honest but rewrites every result.
- ✅ **Splits — settled 2026-08-09.** The SPLICED train set proposed on
  2026-08-08 (train `[2014,2017) ∪ [2022,2025)`, validation 2017-21) was designed
  in full and then **rejected**; what shipped is chronological — train < 2022,
  validation 2022-24, holdout 2025+ (`config/splits.yaml`). The decisive
  objection: two disjoint windows cannot be handed to the engine as one series,
  because `rollovers_between()` derives swap from wall-clock timestamps and a
  position spanning a five-year seam is charged five years of it. Full reasoning
  in the 2026-08-09 logbook entry and in `config/splits.yaml` itself. See the
  "Splits" bullet above for the shipped definition; this item is kept only so
  the rejected design is not re-proposed.
- 📉 **Per-instrument parameter bounds are missing.** `ma_cross`'s `sl_distance`
  is in price units with one global bound; `min: 0.1` was a sane gold floor and
  a 1000-pip EURUSD stop. Widened to `0.0001` on 2026-08-08 so EURUSD is
  testable — which is a **guard traded away, not a fix**: spanning every
  instrument's scale it now admits a 1-pip gold stop and catches nothing. Needs
  per-instrument bounds in the registry before a real multi-asset strategy.
- ⛔ Deliberately deferred (v2): parameter optimization, live trading, and the
  three missing Multifactor Machine stages.

**Scaling, measured 2026-08-01 (not estimated):**

- Import of all 8 timeframes from the 287 MB M1 export: **16.3s**, 142 MB on
  disk (M1 alone is 99 MB). Resampling is O(n) and a non-issue.
- The constraint is the **backtest loop and memory**, not the import. A
  multi-timeframe M1 `Feed` holds ~600 MB (284 MB M1 frame + ~249 MB of
  precomputed visibility indices). Prefer H1/H4 for research; drop to M1 to
  confirm.
- Profiling found `Broker.closed_equity` was O(bars × trades) — it re-summed the
  whole trade list every bar, 212M generator calls over 150k bars, 35% of
  runtime. Now a running total. Invisible at D1; it made M1 impossible.
- **The same defect was then found in `MacroFeed`** (fixed 2026-08-01, second
  session). `released()` rebuilt a DataFrame per bar with `.take()`, and the
  selection grows through a run, so it was O(bars × events): 5.7 ms/bar at
  ~15k released events, i.e. ~5 hours over an M1 train split. `next_release()`
  re-filtered the whole forward schedule per call, same shape. Both now answer
  from a per-filter cached frame via an `.iloc` slice, mirroring how
  `Feed.visible()` has always worked. Measured after: **M15 20 min → 5.0s, M5
  61 min → 14.0s** (~250×), and unbounded `ctx.macro()` now costs the same as
  `ctx.macro(n=1)` — proof the quadratic term is gone rather than reduced.
- **The lesson worth generalising:** both bugs were written against D1, where
  ~3,800 bars hid them completely, and both were exposed only by M1. Anything
  read once per bar must be O(1) in the size of what it returns, not just in
  how it finds it. Cost is set by the **entry** timeframe (`timeframes[0]`) —
  a top-down strategy reading D1 bias but entering on M5 pays the M5 price.

**Invariants that protect the whole thing:**

1. **No peeking** — splits physically truncate; holdout needs an explicit flag.
2. **Closed candles only** — `Feed.visible(tf, i)`.
   2b. **Released macro only** — strict release-time gate; `upcoming()` masks
   `actual` **and the measured half of `payload`** (fail-closed whitelist —
   masking `actual` alone protected nothing on COT).
3. **Worst-case fills** — next candle's open; SL before TP.
4. **Known-answer self-test** — `tests/test_selftest_ma_cross.py` asserts
   hand-calculated numbers. If an engine change breaks it, *the engine is wrong*.
5. **Costs never default to zero** — a pair missing from `config/costs.yaml`
   refuses to run, and one missing from `btlab/instruments.py` refuses too: a
   defaulted point size misprices every measured spread by a power of ten and
   nothing else would notice.
6. **Reproducibility** — every run row answers "which settings produced this?"
7. **One timezone bridge** — `btlab/macro/loader.py`, nowhere else. (Dukascopy
   stamps genuine UTC, which *coincides* with broker time, so that provider
   converts nothing — but it verifies the coincidence on every import.)
   **One sanctioned extension, 2026-08-19.** `resample.py: session_bin_labels()`
   converts to America/New_York to compute the `D1NY` bin edge, and
   `session_store.py` reads a UTC offset per bin to name the DST regime for its
   anchor check. This is a second DST rule in the data layer, so it is written
   down rather than left to be discovered. It does not weaken the invariant: it
   is a pure function of candle timestamps with no macro data near it, it stores
   NO tz-aware timestamp (labels are tz-naive broker time like every other
   store, and `session_date` is a tz-naive midnight), and it is the only place
   in `btlab/data/` permitted to name a timezone. The macro bridge remains the
   only place the two clocks MEET. A third such site is the moment to build a
   shared helper rather than add a third.
9b. **A session-anchored store must prove its anchor, and the obvious
   assertions do not.** "Labels sit at 21:00/22:00 UTC" and "bins are 24 hours"
   are tautologies of the binning. `check_session_anchor()` measures the
   empirical claim — a trading week opens on a bin edge and closes on one — with
   weeks delimited by the DATA's own weekend gaps, never by bin labels (a
   label-based delimiter lets a sliver own the week edge and reads 0.0 for a
   wrong anchor). Four checks, all aborting: the week-CLOSE offset per DST
   regime (absolute, non-tunable, the primary proof); every bar's `session_date`
   must be a trading day (the sliver test); the week-OPEN offset must be
   CONSTANT across the (DST regime × year) cross-product — its LEVEL is
   instrument structure, since spot gold legitimately reopens 18:00 New York on
   its daily maintenance break, but a level that MOVES is a grid on the wrong
   clock; and no week may hold more bins than the modal count. Measured: every
   anchor from 15:00 to 21:00 NY and a fixed 21:00Z grid abort on both
   instruments; 17:00 passes on both. No per-instrument constant anywhere.

8. **Derived candles never invent data, AND are dense enough to be what they
   claim** — resampling may only aggregate: no forward-fill, no partial final
   bar, and a grid anchored to a fixed epoch so a longer re-import cannot
   renumber existing bars. The second half was added 2026-08-08: a daily bar
   built from 5 of 1,440 source minutes invents nothing and is still
   indistinguishable from a real one, which is the property forward-filling was
   banned for. `resample.DENSITY_THRESHOLDS` measures every bar against the
   median of its own **slot in the week** and warns, or aborts below anything
   legitimate ever observed (`--allow-thin-bars` overrides). Thresholds and the
   computed slot medians are stamped into every `.meta.json`.
9. **Price side is recorded, never assumed** — one-sided candles are refused
   unless explicitly overridden, and `price_side` is stamped in every meta.

---

## Part 6 — What's next

**Read `context/2026-09-27-scope-and-edge-audit.md` first** (the rubric audit: three live defects, a per-module KEEP/FINISH/CUT/DEFER scorecard, and a suggested order), then `context/2026-08-16-pre-strategy-audit.md`. It is the standing
list of loose ends between here and the first real strategy, verified against the
repo rather than against this document. Four blockers in it are worth naming
here: ~~a run config with `mode: display` silently backtests the **holdout**~~ (**fixed 2026-08-19** — `run_batch` and `run_one` both reject any mode outside `BACKTEST_MODES`);
`on_bar` is never called on warmup bars, so `warmup:` primes nothing for a
strategy that accumulates state; every recorded run is bankrupt, so no drawdown
threshold is writable yet; and `btlab/engine/metrics.py` — the module every kill
criterion is enforced by — has no test coverage at all.

**The immediate next phase is a COT regime system** — direction given
2026-08-05: *commercial net, roughly 6-week change*. Not yet designed (measure,
lookback, scoring, and how a strategy consumes it are all open). The 2026-08-05
session was the readiness work for it — **but the COT data is NOT yet fully causal** (found 2026-09-27: CFTC publishes MONDAY in federal-holiday weeks, 38 weeks at 72 h early, and the Feb 2023 ION postponement is missing from the overrides, 14–21 days early; ~290 rows across 7 scopes, see `context/2026-09-27-scope-and-edge-audit.md` §0.1) — and
`btlab/macro/positioning.py` is the accessor a regime layer would build on.

**Decide before the second strategy exists, not after:** price-unit strategy
parameters need per-instrument bounds. `ma_cross`'s `params.yaml` declares
`sl_distance` with `min: 0.1`, which is a sane gold floor and a 1000-pip stop on
EURUSD, so the EURUSD smoke batch tests the crossover exit rather than the stop.
`ma_cross` itself is off limits (invariant 4) and this is not a bug in it — it
is the first concrete sign that a single global bound cannot serve two
instruments once a real multi-asset strategy exists.

One question the COT phase has to answer: `with_deltas` diffs against the previous
row *in the frame it is given*. The dashboard passes the whole store, so every
delta is real; a backtest passes a frame already truncated at the split
boundary, so its first rows' deltas are NaN even though those weeks were
genuinely public. How much pre-split history does a 6-week change need before
its first honest verdict? Reaching outside the split to fill it in is what
invariant 1 forbids, so this is left to the caller on purpose.

Locate it on the Multifactor Machine before building: a positioning regime is a
derived **data + signals** feature today, and it becomes the first real step
into **alpha forecasts** the moment it scores rather than gates.

The rest of the critical path is still **yours, not the code's**.

1. **Write `docs/definitions.md`** — the immediate focus, in a dedicated chat.
   Mathematical, serializable definitions of FVG, supply/demand zones, structure
   breaks. Gatekeeper for the concepts library and every real strategy. Part 7
   is the how-to.
2. **`docs/kill_criteria.md`** — to be written before any real strategy is
   tested, not after.
3. ~~Import lower-timeframe data~~ ✅ **done 2026-08-01.** Intraday data is no
   longer the blocker for concept work — `docs/definitions.md` is.
4. **Merge `macro-layer-audit-2026-08-03` into `main`** — it is now 5 commits
   ahead and has never been merged, while `main` still sits at the costs work.
   Worth resolving before the regime branch stacks on top of it.
5. ~~Remove `dashboard_streamlit_backup/`~~ ✅ **done 2026-08-04.** NiceGUI
   confirmed good over several syncs; the Streamlit copy is deleted.
6. ~~Re-import the macro store~~ ✅ **done 2026-08-03.** 4,592/4,592 COT rows
   carry `nonrept_*`, zero-sum identity exact on every row, two consecutive runs
   produce an identical sha256.
7. ~~Re-run the MT5 export and re-import~~ ✅ **done 2026-08-03.** Store at
   **179,826** rows (calendar 132,283 → 175,234). The `2019-04-29 12:30` PCE
   cluster now holds both February and March; chain integrity 0.06% → **0.01%**;
   anchor unmoved at 99.9%. Coverage grew 32% as a side effect — ~43k figures in
   currencies the old export never reached (BRL, INR, SEK, ZAR, MXN, CNY, KRW,
   NOK, SGD, HKD), inert unless a strategy declares those scopes.
   **Note for future imports:** this export needs `--allow-collisions` for 4
   residual groups (3 same-instant revision artifacts, 1 MT5 duplicate pair
   differing only in `value_id`). If that count ever moves off 4, look at it
   rather than re-passing the flag.
8. ~~Re-import after the COT release fix~~ ✅ **done 2026-08-05.** Rebuilt with
   `--replace --allow-collisions`: same 179,826 rows and the same per-source
   counts, so only the release timestamps moved. New sha256 `47b2870e…`; **no
   recorded run is invalidated** (all four runs are `ma_cross` with
   `macro_spec: None`). Verifier exits 0 — anchor 99.9%, chain 0.01%, zero-sum
   exact, and all 4,431 derived COT releases now land on a Friday.
   **A COT-only re-import now needs `--replace` too**, not a merge: corrected
   release instants re-key the rows, and `check_rekeyed_cot` will refuse the
   merge rather than leave one report carrying two releases.

After definitions: first real strategy end to end, following the definitions doc
exactly, killed rather than tuned if it fails validation.

---

## Part 7 — How to write the definitions doc

Whether SMC concepts can be written as mechanical, code-ready rules determines
whether strategies 1–6 are even possible.

### The source matters: these are someone else's described strategies

The 5–6 strategies come from someone else's description, mechanized using your
own trading experience to fill the gaps. That produces a *third thing* — not the
author's strategy, not your trading, but your interpretation of the description.
Legitimate, but the ambiguous gaps are exactly where the supposed edge lives,
and it's tempting to fill them with whatever backtests well. Two guardrails:

- **Mark the fixture set blind.** Commit to each interpretation *before* seeing
  any results, working from the description rather than from what would have
  been profitable. Re-marking until numbers improve is overfitting the
  definition itself — worse than overfitting parameters, because it's invisible.
- **Keep an interpretation log** next to the definitions doc. Every time the
  description is ambiguous and a reading is chosen (e.g. "'strong displacement'
  → body > 1.5× prior-N-candle average range"), record the choice and its
  alternatives. If a strategy fails validation, this separates "the idea doesn't
  work" from "one ambiguous interpretation was wrong". Two failed interpretation
  calls is informative; fifteen tells you almost nothing.

Your trading experience is an asset **as a validator** — sanity-checking whether
a mechanized rule produces obviously stupid entries — never as a runtime input.
Discretion checks the machine; it does not live inside it. Go in prepared to
shelve an entire framework after carefully mechanizing it. A clean "this doesn't
survive costs" is a real, valuable result.

### What each definition must contain

Definitions are not a glossary. Every concept is an **object with a full
lifecycle**, not a birth event:

1. **Formation** — the exact detection rule.
2. **Validity** — when it becomes valid to act on.
3. **Invalidation / consumption** — when it dies (price trades through it, or it
   expires after N candles). The most commonly forgotten part.
4. **Coordinates for serialization** — exact price levels and birth/death
   indices, so the trade inspector can plot *why* a trade happened. If it can't
   be serialized, it can't be recorded, and the inspector breaks.

(The format spec in `docs/definitions.md` states this as five parts: Detection,
Boundaries, States & transitions, Parameters, Dies when.)

### Rules for the whole doc

- **Timeframe is part of the definition.** An FVG on D1 is a different object
  than one on M15. Name the timeframe each definition lives on.
- **Tie-breakers and precedence, decided upfront.** Overlapping FVGs — one zone
  or two? Supply zone inside a demand zone — which wins? Price inside a zone and
  an FVG at once — what fires? These edge cases are where discretion sneaks back
  in; the doc must answer them or the code will answer arbitrarily.
- **Parameters as symbols, not values.** Name every knob and give it a symbol,
  but don't commit to a value as if it were part of the definition. The knob's
  *existence* is the definition; its *value* is a parameter to be tested later.
- **One name per concept.** "Structure break" / "BOS" / "CHoCH" / "MSS" overlap
  and are used differently by different sources. Declare one canonical name and
  list the aliases it replaces. This is the actual mechanism behind "unify key
  terms".
- **Write the fixture set alongside the definitions, not after.** Take a real
  week of D1 gold data and hand-mark every instance *as* each definition is
  written. If a rule can't be cleanly hand-marked from its own written text,
  it's still discretionary and isn't done. And per above, it's marked blind.

The through-line: none of this is "research SMC more." It's about the *form* the
definitions take — lifecycle, coordinates, tie-breakers, parameters-as-symbols,
one canonical name, and a blind hand-marked fixture that proves each rule is
mechanical the moment it's written.
