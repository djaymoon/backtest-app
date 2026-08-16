# 2026-08-09 — Three named sectors, and the dead zone at the start of each

**Headline:** The splits get their purposes written down — *training* /
*performance* / *finalization* — and their boundaries redrawn chronologically
(train < 2022, validation 2022–24, holdout 2025+). An interleaved training
split spanning 2014–16 **and** 2022–24 was designed in full and then rejected,
for a reason worth keeping. And every split's opening bars stop being a blind
spot: `warmup=` loads history from before the boundary, the engine refuses to
trade on it, and the run row records how much (429 tests green, was 409).

---

## Why this session happened

The question was how to split training data three ways, and whether an
interleaved training set — 2014–16 plus 2022–24, validating on the 2017–21
middle — is worth the machinery. The appeal is real: train on two regimes
separated by five years, and the evaluation block contains COVID.

The answer is no, on four grounds, in descending order of how hard they are to
argue with:

**1. The five-year hole cannot be spliced, and this is not a matter of taste.**
`engine/costs.py: rollovers_between(entry_time, exit_time)` derives swap from
wall-clock timestamps, not from bar counts. A position open at the 2016-12-30
seam and closed on the first 2022 bar is charged **five years of swap** — and
swap is already recorded as 97% of total cost on a 28-day hold. The equity
curve, max drawdown and every moving average break across the seam too. This is
exactly the sin invariant 8 forbids for resampled bars: the strategy cannot
distinguish the fake transition from a real one. The honest implementation is
therefore one backtest per contiguous window with trades pooled afterward —
buildable, but the machinery has to be paid for by the other three grounds, and
it isn't.

**2. The regime diversity is already there.** Measured on the actual store
rather than assumed: XAUUSD 2014–16 −7.4% at 13.0% annualized vol, 2017–21
+59.0% at 12.4% (COVID inside it), 2022–24 +43.5% at 13.2%; EURUSD −23.0% over
2014–16. A contiguous 2014–2021 training block already spans a bear market, a
bull market, a crash and a dollar surge, and 2022–24's realized vol is
statistically indistinguishable from 2014–16's. The interleave buys regime
coverage that is mostly already owned.

**3. Validating backward is the wrong direction.** Deployment degrades
*forward* — spreads, participants, microstructure. Fitting on 2022–24 and then
testing on 2017–21 asks whether a strategy would have worked in a market that
no longer exists. The one ordering constraint that genuinely matters —
finalization must be the latest data — was already right in the proposal.

**4. Power, not coverage, is the binding constraint at D1.** `ma_cross` on
XAUUSD D1 produced 54–84 trades over nine years; the finalization sector would
hold roughly 18. Slicing a sample that small into more pieces destroys power
rather than creating information. This bounds D1 work specifically: development
here happens at H1 or lower (~74k bars), where the same sector holds hundreds of
trades.

**Safe to redraw at all** because `results/runs.sqlite` held 6 runs, every one
`mode=train`. No validation or holdout result had ever been looked at, so moving
the boundaries was not the peeking `splits.yaml`'s own header forbids. That
window is now closed.

## What changed, and why

**`config/splits.yaml` — boundaries and vocabulary.** train ends 2022-01-01,
validation runs 2022–24, holdout 2025+. The header now names each split's
purpose, and carries one caveat that matters more than the dates: the
*performance* sector is described as data to improve a strategy on, which makes
it a **second fitting stage, not an out-of-sample test**. After the first look
it is contaminated like any training data. Two development sets and one true
holdout — a fine design, as long as nobody reads the performance number as
evidence of generalization.

The rejection of the interleave is recorded in the file itself, not only here,
because the next person to want it will be editing that file.

**Warmup — the dead zone at each sector's left edge.** A split's opening bars
start cold: a 200-period MA is undefined for its first 200 bars, and
`ctx.macro(n=1)` returns nothing while `positioning.py`'s week-over-week deltas
are NaN on the first row. The strategy is blind over a stretch it is
nonetheless being scored on, and nothing in the equity curve says so.

`warmup="90D"` on `load_candles` and `load_macro` extends the window backward
past the boundary; `Feed(tradable_from=...)` computes a `start_index` and the
engine loop runs `range(feed.start_index, len(feed))`. The warmup bars are
**fully visible** to the strategy — that is the entire point — and never stepped
on, so no signal can exist before the boundary and the broker needed no guard of
its own.

Two properties are worth stating because they are what make it honest rather
than a leak:

- It only ever reaches **backward**, into data the strategy would genuinely
  have had in real time. Nothing about the future crosses the boundary.
- It nonetheless reads bytes belonging to the preceding split, which is why it
  is explicit, bounded, and recorded on the run row (`warmup`, via
  `_ADDED_COLUMNS`). Two runs differing only in warmup are genuinely different
  runs.

**The anchor is the effective start, and that is the subtle part.** Warmup and
`tradable_from` both come from `split_start(mode, start)` — the config's `start`
when it narrows the window, else the split edge. Anchoring to the split edge
instead would hand `Feed` a `tradable_from` *earlier than the frame's first
bar*; `searchsorted` lands silently on index 0, and the warmup bars become
tradable — the exact invariant the feature exists to protect, failing quietly.
There is a test for the composition case specifically.

**`data_start` needed no special-casing.** `results/store.py` reads it off the
equity curve, which the loop now begins at `start_index`, so the run row already
brackets the tradable window and warmup bars stay out of it. Verified rather
than assumed.

## What it costs to start cold

`config/runs/smoke_warmup.yaml` is two runs over the same tradable window
(XAUUSD from 2016-01-01, fast=20/slow=200), one cold and one with 400 days of
warmup:

```
warmup=400D   data_start=2016-01-04   first entry=2016-02-09   9 trades
warmup=None   data_start=2016-01-04   first entry=2017-04-07   8 trades
```

The dead zone itself is eight months. Its *cost* is fourteen, because the
20/200 cross of 2016-02-08 falls inside it and the next one is not until
2017-04-06. Both runs report the same `data_start` and neither opens a trade
before the boundary.

## Test count

429 passed, was 409. New coverage: backward extension by exactly the requested
duration, rejection in `display` mode, no-op when the split has no left edge,
warmup not bypassing the `SplitBoundsError` check, `Feed.start_index` placement
(including a boundary falling between bars), warmup bars still visible at the
first tradable step, a boundary past the last bar raising rather than producing
a silently empty run, and end-to-end: no trade before the boundary, none before
a `start=` override, warmup absent from the equity curve and `data_start`, and
the dead zone measurably removed.

The 6 pre-redraw runs were deleted and `config/runs/smoke.yaml` re-run under the
new boundaries — their `mode=train` label no longer matched the config, and
`results/` is reproducible by construction.

## Open after this session

- **The first validation run is now a one-way door for the boundaries.** Moving
  them after looking is peeking; that has been free until today.
- Warmup is opt-in per run config and nothing selects a default. A strategy has
  no way to *declare* the history it needs, the way it declares `timeframes` and
  `macro_scopes` — so the number is chosen by whoever writes the run config, and
  a wrong one is invisible. That is the natural next step if warmup gets used.
- `docs/kill_criteria.md` and `docs/definitions.md` remain user-authored and
  empty; the concepts library stays blocked on the latter.
- Unchanged and still true: no sizing model, no equity floor, and the three
  missing Multifactor Machine stages (alpha scoring, risk model, portfolio
  construction).
