# Key Term Dictionary — Definitions

This document is the single source of truth for every trading term used by any
strategy. Each term you define here gets exactly ONE implementation in
`btlab/concepts/`, and the code must match this document exactly. Strategies
import from the library — they never re-implement a term.

**Status: six D1NY terms drafted; the author's resolutions applied 2026-08-19.**
Drafted in bucket 1 task 3.5, deliberately BEFORE any detector, any output, or
any marked fixture exists — that ordering is the whole point. All six
`[BRIEF SILENT]` questions raised by the draft have been answered and are
recorded inline with their reasons; none remain open. When
a term is committed it becomes code plus a hand-checked fixture test, and the
fixtures marked against this text record its git sha (see
`btlab/data/fixtures.py`). Decisions are also logged in
`docs/interpretation_log.md`.

---

## How to write a term (format spec)

Every term needs these five parts. Vague words ("strong move", "clean level",
"significant") cannot become code — every rule must be checkable on a chart by
a yes/no question about specific candles and prices.

```
### <Term name>

**Detection** — the exact candle/price rule that makes the object exist.
  Which candles are involved? What comparison between which prices creates it?
  At which candle index is it "born" (i.e., earliest moment a strategy may act)?

**Boundaries** — the price levels of the object (top, bottom, midpoint...),
  each defined from a specific candle's open/high/low/close.

**States & transitions** — the lifecycle after birth (e.g. fresh -> touched ->
  broken). For each transition: what price event triggers it, and is the
  trigger a CLOSE beyond a level or any WICK touch?

**Parameters** — every tunable knob, its meaning, allowed range, and default.
  (These go into params.yaml files and count toward the overfitting budget.)

**Dies when** — the rule that makes the object inactive/invalid forever.
```

---

## Worked example (format demo only — replace with YOUR definition)

### Fair Value Gap (FVG) — EXAMPLE

**Detection** — three consecutive closed candles C1, C2, C3. Bullish FVG exists
when `low(C3) > high(C1)`. Born at close of C3. Bearish mirror: `high(C3) < low(C1)`.

**Boundaries** — bullish: bottom = `high(C1)`, top = `low(C3)`,
midpoint (CE) = `(top + bottom) / 2`.

**States & transitions** — fresh → touched (any wick trades into the zone) →
CE-reached (wick reaches midpoint) → filled (wick reaches the far boundary).

**Parameters** — `min_size_atr`: minimum zone height as fraction of ATR(14) at
C2; range 0–1.0; default 0 (keep all gaps).

**Dies when** — filled. A filled FVG is inactive forever (no inversion in v1).

---

## Terms

> **DRAFT — author's resolutions applied; complete as of 2026-08-20.**
> Sourced from `instructions/pcr-layer1-brief.md` §2 (interpretation log),
> §3 (semantics) and §4 (terms), plus bucket 1 task 3.5's own restatement.
> Every **[BRIEF SILENT]** marker raised in the first draft has been settled by
> the author and is recorded inline as **RESOLVED**, each with its reason. No
> question remains open. Nothing here has been implemented — no detector, no
> output, no marked fixture — and that ordering is the point.

### Conventions for this section

All six terms are defined on **`D1NY`** — the 17:00→17:00 America/New_York daily
store (`data/store/{PAIR}/D1NY.parquet`), never the midnight-anchored `D1`.

`C1`, `C2`, `C3` are **three consecutive `D1NY` bars**, oldest first, as a
rolling window. "Consecutive" means adjacent rows in the store, so a window may
straddle a weekend — the brief settles this (interpretation entry 7: consecutive
bars are consecutive bars). A window may also span a gap left by a declared
`FEED_EXCLUSION` or an absent session, because those bars are simply not in the
store and their neighbours are adjacent rows; the brief requires such setups to
be **skipped and counted** at the Layer 1 level (§5), not redefined here.

A bar is named by its **`session_date`** (the trading day), never by its `time`
label — on this store the label is the bin OPEN, so Monday's session is labelled
Sunday 22:00 UTC (21:00 under EDT).

Every parameter below is a symbol with a default, to be declared in the
consuming strategy's `params.yaml`.

> **Implementation note, not a definition.** Four of the parameters here are
> categorical (`strict | inclusive`, `wick | close`). `btlab/engine/registry.py`
> compares parameters with `<` / `>` and ignores `type:` / `enum:` keys, so a
> categorical knob is **not currently expressible** in `params.yaml`. Recorded
> as a finding (pre-strategy audit item C4); not fixed in this bucket.

---

### Swing point

**Detection** — three consecutive `D1NY` bars C1, C2, C3.

- **Swing high** centred on C2: `high(C2) > high(C1)` **and** `high(C2) > high(C3)`.
- **Swing low** centred on C2: `low(C2) < low(C1)` **and** `low(C2) < low(C3)`.

