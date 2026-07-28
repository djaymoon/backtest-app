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
  items, anything mid-migration (e.g. `dashboard_streamlit_backup/`).
- **What changed since last time** — if you can tell.
- **Where we are on the Multifactor Machine** — which stages are real vs. absent
  (see "The Multifactor Machine" below).

Do this proactively each session without being asked; the user uses it to update
their Claude Project. If they say "skip the summary," don't.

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
| **Data + signals** | `btlab/data/` (candles), `btlab/macro/` (macro events), `btlab/concepts/` (price-structure terms) | data + macro **built**; concepts **blocked** on `docs/definitions.md`. Universe = pairs/TFs in `data/store/` bounded by `config/splits.yaml` |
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

# macro layer: ingest -> canonical store -> verify (run verify after EVERY import,
# and always after changing broker_timezone in config/macro.yaml)
python -m btlab.macro.importer                    # all sources in config/macro.yaml
python -m btlab.macro.importer --sources mt5_calendar --replace
python -m btlab.macro.verify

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
written to disk; the engine never needs the dashboard.

- **`btlab/data/`** — MT5 CSV import → canonical parquet (`data/store/{PAIR}/{TF}.parquet`)
  with validation/quarantine, and the **split-aware loader** (`loader.py`), which is
  the ONLY data API the engine and strategies may use. Split boundaries live in
  `config/splits.yaml` (train / validation / holdout).
- **`btlab/macro/`** — the macro layer, deliberately a mirror of `btlab/data/`:
  `data/macro/raw/*.tsv` → `importer.py` (+ `providers/`) → the single canonical
  store `data/macro/events.parquet` → split-aware `loader.py`. Providers
  (`mt5_calendar`, `cftc_cot`) run at IMPORT time only — a backtest reads the
  frozen parquet and never touches the network. Every record carries TWO
  timestamps, `event_ts_utc` (what it refers to) and `release_ts_utc` (when it
  became public); the gap between them is where look-ahead lives. `verify.py`
  is the post-import check. Store is UTC; `config/macro.yaml`'s
  `broker_timezone` bridges it to broker-time candles at exactly one point.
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
- **`btlab/concepts/`** — key-term dictionary (FVG/zones/structure). NOT BUILT YET:
  blocked until the user writes definitions in `docs/definitions.md` (the format
  spec is in that file). Each term gets one implementation + a hand-checked fixture
  test; strategies import terms, never re-implement them.

## Invariants (do not weaken these)

1. **No peeking**: `load_candles(pair, tf, mode)` physically truncates data at the
   split boundary; requesting dates outside the split raises; holdout requires
   `allow_holdout=True` / `--allow-holdout`. `mode="display"` (full range) is for
   the dashboard only — never for backtests. `load_macro(mode)` applies the same
   rules, but filters on **release time, not event time**: a split boundary is a
   knowledge boundary, so a COT report dated inside the training window but
   published after it is correctly withheld from training.
2. **Closed candles only**: `Feed.visible(tf, i)` returns only candles whose close
   time ≤ the current entry candle's close. Guarded by `tests/test_feed.py`.
2b. **Released macro only**: `MacroFeed.released(i)` returns only events whose
   release time is **strictly before** the current candle's close (strict,
   because the engine fills at the next candle's open, whose timestamp equals
   that close). `MacroFeed.upcoming()` may look at the *schedule* ahead — that is
   genuinely public — but **masks `actual` to NaN**; without that masking,
   "avoid trading into NFP" silently becomes "trade on NFP before it prints".
   Guarded by `tests/test_macro_feed.py`.
3. **Worst-case fills**: signals fill at the NEXT candle's open; when one candle
   spans both SL and TP, SL fills first. Guarded by `tests/test_broker.py`.
4. **Known-answer self-test**: `tests/test_selftest_ma_cross.py` asserts hand-
   calculated trade numbers. If an engine change breaks it, the engine is wrong —
   never update those constants to match new engine output, and never "improve"
   `strategies/ma_cross/`.
5. **Costs are never zero by default**: a pair missing from `config/costs.yaml`
   refuses to run. Current XAUUSDm numbers are PLACEHOLDERS the user must replace
   with real Exness values.
6. **Reproducibility**: every run row in `runs.sqlite` must remain sufficient to
   answer "which settings produced this?" — keep params/costs/data-hash recording
   intact when touching `save_run`. Macro-aware runs also record `macro_spec`
   (declared scopes/impacts/kinds + the macro store's sha256). New columns are
   added via `_ADDED_COLUMNS` in `results/store.py`, which `_connect()` ALTERs in
   on open — editing `_SCHEMA` alone does nothing to an existing database.
7. **One timezone bridge**: candles are tz-naive broker time, macro is tz-aware
   UTC, and `btlab/macro/loader.py` is the ONLY place they meet. Never convert
   anywhere else, and never compare a `*_ts_utc` column to a candle timestamp.
   `config/macro.yaml: broker_timezone` is currently `Etc/UTC` — verified, not
   assumed (the D1 store has a Sunday bar most weeks, which only happens at
   UTC+0; and `python -m btlab.macro.verify` puts 99.9% of US releases on their
   exact expected New York wall-clock time across every DST boundary). If it is
   ever wrong, nothing raises — every event just lands on the wrong candle.

## Conventions

- Timestamps are tz-naive **broker (Exness server) time** everywhere; timeframes
  use canonical codes M1…H4, D1, W1 (`btlab/timeframes.py`; MT5 "Daily" → D1).
  The one exception is the macro store on disk, which is tz-aware UTC — see
  invariant 7.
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
- CFTC contracts in `config/macro.yaml` are matched **exactly, never by
  substring**, and a renamed contract lists all its historical names. Substring
  matching catches "MICRO GOLD" under "GOLD" and the ICE contract under NYMEX
  WTI; those collide on the dedup key and silently overwrite each other.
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
  them in unprompted.
- v2 items deliberately not built: parameter optimization, live trading, and the
  three missing Multifactor Machine stages (alpha scoring, risk model, portfolio
  construction). The economic calendar / news filter is now BUILT (`btlab/macro/`)
  — it is no longer a reserved schema slot.
