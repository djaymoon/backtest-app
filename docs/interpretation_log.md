# Interpretation log — PCR

Every place the source is ambiguous, or where a rule was **added** that the
source does not state. Two categories, and the distinction is load-bearing:

- a **reading** resolves an ambiguity *in* the source;
- an **addition** is a rule invented here.

If the conformance script hits its benchmarks, "the source's rules produce 90%"
and "the source's rules plus my additions produce 90%" are indistinguishable
unless both are computed. So every addition is computed both ways, and the
selection rule is fixed in advance: **an addition stays or goes on whether it
reproduces the video's worked examples — never on which gives the better
survival rate.**

**Provenance of this file.** Entries 1–13 are transcribed from
`instructions/pcr-layer1-brief.md` §2. Entries 14–19 were settled on 2026-08-19
while drafting `docs/definitions.md` (bucket 1 task 3.5) and during the `D1NY`
build (task 3).

> **Numbering discrepancy to resolve.** The brief's §2 table numbers the feed
> mismatch as entry **13**; `instructions/bucket-1-instructions.md` §ME-E refers
> to the same decision as "interpretation entry **15**". This file follows the
> brief, as the later and more complete document. Anything citing entry 15 for
> the feed mismatch means entry 13 here.

---

## Trial ledger

**Configurations evaluated: 4**

`{touch, close} × {guard, no guard}` — declared before any of them was run, per
bucket 1 §ME-A3. This number feeds the Bailey-style false-positive arithmetic
later, where a mis-stated trial count invalidates the conclusion rather than
merely blurring it. **Increment it every time an alternative is computed**,
including sensitivity checks on entries 3 and 14.

Nothing has been run. No configuration has been evaluated against data yet.

---

## Entries

