# 2026-08-01 — Spread stops being a guess

*(Third session on 2026-08-01, after the Dukascopy import and the COT expansion.)*

## Headline

Gold's spread is no longer a placeholder. `config/costs.yaml` now charges each
fill the spread the market **actually recorded on that bar**, scaled by a factor
measured against Exness's own quotes rather than assumed. The calibration came
out of data already sitting in the repo. 179 → **205 tests**.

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

## Tests

179 → **205 passing.** New `tests/test_costs.py` (17) — no cost-specific test file
existed before; cost behaviour was only covered incidentally through
`test_broker.py`. Plus measured-mode fills through the broker, and
`test_resample.py`'s spread assertion rewritten (it asserted `max`).

`tests/test_selftest_ma_cross.py` passes unchanged, which is what proves the fill
path itself was not altered and that `measured` did not leak into flat/session.

## Open after this session

- **`commission_per_lot` and the two swap rates are still fabricated on every
  pair.** These are published EXACT values in the MT5 symbol specification — not
  estimates that need modelling. They now matter more than the spread did:
  swap compounds on every position held overnight, and a wrong sign on the short
  swap flips the economics of an entire strategy direction.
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
