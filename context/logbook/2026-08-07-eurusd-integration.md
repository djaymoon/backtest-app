# 2026-08-07 — EURUSD, and the gold assumption hiding in the spread column

**Headline:** The lab becomes two-instrument. EURUSD imported as mid from paired
Dukascopy bid+ask — 4.65M M1 bars plus seven derived timeframes, costed from the
Exness spec with a measured spread. Getting there exposed a hardcoded `0.001`
point size in both the importer and the cost model that would have rounded every
EURUSD spread to **zero** while reporting a clean import, and two separate
defects in Dukascopy's own EURUSD archive — one of which only became visible
*after* a successful import (389 tests green, was 367).

---

## Why this session happened

The user dropped a 12.5-year Dukascopy EURUSD M1 export (bid + ask) into
`data/raw/` and asked two things in order: is it clean, and if so integrate it.
The order mattered — the answer to the first question changed the shape of the
second twice.

## What changed, and why

### 1. The point size was gold's, in two places, and failed silently

This is the finding that matters, and it is the reason the session was not a
twenty-minute job.

`btlab/data/dukascopy.py` stored the measured bid/ask gap as integer MT5 points
by dividing by a module constant `_POINT = 0.001`. `btlab/engine/costs.py`
multiplied it back by its own `POINT = 0.001`. Both were correct, and both were
gold's three-decimal quote — the only instrument the lab had ever imported, so
nothing exercised the assumption.

EURUSD prices to five decimals. Its median bid/ask gap is 0.00003, which divided
by 0.001 **rounds to zero**. Measured on the real export: 99.78% of bars would
have stored `spread = 0`.

The failure mode is the point. Nothing raises. The import reports success, the
parquet passes every validation, `verify_clock` is happy, the resampler is
happy, backtests run and produce plausible-looking equity curves — and
`spread_for()` sends every zero-point bar to `fallback`, so the entire
`measured` mode silently degrades to a flat constant. Had the column somehow
survived, the read side would then have been wrong the *other* way, charging
0.008 for a 3-point bar: a hundredfold overcharge.

The fix is `btlab/instruments.py`, a new sibling of `timeframes.py`. It could
not live anywhere that already existed: `btlab/data/` must not import from
`btlab/engine/`, so the writer cannot read the point off a cost model, and
`config/costs.yaml` is *venue* configuration while the point is a property of
the instrument's own quote convention — the importer needs it before a cost
model exists. `point_size()` **raises** for an unknown instrument rather than
defaulting, because a default is exactly how this happened.

`CostModel` gains an explicit `point` field rather than looking it up itself.
Deliberate: `test_broker.py` and `test_costs.py` construct models directly with
synthetic pairs, and a lookup inside the frozen dataclass would make every one
of those raise. The fail-loud path lives in `get_cost_model`, at config load,
which is where a config error belongs. The point that actually wrote a store is
also stamped into every `.meta.json` as `spread_point`, so reading the column
back correctly does not depend on a table someone could later edit.

### 2. Two defects in Dukascopy's EURUSD archive, found separately

**The one the validator caught.** After midding, 213 minutes between
2024-10-09 23:09 and 2024-10-10 23:59 have `open`/`close` outside `[low, high]`
— one has `high < low`. Those are hard errors, so the import quarantined. Three
signals agree the whole ~25 hours is stale-tick junk rather than scattered
noise: zero-volume minutes run 1.91% inside against a 0.24% baseline (8×); 155
of the export's 156 ask-below-bid minutes fall in the window, leaving exactly
one outside it; and the user re-downloaded that span, which came back
**byte-identical** — max OHLC difference 0.0 across all 2,870 common minutes,
same 213 broken rows. The corruption is in the provider's archive, so re-pulling
does not help.

**The one nothing caught.** After the first successful import I counted minutes
per day rather than trusting the report, and found 2024-12-02 through 12-06
carrying **one minute each** where a weekday should have ~1,440. The raw export
holds 7,200 minutes for that week, of which 7,195 are flat-OHLC *and*
zero-volume — ten distinct prices across five trading days. The feed published a
frozen last price for a week. `drop_closure_bars` removed all 7,195 correctly,
which is honest, and that is precisely what made it invisible: no error, no
warning beyond an ordinary gap note, and a five-day hole reported as a routine
import.

