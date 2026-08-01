# 2026-07-28 — Macro layer built; repo put under git

*(Retroactive entry, reconstructed from the repo on 2026-07-31. Written after
the fact, so it records outcomes rather than the discussion that produced them.)*

## Headline

The economic calendar — planned as a v2 item and explicitly deferred during
planning — was **built**, and the project was **put under version control**.
Two of the open items from the previous context sync are now closed.

## What changed

**1. `btlab/macro/` — a new layer, deliberately a mirror of `btlab/data/`.**

```
data/macro/raw/*.tsv -> importer.py (+ providers/) -> data/macro/events.parquet
                     -> loader.py (split-aware)    -> engine/macro_feed.py
```

- Providers: `mt5_calendar` (offline TSV parse) and `cftc_cot` (CFTC
  Commitments of Traders, network). Both run at **import time only** — a
  backtest reads a frozen parquet and never touches the network.
- `verify.py` is the post-import check. Run it after every import.
- Store: 133,593 events, 2014-01 → 2026-12. Scopes AUD CAD CHF EUR GBP JPY NZD
  USD WTI XAU.

**2. Two timestamps per record — the whole point of the layer.**
`event_ts_utc` (what it refers to) vs `release_ts_utc` (when it became public).
The gap between them is where look-ahead lives. This produced two new
invariants:

- *Invariant 2b — released macro only.* `MacroFeed.released(i)` returns only
  events released **strictly** before the current candle's close (strict,
  because the engine fills at the next candle's open, whose timestamp equals
  that close). `MacroFeed.upcoming()` may see the schedule ahead — genuinely
  public — but **masks `actual` to NaN**, or "avoid trading into NFP" silently
  becomes "trade on NFP before it prints".
- The split filter is on **release time, not event time**. A split boundary is a
  *knowledge* boundary, so a COT report dated inside training but published
  after it is withheld from training.

**3. Invariant 7 — one timezone bridge.** Candles are tz-naive broker time,
macro is tz-aware UTC, and `btlab/macro/loader.py` is the only place they meet.
`config/macro.yaml: broker_timezone` is `Etc/UTC`, **verified not assumed**: the
D1 store has a Sunday bar most weeks (only possible at UTC+0), and
`python -m btlab.macro.verify` lands 1395/1397 US releases on their exact
expected New York wall-clock time across every DST boundary. If this is ever
wrong, nothing raises — every event just lands on the wrong candle.

**4. Strategy contract extended.** A strategy opts into macro by *declaring its
universe*, exactly like `timeframes`: `uses_macro`, `macro_scopes`,
`macro_impacts`, consumed via `ctx.macro()` and `ctx.macro_ahead()`.
`ctx.macro()` on a strategy that didn't declare **raises** — a silent empty
frame would make a broken strategy merely look unprofitable.

**5. Reproducibility extended.** The runner records `macro_spec` (declared
scopes/impacts/kinds + the macro store's sha256) on each run row. New columns go
through `_ADDED_COLUMNS` in `btlab/results/store.py`, which `_connect()` ALTERs
in on open — editing `_SCHEMA` alone does nothing to an existing database.

**6. CFTC contracts matched exactly, never by substring.** Substring matching
catches "MICRO GOLD" under "GOLD" and the ICE contract under NYMEX WTI; they
collide on the dedup key and overwrite each other. A renamed contract lists all
its historical names (NYMEX light sweet crude → WTI-PHYSICAL, Feb 2022) —
without the second name, COT for WTI just stops in February 2022.

**7. Dashboard gained a macro page** — coverage by year and scope, release-lag
display, filterable calendar table. Read-only like everything else.

**8. Git initialized** — `7dfcc6c "Initial commit: backtest lab with macro layer"`.

**9. CLAUDE.md gained the Multifactor Machine map** (Grinold & Kahn, *Active
Portfolio Management*) as the frame to locate every future request on, with an
honest per-stage status table. The blunt conclusion recorded there: this is a
**single-asset signal-testing lab on a strong implementation model**, not yet a
multifactor portfolio machine. Missing, in order: alpha scoring, risk model,
portfolio construction.

## Tests

66 → **127 passing**.

## Not changed

`docs/definitions.md` and `docs/kill_criteria.md` are still format spec only.
The concepts library is still blocked. Still XAUUSDm D1 only.
