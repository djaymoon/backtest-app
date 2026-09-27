# PCR Layer 1 — conformance script

**For: Claude Code. Hand over only after bucket 1 is complete.**
**Source: Hermes / Talaria Trade, PCR strategy, video 1.**

## What this is and is not

A **standalone pandas conformance script**. Not a `Strategy` subclass. No fills,
no position sizing, no P&L, no engine involvement.

It answers one question: does the mechanised bias logic reproduce the source's
stated **~90% day-3** and **~82–83% day-4** invalidation-survival benchmarks, and
does it agree with the hand-marked fixtures?

That scope is deliberate. Turning this into a tradeable strategy needs a
breakeven-stop capability the broker does not have, a position-size decision, and
a two-leg partial simulation — all of which are worth building only if the bias
logic conforms first. They are bucket 3.

## Prerequisites — verify before starting

- `D1NY` store exists for EURUSD, verified per bucket 1 task 3.
- Six term definitions committed in `docs/definitions.md`.
- `load_fixture()` working; `data/fixtures/blind/` populated with marks.
- `docs/interpretation_log.md` exists with the entries in §2.
- `docs/kill_criteria.md` written (§7).

If any is missing, stop and say so rather than working around it.

---

## 1. Why Layer 1 is isolated

Layer 1 is bias + draw: pure D1 OHLC arithmetic, ~5 parameters, no concepts
library. Layer 2 is entry refinement: 20+ parameters, requiring order block,
displacement, MSS, breaker, unicorn, FVG, rejection block, turtle soup.

If Layer 1's bias has no directional information, Layer 2 cannot create any — it
only improves entry price on a call Layer 1 already made. So Layer 1 gets a
baseline, and Layer 2 is later measured **only as a delta over it**.

The two stated figures are the cheapest available evidence that the
interpretation matches the source. Testing them costs days rather than the weeks
Layer 2 would cost.

---

## 2. Interpretation log entries (should already exist — verify)