The reason to exclude it is the **residue**. Five stray live minutes survive,
one per day, and the resampler aggregates each into a D1 candle. A daily bar
built from a single minute at 19:30 is not a day — it is a tick wearing a daily
bar's clothes, and a strategy cannot tell the difference. That is what invariant
8 exists to prevent, arrived at from the other direction.

The window starts at the **Sunday 22:00 reopen**, not Monday 00:00, and that
costs 119 genuinely live minutes deliberately. The first cut ended at Monday and
left the residue problem one timeframe up: the W1 bin is Sunday-anchored, so
that week's weekly bar survived built from the Sunday evening session alone —
119 source minutes against a store median of 7,183 and a 5th percentile of
7,084. It was the only W1 bar in either instrument under 5,000 minutes (gold's
thinnest week, a Christmas one, is 5,279), so it was an artifact rather than a
holiday shape. Two hours presented as a week is the same defect as one minute
presented as a day. With the reopen inside the window the bin has no source
minutes and correctly yields no bar at all; W1 goes 652 → 651 and its minimum
source count rises to 5,618, in line with gold.

Worth recording as a method note: **the first fix was verified at day
granularity and the artifact it left was at week granularity.** Checking one
level coarser than the thing you changed is cheap and it is where this one was.

Gold over the same window is completely normal (1,380 minutes/day), so this is
EURUSD-specific, not a provider-wide outage. Both windows sit in the
**validation** split; training data is untouched.

**Why declared windows and not a general rule.** The tempting fix is "drop rows
that fail validation." That would convert a hard quarantine into silent data
loss for every future import — the failure class this repo aborts on everywhere
else. `FEED_EXCLUSIONS` instead names a window per instrument with the evidence
in the entry, the same bargain as `cot_release_overrides`: the count and the
reason go into the import summary and into every `.meta.json`, because a gap
nobody declared is indistinguishable from missing history. A test pins that
undeclared broken OHLC still quarantines, and another that an excluded hour
comes back as a real gap rather than a forward-filled bar.

### 3. EURUSD costs, calibrated the same way gold was

The user supplied the Exness EURUSDm specification (swap **in points**: -5.9
long, 0 short; contract size 100,000; Wednesday triple) and an Exness daily
export to use **as a spread reference only** — explicitly not as tradeable data.

Swap converts as `points × point_size × contract_size` = **-5.90** per lot per
rollover. The same formula reproduces gold's existing `-48.25` from -482.5
points exactly, which is the cross-check that says the conversion is right
rather than merely plausible. Shorts earn nothing, as on gold.

`scale` was measured exactly as gold's 0.56 was — Exness's own `<SPREAD>` column
against Dukascopy's, over the 2,850 overlapping days carrying a non-zero value:
Exness median 8 points (0.00008) / Dukascopy median 3 points (0.00003) =
**2.667**. Note the direction: this is the **opposite** of gold, where Exness is
*tighter* than Dukascopy. The mini EURUSD is ~2.7× wider than a near-
institutional feed. Which is the whole argument for measuring the scale per pair
instead of assuming one.

Recorded honestly in the config: this scale is **less precisely pinned** than
gold's. Both series quantise to a handful of integer points, so the ratio lands
on coarse rationals — the 00:00-minute cross-check gives 2.00 against 2.667,
where gold's two estimates agreed to 1%. Per-day ratio IQR is 1.80–2.67. 2.667
is the like-for-like figure and the more conservative one.

