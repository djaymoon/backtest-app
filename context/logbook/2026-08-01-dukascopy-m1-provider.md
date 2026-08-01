# 2026-08-01 — Dukascopy M1 provider, timeframe derivation, and an O(n²) in the broker

## Headline

Built the Dukascopy M1 import path (provider + resampler, 38 new tests, suite now
**165 green**) and imported gold as a **mid** series: 4,427,203 M1 bars plus seven
derived timeframes, 2014-01-14 → 2026-07-17. The repo goes from 3,848 D1 bars to
52,960 H1 training bars. Separately, profiling the engine at M1 scale found a
genuine quadratic in `Broker.closed_equity` that made M1 backtests impossible;
fixed.

The session ran ask-only at first (the bid export arrived mid-session), which is
why so much of the reasoning below is about price side — the importer refuses a
one-sided import by default, and that refusal is what made the wait deliberate
rather than accidental.

## What changed

**1. The data was sanity-checked before any code was written.** 4,440,119 M1
bars, 2014-01-14 00:00 → 2026-07-17 00:00. Clean on every rule the importer
enforces: no duplicate timestamps, sorted, no NaN/non-positive prices, no
`high < low`, nothing outside `[low, high]`.

**2. The UTC claim was verified, not trusted.** The week opens Sun 22:00 UTC
Apr–Oct and Sun 23:00 Nov–Mar, closing Fri 20:59 / 21:59 respectively. Both
regimes land on **18:00 → 16:59 New York**, and the boundary moves by exactly one
hour across every US DST transition in twelve years. That seasonal shift is the
part that matters: a feed stamped in New York time would show a *constant*
boundary, and a fixed-offset feed would shift but sit at different absolute
hours. So Dukascopy's clock coincides with broker time (`Etc/UTC`) and nothing is
converted — but `verify_clock()` re-checks it on every import, because if the
zone were ever wrong nothing would raise; every candle would just land silently
on the wrong day.

**3. Reconciled against the Exness D1 store** over 3,842 overlapping days. Close
correlation **0.99999966**. Every residual difference is explained:

- A stable **+0.25 to +0.45 price offset**, flat across all 13 years with no
  drift — that is the bid-ask spread. The export is ASK; Exness D1 is BID.
- 6 days in Exness only: five are **Good Friday** (Dukascopy correctly has no
  ticks; Exness prints a thin bar), plus 2014-08-24.
- 47 days in Dukascopy only: 37 Sundays, 35 of them in 2017, when Exness simply
  had no Sunday bar.
- Largest non-stub outlier, 2025-10-10 (+$9.18): the two feeds' **Friday closes
  differ by about an hour**, and gold moved hard in that hour.
- 2026-07-17 contains exactly **one minute** of data.

**4. `btlab/data/resample.py`** — M1 → M5/M15/M30/H1/H4/D1/W1. Three rules carry
the correctness, and all three are about *not inventing data*:

- **Never forward-fill.** A period with no source minutes produces no bar. A
  synthetic flat candle over a weekend is indistinguishable from a real one to a
  strategy, and would let it "trade" a shut market.
- **Drop the incomplete tail.** The source ends mid-period, so the final bin's
  high/low/close are partial — and it is exactly the bar an engine treats as most
  recent. Only the *final* bin can be judged this way; for any earlier one,
  "no more minutes" means the market was closed, not that the data ran out. This
  is what removes the 2026-07-17 one-minute stub.
- **Anchor the grid to a fixed epoch** (1970-01-04, a Sunday, for W1), not to the
  data. Otherwise re-importing a longer export silently renumbers every
  historical candle.

**5. `btlab/data/dukascopy.py`** — a sibling of `importer.py`, not a branch
inside it: the layout, clock, volume units and price side all differ, and
pretending otherwise is how a feed ends up mislabelled. It pairs bid+ask into
mid, drops closure bars, verifies the clock, and fans out every timeframe,
recording source hashes, resample rule, price side and measured spread in each
`.meta.json`.

- **Closure bars**: 12,913 minutes (0.29%) are flat-OHLC **and** zero-volume —
  carried-forward dead ticks — and are dropped. The conjunction is the point: a
  further 12,477 are flat-OHLC *with* real volume, which is genuinely thin
  trading, and dropping on flatness alone would delete real data.
- **Volume units**: Dukascopy volume is a float (median ~0.03), not an MT5
  integer tick count. `real_volume` is now **float64 across the whole store** —
  the old int64 cast would have zeroed the entire column.
- **Measured spread**: pairing bid and ask yields a real per-minute spread series
  stored in `spread` as MT5 points. That is strictly better information than the
  session-averaged placeholders in `config/costs.yaml`.