Highs are compared only to highs, lows only to lows (interpretation entry 2).
Whole-candle containment is explicitly rejected: under it an outside bar could
never form a swing, which would make the source's outside-bar section
(11:20–12:13) describe an impossible case.

Comparison is **strict** (entry 3): an equal extreme is not a swing.

Born at the **close of C3** — the earliest bar at which both neighbours exist. A
swing is therefore never visible on the day it is centred on.

C2 may be **both** a swing high and a swing low at once; that is the sandwich.

**Boundaries** — swing high: `swing_price = high(C2)`. Swing low:
`swing_price = low(C2)`. A swing has one price, not a zone.

**States & transitions** — `fresh` → `swept`.

`swept` when price trades through `swing_price` on a later bar: for a swing high
when a later bar's `high > swing_price`; for a swing low when `low < swing_price`.
The trigger is a **wick** by default — a swing point marks resting liquidity, and
liquidity is taken by trade, not by settlement.

**RESOLVED (author, 2026-08-19): `wick`, and the same trigger governs
invalidation.** The brief fixes the *continuation* trigger (entry 8, §3.3) but
not the sweep trigger for a swing point. `wick` matches §8's draw rule, which
counts a draw as reached on a wick — a level either got traded to or it did not,
and applying one trigger to the draw and another to the level that produced it
would make the two incomparable. Applied to **invalidation** on the same
reasoning: a stop resting at a level is filled by trade, not by settlement.

**Parameters**
- `swing_lookback` — bars compared on each side of the centre. Range 1–5,
  **default 1** (entry 4). Larger values shift the day-3/4/5 numbering the
  source's stated figures assume, so this is not a free knob.
- `swing_equal_extremes` — `strict` | `inclusive`. **Default `strict`** (entry 3,
  recorded there as a coin-flip with a sensitivity check planned).
- `swing_sweep_trigger` — `wick` | `close`. **Default `wick`** — see the
  resolution above; it governs invalidation as well as the sweep.

**Dies when** — never. A swing point is a historical fact about three bars and
stays true forever. Being `swept` disqualifies it as a live liquidity pool but
does not unmake the swing.

**Precedence** — when a swing high centred on day *i* and a swing low centred on
day *i+1* both exist, **the older wins** and owns its trade day; the newer is
ignored until the older window expires (entry 5). Newer-wins is rejected because
it is not evaluable in real time.

---

### Inside bar

**Detection** — bar `B` is inside its immediate predecessor `A` when
`high(B) < high(A)` **and** `low(B) > low(A)`.

In the PCR window this is applied as **C3 inside C2**: `high(C3) < high(C2)` and
`low(C3) > low(C2)`. Born at the close of C3.

Compares the **range**, not the body.

**RESOLVED (author, 2026-08-19): `strict` — one decision covering swing point,
inside bar and outside bar together.** Interpretation entry 3 fixed strictness
for swings only. Uniformity is not a matter of taste: **the sandwich↔double-swing
equivalence requires it.** That proof reads the same four inequalities in both
directions, so if `high(C3) == high(C2)` were an inside bar (inclusive) while
`high(C2) > high(C3)` were required for a swing high (strict), an outside C2
followed by an equal-high C3 would be a sandwich under the bar formulation and
not a swing under the swing formulation. The two would diverge on real data and
the sandwich term would silently stop being the swing rule.

**Boundaries** — the containing range is `[low(A), high(A)]`; the contained range
is `[low(B), high(B)]`. An inside bar defines no level of its own.

**States & transitions** — **none.** This is a classification of a fixed pair of
bars, not an object with a lifecycle: it is true at the close of B and stays
true. The format's states section does not apply, and inventing one
(`fresh → broken` on a later range break) would be a rule the source does not
state.

**Parameters**
- `inside_bar_equal_extremes` — `strict` | `inclusive`. **Default `strict`**.
  Expected to move with `swing_equal_extremes`, but declared separately because
  nothing in the source ties them.

**Dies when** — n/a; see states.

**Role in PCR** — an `inside_bar_c3` setup (non-outside C2 with C3 inside it) is
**tradeable and tagged** (entry 10). It is structurally worse by construction —
the draw sits closer and the invalidation further (§3.2) — and that is handled by
reporting R:R split by tag, never by excluding it.

---

### Outside bar

**Detection** — bar `B` engulfs its immediate predecessor `A` when
`high(B) > high(A)` **and** `low(B) < low(A)`.

In the PCR window this is applied as **C2 outside C1**: `high(C2) > high(C1)` and
`low(C2) < low(C1)`. Born at the close of C2.

Compares the **range**, not the body. Body engulfment is a different idea and is
not this term.

