# 2026-08-08 — Making a thin bar impossible to ship quietly

**Headline:** Invariant 8 gains its second half. It said derived candles must
never *invent* data; it now also says a bar must be **dense** enough to be what
it claims, enforced by a standing slot-relative guard with thresholds read off
the two real stores. Point sizes move out of code into `config/instruments.yaml`
with the importer deriving and cross-checking them. `FEED_EXCLUSIONS` becomes
anchor-agnostic by measuring density rather than intersection. And every run row
now records `min_equity` and `bankrupt` — because all six runs in the store had
traded past zero and were reporting profit factors anyway (409 tests green, was
389; gold's parquet byte-identical throughout).

---

## Why this session happened

The EURUSD integration ended with two Dukascopy defects declared as exclusion
windows. That mechanism was right. The way one of them was *found* was not: the
frozen week of 2024-12-02 — 7,195 of 7,200 minutes dead — passed every validator
and reported a clean import. It surfaced only because someone counted minutes
per day afterwards. Then the fix for it left a second artifact one timeframe up,
found the same way.

The shape is worth stating plainly, because it is not a bug in anything:
`drop_closure_bars` behaved correctly, and **its correct operation is what
produced the hazard.** Any step that removes rows changes the composition of
every bar derived from them.

## What changed, and why

### 1. Density is now measured, and the measurement is slot-relative

A daily bar built from 5 of 1,440 minutes invents nothing and is still
indistinguishable from a real one — precisely the property forward-filling was
banned for. `resample.py` now counts source minutes per derived bar and compares
each against the median for **its own slot in the week**, `(dayofweek, hour-of-bin)`.

That refinement is the whole reason the guard is usable. The obvious rule — a
fraction of the timeframe's global median — flags the ordinary **Sunday session
bar**, which legitimately holds ~120 minutes against a weekday's ~1,440:

| Rule | EURUSD D1 | XAUUSD D1 | XAUUSD H4 |
|---|---|---|---|
| flat median, <50% | **666** | **662** | **840** |
| slot-relative, <50% | 21 | 45 | 137 |

660 false positives per pair is a guard that gets switched off in a fortnight.

**Thresholds come from the data, not from 1,440.** The lowest *legitimate* ratio
per timeframe, measured across both stores: H1 1.7%, H4 5.8%, D1 4.1%, W1 76.5%.
So H1 gets **no abort threshold at all** — 1/60 is the smallest non-zero ratio it
can express and gold hits it legitimately on Memorial Day, Columbus Day and
Thanksgiving, so nothing there can separate defect from holiday. It warns and
stops. D1 aborts below 2%, which still catches the December pathology at 0.35%.

The abort is overridable by `--allow-thin-bars`, following the existing
`--allow-skipped-sources` pattern. An abort with no escape hatch gets worked
around by lowering the threshold, which is strictly worse than a recorded flag.

Two things are stamped into every `.meta.json`: the thresholds, and **the
computed slot medians**. The medians are the part that matters later. A
*localized* defect cannot hide from a median computed alongside it, but a
*systemic* one can — a provider halving tick density from some year onward would
degrade the median in step with the data and this guard would stay silent
throughout. Stored medians let the next import compare against the last.

### 2. Exclusions drop by density, not by intersection

An exclusion is applied to M1, so which *bins* it damages depends on the resample
grid — and the grid is not fixed forever. Measured on the real October window
under four daily anchors:

| anchor | bin A | bin B |
|---|---|---|
| +0h | 95.8% | **0.0%** |
| +5h | 74.9% | **20.9%** |
| +12h | **45.7%** | 50.2% |
| +17h | **24.8%** | 71.2% |

The concern is real: at +5h a 20.9%-dense bar survives as an ordinary daily
candle — the December pathology reintroduced by the fix for the other defect.

**But the obvious remedy, "drop every bin the window touches", is wrong, and the
measurement is what shows it.** At every anchor the window also touches a healthy
bin, and on the current grid that rule would destroy a 95.8%-dense daily bar and
a 79.1%-dense weekly bar. Real data, deleted for nothing. At W1 it is sharper
still: a future five-minute exclusion would take out an entire week.

So the criterion is density. It is anchor-independent by construction — it
removes exactly the degenerate bin at each anchor above and keeps every healthy
one — and it collapses two mechanisms into one measurement with two dispositions:
a bin thinned by a *declared* window is dropped silently (it is accounted for);
anything thin for another reason warns or aborts.

### 3. Point sizes leave the code

`config/instruments.yaml` now holds the table, so adding NQ, SPY or an
international-broker CFD is one config line rather than a code edit. The importer
**derives** the point from the export's own decimal text and **raises** if it
disagrees with the declaration.

Derivation is a check, never a fallback, and the distinction is the point: an
undeclared instrument still raises. A value nobody declared is how the original
bug happened, and a sample-derived value is better evidence but still not a
declaration — an export that happened to quote coarsely over its window would
derive a tenfold-too-large point and be silently wrong everywhere downstream.

The observed **tick** is reported as a warning when it differs from the point,
never enforced: NQ ticks in 0.25 while quoting two decimals, so its point is 0.01
and its tick is 0.25. That divergence is a fact about the instrument.

One consequence worth recording: the test fixtures wrote prices like `2000.5`,
i.e. a one-decimal instrument, and the importer correctly refused them as
not-gold. The fixtures were never gold-shaped; nothing had ever looked.

### 4. A bankrupt run can no longer pass for a valid one

This is the half of the drawdown question that was not a missing feature.

Asked why the dashboard showed 377% and 457% drawdowns, the answer turned out to
be that neither the metric nor the formatter is wrong. `max_drawdown` returns a
fraction of peak equity and renders it correctly. Equity ran $10,000 → peak
$12,840 → **−$35,588**, and the broker kept trading: `ma_cross` sizes at a fixed
1.0 lot (~10× leverage on EURUSD, ~20× on gold) and `closed_equity` is
`starting_equity + realized_pnl`, unbounded below. **All six runs in the store
were bankrupt**, gold's included at 544.9%.

The margin model is portfolio construction and stays deferred. But a drawdown
above 100% is not a large number, it is a **degenerate** one — the peak it
divides by was never real, and the profit factor is computed over trades that
could not have been placed. `min_equity` and `bankrupt` now go on the run row
(via `_ADDED_COLUMNS`, per invariant 6), the run browser marks the row `BUST`,
and run detail replaces the PF subtitle with "NOT MEANINGFUL — TRADED PAST ZERO"
above a banner explaining why.

This matters *now* rather than later because `docs/kill_criteria.md` is the next
thing to be written and will carry a max-drawdown criterion — an acceptance
threshold against a metric that was meaningless on every run in the store.

### 5. `ma_cross`'s stop bound, and what it cost

`sl_distance.min` was `0.1`: sane for gold, and a **1000-pip stop on EURUSD**,
which is why no EURUSD run had ever recorded a single `sl` exit. Widened to
`0.0001` on request, and logged for what it is — **a guard traded away for
testability, not a fix.** Spanning every instrument's scale, the bound now admits
a 1-pip stop on gold and catches nothing. The real answer is per-instrument
parameter bounds in the registry, recorded as debt.

The known-answer self-test was **run, not read** (invariant 4's whole point):
10 passed, unchanged.

Re-run at a realistic 40 pips, EURUSD now exits **78 of 93 trades on `sl`**.

### 6. Housekeeping that turned out not to be

The Dukascopy XAUUSD sample runs had **no run config at all** — produced ad hoc,
quietly breaking the rule that makes `results/` safe to gitignore ("reproducible
from a run config + the data stores"). `smoke.yaml` now covers both gold stores.

## Verified, not assumed

- **409 tests green** (was 389). `test_selftest_ma_cross.py` run explicitly.
- **The guard fires.** A synthetic five-minute day aborts the import and leaves
  no store behind; `--allow-thin-bars` lets it through and says so; a
  slot-normal month passes with zero warnings. The cost `floor`, which never
  binds on real data by design, has a synthetic tight-quote case proving it can.
  None of this was verified only where the guard stays silent.
- **XAUUSD and XAUUSDm parquet byte-identical** to the pre-session baseline
  across two full re-imports, sha256 compared. Gold's point, exclusions and grid
  are unchanged, so a re-import had to be a no-op — and was.
- **Engine behaviour unchanged, by accident and usefully.** Re-running the gold
  smoke batch reproduced the one existing run that postdated the cost fix
  *exactly* (PF 0.572004, DD 5.448964). The runs whose numbers moved all predate
  commit `4db2ad6`, i.e. they were stale against the current cost model — which
  is its own small hazard now removed.
- **`docs/data_quality.md` written** by `tools/data_quality_audit.py`, covering
  every store. Of ~196,000 derived bars, **3 thin bars survive classification**,
  and two of them fall at the same instant in *both* instruments — independent
  markets do not go quiet together, so those are provider collection gaps.
  `2015-07-01 00:00` is the UTC leap second. US holidays are computed from their
  rules; a first pass used fixed month/day pairs and left 36 gold bars
  "unexplained" that were simply Memorial Day, Labor Day, MLK and Presidents'
  Day, all of which float.

## On the validation split

The EURUSD defect hunt read data inside the **validation** split (both declared
windows fall in 2024). Recorded deliberately, since the rule being protected is
one shot, no re-tuning: the split was examined for **data quality only** — OHLC
consistency, zero-volume rates, minutes per bar. No strategy was run on it, no
parameter was chosen against it, and no result was looked at. Excluding corrupt
minutes is not tuning; the conclusion was about the provider, not the market.

## Open after this session

- **The data layer is now frozen** until a strategy baseline exists. Anything
  found from here gets recorded, not chased. Nine-plus silent-corruption bugs
  across recent sessions were each worth finding, and that is also how a project
  spends a long time without a result attributable to a strategy rather than to
  infrastructure.
- **Spliced splits — next session, decided not deferred.** Train
  `[2014-01-01, 2017-01-01) ∪ [2022-01-01, 2025-01-01)`, validation
  `[2017-01-01, 2022-01-01)`, holdout `[2025-01-01, …)`. Verified to partition
  cleanly: every bar covered exactly once, no gaps, no overlap, 47.6% / 40.0% /
  12.3%, and the two train blocks balanced (EURUSD D1 927 and 931).
  Implementation is **one run per contiguous block with trades pooled**, so the
  engine never meets a seam — a spliced frame would hold an open position across
  a five-year gap and charge ~1,826 days of swap, and blend indicators across
  the discontinuity. Worth stating the methodological cost too: training on
  2022-24 while evaluating on 2017-21 puts the training set *after* the
  evaluation window, so knowledge of what happened later is a leak no code can
  guard. The holdout becomes the only genuinely clean read.
- **Deferred, recorded not fixed:** the margin model and position sizing
  (portfolio construction); per-instrument parameter bounds in the registry;
  EURUSD dashboard rendering verified at reader level only — the `BUST` marker
  and banner have unit coverage but nobody has looked at a rendered page.
- `macro-layer-audit-2026-08-03` is now **6 commits ahead of `main`**, with two
  sessions of work uncommitted on top and a branch name that no longer describes
  its contents.
- `docs/definitions.md` and `docs/kill_criteria.md` — still yours. The second is
  the natural next thing, and §4 above was done so that its drawdown criterion
  means something.