| # | Ambiguity | Chosen | Rejected |
|---|---|---|---|
| 1 | D1 anchor | **17:00 America/New_York, DST-aware** (`D1NY`) | Fixed 21:00Z (his broker's session — produces a 1-hour Friday bar every winter week); fixed 05:00Z (inferred from a chart clock setting, which is display-only). Evidence in bucket 1 §ME-E |
| 2 | Swing comparison | **Highs only** for swing high, lows only for swing low | Whole-candle containment — outside bars could then never form swings, and the source's outside-bar section (11:20–12:13) would describe an impossible case |
| 3 | Equal extremes | **Strict `>`** — a tie is not a swing | `>=`. Coin-flip; sensitivity check later |
| 4 | Swing lookback | **1 each side** (`swing_lookback`, default 1) | Larger N shifts the day-3/4/5 numbering the stated figures assume |
| 5 | Overlapping swings | **Older swing wins** | Newer wins — not evaluable in real time. Also rejected: a rolling-window trend filter, which adds a tunable lookback and makes collision resolution parameter-dependent |
| 6 | Sunday session | **No rule needed** — at a 17:00 NY boundary the market open coincides with the bin edge | A merge rule, and a separate Sunday stub. Both were artifacts of a wrong anchor |
| 7 | Weekend-straddling swings | **Valid** — consecutive bars are consecutive bars | Invalid. Not addressed in the source |
| 8 | Continuation trigger | **Touch** as the primary; **close** computed alongside | Close-only. See §3.3 — the two must not be conflated |
| 9 | Umbrella vs sandwich | **Sandwich wins** — no trade | Umbrella wins. Sandwich is the general rule, and the asymmetry favours it: the rule can only remove setups, so an error suppresses results rather than inflating them |
| 10 | Inside-bar C3 | **Tradeable, tagged** | Exclusion. Geometry is valid; R:R screens the poor ones (§3.2) |
| 11 | C4 guard | **Retained**, logged as an **addition** — the source does not state it | Omission. Selection rule pre-committed: it stays or goes on worked-example reproduction, never on which survival rate is better |
| 12 | Entry timing | **Addition, not a reading.** The source specifies no mechanical entry time | — Not load-bearing here; this script measures level survival, not P&L |
| 13 | Feed mismatch | **Accepted and logged.** His feed is one hour offset from ours in winter, identical in summer | Copying his session — see entry 1 |

---

## 3. Semantics — implement exactly as written

### 3.1 Two labels, not three

- **`sandwich`** — outside-bar C2 followed by inside-bar C3. Implement as *both a
  swing high and a swing low centred on the same C2*. No trade. Tag and count.

  The two formulations are equivalent in both directions. Outside C2 gives
  `high(C2) > high(C1)` and `low(C2) < low(C1)`; inside C3 gives
  `high(C3) < high(C2)` and `low(C3) > low(C2)`; together those are exactly the
  swing-high and swing-low conditions. The source states this directly at 11:41 —
  an outside bar leaves you with both a swing high and a swing low, targeted at
  the same rate.

- **`inside_bar_c3`** — non-outside C2, C3 contained inside C2's range.
  Tradeable, tagged.

Deliberately **no third label** for "C4 before it has swept anything." That
describes every C4 prior to its outcome, not an object.

### 3.2 R:R is computed, not judged

An `inside_bar_c3` setup is structurally worse by construction: the draw sits
closer (`low(C3)` is above `low(C2)`) and the invalidation further (`high(C2)` is
above `high(C3)`).

Per setup, compute:

- **Offered R:R** = `(reference_price − draw) / (invalidation − reference_price)`,
  where `reference_price` is the trading day's open. Signed for direction.

`min_rr` is declared, **default 0.0** — this script runs unfiltered. Report the
offered-R:R distribution **split by tag**; pooled figures get dragged by the
`inside_bar_c3` subpopulation. A floor value, if any, is chosen from that
distribution afterwards and counts as a trial.

Realised R:R is a bucket-3 concept — it needs fills.

### 3.3 Continuation trigger: two rules, two purposes

- **Primary: `touch`** — C4 wicking beyond C3's opposing extreme suffices.
- **Benchmark comparison: `close`** — the source's figures come from his backtest
  with his rule; at 9:29 he requires C4 to *close* beyond. Measuring on `touch`
  and comparing to his numbers is uninterpretable, because a mismatch would not
  distinguish a wrong interpretation from a different measurement.

Implement `continuation_trigger: close | touch`. **The §8 benchmark check uses
`close`.** Both are reported.

The **C4 guard** — C4 must not have breached C3's extreme in the bias direction —
is retained and computed both ways, per interpretation entry 11.

### 3.4 Continuation levels

| | New draw | New invalidation |
|---|---|---|
| Swing high | `low(C4)` | `high(C3)` |
| Swing low | `high(C4)` | `low(C3)` |

At 10:06–10:24 the source gives ~90% for day 3's extreme and ~82–83% for day 4's.
Implement `continuation_invalidation: c3 | c4` and measure both.

### 3.5 Early sweep

Reaching the draw is the **win** condition, not invalidation. The source (8:16,
9:00) describes the draw being reached *before entry was possible*. Record as
`missed_early_sweep`; do not exclude.

---

## 4. Terms — already defined

The six D1 terms are in `docs/definitions.md`, drafted and committed in bucket 1
task 3.5: swing point, inside bar, outside bar, sandwich, umbrella, liquidity
pool.

**Implement from that document, not from this brief.** If the two disagree, the
definitions document wins and the disagreement is a finding to report — the
fixtures were marked against it, so a silent divergence would make every fixture
comparison meaningless.

Umbrella, restated only because it is the fiddliest: C3's **body** (open and
close) sits entirely inside one of C2's **wicks**. Body in the upper wick →
umbrella draw is `high(C2)`; lower wick → `low(C2)`. Opposing the swing direction
means two opposing high-probability draws and no clear bias, so no trade (12:34–
13:34). Agreeing means confirmation — tag and report separately (13:37–13:56).
C1 also inside C2 makes it a sandwich, and sandwich wins.

---

## 5. Setup detection and precedence

Detect on `D1NY`, **train split only (`< 2022-01-01`)**.

- **Older swing wins.** When a swing high centred on day *i* and a swing low
  centred on day *i+1* both exist, the older one owns its trade day; the newer is
  ignored until the older window expires.
- **Drop any setup whose evaluation window crosses a split edge** — a setup needs
  four subsequent bars, and a window landing in the next split is peeking. Report
  the count dropped.