The `floor` is deliberately set **below** the tightest real quote (0.00002,
against a 1-point bar's 0.000027). Applying gold's floor-to-typical ratio would
have given 0.00004, which binds on 30% of EURUSD minutes — silently overwriting
a third of the measured series with a constant, i.e. reintroducing the flat
model this mode exists to replace.

### 4. Housekeeping that is not housekeeping

`data/reference/` is new, and it exists because of a specific hazard. The Exness
`EURUSDm_Daily_*.csv` the user supplied as a spread reference matches the **MT5
importer's** filename pattern, so the next routine `python -m btlab.data.importer`
would have swept it into `data/store/EURUSDm/D1.parquet` as a tradeable series —
exactly what the user said not to do with it. The two re-downloaded patch files
match `FILENAME_RE` too, and `discover()` maps one file per pair+side, so the
later-sorted one would have silently won. All three moved out, with a README
recording what each was used for.

The `_(1)` browser duplicate-download suffix was renamed off the two real
exports rather than taught to the regex. A tolerant pattern would mean a future
`_(2)` lands in that same pair→side map and quietly overwrites.

## Verified, not assumed

- **389 tests green** (was 367). `test_selftest_ma_cross.py` unmoved — nothing
  here touches the fill path.
- **XAUUSD and XAUUSDm parquet files byte-identical** before and after (sha256
  compared across the whole store). Gold's point stays 0.001, its store was not
  re-imported, and `spread_for(327 points)` still returns 0.18312.
- **The spread column is real.** Stored EURUSD M1: median 3 points, mean 3.99,
  max 331, and `0.000021%` zero — against the 99.78% zeros the old constant
  would have produced. This was the single most important post-import check.
- **The store is clean.** 4,651,945 M1 rows, zero OHLC violations, every
  remaining thin weekday is Christmas Day or New Year's Day, and no W1 bar is
  built from less than 5,618 minutes. All eight timeframes validate with zero
  errors.
- **Gold checked for the same pathologies** and has neither: all 19 of its
  sub-600-minute weekdays are holiday half-sessions, and its thinnest W1 bar
  draws on 5,279 minutes.
- **End-to-end run.** `config/runs/smoke_eurusd.yaml`, 93 trades, and the cost
  arithmetic reconciles by hand: spread 4 points × 0.00001 × 2.667 × 100,000 =
  **$10.668** (the median charged); swap 13 rollovers × $5.90 = **$76.70** (the
  median charged); slippage 2 sides × 0.00005 × 100,000 = **$10.00**; commission
  $0. Swap totals -$8,992 against spread -$3,590 across the batch, consistent
  with swap dominating any overnight hold.
- **Splits and the holdout guard** behave on the new pair: train ends
  2022-12-30, validation 2023-01-01 → 2024-12-31, and holdout raises
  `HoldoutAccessError` without the explicit flag.
- **The dashboard reader sees it** — `runs_df()` and `run_options()` enumerate
  both runs with `EURUSD D1` labels, and the suite's `nicegui.testing.User`
  smoke tests pass. Not the same as eyes on a rendered page: those tests run
  against sandboxed paths, so no EURUSD run has actually been drawn in
  `run_detail`. Launch `python dashboard/app.py` and open one to close that.

## Open after this session

- **`ma_cross`'s `params.yaml` bounds are gold-scaled.** `sl_distance` is in
  price units with `min: 0.1`, which on a 1.05 quote is a 1000-pip stop, so the
  EURUSD smoke batch effectively tests the crossover exit rather than the stop.
  Left alone deliberately — invariant 4 puts that package off limits — but it is
  the first concrete sign that **price-unit parameters need per-instrument
  bounds** before any real multi-asset strategy exists. Worth deciding before
  the second strategy, not after.
- **EURUSD's `slippage` (0.00005) and `commission_per_lot` (0.0) remain
  assumptions**, the same two that are still assumptions on gold. The commission
  zero is a decision (Exness Standard is spread-only) and is pinned by a test;
  the slippage is a modelling guess scaled from gold's.
- **The `measured` scale could be tightened.** 2.667 vs 2.00 depending on
  methodology is a wider band than gold's 1%, and it comes from both series
  being quantised to a few integer points. An intraday Exness export with a
  finer spread record would settle it.
- **Nothing is costed on the macro side for EURUSD yet.** The store carries
  EUR-scope COT and calendar rows already; no strategy declares them.
- `macro-layer-audit-2026-08-03` is now **6 commits ahead of `main`** and still
  unmerged — this session's work is uncommitted on top of that.
- `docs/definitions.md` and `docs/kill_criteria.md` — unchanged, still yours.
