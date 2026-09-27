# 2026-08-19 — The D1NY store, the fixture format, and six drafted terms

**Headline.** Bucket 1 tasks 1–4 done: the runner now refuses non-backtest modes,
the unaccounted `ask < bid` minute is identified as one of three feed-stall
episodes in a single 15-day window, the `D1NY` 17:00-New-York daily store is
built and verified for both instruments, `load_fixture()` is real, and six D1NY
terms are drafted, resolved and waiting at a review gate. 499 tests green, up
from 429.

---

## Task 1 — `mode: display` can no longer backtest the holdout

`run_batch` guarded only `holdout`. `display` was a legal mode that set
`lo, hi = None, None` — the full store — and made `split_start()` return `None`,
so `Feed.tradable_from` was `None` and every bar including every warmup bar was
tradable. The run then recorded `mode="display"` into a column whose own schema
comment reads `train | validation | holdout`, filing the contamination as an
oddity rather than an alarm.

The guard went in at the **runner**, not the loader: `display` returning the full
store is correct, and the read-only dashboard is its only legitimate consumer, so
truncating it would break the legitimate caller to stop the illegitimate one.

One deviation from the spec, deliberately: the check is in **`run_one` as well as
`run_batch`**. `run_batch` delegates there, but `run_one` is a public entry point
tests and ad-hoc callers reach without a config, and guarding only the batch
leaves the hole open on the path that has no config behind it.

## Task 2 — the ask<bid minute is `2025-02-21 09:43`, in HOLDOUT

Not 2015-05-06. The supplied Bund-selloff hypothesis was offered as a hypothesis
and is wrong; that date does carry a defect, but a different one — a thin H1 bar
at 41.7% of its slot median.

**It is not timestamp misalignment.** Both raw exports contain exactly the same
4,678,196 timestamps — zero minutes present in only one file. The mechanism is a
**stale ask-side tick stream during a fast move**: at 09:43 the bid ran
1.04741 → 1.04757 → 1.04755 on 57.6 volume while the ask sat at 1.04744–1.04750
on 20.8 and never tracked it, closing 10 points below the bid. Neighbours are
*wide, not crossed* on close (+4 to +14 points against a 3-point median).

The distribution in time is the real finding. Counting minutes where one side was
flat-and-zero-volume while the other was active gives **34 in twelve and a half
years — and all 34 fall on three dates inside a 15-day window**:

| date | dead side | minutes | span |
|---|---|---|---|
| 2025-02-21 | ask | 2 | 09:41–09:44 |
| 2025-03-03 | ask | 25 | 10:32–10:56 (contiguous) |
| 2025-03-07 | bid | 7 | 01:46–01:52 (contiguous) |

Three contiguous single-side stalls, ask-dead 27 : bid-dead 7. The crossed minute
sits inside the first. The surviving side's volume median is 0.56× a normal
minute but its p25 is identical (50.0 vs 51.7) — these are quiet minutes, not
extreme ones; the distinguishing feature is one feed stalling.

**No data or config changed.** Classification is the author's (§ME-D), and this
is a **holdout-side** data-quality look — a third case beyond the train/validation
split the spec anticipated, and one for the register.

## Task 3 — the `D1NY` store

**EURUSD 3,248 bars** (train 2,073 / validation 775 / holdout 400);
**XAUUSD 3,227** (2,056 / 774 / 397). Both rebuild bit-for-bit identical, and all
four existing `D1` hashes are unchanged before and after.

### Why it is built from the store's M1, not the raw CSVs

Deriving it inside `import_dukascopy` would mean re-running that pipeline to add
a timeframe, which rewrites `D1` — turning "the existing D1 is byte-identical"
from a fact into a claim about pipeline determinism. Reading
`data/store/{PAIR}/M1.parquet` makes both guarantees trivial. The cost is that a
raw re-import will not refresh it, so the meta records `source_m1_sha256` and
`load_candles` warns (never raises) when they diverge.

### Naive-local binning, and why absolute-time arithmetic is wrong