**6. One-sided import is refused by default.** The engine takes candle prices
as-is for SL/TP *triggers* while charging spread separately as *cash*, so
ask-side candles put every long stop ~$0.36 too far away and every long
take-profit ~$0.36 too close. The cash accounting stays correct; the trigger
logic silently skews, always in the strategy's favour — roughly 3.5% on a $10
gold stop. `allow_single_sided=True` exists to accept that deliberately, and
stamps `price_side` in the meta so it can never later be mistaken for mid.

**The mid construction then verified itself.** Against the Exness D1 store, the
ask-side median offset was **+0.359**; after pairing bid and ask it is **+0.145**
— essentially the predicted half-spread — and correlation rose from 0.99999966
to 0.999999895. The measured spread median (0.327) independently matches the
offset that first revealed the file was ask-side. Three separate measurements
agreeing is what makes this trustworthy rather than plausible.

**7b. The store is internally consistent.** H1 rebuilt from the stored M1 matches
the stored H1 to 0.0000000000 on every OHLC field across all 73,886 bars, and all
eight timeframes read back through the split-aware `loader.py`.

**Measured spread is flatter than the cost model assumes.** By UTC hour the
median sits at $0.31–0.34 all day, widening to $0.40 at the 22:00 rollover.
`config/costs.yaml` currently guesses london 0.20 / newyork 0.25 / asia 0.35 —
so the London number is optimistic by roughly 50%. That is Dukascopy's spread,
not Exness's, so treat it as the *shape* to calibrate against rather than as
your fill cost.

**7. `Broker.closed_equity` was O(bars × trades).** It computed
`sum(t.pnl for t in self.trades)` on every access, and the engine loop reads it
once per bar. Profiling 150k M1 bars: that generator ran **212,203,975 times —
35% of total runtime**. Invisible at D1 (3,848 bars × ~50 trades), fatal at M1.
Replaced with a running `_realized_pnl` accumulated in `_close()`. Accumulation
order is unchanged, so results are bit-identical — and
`tests/test_selftest_ma_cross.py` is the proof, which is exactly what that
known-answer test is for.

**8. Fixed a live bug in `import_all()`.** `parse_filename` was called *outside*
`import_csv`'s `try`, so any unrecognised filename in `data/raw/` aborted the
whole MT5 batch with an uncaught `ValueError` — which the Dukascopy CSV sitting
there was already doing. It now skips Dukascopy exports with a pointer to the
right command, and quarantines other unparseable names instead of crashing.

**9. Scaling, measured rather than guessed** (the open question from this
session). Import is a non-issue: 16.3s end-to-end for all eight timeframes,
142 MB on disk, M1 being 99 MB of it. The real constraint is the backtest loop
and memory — see "Open" below.

## Tests

**165 passed** (was 127). 38 new: `tests/test_resample.py` (13) and
`tests/test_dukascopy.py` (25).

**10. `.gitignore` updated for bulk data.** The previous policy tracked all of
`data/raw/` and `data/store/`, written when raw data was a 230 KB daily CSV. The
Dukascopy exports are 273.8 MB each and `M1.parquet` is 124.8 MB — all three
exceed GitHub's hard 100 MB per-file limit and would be rejected on push, after
putting ~850 MB into history permanently. Raw M1 exports and the M1/M5/M15/M30
parquets are now ignored; H1 and up (~4.5 MB) stay tracked so a fresh clone is
still runnable. The `.meta.json` files stay tracked even where the parquet does
not, so provenance survives.

## Open after this session

- **Keep the Exness store (`XAUUSDm` D1).** The plan was to drop it once
  Dukascopy landed, but it earned its keep this session: it is the only
  independent price feed in the repo, it is what caught the ask-side offset and
  then confirmed the mid construction, and it costs 172 KB. Recommend keeping it
  purely as a reconciliation reference — it is not in any run config, so it costs
  nothing else.
- **M1 backtests remain expensive even after the fix** — ~3,550 bars/s, so a full
  M1 run is ~21 minutes, and a multi-timeframe M1 `Feed` holds ~600 MB (284 MB
  frame + ~249 MB of precomputed visibility indices). Prefer H1/H4 for research
  and drop to M1 only to confirm. The fix removed the *quadratic*, not the
  constant.
- `config/costs.yaml` has an `XAUUSD` entry, still **placeholders** — though the
  store now carries a measured spread series to calibrate against. Data source is
  not execution venue: the candles are Dukascopy, the costs must model Exness.
- **Splits are unchanged and now much better populated**: H1 train 52,960 /
  validation 11,828. Worth deciding whether 2014–2023 is still the right train
  boundary now that intraday data exists.
- `docs/definitions.md`, `docs/kill_criteria.md` — still empty, still yours. They
  are now the *only* thing blocking intraday concept work; the data no longer is.
- Working tree still carries the uncommitted dashboard/COT changes from
  2026-07-31, plus everything above.