| # | Ambiguity | Type | Chosen | Rejected / reason |
|---|---|---|---|---|
| 1 | D1 anchor | reading | **17:00 America/New_York, DST-aware** (`D1NY`) | Fixed 21:00Z (his broker's session — yields a 1-hour Friday bar every winter week); fixed 05:00Z (inferred from a chart clock setting, which is display-only). Evidence in bucket 1 §ME-E |
| 2 | Swing comparison | reading | **Highs only** for a swing high, lows only for a swing low | Whole-candle containment — outside bars could then never form swings, making the source's outside-bar section (11:20–12:13) an impossible case |
| 3 | Equal extremes | reading | **Strict `>`** — a tie is not a swing | `>=`. Coin-flip; sensitivity check later. See entry 14, which extends this to the bar terms and explains why it must |
| 4 | Swing lookback | reading | **1 each side** (`swing_lookback`, default 1) | Larger N shifts the day-3/4/5 numbering the stated figures assume |
| 5 | Overlapping swings | reading | **Older swing wins** | Newer wins — not evaluable in real time. Also rejected: a rolling-window trend filter, which adds a tunable lookback and makes collision resolution parameter-dependent |
| 6 | Sunday session | reading | **No rule needed** — at a 17:00 NY boundary the market open coincides with the bin edge | A merge rule, and a separate Sunday stub. Both were artifacts of a wrong anchor. **Confirmed empirically 2026-08-19**: the weekly reopen lands on the bin edge in both DST regimes, measured offset 0.0 |
| 7 | Weekend-straddling swings | reading | **Valid** — consecutive bars are consecutive bars | Invalid. Not addressed in the source |
| 8 | Continuation trigger | reading | **Touch** primary; **close** computed alongside | Close-only. The §8 benchmark check uses `close`, because his figures come from his backtest with his rule (9:29) |
| 9 | Umbrella vs sandwich | reading | **Sandwich wins** — no trade | Umbrella wins. Sandwich is the general rule, and the asymmetry favours it: the rule can only remove setups, so an error suppresses results rather than inflating them |
| 10 | Inside-bar C3 | reading | **Tradeable, tagged** | Exclusion. Geometry is valid; R:R screens the poor ones (§3.2) |
| 11 | C4 guard | **ADDITION** | **Retained** — the source does not state it | Omission. Selection rule pre-committed: it stays or goes on worked-example reproduction, never on which survival rate is better. **If Layer 1 fails conformance, this is the first thing to pull** |
| 12 | Entry timing | **ADDITION** | Bar open — the earliest causally-clean moment and the worst realistic price | The source specifies no mechanical entry time. Not load-bearing for the conformance script, which measures level survival rather than P&L; becomes load-bearing in bucket 3 |
| 13 | Feed mismatch | reading | **Accepted and logged.** His feed is one hour offset from ours in winter, identical in summer | Copying his session — see entry 1. Handled in bucket 1 §ME-C2: worked examples are compared against **both** grids over the video's window, because those dates are EST |
| 14 | Strictness across the bar terms | reading | **`strict` for swing point, inside bar AND outside bar — one decision** | Per-term strictness. Entry 3 fixed it for swings only. Uniformity is forced by the **sandwich↔double-swing equivalence**: that proof reads the same four inequalities in both directions, so a mixed setting would make an outside C2 followed by an equal-high C3 a sandwich under the bar formulation and not a swing under the swing formulation. The two would diverge on real data and the sandwich term would silently stop being the swing rule |
| 15 | Swing sweep trigger | reading | **`wick`, and the same trigger governs invalidation** | `close`. Matches §8's draw rule, which counts a draw reached on a wick. Applying one trigger to the draw and another to the level that produced it would make the two incomparable; and a stop resting at a level is filled by trade, not by settlement |
| 16 | Umbrella containment | reading | **`inclusive`** — a body reaching exactly to the wick's extreme is inside it | `strict`. Decided on the §ME-A1 asymmetry argument: inclusive detects *more* umbrellas, and an umbrella can only add an `umbrella_oppose` no-trade or an `umbrella_agree` tag — never manufacture a setup. An error therefore suppresses results rather than inflating them |
| 17 | Degenerate umbrella geometry | reading | **A zero-height WICK yields no umbrella; a zero-height BODY does.** Deliberately asymmetric — see below | Mirroring the two. A wick with no extent is not an interval and cannot contain anything; a zero-height body is an ordinary point that either lies in a real interval or does not, and under entry 16 (inclusive) it does |
| 18 | `pool_lookback` horizon | reading | **Declared but unused in Layer 1; value deferred** | Inventing a number. The brief gives no horizon and no §8 measurement reads one, so there is nothing to calibrate against. The symbol exists so Layer 2 has a name to bind; Layer 1 must not read it |
| 19 | XAUUSD anchor | **DECISION** | **17:00 New York, the same anchor as EURUSD** | A gold-specific 18:00 anchor. See below — this one needs more than a table row |

---

## Entry 17 in full — why the two degenerate cases do NOT mirror each other

Written out because the two rules look inconsistent, and the next reader's
instinct will be to "fix" one of them.

They are not the same shape. **Resolution 2 is about the CONTAINER; resolution 3
is about the CONTENTS.**

- A **wick with no extent** is not an interval. `upper_wick(C2)` when C2 closes
  at its high is a single point, and a point cannot contain anything. There is
  no umbrella because there is no container.
- A **body with no extent** is an ordinary point. A point either lies inside a
  real interval or it does not, and under entry 16 (inclusive containment) a
  point on the boundary lies inside. There is a container, it has extent, and
  the contents fit.

**The error direction confirms it**, on the same §ME-A1 asymmetry that settled
entries 9 and 16: inclusive containment creates *more* umbrellas, opposing
umbrellas cancel setups, so an error in this direction **suppresses** results.
Excluding the zero-height body would push the other way and *add* setups, which
is the direction this project does not accept errors in.

**And it is not a curiosity.** On a 5-decimal FX quote, exact ties are common
enough that §ME-C makes them a **mandatory blind-fixture category** — so this
case will be marked by hand, not left to be discovered by a detector.

**The residual, closed with no new rule.** Both wicks qualify only when C2 is a
doji with non-zero wicks (`open(C2) == close(C2)`, so the wicks meet at a point)
and C3's body sits exactly there. The umbrella then has two draws at the same
rate — which is the `umbrella_oppose` condition by definition, and resolves the
way it already does: no trade. That follows from §ME-A1, not from the source.

---

## Entry 19 in full — why gold keeps the 17:00 anchor

Recorded because gold's weekly open sits 60 minutes off the bin edge on **645 of
645** weeks, and an unexplained standing deviation is indistinguishable from
noise. (It no longer *emits* 645 warnings — the guard was measuring each week
against zero rather than against its own regime's median. Fixed, it flags 30 of
653, which is a holiday list.)

**The measurement.** Spot gold's trading week opens **18:00 New York** and closes
16:59 New York; EURUSD opens **17:00** and closes 16:59. So on a 17:00 anchor
gold's weekly open sits 60 minutes after the bin edge, in both DST regimes, on
every week in the store. `dukascopy.py`'s own module header already stated gold's
week as "18:00-to-16:59 New York", written when gold was the only pair imported.

**Why that is not an anchor error.** Gold's 60-minute gap is a **daily
maintenance break**, not a late weekly open: 0% of peak minutes fall in the
17:00–18:00 New York hour on *every* trading day, and gold's median D1NY bin
holds **1,380** source minutes against EURUSD's **1,438** — exactly the missing
hour. The break sits at the start of every bin, and the weekly figure is just
the first instance of it.

**Why 17:00 rather than 18:00 for gold.** The anchor's claim is about the daily
**close** boundary, and both instruments close at 16:59 New York — measured
close offset **0.0** for gold in both regimes. Anchoring gold at 18:00 would put
its bin edge an hour *after* its own daily close, cutting each session an hour
early and leaving a stray hour to spill somewhere. It would also make the two
instruments' daily bars non-comparable for no gain.

**What this costs.** Gold's first bar of each week covers 23 hours of market
rather than 24. That is a property of the venue, not of the grid, and it is
identical to what the other 1,380-minute bars already carry.

**Consequence for the guard — settled 2026-08-19.** The weekly-open offset's
LEVEL is instrument structure and cannot distinguish a correct gold store from a
mis-anchored one: both read 60. So the guard does not check its level. It checks
that the level is **constant across the (DST regime × year) cross-product**,
which needs no declared constant and no per-instrument value — gold's 60 is
constant, and a grid on a fixed UTC hour reads one value in summer and another
in winter. A per-instrument declared expectation was considered and rejected: it
would have been the only number in `config/instruments.yaml` with no independent
cross-check (a `point` is derived from the export's own decimals and the
importer raises on mismatch), and it would have put a **venue** property in a
file whose header says it holds **instrument** properties.

The measured value is stamped into every `.meta.json` as
`weekly_open_offset_minutes` regardless, so a change stays visible.

**Cost of getting this wrong, recorded because it nearly shipped.** The guard's
first version delimited trading weeks by counting Sunday-labelled bins. A
spilled sliver is Saturday-labelled, so it attached to the previous week and its
bin end coincided with the next week's open — reading a close offset of 0.0 for
an anchor that was a full hour wrong. Measured before the fix: an 18:00 anchor
read 0/0 in both regimes on EURUSD. Weeks are now delimited by the M1 data's own
weekend gaps.

---

## Rule changes prompted by a worked-example disagreement

None yet — no comparison has been run.

Per bucket 1 §ME-C3, every rule change that comes out of a worked-example
disagreement gets logged here, tagged with the date that prompted it. **This is
the count that decides whether validation is still usable**: two is a footnote,
fifteen means it is dead, and that needs to be visible before it flatters
anything.

| date that prompted it | term | change | why |
|---|---|---|---|
| — | — | — | — |