Bin labels are computed by converting to New York wall time, flooring to the
17:00 boundary **in naive local time**, then re-localizing. The obvious version —
subtract 17h, floor, add 17h in absolute time — is wrong on a transition day,
which is only 23 absolute hours long: it puts every minute after the spring-forward
into the wrong bin. 17:00 local is never ambiguous or nonexistent (US clocks change
at 02:00), so `tz_localize` is given no ambiguity policy and will raise loudly if
that ever stops being true.

Every bin is exactly 24 absolute hours, verified across all 3,248 bars.

### The labels run Sun–Thu, and that is forced

Open-labelling is not a choice: `Feed` computes a candle's close as
`time + bar_duration(tf)` and nothing else, so any other label breaks the
closed-candle invariant for this timeframe. The bin covering **Monday's** session
therefore opens **Sunday** 17:00 New York, and the store holds 649 Sunday-dated
labels. The spec's "no Sunday bar" is true only in the sense that matters —
there is no Sunday *sliver* and no merge rule — but the labels are what they are.

Hence the stored `session_date` column, the one column outside
`CANONICAL_COLUMNS`. It is not a convenience: the nine sub-20-hour bars are
labelled Dec 24 and are **Christmas Day sessions**. Naming a bar by its label is
wrong by a day.

### The anchor guard — three wrong turns before it worked

The tempting assertions — labels at 21:00/22:00 UTC, bins of 24 hours — are
tautologies of flooring to a local 17:00 grid. They hold for a wrong anchor
exactly as well as a right one. So `check_session_anchor()` tests the empirical
claim: a trading week opens on a bin edge and closes on one. (Everything else
follows — a 24h grid pinned at both ends of a week has its phase fixed mod 24h.)

Getting there took three corrections, and the sequence is the point.

**First**, the guard was written to abort on the week-OPEN offset and shipped
with a docstring claiming it caught the fixed-21:00Z anchor §ME-E ruled out. A
synthetic test then appeared to show it did not — reading 0.0 in both regimes —
so the open check was demoted to a warning and the docs rewritten around
"the offsets are blind to this".

**Second**, the author's own arithmetic disagreed with that finding and he asked
for the experiment to be re-run against real EURUSD M1 re-binned at fixed
21:00Z, rather than against the synthetic. It read **open 60, close 1380** in
EST — exactly his numbers. The synthetic had the geometry **inverted**: it built
a fixed-offset FEED on a correct GRID, when the rejected alternative was a
correct feed on a fixed-offset GRID. Those are different shapes, and the wrong
one was degenerate.

**Third**, and worse, a review found a real bug underneath. Weeks were delimited
by counting Sunday-labelled bins. A spilled sliver is **Saturday**-labelled, so
it did not start a week — it attached to the END of the previous one, and its
bin end coincides exactly with the next week's real open, so the close offset
computed as **0.0** for an anchor a full hour wrong. Measured: an 18:00 anchor
read 0/0 in both regimes on EURUSD. The same line merged whole weeks wherever a
Sunday-labelled bin was missing — EURUSD 2 groups of 9 bins, XAUUSD 4 of 13,
every one a Christmas/New Year boundary, i.e. precisely the boundaries most
likely to expose a fault, and never measured at all.

**What it looks like now.** Weeks are delimited by the M1 data's own weekend
gaps — a gap spanning a Saturday, reusing the test `validate_candles` already
applies — and each edge is measured against the bin its edge minute actually
falls in, so a sliver cannot own a week boundary. Four checks, every one
aborting:

- **week-CLOSE offset per DST regime**, absolute and non-tunable. The primary
  proof. Per regime because pooling hides a seasonal fault: EDT weeks outnumber
  EST 427:225, so a pooled median over a winter-only fault reads 0.0.
- **the sliver test** — every bar's `session_date` must be a trading day.
- **week-OPEN offset CONSTANCY** across the (DST regime × year) cross-product.
  Not its level — see below.
- **bins per week** — nothing above the modal count.

Verified by measurement rather than assertion: **every** anchor from 15:00 to
21:00 New York, and a fixed 21:00Z grid, now aborts on both instruments, while
17:00 passes on both. The fixed-21Z grid trips all four.

