# Key Term Dictionary — Definitions

This document is the single source of truth for every trading term used by any
strategy. Each term you define here gets exactly ONE implementation in
`btlab/concepts/`, and the code must match this document exactly. Strategies
import from the library — they never re-implement a term.

**Status: waiting for definitions.** Fill in terms using the format below.
When a term is written, tell Claude to implement it — it becomes code + a
hand-checked fixture test.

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

*(yours go here — one section per term, following the format above)*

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
