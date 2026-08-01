# 2026-08-01 — Costs stop being guesses (spread, then swap)

*(Third session on 2026-08-01, after the Dukascopy import and the COT expansion.)*

## Headline

Gold's costs are no longer placeholders. Spread is now charged **per bar from
what the market actually recorded**, calibrated against Exness's own quotes. Then
the real swap arrived from the MT5 symbol spec and turned out to matter far more:
**swap is 61× the spread cost** on a multi-day strategy, and the placeholder had
been understating it by 62% *and* paying a fabricated credit to hold shorts.
179 → **300 tests**.

The order of that discovery is the lesson. A session was spent precision-
engineering the spread model; the single biggest cost error in the repo was in a
number that takes thirty seconds to read off a dialog box.

## What changed

**1. The calibration existed in the repo and nobody had looked for it.**

The question was framed as a choice between distributing observed Exness numbers
across the dataset or picking one flat constant. Both throw away the thing the M1
import had just bought. There was a third option, and the data to justify it was
already on disk:

- `data/store/XAUUSD/*` carries a **measured per-minute spread** — 4.43M
  observations from the real bid/ask gap.
- The Exness MT5 export carries **Exness's own recorded spread** in `<SPREAD>`,
  from 2017-05-03 onward.

Over **2,817 matched days**:

| | median |
|---|---|
| Exness recorded | $0.200 |
| Dukascopy measured | $0.355 |
| **ratio** | **0.563** |

Cross-checked at 0.556 by matching only Dukascopy's 00:00 minute, which makes the
factor robust to the undocumented question of *when* MT5 samples its D1 spread.
Per-day ratio IQR 0.46–0.68. So gold now uses the Dukascopy series for its
**shape** and 0.56 to pin the **level** to the venue.

**2. Why the shape is the part that matters.** The distribution is violently
skewed — median $0.327, p99 $1.044, p99.9 $2.514, **max $14.740, 45× the
median**. 1.23% of minutes sit above 3× median, clustered at the 22:00–23:00
rollover and in March 2020.

1.23% sounds ignorable. It is not, because breakout and news-reactive strategies
place their entries *precisely* in those minutes. A session or flat model charges
an NFP fill exactly what it charges a dead Asia minute, and so flatters the
strategy families most likely to be illusory. This is the "costs are where retail
strategies die" concern from the original planning, finally made measurable.

Confirmed on a real run (54 trades, `ma_cross` on XAUUSD train):

- **47 distinct spread values** charged, where a session model can produce at most 4.
- Median $0.1907 — within a cent of the old $0.20 guess, which is exactly why a
  static model *looks* fine in aggregate.
- Widest fill $0.8422, **4.2× the old flat guess** (2020-06-21; the next two are
  2020-04-02 and 2015-05-17).
- Total spread paid $1,209 vs $1,080 under the old guess — only 12% more overall,
  but concentrated on specific trades rather than smeared evenly. The aggregate
  hides everything; the per-trade distribution is the point.

**3. `mode: measured` refuses to guess on your behalf.** It will not load without
an explicit `scale` **and** `fallback`:

- Defaulting `scale` to 1.0 would silently assert that the data provider and the
  broker charge the same. That is the exact mistake the mode exists to prevent,
  and it would fail quietly in the strategy's favour.
- A missing `fallback` would make every bar recording 0 points a free trade —
  which is 26.8% of the Exness D1 store, all of it pre-2017-05.

**4. `resample.py` now aggregates `spread` with `first`, not `max`.** The engine
fills at the bar's **open**, so the opening quote is the one actually paid; the
period maximum charged every trade the worst spread occurring anywhere inside the
bar, which at D1 means the worst spread of the whole day.

This surfaces something true rather than smoothing it away: D1 bars open at 00:00
UTC, immediately after the 22:00–23:00 rollover where gold spreads are widest.
Measured after the change, D1 fills charge a median of **$0.2033 against $0.1831
across all minutes** — daily-open strategies genuinely do pay ~11% more, and now
the backtest says so.

**5. Reproducibility came for free, but was verified anyway.** `runner.py` snapshots
the model with `dataclasses.asdict`, so making the three knobs dataclass fields
was sufficient for **invariant 6**. Read back off an actual run row rather than
assumed: `spread_mode: measured`, `scale: 0.56`, `floor: 0.1`, `fallback: 0.35`.

**6. Then the real swap numbers arrived, and dwarfed all of it.**

From the Exness XAUUSDm specification — swap type **in points**, long −482.5,
short 0, and a rollover schedule of 3 on Wednesday, 1 on other weekdays.
Contract size confirmed at 100 oz/lot.

```
-482.5 pts  x  0.001 $/pt  x  100 oz/lot  =  -$48.25 per lot per rollover
```

| | placeholder | real spec | |
|---|---|---|---|
| swap long | −30.00 | **−48.25** | 62% understated |
| swap short | **+15.00** | **0.00** | a credit that does not exist |