- **Skip setups touching a declared `FEED_EXCLUSION` window or a
  retained-but-clipped bar** (`docs/data_quality.md`). A bar retained at 79–96%
  has extremes drawn from an incomplete session, and every rule here compares
  extremes. Report the count.

---

## 6. Fixture conformance — run this first

Before any aggregate statistic, run the detector against `data/fixtures/blind/`
and report agreement per fixture.

- Report **precision and recall** against the marks. Every chosen week was marked
  in full, so both are measurable.
- For every disagreement, print the bar, the mark's `reason`, and what the
  detector concluded.
- **Report `worked_examples/` separately.** Never pool the two sets — they answer
  different questions, and `worked_examples/` sits in validation.

For `worked_examples/`, also run the comparison against a fixed-21:00Z grid over
the same window. Those dates are EST, which is exactly where the two anchors
differ by an hour, so a disagreement may be the grid rather than the rule. Report
which grid reproduces his marks.

**If fixture agreement is poor, stop and report. Do not proceed to §8 and do not
adjust the definitions to fit.** A definition change at this point is a logged
event (bucket 1 §ME-C3), not a silent correction.

---

## 7. Kill criteria

`docs/kill_criteria.md` must exist before §8 runs. User-authored; prompt for it,
do not fill it.

Thresholds depending on first-run data are named placeholders until the study
returns. Writing the document after seeing results is how a bar becomes whatever
the result cleared.

---

## 8. The benchmark study

`D1NY`, EURUSD, **train split only**.

**Report setup count first.** Under a few hundred and the acceptance bar needs
rethinking before anything else is read.

Then per setup:

1. `P(draw reached on the trading day)` — wick counts.
2. `P(invalidation hit before the draw)`.
3. Continuation: `P(C3 extreme not breached during day 5)` — target **~90%**.
4. Same against C4's extreme — target **~82–83%**.

**3 and 4 computed on `close`** (§3.3), and each reported two ways: *not breached
at all during the day*, and *not breached before the draw was reached*. The source
does not say which he means and the numbers will differ.

Compute the full trial grid — {touch, close} × {guard, no guard} — and report all
four. **Increment the trial ledger in `docs/interpretation_log.md` to match.**

Also record per setup:

- offered R:R (§3.2),
- **hour of draw hit** and **hour of invalidation hit**, as distributions — the
  evidence that later justifies or rejects a session window,
- tags: `inside_bar_c3`, `outside_bar`, `sandwich`, `umbrella_agree`,
  `umbrella_oppose`, `weekend_straddle`, `missed_early_sweep`.

**Reading the result.** Near 90% / 82% means the interpretation is probably right.
Near 60% means something in §2 or §3 is wrong — stop and revisit rather than
proceeding. Do not tune to close the gap; the trial ledger exists so that
attempts to are countable.

---

## 9. Output

A written report, not a dashboard page and not a run row. This produces no
`runs.sqlite` entry, because there is no backtest.

Sections: fixture conformance, benchmark table (all four trial cells), tag
breakdown, R:R distribution by tag, draw-hit and invalidation-hit hour
distributions, dropped-setup counts with reasons.

---

## 10. Out of scope

Do not begin: order block, displacement, MSS, breaker, unicorn, FVG, rejection
block, turtle soup, CSD, inversion FVG, compression, `path_resistance`, session
windows, rolling-window trend filter.

Do not build: a `Strategy` subclass, position sizing, the breakeven-stop broker
capability, the two-leg partial simulation. All bucket 3, all conditional on this
script conforming.

**Power of three** has no detector — it is the rationale for the strategy's shape
(draw → manipulation → expansion). Dropping it saves a definition.

**PDA** is a category (the set of Layer 2 arrays). **Bias** is the output of the
swing rule. Neither is a detectable object; neither becomes a term.

When Layer 2 starts: order block → breaker → unicorn; displacement → CSD →
inversion FVG; MSS → compression. Displacement, order block and MSS are
**top-level terms** even though the source videos introduce them mid-explanation,
or displacement gets defined once inside CSD and again inside inversion FVG.

---

## 11. Session close

Per `CLAUDE.md`: logbook entry, `INDEX.md` row, affected sections of
`PROJECT_CONTEXT.md`. Include the conformance verdict, the trial ledger's new
count, and any definition changes with the fixture date that prompted each.