A vacuous pass is reported rather than shown green: fewer than two eligible
cells emits a "NO POWER" warning.

### Gold reopens an hour later than EURUSD

The guard then fired on XAUUSD — a **true positive about gold**. Its weekly open
sits 60 minutes after the bin edge in both regimes, on 645 of 645 weeks, with a
close offset of 0.0 throughout. Confirmed three ways: spot gold reopens **18:00
New York** against EURUSD's **17:00**, both close 16:59, and `dukascopy.py`'s own
header already stated gold's week as "18:00-to-16:59 New York" — written when
gold was the only pair.

So the open offset's **level** is instrument structure and must not abort — but
its **constancy** must. Gold's 60 is the same in both regimes and every year; a
grid on a fixed UTC hour reads one value in summer and another in winter. That
formulation needs no per-instrument declared constant, which was the design
first proposed and then rejected: it would have been the only number in
`config/instruments.yaml` with no independent cross-check, and a **venue**
property in a file whose header says it holds **instrument** properties.

A side effect worth having: gold's warning was firing on 645 of 645 weeks —
saturated, and therefore carrying no information at all, under a correct anchor
and a wrong one alike. Measured from each week's own regime median instead, it
flags **30 of 653**, which is a holiday list.

### Split boundaries: no code was needed

"The bar's label decides" is already implemented. `load_candles` filters on
`time`, and on this grid `time` **is** the label. On real EURUSD **no bar
straddles either boundary** — both fall inside a market closure — so the explicit
per-boundary test is synthetic, against the sandbox's Wednesday holdout edge.

### Every absent bar is accounted for

3,264 calendar session bins are expected; 3,250 exist; **all 14 absences have
zero source minutes** and are either a **New Year's Day session** (9 of them, the
years 31 Dec fell Sun–Thu) or the declared **2024-12-01 → 12-07 exclusion week**
(5). The weekday spread the spec read as evidence of mislabelling (651/650/650/
650/649) is just the calendar: weekday slots have different expected counts, and
New Year's Day walks across weekdays. Three Monday-session bars are absent, not
two: 2017-12-31, 2023-12-31 and 2024-12-01.

The two bars between the 3,250 raw bins and the 3,248 stored are the documented
drops — the incomplete final bin, and `2024-10-09 21:00` left at 8.2% of its slot
median by the declared October exclusion.

## Task 3.5 — six terms drafted, stopped at the review gate

`docs/definitions.md` now carries **swing point, inside bar, outside bar,
sandwich, umbrella, liquidity pool**, all on `D1NY`, in the house five-part
format, every parameter a symbol with a default.

Two things worth keeping:

- **The sandwich is implemented as the double-swing test**, not as two bar
  classifications, and the equivalence is proved in four lines in the document.
  Written that way it cannot drift out of agreement with the swing rule, because
  it *is* the swing rule.
- **Stateless terms say so.** Inside bar, outside bar and sandwich have no
  lifecycle — they are classifications of fixed candle sets. Inventing a
  `fresh → broken` transition to fill the format's states section would be a rule
  the source does not state.

**Six `[BRIEF SILENT]` markers** are flagged for the author rather than resolved:
swing-sweep trigger (wick vs close); inside- and outside-bar strictness (entry 3
fixes strictness for *swings* only); and three on umbrella — containment against
the wick boundary, degenerate zero-height wicks, and which wick wins when both
qualify. Plus `pool_lookback`, for which the brief gives no horizon at all.

Recorded but not fixed: three of these parameters are categorical
(`strict | inclusive`, `wick | close`) and `registry.py` compares parameters with
`<` / `>` and ignores `type:` / `enum:`, so a categorical knob is **not currently
expressible** in `params.yaml` (audit item C4).

## Task 4 — `load_fixture()` is real

Was a dead three-line stub reading `data/fixtures/<name>.parquet`, called by
nothing. Now `btlab/data/fixtures.py`: one directory per fixture holding
`bars.parquet`, `marks.json`, `meta.json`.