**RESOLVED (author, 2026-08-19): `strict`** — the same single decision recorded
under inside bar. All three range comparisons (swing, inside, outside) use strict
inequality, because the sandwich↔double-swing equivalence is only valid if they
agree.

**Boundaries** — `top = high(B)`, `bottom = low(B)`. Both are meaningful: an
outside bar has taken liquidity on both sides, which is why it yields a swing
high and a swing low at once.

**States & transitions** — **none**, for the same reason as inside bar. Its two
extremes acquire lifecycles as swing points, not as properties of this term.

**Parameters**
- `outside_bar_equal_extremes` — `strict` | `inclusive`. **Default `strict`**.

**Dies when** — n/a; see states.

---

### Sandwich

**Detection** — an **outside-bar C2 followed by an inside-bar C3**:

```
high(C2) > high(C1)  and  low(C2) < low(C1)      # C2 outside C1
high(C3) < high(C2)  and  low(C3) > low(C2)      # C3 inside C2
```

Born at the close of C3.

**Equivalently — and this is the implementation the brief specifies (§3.1) — C2
is simultaneously a swing high and a swing low.** The two formulations are
identical in both directions:

| from | gives |
|---|---|
| C2 outside C1 | `high(C2) > high(C1)`, `low(C2) < low(C1)` |
| C3 inside C2 | `high(C2) > high(C3)`, `low(C2) < low(C3)` |
| ⇒ swing high on C2 | `high(C2) > high(C1)` **and** `high(C2) > high(C3)` ✓ |
| ⇒ swing low on C2 | `low(C2) < low(C1)` **and** `low(C2) < low(C3)` ✓ |

The converse holds by reading the same four inequalities upward. The source
states the equivalence directly at 11:41 — an outside bar leaves you with both a
swing high and a swing low, targeted at the same rate.

Implementing it as the double-swing test rather than as two bar classifications
means the sandwich cannot drift out of agreement with the swing rule, because it
**is** the swing rule.

**Boundaries** — `high(C2)` and `low(C2)`: two opposing draws at the same rate.

**States & transitions** — **none.** It resolves at birth: no trade.

**Parameters** — none of its own. It inherits `swing_lookback` and
`swing_equal_extremes` from the swing rule it is defined in terms of.

**The equivalence constrains the strictness parameters.** `swing_equal_extremes`,
`inside_bar_equal_extremes` and `outside_bar_equal_extremes` must hold the same
value, or the proof above breaks and this term stops being the swing rule. They
are declared separately because nothing in the source ties them, but a run that
sets them differently is incoherent and should be REJECTED rather than
interpreted.

**Dies when** — n/a; resolved at birth.

**Precedence** — **sandwich wins over umbrella** (entry 9). Chosen partly on
asymmetry: the rule can only *remove* setups, so an error here suppresses results
rather than inflating them. Tag and count; produce no trade.

---

### Umbrella

**Detection** — **C3's body sits entirely inside one of C2's wicks.** With

```
body(C3)       = [min(open(C3), close(C3)), max(open(C3), close(C3))]
upper_wick(C2) = [max(open(C2), close(C2)), high(C2)]
lower_wick(C2) = [low(C2), min(open(C2), close(C2))]
```

an umbrella exists when `body(C3) ⊆ upper_wick(C2)` or `body(C3) ⊆ lower_wick(C2)`.
Born at the close of C3.

**Boundaries** — the umbrella's draw is the extreme of the wick the body sits in
(§4):

| body in | umbrella draw |
|---|---|
| C2's upper wick | `high(C2)` |
| C2's lower wick | `low(C2)` |

**States & transitions** — resolves at birth into one of two tags, by whether the
umbrella draw agrees with the swing direction centred on C2:

- **`umbrella_agree`** — umbrella draw and swing point on the same side.
  Confirmation. Tradeable, tagged, reported separately (13:37–13:56).
- **`umbrella_oppose`** — opposite sides. **No trade**: two opposing
  high-probability draws leave no clear bias (12:34–13:34).

**RESOLVED (author, 2026-08-19) — two settled, the third narrowed:**

1. **Containment is `inclusive`.** Boundary touching counts:
   `max(open(C3), close(C3)) == high(C2)` is still inside the upper wick.
   Decided on the §ME-A1 asymmetry argument — inclusive detects *more*
   umbrellas, and an umbrella can only add an `umbrella_oppose` no-trade or an
   `umbrella_agree` tag; it can never manufacture a setup that was not already
   there. An error in this direction therefore **suppresses** results rather
   than inflating them, which is the same reasoning that settled
   sandwich-over-umbrella.
