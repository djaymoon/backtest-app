# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Session start: repo-sync summary

At the START of every new conversation, before doing anything else, produce a
short **repo-state summary in the chat** (not a file) so the user can keep an
external Claude Project synced. Base it on the ACTUAL current repo, not on this
doc — verify by looking. Keep it tight (≤ ~25 lines) and cover:

- **What this is** — one line on the project.
- **Layers & status** — data / engine / results / strategies / dashboard: built
  vs. stubbed vs. blocked (e.g. concepts library still blocked on definitions).
- **Tests** — run `python -m pytest tests -q` and report pass/fail count.
- **What exists now** — strategies present, sample runs in `results/`, pairs/TFs
  in `data/store/`, dashboard framework in use.
- **Open threads / not-built** — user-authored docs still empty
  (`docs/definitions.md`, `docs/kill_criteria.md`), deliberately-deferred v2
  items, anything mid-migration.
- **What changed since last time** — if you can tell.
- **Where we are on the Multifactor Machine** — which stages are real vs. absent
  (see "The Multifactor Machine" below).

Do this proactively each session without being asked; the user uses it to update
their Claude Project. If they say "skip the summary," don't.

## Session end: logbook entry + context doc

`context/` exists so the external Claude Project can be re-synced by COPY-PASTE
rather than re-derived. Two artifacts, both maintained by you:

- **`context/PROJECT_CONTEXT.md`** — the living full-project document (planning
  decisions, architecture, verified current state, what's next). Update the
  affected sections and the `Last updated` date whenever a session changes
  something real. Do not let it drift: everything in its "current state" section
  must be read off the actual repo, not carried forward on faith.
- **`context/logbook/YYYY-MM-DD-<slug>.md`** — ONE FILE PER SESSION that changed
  anything. Write it at the end of the session, unprompted. Then add a row to
  `context/logbook/INDEX.md` (newest first).

A logbook entry is a record the user pastes into a chat, so write prose, not a
diff: a one-line **Headline**, **What changed** (the decision and the REASON —
especially any subtle correctness reason, since that is what gets lost), test
count, and **Open after this session**. If a session only read code and changed
nothing, don't write an entry.

## The Multifactor Machine (the system this repo is building toward)

The reference model is Grinold & Kahn, *Active Portfolio Management* — "active
management = forecasting the market's errors." The end-to-end pipeline, and how
much of it actually exists here, is the map to keep in mind when adding
anything. Do NOT quietly re-plan this; it is the user's chosen frame.

```
DATA + SIGNALS ─┬─> ALPHA FORECASTS ─┬─> PORTFOLIO    ─> IMPLEMENTATION ─> PERFORMANCE
   (define the  │      (α = vol ×    │   CONSTRUCTION     + TRADING         ANALYSIS
    universe)   └─> RISK MODEL ──────┘  (max return −    (subtract as      (skill vs luck)
                                         risk − cost)     little as             │
                                                          possible)             │
        └────────────── factors decay → the research loop never ends ───────────┘
```

| Stage | In this repo | Status |
|---|---|---|
| **Data + signals** | `btlab/data/` (candles), `btlab/macro/` (macro events), `btlab/concepts/` (price-structure terms) | data + macro **built**; concepts **still unbuilt**, but no longer blocked on the document: six D1NY terms are DRAFTED in `docs/definitions.md` (2026-08-19) and sit at a review gate with six `[BRIEF SILENT]` questions for the author. Universe = pairs/TFs in `data/store/` bounded by `config/splits.yaml` |
| **Alpha forecasts** | `strategies/<name>/` | **partial** — strategies emit binary entry signals, not scored/volatility-scaled alphas. There is no `α = volatility × skill × score` layer, and no notion of one strategy being one factor among several |
| **Risk model** | — | **not built**. Risk today is per-trade only (a mandatory stop on `EntrySignal`). No factor exposures, no covariance, no common-vs-specific decomposition |
| **Portfolio construction** | `btlab/engine/broker.py` | **not built**. The broker holds ONE position, one pair, fixed size. No sizing optimizer, no multi-asset allocation, no turnover or exposure limits |
| **Implementation + trading** | `btlab/engine/costs.py`, `broker.py` | **the most developed stage** — session-aware spreads, commission, swap, always-adverse slippage, worst-case fills. Implementation shortfall is genuinely modelled |
| **Performance analysis** | `btlab/engine/metrics.py`, `results/`, `dashboard/` | **partial** — PF, win rate, RR, drawdown, and `pf_strip_best3` (an outlier-robustness check). No information ratio, no significance testing, no explicit skill-vs-luck verdict |
| **The feedback loop** | `config/splits.yaml`, `docs/kill_criteria.md` | **partial** — split discipline is enforced in code; kill criteria are still an empty user-authored doc |

Practical consequence: this is currently a **single-asset signal-testing lab**
sitting on a strong implementation model, not yet a multifactor portfolio
machine. The three genuinely missing stages are alpha scoring, the risk model,
and portfolio construction — in that order. When the user asks for something,
locate it on this map first and say which stage it belongs to.

## Commands

```powershell
# tests (the whole suite must stay green — see "Invariants" below)
python -m pytest tests -q
python -m pytest tests/test_selftest_ma_cross.py -q   # single file
python -m pytest tests -k "closed_candle" -q          # single test by name

# import MT5 CSVs from data/raw/ into the canonical parquet store
python -m btlab.data.importer

# import Dukascopy M1 exports (bid+ask -> mid) and fan out every derived TF.
# Needs BOTH sides; one-sided prices bias every SL/TP trigger by a full spread.
python -m btlab.data.dukascopy
python -m btlab.data.dukascopy --pair XAUUSD          # or --pair EURUSD
python -m btlab.data.dukascopy --allow-single-sided   # accept that bias deliberately
python -m btlab.data.dukascopy --allow-thin-bars      # accept degenerate derived bars
python tools/data_quality_audit.py                    # regenerate docs/data_quality.md

# session-anchored daily stores (D1NY: 17:00->17:00 America/New_York, DST-aware).
# Built from the STORE's M1, never the raw CSVs — so it cannot rewrite D1, and a
# rebuild is bit-for-bit reproducible. A raw re-import does NOT refresh it; the
# meta records source_m1_sha256 and load_candles warns when they diverge.
python -m btlab.data.session_store --pair EURUSD
python -m btlab.data.session_store --pair XAUUSD --dry-run   # report, write nothing

# dump a daily slice as CSV for HAND-MARKING (writes nothing into the repo).
# session_date is the FIRST column on purpose: the label is a day earlier, and
# marking is done in trading-day terms. --truncate-at is a blindness tool, not a
# convenience: it cuts the file at C3 so C1-C3 can be marked with C4 physically
# absent, which is what makes "I marked this before I saw C4" a record.
python tools/dump_d1_fixture.py --pair EURUSD --tf D1NY --start 2019-03-04 --end 2019-03-16
python tools/dump_d1_fixture.py --pair EURUSD --truncate-at 2019-03-06 --out week.csv
# data/reference/ holds evidence and calibration files ONLY, and is swept by
# neither importer. Anything left in data/raw/ gets imported — an Exness daily
# export kept "just as a spread reference" matches the MT5 importer's filename
# pattern and would land in the store as tradeable data.

# macro layer: ingest -> canonical store -> verify (run verify after EVERY import,
# and always after changing broker_timezone in config/macro.yaml)
python -m btlab.macro.importer                    # all sources in config/macro.yaml
python -m btlab.macro.importer --sources mt5_calendar --replace
python -m btlab.macro.verify
# The importer ABORTS rather than lose data quietly. Three guards, three flags:
python -m btlab.macro.importer --allow-skipped-sources  # a source collected 0 events
python -m btlab.macro.importer --allow-collisions       # rows share a dedup key but differ
# Calendar ingest starts OUTSIDE Python: run tools/export_calendar.mq5 inside MT5,
# put the TSV in data/macro/raw/, then import. An export that gained the `period`
# column re-keys every calendar row, so that import needs --replace (the importer
# detects the transition and says so rather than silently doubling the store).

# run a backtest batch (headless; the only writer of results/)
python -m btlab.runner config/runs/smoke.yaml
python -m btlab.runner config/runs/my.yaml --allow-holdout   # holdout needs the explicit flag

# dashboard (read-only viewer; opens as a native OS window, no browser tab)
python dashboard/app.py
# or double-click "Launch Backtest Lab.vbs" in the project root (no console flash)
```

Setup after a fresh clone: `pip install -e .` plus `pip install pytest pytest-asyncio`.
COT ingest additionally needs `pip install cot_reports` (optional — the macro
importer logs a warning and skips that source if it is absent).

## Architecture

Three strictly separated layers. The dashboard only READS what the engine has
written to disk; the engine never needs the dashboard. **Enforced by
`tests/test_layering.py`** (an AST import scan, added 2026-09-27; until then
this was prose only): data never imports engine/macro/results/runner; macro and
engine never import results/runner/dashboard; the dashboard and strategy
`pages/` never import the runner, engine loop or broker; and `save_run` is
imported nowhere but `btlab/runner.py`. Add a rule there, not here.

- **`btlab/data/`** — CSV import → canonical parquet (`data/store/{PAIR}/{TF}.parquet`)
  with validation/quarantine, and the **split-aware loader** (`loader.py`), which is
  the ONLY data API the engine and strategies may use. Split boundaries live in
  `config/splits.yaml` (train / validation / holdout). Two providers, deliberately
  siblings rather than one branching importer:
  - `importer.py` — MT5/Exness exports, one file per pair+TF, already at final TF.
  - `dukascopy.py` — Dukascopy M1 exports. Pairs a **bid** and an **ask** file into
    a mid series, drops flat-OHLC *and* zero-volume closure bars, verifies the UTC
    claim against the shape of the trading week (`verify_clock`), then materializes
    M1 plus every timeframe derivable from it via `resample.py`. Records source
    hashes, resample rule, price side and the measured bid/ask spread in each
    `.meta.json`.
  - `FEED_EXCLUSIONS` in `dukascopy.py` — declared windows of verified provider
    corruption, cut from the mid series BEFORE validation, with the count and
    reason reported and stamped into every `.meta.json`. Deliberately named
    windows carrying their evidence, never a general "drop rows that fail
    validation": broken OHLC quarantines the whole export, and that guarantee is
    what stops the next import's corruption becoming silent loss. Same bargain
    as `cot_release_overrides`. Two entries today, both EURUSD, both upstream
    (one re-download came back byte-identical).
  - `session_store.py` — the SECOND daily grid, `D1NY`, binned 17:00→17:00
    America/New_York. A sibling of `D1`, never a replacement: `D1` keeps its
    midnight meaning and its bytes are never touched. Reads `data/store/{PAIR}/
    M1.parquet`, not the raw exports, which is what makes "D1 is byte-identical"
    a fact rather than a claim about pipeline determinism. Bins in NAIVE LOCAL
    wall time then re-localizes — absolute-time arithmetic is wrong on a
    transition day, which is only 23 absolute hours long. `D1NY` is deliberately
    absent from `DERIVABLE`, so `import_dukascopy` cannot emit it.
    `check_session_anchor()` is its guard — see invariant 10.
  - `fixtures.py` — hand-marked fixtures (`load_fixture`). Bars are COPIED, not
    referenced by date range, so a re-import cannot change what a fixture means;
    `meta.json` records the source store's sha256 (divergence WARNS, never
    raises — the copy is still valid) and the **git sha of `docs/definitions.md`
    at marking time**, which is the evidence that a mark predates any result.
    `definitions_sha()` returns `""` unless the working copy IS a committed
    version (a modified file used to stamp HEAD's OLD blob: for five weeks that
    was the 77-line stub). The loader resolves the recorded sha against the
    file's own git history: it raises if the sha was never a version, and warns
    if it is an older one or if git cannot answer. A blob proves WHICH text,
    never WHEN; "before" rests on commit order (definitions → marks → detector)
    pushed to `origin`.
    Two sets, never merged and never addressable by a bare name: `blind/`
    (train only, proves the rule is mechanical) and `worked_examples/`
    (validation, the source's own marks — `meta.json` MUST carry
    `burned_region: true` or the loader refuses, because each is a withdrawal
    from validation's one-shot budget). `tools/dump_d1_fixture.py` is the input
    side: it emits the CSV a mark is made FROM, leads with `session_date`, and
    `--truncate-at` withholds every later trading day so C1-C3 can be marked
    with C4 absent from the file. It rounds to the instrument's half-point,
    which is lossless (measured: every stored price is within 2.2e-16 of that
    grid) and which makes an exact TIE visible instead of hiding it behind
    float noise — ties being what the strict/inclusive rules turn on.
  - `resample.py` — M1 → higher TF. Open-labelled bars on a fixed epoch-anchored
    grid, no forward-fill (an empty period yields NO bar), and the incomplete final
    bar is always dropped. `spread` aggregates with `first`, not `max`: the engine
    fills at the bar's OPEN, so the opening quote is the one actually paid.
- **`btlab/macro/`** — the macro layer, deliberately a mirror of `btlab/data/`:
  `tools/export_calendar.mq5` → `data/macro/raw/*.tsv` → `importer.py`
  (+ `providers/`) → the single canonical store `data/macro/events.parquet` →
  split-aware `loader.py`. Providers (`mt5_calendar`, `cftc_cot`) run at IMPORT
  time only — a backtest reads the frozen parquet and never touches the network.
  Every record carries TWO timestamps, `event_ts_utc` (what it refers to) and
  `release_ts_utc` (when it became public); the gap between them is where
  look-ahead lives. **Both sources populate both, honestly** — the calendar's
  `event_ts` is the MT5 `period` (the interval the figure describes), NOT the
  release instant. It used to be the release instant, on the reasoning that a
  scheduled release refers to the moment it prints; that is false whenever an
  agency publishes two reference periods at once (the BEA's Feb+Mar 2019 PCE
  after the shutdown, Japan's MOF holiday double-weeks), and those rows then
  collided on the dedup key and one was destroyed. `verify.py` is the
  post-import check. `positioning.py` is the read-side counterpart: it unpacks
  COT's `payload` into numeric columns and adds week-over-week deltas, and it
  lives here rather than in the dashboard so the engine and the viewer read one
  set of numbers (it is a LOAD-time helper — it parses json per row, so call it
  once on what `load_macro()` returns, never inside `on_bar`).
  Store is UTC; `config/macro.yaml`'s `broker_timezone`
  bridges it to broker-time candles at exactly one point.
  `tools/export_calendar.mq5` is stage one and lives in the repo precisely
  because it once did not, and the missing column could not be added.
- **`btlab/engine/`** — event loop (`engine.py`) stepping on the entry timeframe;
  multi-TF `feed.py`; `macro_feed.py` (release-time gate, the macro counterpart
  to `feed.py`); `broker.py` (fills, SL/TP, MAE/MFE, trade log); `costs.py`
  (per-pair cash cost model from `config/costs.yaml`); `metrics.py`;
  `registry.py` (strategy discovery + parameter registry enforcement).
- **`btlab/results/`** — `results/runs.sqlite` (one row per run with FULL metadata:
  exact params, cost snapshot, data hashes) + `results/<run_id>/{trades,equity}.parquet`.
  Only `btlab/runner.py` writes here.
- **`strategies/<name>/`** — self-contained strategy packages: `strategy.py` (exactly
  one `Strategy` subclass), `params.yaml` (every knob declared with default/min/max —
  undeclared or out-of-bounds params fail the run), optional `pages/*.py` (auto-
  discovered NiceGUI pages shown under the strategy's own section in the dashboard's
  left-drawer nav — see `dashboard/plugins.py` for the plugin contract each page
  module must declare: `PAGE_PATH`, `PAGE_TITLE`, and a `@ui.page(PAGE_PATH)` view).
- **`dashboard/`** — NiceGUI app (`python dashboard/app.py`), launched in native-window
  mode (`ui.run(native=True, ...)`) — no browser tab, no manual server start.
  `app.py` wires up core pages + strategy plugins (`plugins.py`) into the nav built
  by `layout.py`; shared renderers/caching in `common.py`. Strictly read-only.
  Styling follows the "Paper Terminal" spec in `docs/design-doc.md`: all
  tokens/CSS/plotly template live in `dashboard/theme.py` (global CSS injected once
  via `ui.add_head_html(..., shared=True)`; fonts self-hosted and served via
  `app.add_static_files("/fonts", ...)` from `dashboard/static/fonts/`) —
  components reference tokens, never raw hex. Card/table/stat markup is built as
  raw HTML strings and rendered via `ui.html()`, matching the original design
  system almost verbatim.
- **`btlab/instruments.py`** — per-instrument quote conventions, a sibling of
  `timeframes.py`, reading `config/instruments.yaml`. The store's `spread`
  column is integer POINTS, and one point is worth 0.001 on gold's 3-decimal
  quote and 0.00001 on a 5-decimal FX pair. `dukascopy.py` divides by it on the
  way in, `engine/costs.py` multiplies by it on the way out; the two must agree
  or every `measured` fill is mispriced. It lives here because `btlab/data/` may
  not import from `btlab/engine/`, and because a point size is a property of the
  instrument, not of the venue that `config/costs.yaml` describes. Adding an
  instrument (NQ, SPY, a broker's CFD) is a **config line, not a code edit**.
  `point_size()` **raises** for an undeclared instrument — it was a hardcoded
  `0.001` in both places until EURUSD arrived, which rounded its measured spread
  to zero on 99.78% of bars while the import, the validation and the backtest
  all reported success. The importer independently **derives** the point from
  the export's own decimal text and **raises on mismatch**; derivation is a
  cross-check, never a fallback, because a sample can quote coarsely and lie.
  `observed_tick_size` is reported but never enforced — NQ ticks 0.25 on a
  2-decimal quote, so tick ≠ point is a fact about futures, not a fault.
- **`btlab/concepts/`** — key-term dictionary (FVG/zones/structure). NOT BUILT YET:
  blocked on `docs/definitions.md`, which now holds six DRAFTED D1NY terms
  (swing point, inside bar, outside bar, sandwich, umbrella, liquidity pool)
  awaiting the author's review — nothing may be implemented from a draft, and
  the review gate is deliberate: the blind fixtures are marked against this text
  and record its git sha, so implementing first would destroy the ordering that
  makes the marks evidence (the format spec is in that file). Each term gets one implementation + a hand-checked fixture
  test; strategies import terms, never re-implement them.

## Invariants (do not weaken these)

1. **No peeking**: `load_candles(pair, tf, mode)` physically truncates data at the
   split boundary; requesting dates outside the split raises; holdout requires
   `allow_holdout=True` / `--allow-holdout`. `mode="display"` (full range) is for
   the dashboard only — never for backtests. `load_macro(mode)` applies the same
   rules, but filters on **release time, not event time**: a split boundary is a
   knowledge boundary, so a COT report dated inside the training window but
   published after it is correctly withheld from training.
   The three splits are named for their PURPOSE in `config/splits.yaml`:
   train = *training* (fit freely), validation = *performance* (a second
   fitting stage — after the first look it is contaminated like any training
   data, so never read it as evidence of generalization), holdout =
   *finalization* (one look, then forward-test). They are contiguous and
   chronological on purpose: an interleaved training split cannot be handed to
   the engine as one series, because `costs.rollovers_between()` derives swap
   from wall-clock timestamps and a position spanning the seam is charged years
   of it.
1b. **Warmup is the one sanctioned backward read**: `warmup="90D"` on
   `load_candles`/`load_macro` extends the window BEFORE the split's left edge
   so indicators and macro state are primed, and `Feed(tradable_from=...)` +
   the engine loop's `range(feed.start_index, ...)` make those bars visible but
   never tradable. Causally legitimate — in real time you would have had that
   history — and it only reaches backward. It is recorded on the run row
   (`warmup` column) because it does touch the preceding split's bytes, and
   because a cold run is genuinely a different run: on XAUUSD a 200-period MA
   costs a cold start eight months of dead zone, and the 2016-02-08 cross that
   falls inside it does not recur until 2017-04-06. **The anchor is the
   EFFECTIVE start** — `split_start(mode, start)`, i.e. the config's `start` when
   it narrows the window, else the split edge. Anchoring to the split edge
   instead makes `tradable_from` precede the frame's first bar, `searchsorted`
   returns 0, and the warmup bars silently become tradable.
2. **Closed candles only**: `Feed.visible(tf, i)` returns only candles whose close
   time ≤ the current entry candle's close. Guarded by `tests/test_feed.py`.
2b. **Released macro only**: `MacroFeed.released(i)` returns only events whose
   release time is **strictly before** the current candle's close (strict,
   because the engine fills at the next candle's open, whose timestamp equals
   that close). `MacroFeed.upcoming()` may look at the *schedule* ahead — that is
   genuinely public — but **masks `actual` AND the measured half of `payload`**;
   without that masking, "avoid trading into NFP" silently becomes "trade on NFP
   before it prints". Masking `actual` alone is NOT enough: COT has no `actual`
   at all (null on all 4,592 rows — the three trader legs live in `payload`), so
   for the one source this layer was built for the mask was a complete no-op and
   `macro_ahead(kind="cot")` returned unpublished positioning. Payload masking is
   a fail-closed whitelist, `SCHEDULE_SAFE_PAYLOAD_KEYS`: a kind with no entry
   loses its whole payload, so a new provider cannot leak a measured field by
   nobody having thought about it yet.
   **Both views index `release_time`, never `event_time`**, and cut the same
   ordering at the same cursor, so they partition the universe with no gap. For
   calendar rows the two columns are equal and the choice is invisible; for COT
   (dated Tuesday, published Friday 15:30 ET) an event-time forward view answers
   about the wrong instant in both directions — it fires a news blackout on the
   Monday and none at all when the report actually prints. Guarded by
   `tests/test_macro_feed.py` and `tests/test_macro_feed_partition.py`.
3. **Worst-case fills**: signals fill at the NEXT candle's open; when one candle
   spans both SL and TP, SL fills first. Guarded by `tests/test_broker.py`.
4. **Known-answer self-test**: `tests/test_selftest_ma_cross.py` asserts hand-
   calculated trade numbers. If an engine change breaks it, the engine is wrong —
   never update those constants to match new engine output, and never "improve"
   `strategies/ma_cross/`.
5. **Costs are never zero by default**: a pair missing from `config/costs.yaml`
   refuses to run, and a pair missing from `btlab/instruments.py` refuses too —
   a defaulted point size misprices every `measured` spread by a power of ten
   and nothing raises. Spreads/slippage are in PRICE units and therefore
   instrument-scaled: 0.20 on gold and 0.00008 on EURUSD are both "a typical
   spread", so never copy a number between pair blocks without rescaling it. Gold's spread and swap are now real (measured / read off the
   Exness spec); `commission_per_lot` and `slippage` are the remaining
   assumptions. **Data source is not execution venue** — candles may come from
   Dukascopy, but costs must model the account you would actually trade on.
   **Swap dominates any strategy holding overnight** — 97% of total costs and 61x
   the spread on a 28-day-hold test — so swap errors matter far more than spread
   errors. It is charged per weighted ROLLOVER, never per calendar day: the
   market is shut Sat/Sun (0) and Wednesday carries triple (3) to cover T+2
   weekend settlement. The weights sum to 7 per week, so a wrong schedule is
   invisible in aggregate and lands entirely on individual trades — which is
   exactly how the calendar-day version hid. `swap_schedule` must sum to 7 or
   config load raises. XAUUSD's spread uses `mode: measured`,
   which charges each fill the spread the candle actually recorded, times a
   `scale` calibrating the provider's quotes to the venue's (0.56 for gold,
   measured over 2,817 days against Exness's own `<SPREAD>` column). `measured`
   refuses to load without an explicit `scale` and `fallback` — a default of 1.0
   would silently assert that the data provider and the broker charge the same,
   and a missing fallback would make every unrecorded-spread bar a free trade.
8. **Derived candles never invent data, and are dense enough to be what they
   claim**: `resample.py` may only aggregate. A period with no source minutes
   produces no bar (never a forward-filled flat one, which a strategy cannot
   distinguish from a real candle and would let it "trade" a shut market), and
   the final partial bar is dropped rather than presented as closed. The bin
   grid is anchored to a fixed epoch, so re-importing a longer export cannot
   renumber existing bars.
   **The density half**: a daily bar built from 5 of 1,440 source minutes
   invents nothing and is equally indistinguishable from a real one — that is
   how EURUSD's 2024-12-02 week shipped five one-minute daily candles past every
   validator. `DENSITY_THRESHOLDS` measures each bar against the median of its
   own **slot in the week** `(dayofweek, hour-of-bin)`, warns below one
   threshold and aborts below another. Slot-relative is load-bearing: a flat
   median flags the ordinary Sunday session bar (~120 minutes against a
   weekday's ~1,440) — 666 of EURUSD's 3,904 D1 bars, versus 21 slot-relative.
   Thresholds are read off the real stores, not picked: H1 has **no abort at
   all**, because 1/60 is the smallest ratio it can express and gold hits it
   legitimately on Memorial Day. `--allow-thin-bars` overrides; thresholds and
   the computed slot medians are stamped into every `.meta.json` (stored medians
   are what make *gradual* provider degradation visible later).
   Declared `FEED_EXCLUSIONS` drop derived bins by the same density measure
   rather than by intersection — which bins a window damages depends on the
   resample grid, and "drop every bin it touches" destroys healthy bars
   (measured: 95.8% D1 and 79.1% W1 on the current anchor).
   `python tools/data_quality_audit.py` regenerates `docs/data_quality.md`.
9. **Price side is recorded, never assumed**: the engine uses candle prices
   as-is for SL/TP triggers while charging spread separately as cash, so
   one-sided (bid-only or ask-only) candles put every stop a full spread too far
   away and every take-profit a full spread too close — always in the strategy's
   favour, and invisible in the P&L. `dukascopy.py` therefore refuses a
   single-sided import unless explicitly overridden, and stamps `price_side`
   into every `.meta.json`.
6. **Reproducibility**: every run row in `runs.sqlite` must remain sufficient to
   answer "which settings produced this?" — keep params/costs/data-hash recording
   intact when touching `save_run`. Every run must also be reproducible from a
   config in `config/runs/`; an ad-hoc run leaves a result nobody can rebuild,
   which is what makes `results/` safe to gitignore.
   Rows also carry `min_equity` and `bankrupt`. There is no margin model or
   equity floor — `closed_equity` is unbounded below — so a run will happily
   trade on from an account that reached zero, and every run in the store has.
   A drawdown over 100% is **degenerate, not large**: the peak it divides by was
   never real. The dashboard marks such runs; do not compare them with solvent
   ones, and do not write a max-drawdown kill criterion until sizing exists. Macro-aware runs also record `macro_spec`
   (declared scopes/impacts/kinds + the macro store's sha256). New columns are
   added via `_ADDED_COLUMNS` in `results/store.py`, which `_connect()` ALTERs in
   on open — editing `_SCHEMA` alone does nothing to an existing database.
7. **One timezone bridge**: candles are tz-naive broker time, macro is tz-aware
   UTC, and `btlab/macro/loader.py` is the ONLY place they meet. Never convert
   anywhere else, and never compare a `*_ts_utc` column to a candle timestamp.
   **ONE SANCTIONED EXTENSION, added 2026-08-19 and deliberately narrow.**
   `btlab/data/resample.py: session_bin_labels()` converts to
   America/New_York to compute the `D1NY` bin edge, and `session_store.py`
   reads a UTC offset per bin to name the DST regime for its anchor check. This
   is a SECOND DST rule in the data layer, so it is written down rather than
   left to be discovered. Why it does not weaken the invariant: it is a pure
   function of the candle timestamps with no macro data anywhere near it; it
   stores NO tz-aware timestamp — the labels it returns are tz-naive broker time
   like every other store, and `session_date` is a tz-naive midnight; and it is
   the only place in `btlab/data/` permitted to name a timezone. The macro
   bridge is still the only place the two clocks MEET. If a third such site
   appears, that is the moment to build a shared helper rather than add a
   third.
   `config/macro.yaml: broker_timezone` is currently `Etc/UTC` — verified, not
   assumed (the D1 store has a Sunday bar most weeks, which only happens at
   UTC+0; and `python -m btlab.macro.verify` puts 99.9% of US releases on their
   exact expected New York wall-clock time across every DST boundary). If it is
   ever wrong, nothing raises — every event just lands on the wrong candle.

10. **A session-anchored store must prove its anchor, and the obvious
   assertions do not.** "Labels sit at 21:00/22:00 UTC" and "every bin is 24
   hours" are tautologies of flooring to a local 17:00 grid GIVEN A SAFE ANCHOR
   HOUR — they hold for a wrong anchor exactly as well as a right one. What the
   anchor actually claims is that a trading week OPENS on a bin edge and CLOSES
   on one; a 24h grid pinned at both ends of a week has its phase fixed mod 24h,
   so every intraweek edge follows. That is why weekly-edge checking suffices
   even though EURUSD never stops trading at 17:00 mid-week.

   **Weeks are delimited by the M1 data's own weekend gaps (a gap spanning a
   Saturday), never by bin labels.** A label-based delimiter is wrong twice, and
   both errors ZERO the signal: a spilled leading sliver is SATURDAY-labelled so
   it attaches to the previous week and its bin end coincides with the next
   week's open (close offset reads 0.0), and a missing Sunday-labelled bin
   MERGES two weeks so that boundary is never measured. Measured before the fix:
   an 18:00 anchor read 0/0 in both regimes on EURUSD, and the merged groups
   were EURUSD 2×9 bins and XAUUSD 4×13 bins — every one a Christmas/New Year
   boundary, i.e. the boundaries most likely to expose a fault.

   Four checks. Coverage is measured against deliberately wrong anchors, not
   asserted — every anchor from 15:00 to 21:00 NY, and a fixed 21:00Z grid,
   aborts on both instruments while 17:00 passes on both:
   - **CLOSE offset per DST regime — ABORTS.** The primary proof and the only
     one needing no instrument-specific input. Per regime because a seasonal
     fault is invisible pooled: EDT weeks outnumber EST 427:225 on EURUSD, so a
     pooled median over a winter-only fault reads 0.0. Measured 0.0 in both
     regimes on both instruments; the fixed-21Z grid reads **1380**.
   - **The SLIVER test — ABORTS.** Every bar's `session_date` must be a trading
     day. Complementary, not redundant, and needs no threshold. It has its own
     blind spot: an anchor landing inside a venue's daily break spills nothing,
     so gold at 18:00 produces ZERO slivers where EURUSD produces 647. **The
     density guard cannot see a sliver either** — it forms its OWN
     `(dayofweek, hour)` slot, so its slot median IS its own length and it
     scores 100%.
   - **OPEN offset — CONSTANCY, never level.** The LEVEL is instrument
     structure and must not abort: spot gold legitimately reopens 18:00 New York
     against EURUSD's 17:00 (its daily maintenance break — 0% of minutes in that
     hour, median 1,380 minutes per bin against EURUSD's 1,438), so it reads 60
     on a correct store on 645 of 645 weeks. What cannot be legitimate is that
     level MOVING. Checked as the spread of the per-cell median across the
     **(DST regime × year)** cross-product with a minimum-weeks gate. Per-year
     pooled would be blind for the same arithmetic reason as pooling regimes —
     each year is ~2/3 EDT — so the cross-product is the stratification, not
     either axis. **No declared per-instrument constant**, therefore no knob.
   - **BINS PER WEEK — ABORTS above the modal count.** A week of a 24h grid
     between weekends holds exactly five bins; a sixth is a sliver by
     construction.

   A vacuous pass is REPORTED, never silently green: fewer than two eligible
   cells (a short store, a fixture, an anchor zone with no DST) emits a
   "NO POWER" warning. The per-week outlier warning measures each week against
   **its own regime's median**, not against zero — against zero it fired on 645
   of 645 gold weeks under the correct anchor AND under a wrong one, i.e. it was
   saturated and carried no information; measured from the regime median it
   flags 30 of 653.

   Per-regime and per-year medians are stamped into every `.meta.json`, along
   with `weekly_open_offset_minutes`: a provider that changes session partway
   through its history moves a few cells, not the aggregate.

## Verify a handoff spec before planning around it

**A handoff spec's section citations, and its claims about what a function does,
get checked against the actual file before any plan is built on them.** Quote
behaviour from the code, the way split boundaries are quoted from
`config/splits.yaml` and never from a doc.

This is not hypothetical caution. In bucket 1, five specific claims were wrong:

1. The definitions source was cited as the PCR brief's **§6**; §6 is fixture
   conformance. The rules are in §3 and §4.
2. "`verify_clock` may mislead for this store, give it a variant or an
   exemption" — it runs on the **M1** frame at raw-import time over Sunday/Friday
   *minute* boundaries and never looks at a daily bar at all. There was nothing
   to exempt.
3. "No Sunday bar" — open-labelling produces 649 Sunday-dated labels on EURUSD,
   because Monday's session opens Sunday evening.
4. The split-boundary example named a bar labelled `2021-12-31 22:00`; 31 Dec
   2021 was a Friday and this grid has no Friday label. **No bar straddles the
   train/validation boundary at all** — it falls inside a weekend closure.
5. "Two missing Monday-session bars" — there are three, and all 14 absent bins
   across every weekday slot are either a New Year's Day session or the declared
   December-2024 exclusion week.

The cost of checking is minutes; the cost of not checking is a session spent
building the wrong thing, or worse, building a guard that does not guard. An
author writing a spec from memory is doing exactly what this repo forbids
everywhere else — asserting a number without reading it off the system.

**The same applies to your own claims, and to the fixtures that verify them.**
The `D1NY` anchor guard was documented as catching the fixed-21:00Z failure via
its offset medians; a test then "showed" it did not, and the docs were rewritten
around that. Both were wrong. The test had the geometry INVERTED — it built a
fixed-offset FEED on a correct GRID, when the rejected alternative was a correct
feed on a fixed-offset GRID — and a separate week-delimitation bug zeroed the
close offset for a whole family of wrong anchors. Re-measured on the real store,
that grid reads a close offset of **1380** and trips all four checks.

Two lessons, and the second is the expensive one. A test can encode a bug as a
guarantee — this one asserted `close_median == 0.0` and would have locked the
delimitation bug in permanently had it been committed. And a synthetic fixture
can be degenerate in a way that looks like a finding, so **when a synthetic
result contradicts an expectation, re-run it against the real store before
rewriting the expectation.** Both were caught in the same session only because
the author's own arithmetic disagreed with the reported numbers and he asked for
the real-data re-run rather than accepting them.

## Conventions

- **`D1NY` labels run Sun–Thu, and that is not a bug.** Open-labelling is forced
  — `Feed` computes a candle's close as `time + bar_duration(tf)` and nothing
  else — so the bin covering MONDAY's session opens Sunday 17:00 New York
  (22:00 UTC in winter, 21:00 in summer). The store therefore holds 649
  Sunday-dated labels on EURUSD, and reading a label as a weekday is wrong by a
  day. The `session_date` column is the trading day and is the ONLY thing to
  name a bar by — the nine sub-20-hour bars are labelled Dec 24 but are
  Christmas *Day* sessions. There is no Sunday sliver bar and no merge rule:
  the weekly reopen lands on the bin edge in both seasons, and the merge rule an
  earlier draft needed was an artifact of a wrong anchor, not a property of the
  market. `session_date` is the one column outside `CANONICAL_COLUMNS`, and only
  on this family.
- Timestamps are tz-naive **broker (Exness server) time** everywhere; timeframes
  use canonical codes M1…H4, D1, W1 (`btlab/timeframes.py`; MT5 "Daily" → D1).
  The one exception is the macro store on disk, which is tz-aware UTC — see
  invariant 7. Dukascopy stamps genuine UTC, which coincides with broker time
  (`broker_timezone: Etc/UTC`), so that provider converts nothing either — but it
  *verifies* the coincidence on every import rather than trusting the header.
- `real_volume` is **float64** across the whole store. MT5 reports an integer, but
  tick-derived providers report fractional volume (Dukascopy's median minute is
  ~0.03) and an int64 cast silently truncates every such row to zero.
  `tick_volume` stays int64, and is 0 for providers that ship no tick counts.
- Anything read once per bar in the engine loop must be **O(1)**. `Broker`
  keeps a running `_realized_pnl` rather than re-summing `trades` in
  `closed_equity`, because the loop reads it every bar: at D1 that quadratic was
  invisible, at M1 (4.4M bars) it was 35% of runtime and grew without bound.
  `MacroFeed` caches one filtered frame per distinct filter and returns `iloc`
  slices of it, for the same reason. `tests/test_engine_scaling.py` is the
  standing guard: it runs the loop at two sizes an octave apart and compares
  cost **per bar**. No correctness test can catch this class — the answers stay
  right, the run just never finishes. **The ratio test alone cannot see a
  quadratic in the TRADE list** at any size a test can afford (a ~400 µs/bar
  baseline swamps it; measured 1.05× with the original bug reinstated, and until
  2026-09-27 its probe made zero trades), so each known instance is ALSO pinned
  by its mechanism: `closed_equity` must not iterate `trades`; `released()` and
  `upcoming()` must return slices, not copies. A new per-bar read gets a pin of
  its own.
- A strategy opts into macro by DECLARING its universe, exactly like `timeframes`;
  the runner loads that and only that, then records it on the run:

  ```python
  class MyStrategy(Strategy):
      timeframes = ["H1"]
      uses_macro = True
      macro_scopes = ["USD"]      # narrow these — an over-broad universe is both
      macro_impacts = ["high"]    # slow and dishonest about what you depend on

      def on_bar(self, ctx):
          if len(ctx.macro_ahead(pd.Timedelta(hours=4))):
              return None                       # don't open into a scheduled release
          last = ctx.macro(scope="USD", n=1)    # already-published figures only
  ```

  `ctx.macro()` on a strategy that did not set `uses_macro` raises rather than
  returning an empty frame — a silent empty would make a broken strategy merely
  look unprofitable.
- **A macro datum is identified by WHAT IT DESCRIBES and WHEN IT WAS PUBLISHED**
  — `DEDUP_KEYS` carries both `event_ts_utc` and `release_ts_utc`, and it has
  held only one at a time until now. Release alone could not separate two
  reference periods published at the same instant (the BEA's Feb+Mar 2019 PCE):
  94 rows destroyed per import. Period alone is far worse — it cannot separate
  the FLASH from the FINAL estimate of one period, and 10,158 reference periods
  carry more than one release, so it would have destroyed 10,573 rows. Both
  together take differing collisions from 10,162 to 4. A new release stage is
  genuinely new data and becomes its own row rather than overwriting the
  estimate a strategy could actually have traded on at the earlier time.
- **`event_ts_utc` may be AFTER `release_ts_utc`** — a forecast describes a
  period that has not happened yet (Germany's GfK, Japan's 2-month-ahead IP
  forecast: 647 rows, six series). This costs nothing in look-ahead terms
  because nothing GATES on event time — the split filter, `MacroFeed.released()`
  and `macro_ahead()` all key on release time, so a forecast published 30 Jan is
  visible on 30 Jan and not before. `event_ts` answers "which period is this
  about" and nothing more. A lead beyond `MAX_FORECAST_LEAD` (92 days) still
  raises: that is a misread date column, not a long-range forecast.
- **The macro importer aborts rather than lose rows quietly.** Three cases, all
  of which previously looked like a successful import: every requested source
  collecting nothing (the merge with the existing store makes a no-op
  indistinguishable from a refresh), rows sharing a dedup key but carrying
  DIFFERENT values (one gets destroyed), and a calendar whose `event_ts_utc` has
  been re-keyed by a new export (a merge would add ~132k rows rather than update
  them). Each has an explicit flag. Byte-identical duplicates stay silent — they
  lose nothing, and re-importing the same export produces them by design.
- `merge()` sorts with **`kind="stable"`**, and that is load-bearing: a revision
  shares its dedup key and therefore its `release_ts_utc` with the row it
  replaces, so every revision is a sort TIE, and `keep="last"` only picks the
  newer row if concat order survives. pandas defaults to quicksort, which
  resolved them at random (197 stale survivors out of 200 in a direct repro).
  It hid because numpy uses insertion sort below 16 elements, so every small
  test passed.
- **Filters that apply at two layers must agree at both.** `impact` is a
  calendar concept — COT rows carry a null impact — so filtering it needs
  `(kind != "calendar") | impact.isin(...)` in `macro/loader.py` AND in
  `engine/macro_feed.py: _view()`. Fixing only the loader left
  `ctx.macro(impact="high")` silently returning zero positioning rows to a
  strategy that had declared and loaded them correctly.
- CFTC contracts in `config/macro.yaml` are matched **exactly, never by
  substring**, and a renamed contract lists all its historical names. Substring
  matching catches "MICRO GOLD" under "GOLD" and the ICE contract under NYMEX
  WTI; those collide on the dedup key and silently overwrite each other.
- **A COT release instant is DERIVED, and the derivation cannot see an outage.**
  The CFTC's files record the report's as-of date and nothing about publication,
  so `providers/cot.py` computes "the Friday of the following week" — advance to
  the next Friday, never `+3 days`, because 42 reports are dated Monday
  (holiday weeks) and `+3` puts those on a Thursday, a day early. What the rule
  cannot know is a week the agency was shut: two federal lapses (2018-19, 2025)
  suspended COT and the backlog came out weeks later, on Mondays/Tuesdays/
  Wednesdays. `cot_release_overrides` in `config/macro.yaml` carries those
  verified dates (23 report dates × 7 scopes = 161 rows, up to **50 days** of
  look-ahead removed), sourced from CFTC press releases 7864-19 and 9147-25.
  Every row records `release_derived`, so a computed instant is distinguishable
  from a declared one, and `verify.py` check 7 holds only the DERIVED ones to
  the Friday rule — a declared release is by definition one that broke it.
  Correcting a release **re-keys the row** (`release_ts_utc` is in `DEDUP_KEYS`),
  so `check_rekeyed_cot` refuses a merge that would leave one report with two
  releases; use `--replace`.
  **The overrides are NOT complete, and check 7 cannot tell.** Check 7 tests that
  the rule was APPLIED, not that it is TRUE. Found 2026-09-27: federal-holiday
  weeks publish on the MONDAY after (CFTC release schedule), 38 weeks at 72 h
  early; and the Feb 2023 ION ransomware postponement (CFTC press release
  8662-23) is absent, 14–21 days early, in validation. **`verify.py` check 8**
  compares every COT release with the MT5 calendar's own `CFTC …` rows, an
  independent record of the print time. It needs no holiday or outage list, it
  agrees exactly with the declared 2018-19 overrides, and it fails on any
  release EARLIER than the calendar (look-ahead). A later one is reported, not
  failed. Until the store is corrected it exits 1 on 41 report dates, and that
  exit is correct.
- Trade `overlays` (recorded on `EntrySignal`) follow the shape documented in
  `dashboard/pages/trade_inspector.py` — boxes `{top, bottom, from, to, label}`,
  lines `{price, label}`.
- Tests run against sandboxed paths via the `sandbox` fixture in `tests/conftest.py`
  (monkeypatched module constants) — never against the real `data/` or `results/`.
- Dashboard tests (`tests/test_dashboard_smoke.py`) use `nicegui.testing.User`,
  which executes `dashboard/app.py` (the `main_file` set in `pyproject.toml`'s
  pytest config) via `runpy` per test — real render/exception coverage, not just
  an HTTP-200 check. Requires `pytest_plugins = ["nicegui.testing.user_plugin"]`
  in the rootdir `tests/conftest.py` and `asyncio_mode = "auto"`.
- `tests/` MUST keep its `__init__.py`. Without it `tests` is only a namespace
  package, and a real `tests` package installed into site-packages by any
  dependency wins the import — `gdeltdoc` ships exactly that, and it silently
  broke every `from tests.conftest import ...` in the suite.
- Dashboard page modules must NOT be imported from an autouse test fixture:
  that registers their `@ui.page` against an app the `User` fixture then resets,
  and the later runpy import is a no-op from `sys.modules`, so the route 404s.
  Cached readers therefore live in `dashboard/common.py`, not in page modules.
- `docs/kill_criteria.md` and `docs/definitions.md` are user-authored; don't fill
  them in unprompted. The six D1NY terms drafted there on 2026-08-19 were an
  explicitly commissioned exception (bucket 1 task 3.5), and they END AT A REVIEW
  GATE: do not implement a detector, do not write a comparison harness, and do
  not resolve a `[BRIEF SILENT]` marker on the author's behalf.
- v2 items deliberately not built: parameter optimization, live trading, and the
  three missing Multifactor Machine stages (alpha scoring, risk model, portfolio
  construction). The economic calendar / news filter is now BUILT (`btlab/macro/`)
  — it is no longer a reserved schema slot.