The fake short credit is the worse error. Overcharging is survivable; a
fabricated financing *income* manufactures edge, and it would have flattered every
short-biased swing strategy in a way no amount of out-of-sample testing would
catch, because the bias is in the accounting rather than the signal.

**7. The rollover schedule is now modelled, and it is not a calendar-day count.**
`broker.py` used `(exit - entry).days`. Real rollovers are weighted: 0 on
Saturday and Sunday because the market is shut, 3 on Wednesday to cover the
weekend's T+2 settlement. The weights **sum to 7 across a week** — the same total
financing as a calendar count.

That equality is exactly why the bug was invisible: aggregate financing was
right, so nothing looked wrong, while individual trades were badly mischarged.
A Friday→Monday hold was charged 3 rollovers when the true answer is 1; a
Tuesday→Wednesday hold was charged 1 when the true answer is 3. Measured on the
54-trade run: totals differ by only 0.7% (1,524 vs 1,534), but **27 of 54 trades
are charged differently**, by up to 2 rollovers each.

`rollovers_between()` is closed-form O(1) — whole weeks multiplied, only the
sub-week remainder walked — and is tested against a naive day-by-day reference
across every start weekday and eleven holding periods, the same idiom the
`MacroFeed` optimisation used. The schedule **must sum to 7** or config load
raises; a schedule that does not is a typo that would silently rescale every
overnight cost.

Default is `(1,) * 7`, i.e. exactly the old calendar behaviour, so any pair
declaring no schedule is unchanged — which is what keeps
`tests/test_selftest_ma_cross.py`'s hand-calculated `swap == -30 × 6` valid.

**8. What the corrected costs actually did.** Same 54 trades, same signals:

| | placeholder | real spec |
|---|---|---|
| swap | −$45,720 | **−$74,016** |
| net P&L | −$26,306 | **−$54,601** |
| profit factor | 0.772 | **0.572** |

Full cost breakdown on the corrected run:

| line item | cost | |
|---|---|---|
| swap | $74,016 | **97% of all costs** |
| spread | $1,209 | |
| slippage | $1,080 | |
| commission | $0 | |

**Swap is 61× the spread.** For anything holding overnight, swap *is* the cost
model and everything else is rounding. (Caveat: `ma_cross` is the engine
self-test, not a trading idea, and its fixed 1.0 lot on $10k is ~40× leverage, so
the absolute figures are an artifact of the harness. The ratios are not.)

## Tests

179 → **300 passing.** New `tests/test_costs.py` — no cost-specific test file
existed before; cost behaviour was only covered incidentally through
`test_broker.py`. Covers measured-spread conversion/scale/floor/fallback, the
rollover schedule against a naive reference, the sum-to-7 config guard, and the
swap points→cash conversion. Plus measured fills and schedule-aware swap through
the broker, and `test_resample.py`'s spread assertion rewritten (it asserted `max`).

`tests/test_selftest_ma_cross.py` passes unchanged, which is what proves neither
the fill path nor the swap default was altered.

## Open after this session

- **`commission_per_lot` resolved: deliberately 0.** The target account is Exness
  **Standard**, which is spread-only — the dealing cost is already inside the
  spread and charging again would double-count it. Asserted in tests rather than
  left as a bare zero, because invariant 5 exists precisely so a zero cost is
  never mistaken for an unfilled field.

  This also cross-checks the spread work: `scale: 0.56` was calibrated against
  Exness's own recorded median of $0.200, and $0.200 on gold *is* Standard
  pricing — Raw Spread quotes roughly half that and bills the difference as
  commission. So the calibration and the zero commission describe the same
  account, which is what makes the pair of them trustworthy rather than two
  independent guesses that happen to coexist.

  With that, every input in `costs.yaml` is now either measured or read off the
  specification, except `slippage: 0.10` — a modelling assumption by nature, and
  always will be.
- **Known limitation, deliberately accepted:** spread is charged as ONE crossing
  at the ENTRY bar's spread. A position entered calm and stopped out during a
  news spike is charged the calm spread. Splitting it half-at-entry /
  half-at-exit is more honest but changes every existing result; deferred, and
  pinned by a test so it stays a decision rather than an accident.
- `scale: 0.56` is **gold-specific and account-type-specific**. GBPUSD/EURUSD will
  each need their own overlap comparison, and it should be re-derived if the
  Exness account type changes.
- `XAUUSDm` deliberately stays on `mode: session` — it is a reconciliation
  reference now, not a research pair, and changing it would perturb the one
  comparison baseline.
- Working tree still **uncommitted** across four sessions now: dashboard/COT,
  Dukascopy, macro fixes, and this.
- `docs/definitions.md` and `docs/kill_criteria.md` — still empty, still yours,
  and now unambiguously the only thing on the critical path.