2. **A zero-height WICK yields no umbrella.** If C2 closes at its high,
   `upper_wick(C2)` is a single point and cannot contain anything. Enforced by
   `umbrella_min_wick` compared **strictly**, so its default of 0.0 excludes
   exactly the degenerate container and nothing else. **Scoped to wicks only** —
   see resolution 3, which deliberately does not mirror it.

3. **A zero-height C3 body IS an umbrella, provided the wick has extent.**

   Resolutions 2 and 3 look like they should agree in form. They must not, and
   the reason is written here so that nobody later "fixes" the inconsistency:
   **resolution 2 is about the CONTAINER; this is about the CONTENTS.** A wick
   with no extent is not an interval and cannot contain anything. A zero-height
   body is an ordinary point, and a point either lies inside a real interval or
   it does not — under resolution 1 (inclusive) it does.

   The error direction confirms it, on the same §ME-A1 asymmetry that settled
   resolutions 1 and 9: inclusive containment creates *more* umbrellas, opposing
   umbrellas cancel setups, so an error here **suppresses**. Excluding the
   zero-height body would push the other way and *add* setups, which is the
   direction this project does not accept errors in.

   Not a curiosity. On a 5-decimal FX quote exact ties are common enough that
   §ME-C makes them a **mandatory blind-fixture category**.

   **When both wicks qualify** — reachable only when C2 is a doji with non-zero
   wicks (`open(C2) == close(C2)`, so its two wicks meet at a single point) and
   C3's body sits exactly at that price — the umbrella has two draws,
   `high(C2)` and `low(C2)`, at the same rate. That is the `umbrella_oppose`
   condition by definition, so it resolves the way `umbrella_oppose` already
   does: **no trade.** No new tie-break rule is introduced. Follows from §ME-A1
   rather than from the source, and is recorded as such.

**Parameters**
- `umbrella_body_containment` — `strict` | `inclusive`. **Default `inclusive`**.
  See resolution 1 above.
- `umbrella_min_wick` — minimum height for a wick to be eligible, as a fraction
  of C2's full range, compared **strictly**
  (`wick_height > umbrella_min_wick × range(C2)`). Range 0.0–1.0,
  **default 0.0** — which, with strict comparison, is exactly resolution 2: a
  zero-height wick is never eligible, and nothing else is excluded.

**Dies when** — n/a; resolves at birth.

**Precedence** — if **C1 is also inside C2**, the window is a sandwich and
**sandwich wins** (§4, entry 9): no trade, whatever the umbrella says.

---

### Liquidity pool

**Detection** — a **swing extreme price has not yet traded through**. Derivable
from the swing-point term alone: a liquidity pool is exactly a swing point in
state `fresh`.

- **Buy-side pool** — a `fresh` swing high, at `high(C2)`. Resting buy stops.
- **Sell-side pool** — a `fresh` swing low, at `low(C2)`.

Born when its swing point is born (close of C3).

**Boundaries** — one price: the swing's `swing_price`. A pool is a level, not a
zone. Two swings at the same price are distinct pools that happen to coincide;
they are not merged.

**States & transitions** — `fresh` → `swept`, inherited from the underlying swing
point. `swept` when a later bar trades through the level (wick by default). A
swept pool is no longer a pool.

**Parameters**
- `pool_lookback` — how many `D1NY` bars back to search for unswept swings.
  **DECLARED BUT UNUSED IN LAYER 1; value deferred (author, 2026-08-19).** The
  brief gives no horizon, and no measurement in it reads one — §8 scores draw
  reach, invalidation and continuation survival, none of which enumerate prior
  pools. There is therefore nothing to calibrate against, and any number would
  be invented. The symbol is declared so Layer 2 has a name to bind; it carries
  **no default**, and Layer 1 must not read it. A Layer 1 run that does is a
  bug.
- `pool_sweep_trigger` — `wick` | `close`. **Default `wick`**, tracking
  `swing_sweep_trigger`. Declared separately because nothing ties them.

**Dies when** — swept. A swept pool is inactive forever; no re-arming and no
inversion in Layer 1.

**Relation to the draw.** The brief's phrasing is "prior swing extremes **beyond
the draw**, not yet traded through" — the pools that matter for a given setup are
those lying past that setup's own target, in the direction of travel. That filter
is a **Layer 1 concern and not part of this term**: it depends on the draw, which
the bias rule produces. The term defines the pool; the strategy selects which
pools lie beyond its draw.

---

## Shared conventions

- All detection runs on **closed candles only**; the engine guarantees a
  higher-timeframe candle is never visible before it closes.
- Every detected object carries: birth time/index, price boundaries, current
  state, state-change history, and source timeframe — so the trade inspector
  can draw it and strategies can consume it from any lower timeframe.
- If two strategies need *different* versions of the same idea (e.g. two zone
  definitions), they are two differently-named terms here — not one term with
  a switch.