**Bars are copied, never referenced by date range** — a fixture addressed by
dates changes meaning on the next import with nothing raising, the same
representation-too-coarse shape as the defects already in the register. The
source store's sha256 is recorded beside the copy, and divergence **warns**
rather than raises: the frozen copy is still valid, and the drift is information.

`meta.json` records the **git sha of `docs/definitions.md` at marking time**.
That field is what the whole exercise is for — "I marked this before I saw
results" is a claim; a committed sha is evidence — so it is validated as an
actual git object sha, not merely present.

The two sets are addressable only with their set named: `load_fixture("blind/x")`
works, `load_fixture("x")` raises. `worked_examples/` additionally requires
`burned_region: true` and a `source`, because every day there is a recorded
withdrawal from validation's one-shot budget.

The round-trip test is **capable of failing**: it feeds a deliberately
disagreeing stub verdict and asserts the disagreement surfaces. A fixture whose
marks are trivially satisfiable is not a guard, and that failure shape is in the
register five times. A further guard cross-checks each mark's `session_date`
against the copied bars at its `bar_index` — on a session-anchored store those
two disagree exactly when one was transcribed wrong.

The comparison harness itself is **not** built; it ships with Layer 1.

## Five spec claims that were wrong

Recorded because a new standing rule in `CLAUDE.md` came out of it: a handoff
spec's citations and its claims about function behaviour get checked against the
actual file before a plan is built on them.

1. The definitions source was cited as the brief's §6; §6 is fixture conformance
   and the rules are in §3/§4. (Caught by the author.)
2. `verify_clock` "may mislead" — it runs on the M1 frame and never sees a daily
   bar. There was nothing to exempt.
3. "No Sunday bar" — 649 of them.
4. The straddling-bar example named `2021-12-31 22:00`; that was a Friday and
   this grid has no Friday label. No bar straddles that boundary at all.
5. "Two missing Monday-session bars" — three.

And two of mine, which is why the rule is phrased to cover self-claims and
fixtures alike. The anchor guard was documented as catching §ME-E via its offset
medians; a synthetic test then "showed" it did not, and the docs were rewritten
around that. **Both the original claim and the correction were wrong.** The test
had the geometry inverted, and a week-delimitation bug underneath it zeroed the
close offset for a whole family of wrong anchors. On the real store that grid
reads close **1380** and trips all four checks. Caught only because the author's
own arithmetic disagreed with the reported numbers and he asked for the
real-data re-run rather than accepting them.

## Tests

**499 passed** (was 429). New: `tests/test_session_store.py` (27),
`tests/test_fixtures.py` (39), plus 4 runner-mode tests. No test in
`tests/test_selftest_ma_cross.py` was touched.

Two of the session-store tests were rewritten mid-session after they were found
to encode the delimitation bug as a guarantee — one asserted
`close_median == 0.0` for a wrong anchor. The replacement builds a fixed-21:00Z
**grid** over a correct feed, which is the alternative that was actually
rejected, and asserts the loud numbers instead.

## Open after this session

- **Author's review gate on `docs/definitions.md`** — six `[BRIEF SILENT]`
  questions, then commit. Marking cannot begin until it is committed, because
  `meta.json` records its sha.
- **§ME-D: classify `2025-02-21 09:43`** — declared `FEED_EXCLUSION` with the
  three-episode evidence above, or accepted defect with a written reason. Note
  it is holdout-side, and that the 2025-03-03 stall is 25 contiguous minutes.
- **§ME-C1/C2: mark the blind fixtures and transcribe the worked examples.**
  Directories and loader are ready and empty.
- **Trial ledger** — `docs/interpretation_log.md` does not exist yet; the brief's
  §2 expects it with 13 entries and a count of 4.
- **`docs/kill_criteria.md`** still a stub; the brief gates §8 on it.
- Not refreshed: `tools/data_quality_audit.py` does not know about `D1NY`, so
  `docs/data_quality.md` omits it.
- `results/runs.sqlite` untouched — this session wrote no run rows.
