# Pre-strategy audit — loose ends before the first real strategy

**Compiled 2026-08-16**, against branch `macro-layer-audit-2026-08-03` at
`3b61621`, working tree clean.

Two pieces of work are queued: **the first real strategy** (`ma_cross` is the
engine self-test and is frozen under invariant 4) and **rewriting
`docs/kill_criteria.md`** (today a 27-line stub with three empty tables).

Both are gated by things the repo either does not have, or has in a shape that
would make the result quietly wrong. A kill criterion can only reference a number
the system actually computes; a strategy can only express what the broker
actually supports. This is the list of what stands in the way.

Everything below was read off the repo, not carried forward from a document.

## Verified baseline

- `python -m pytest tests -q` → **429 passed**, 51.7s. No skipped/xfail tests anywhere.
- Working tree clean; branch is **7 commits ahead of `main`**, 0 behind.
- **Zero** `TODO`/`FIXME`/`XXX`/`HACK` comments in the repo. Every "not built"
  marker is a deliberate design note.
- `results/runs.sqlite`: **6 runs, all `ma_cross`, all `mode=train`, all `bankrupt=1`**.
- Stores: `XAUUSD`, `EURUSD` (Dukascopy mid, 8 TFs each), `XAUUSDm` (Exness bid,
  D1 only). All end **2026-07-17** — ~1 month stale. Macro store 179,826 rows,
  built 2026-08-05.

---

## A. Blockers — settle before either piece of work

### A1. `mode: display` in a run config silently backtests the holdout

`btlab/runner.py:170-172` guards only `mode == "holdout"`. `display` is a legal
mode (`btlab/data/loader.py:35`) and sets `lo, hi = None, None`
(`loader.py:146-147`) — the **full store, holdout included**.
`split_start("display")` returns `None` (`loader.py:106-107`), so
`Feed.tradable_from` is `None` and every bar is tradable. The run then saves with
`mode="display"` into a column whose own schema comment reads
`train | validation | holdout` (`btlab/results/store.py:32`).

`loader.py:9-10` states display is "Never accepted by the engine/runner for
backtests". Nothing enforces it, and no test covers it — `tests/test_loader.py`
only asserts display *works* for the dashboard.

**Fix:** reject any mode outside `BACKTEST_MODES` in `run_batch`, plus a test.
Small, and it closes the one point where invariant 1 is currently open.

### A2. Warmup does nothing for a strategy that accumulates state

`btlab/engine/engine.py:54` — `for i in range(feed.start_index, len(feed))`.
`on_bar` is **never called on warmup bars**. Warmup primes look-back indicators
that recompute from `ctx.bars()` on every call (`ma_cross`'s MA), and does
nothing at all for a strategy that builds state incrementally — an FVG/zone
registry, a structure tracker, a rolling COT regime. That is the shape of every
planned SMC strategy.

There is no priming hook either: no match for `on_start|def setup|on_init`
anywhere in `btlab/`. `on_bar` is the entire surface.

`config/splits.yaml:35-37` and `results/store.py:77-85` both claim warmup "primes
indicators and macro state". For stateful strategies that claim is false today.

### A3. Every recorded run is bankrupt, so no drawdown threshold is writable

`Broker.closed_equity` is unbounded below (`broker.py:81-83`); no margin model,
no equity floor. All six runs went through zero — `min_equity` −$8,489 to
−$48,580 on $10,000, `max_drawdown_pct` 111%–502%. `metrics.py:84-95` and
`results/store.py:61-74` already explain why the numbers are then meaningless,
and `PROJECT_CONTEXT.md` states this must be settled before `kill_criteria.md`
can carry a drawdown number.

### A4. `btlab/engine/metrics.py` has zero direct test coverage

No test file references `compute_stats`, `profit_factor`, `max_drawdown`, or
`pf_strip_best3`. **Every threshold in `kill_criteria.md` will be enforced by
arithmetic that nothing tests.** Edge cases already visible in the code:

- `profit_factor` returns `inf` / `0.0` on zero losses (`metrics.py:15-16`);
  `inf` is stored as SQL `NULL` but as the *string* `"inf"` in the stats JSON
  (`store.py:119`, un-stringed on read at `store.py:212-214`).
- `pf_strip_best3` strips 3 of N, so it is meaningless below ~10 trades — both
  the 8- and 9-trade runs report `0.0`.
- `win_rate` uses `pnl > 0`; `avg_loss` uses `pnl <= 0`. A breakeven trade is a
  loss in one and neither in the other.
- `max_drawdown_pct` is the fraction *at the point of largest cash drawdown*, not
  the maximum of the drawdown-fraction series. On a growing curve they differ.
- The empty-trades branch (`metrics.py:45-60`) never looks at the equity curve,
  so a no-trade run reports `max_drawdown_pct = 0.0` by construction.

---

## B. Numbers on screen that are wrong

### B1. "Costs paid" omits swap — understates cost by ~22×

`dashboard/pages/run_detail.py:102-105` sums `spread_cost + commission +
slippage_cost` and drops `swap`. On run `…-3c3a26` that displays **3,055**
against a true cost of **68,578** (swap −65,524). `config/splits.yaml:24-25` and
CLAUDE.md both state swap is ~97% of cost on a multi-week hold. Any criterion
phrased "costs < X% of gross" cannot cite this tile. (`swap` is signed — `+` is
credit — so the fix subtracts it.)

### B2. The comparison page has no `bankrupt` handling

`dashboard/pages/comparison.py` renders 8 metrics side by side with no delta, no
ratio and no bust flag — it will line a blown-up run against a solvent one in
silence. Run browser (`run_browser.py:74-78`) and run detail
(`run_detail.py:73-90`) both flag it. Comparison is also the page whose docstring
calls it "where 'works only on XAUUSD' gets exposed" — the natural place to
adjudicate a kill criterion.

### B3. Nothing in the repo compares two runs numerically

No degradation metric, no train-vs-validation delta, no ratio. `comparison.py`
lays values out; it computes nothing. A criterion of the form "validation PF must
be ≥ 70% of training PF" would have to be evaluated by hand.

---

## C. Strategy-authoring surface

### C1. What the engine does not support

One position at a time; an `EntrySignal` while in position is dropped and counted
(`broker.py:89-91`). Not supported at all: **partial exits, pyramiding, multiple
concurrent positions, pending/limit/stop orders, same-bar reversal, multi-pair**.
Exits fill only at the next bar's open (`ExitSignal`) or on SL/TP.

Two silent drops a strategy author will trip over, both **uncounted**:

- an `ExitSignal` while flat (`broker.py:92-93`);
- a signal emitted on the **final** bar — the loop ends and `close_at_end` runs
  instead (`engine.py:62`).

### C2. The trailing-stop backdoor

There is no SL/TP amend API, but `ctx.position` returns the live mutable
`Position` dataclass (`contract.py:100-103` → `broker.py:27-40`). So
`ctx.position.sl = x` inside `on_bar` works, is honoured from the next bar, and
is what gets recorded on the closed trade. It is causally sound, **undocumented,
untested**, and it bypasses the stated "strategies emit signals, the engine owns
positions" design (`contract.py:1-7`). Bless it or block it before a strategy
depends on it.

### C3. `EntrySignal` validation is thin

Only `direction ∈ {1,-1}` and `sl is not None` (`contract.py:27-31`). Not
checked: a stop on the wrong side of entry (it stops out on the entry candle,
`broker.py:126-141`), a TP on the wrong side, `size <= 0` (a negative size
silently inverts P&L, `broker.py:157`), NaN prices.

### C4. `params.yaml` has no types and no per-instrument bounds

`registry.py:60-64` compares with `<`/`>`, so a string or bool knob raises a raw
`TypeError` rather than a `ParamError`; `type:`/`enum:` keys are ignored, so a
categorical knob (`side: long|short|both`) is not expressible. The top-level
`name:` key is read by nobody (`registry.py:40`).

Per-instrument bounds remain the recorded debt: `ma_cross`'s `sl_distance.min`
was widened `0.1 → 0.0001` so EURUSD would run, and the file itself
(`strategies/ma_cross/params.yaml:12-24`) calls it *"a GUARD TRADED AWAY, not a
fix … now admits a 1-pip stop on gold and catches nothing."*

### C5. No worked example beyond a frozen one

`ma_cross` is the only strategy and is explicitly off limits. Nothing in the repo
demonstrates a **short entry, a TP, overlays, multi-timeframe access, or macro
use** — the macro example exists only as a snippet in CLAUDE.md. `uses_macro =
True` appears in two test files and no strategy: ~180k events and three sessions
of look-ahead audits have **zero production consumers**.

### C6. The quadratic trap has no strategy-side guard

`ctx.bars()` with no `n` returns the whole visible frame; `.rolling()` over it
per bar is O(bars²). `tests/test_engine_scaling.py` guards the engine, not
strategies. Both historic instances of this bug were written against D1 and
exposed only at M1.

### C7. Smaller sharp edges

- Run configs get **no schema validation**: unknown keys are silently ignored
  (`warm_up:`, `equity:`, `macro:` all vanish without a word).
- `params` *and* `param_sets` together silently run N+1 combinations
  (`runner.py:177-179`).
- `run_one` has no `try/except` in the batch loop — one strategy exception aborts
  the batch, leaving earlier runs already written.
- `strategy.py` is loaded as a top-level module (`registry.py:74-78`), so
  relative imports (`from .helpers import x`) do not work; and *any* second
  `Strategy` subclass visible in that file — including a shared base class
  imported from a helper — fails the load (`registry.py:80-88`).
- `registry.list_strategies()` is dead code; `build_strategy()` is used only by a
  test while the runner reimplements it inline (`runner.py:124-126`).

---

## D. Data layer

The data layer is in good shape and was declared frozen on 2026-08-08. What
remains:

- **All three stores end 2026-07-17** — a month stale. Latest COT report is
  2026-07-28, ~3 weeks behind.
- **`XAUUSDm` is the odd one out and is still in the smoke batch**
  (`config/runs/smoke.yaml:20`): D1 only, 3,848 bars, **bid-side not mid**
  (`config/instruments.yaml:33`), imported 2026-07-18 (before the density guard),
  absent from `docs/data_quality.md`, and carrying 5 recorded gap warnings. Two of
  the six recorded runs are on it. Keep it as the reconciliation reference — but
  it should not be a strategy's baseline.
- **EURUSD: 156 minutes where ask < bid**, clamped to zero spread
  (`data/store/EURUSD/D1.meta.json`). 155 fall inside the declared 2024-10-09
  exclusion; **one is outside and unaccounted for**. XAUUSD's count is 0.
- **Both EURUSD feed exclusions sit inside the validation split.** That split's
  one-shot budget has already been partly spent on a data-quality look — recorded
  deliberately in the 2026-08-08 logbook entry.
- **Three thin bars survive classification and are kept on purpose**
  (`docs/data_quality.md:157-166`), two at the same instant in both instruments
  (provider gaps; the other is the 2015 leap second).
- **`load_fixture()` is a dead API with no data behind it** — `loader.py:171`,
  exported from `btlab/data/__init__.py`, no caller anywhere including tests, and
  `data/fixtures/` is empty. This is the mechanism `docs/definitions.md` promises
  its hand-marked fixture set will use.
- Config coverage is complete: all three pairs present in `costs.yaml` and
  `instruments.yaml`. No gaps.

## E. Macro layer

- **`impact_levels` in `config/macro.yaml:153` is read by no code** — the only
  occurrence of the string in the repo, despite a comment claiming the importer
  normalizes every provider's spelling into that vocabulary.
- **`cot_release_overrides` stops at report 2025-12-23** (`config/macro.yaml:148`).
  Everything after relies on the derived next-Friday rule. A 2026 publication
  lapse would go undetected in exactly the way the 2018-19 one did.
- **`cot_reports` is an undeclared dependency** (`providers/cot.py:386`, absent
  from `pyproject.toml`). It fails loudly now, but a fresh environment cannot
  rebuild the COT half of the store without knowing to install it. `numpy` is
  also imported directly in three engine modules and undeclared (it resolves
  transitively via pandas).
- **`btlab/macro/verify.py` (7 checks) and `tools/data_quality_audit.py` have no
  test coverage.** Both are the documented gatekeepers for their stores, and both
  are manual-CLI-only.
- `events.meta.json` records `collected 175,238` against `stored 175,234` — 4
  rows dropped in dedup, recorded but never explained.

## F. Docs and config that have drifted

*(The two `PROJECT_CONTEXT.md` items were corrected on 2026-08-16; the rest stand.)*

- ~~`PROJECT_CONTEXT.md` open threads described the **rejected** spliced-splits
  plan as "to be implemented next session"~~ — **fixed 2026-08-16.**
- ~~`PROJECT_CONTEXT.md` claimed six runs across "XAUUSDm, XAUUSD, EURUSD — two
  each"; there is no EURUSD run at all~~ — **fixed 2026-08-16.**
- **`config/costs.yaml:4`** still shouts *"STILL PLACEHOLDERS: commission, swap
  and slippage on EVERY pair"*. Swap is spec-read and commission is a decision
  (lines 43-48, 105-117, 160-165). Genuinely still assumptions: `slippage` on all
  three pairs, and XAUUSDm's whole session-band spread. The banner now
  contradicts the file beneath it.
- **`btlab/engine/contract.py:76-78`** — `macro_ahead`'s docstring says only
  "`actual` is masked". Masking is now a fail-closed payload whitelist; masking
  `actual` alone was precisely the 2026-08-05 bug.
- **`docs/design-doc.md`** predates the current dashboard (2026-07-19): its page
  list omits the macro page, and line 97 still branches on *"If the dashboard is
  Streamlit"*.
- **`btlab/concepts/` is an empty directory** — not even an `__init__.py` — while
  `docs/definitions.md:5` promises implementations there.
- **`.streamlit/config.toml` is tracked but dead** (Streamlit removed 2026-08-04).
- **`Launch Backtest Lab.vbs:13` hardcodes** `C:\Users\ASUS\...\pythonw.exe`.
- **EURUSD has never been looked at in the rendered dashboard** — reader-level
  verification only (2026-08-08 logbook), and with no EURUSD run row it cannot be
  looked at without re-running the batch.

## G. Git

- **7 commits sit off `main`**, never merged: the whole macro audit, the COT
  causality fixes, EURUSD integration, the density guards,
  `config/instruments.yaml`, and the split/warmup work. `main` is still at the
  cost-model commit. The branch name `macro-layer-audit-2026-08-03` no longer
  describes half of what it carries.
- `costs/measured-spread-and-real-swap` is fully merged into `main` — a stale
  local branch, safe to delete.
- **The split redraw is a one-way door that is still open.** It was legitimate
  only because all 6 runs are `mode=train` (confirmed in `runs.sqlite`). The first
  validation run closes it permanently.

---

## H. Decisions taken 2026-08-16

1. **Sizing (A3): risk-based `size` computed inside the new strategy.**
   `EntrySignal.size` already exists (`contract.py:22`), so the strategy derives
   lots from `ctx.equity` and its stop distance (e.g. risk 1% per trade). No
   engine change, runs come out solvent, drawdown becomes a real number — and it
   does not touch the deliberately-deferred portfolio-construction stage.
   Note `ctx.equity` is **realised-only** (`contract.py:106-107`); there is no
   `ctx.unrealized()` and no `ctx.contract_size`, so the strategy must carry the
   contract size itself or take it as a declared parameter.
2. **Warmup (A2): call `on_bar` during warmup and have the broker refuse
   signals.** The loop runs from bar 0; anything emitted before `tradable_from` is
   dropped and **counted**, not silently ignored. Stateful strategies get
   genuinely primed and the closed-candle / no-peek guarantees are untouched.
   When this is implemented, `tests/test_selftest_ma_cross.py` must pass
   **unchanged** — if its hand-calculated numbers move, the change is wrong
   (invariant 4).

---

## What `kill_criteria.md` may reference

**Exists as an SQL column on `runs`** (filterable, sortable): `trade_count`,
`net_profit`, `profit_factor`, `pf_strip_best3`, `win_rate`, `avg_rr`,
`max_drawdown_pct`, `return_pct`, `skipped_signals`, `min_equity`, `bankrupt`.
Plus the reproducibility fields — `params`, `costs`, `data_hashes`, `warmup`,
`macro_spec`, `strategy_version` — so a "parameter count budget" criterion is
checkable from the row alone.

**Exists in the stats JSON only** (not SQL-filterable): `avg_win`, `avg_loss`,
`max_drawdown` (cash).

**Derivable per run from `trades.parquet`** but computed nowhere: cost-to-gross
ratio (all four cost components are itemized per trade), exit-reason mix, trade
duration, R-multiples (`sl` is stored per trade), aggregate MAE/MFE (stored per
trade in **price units** — not R, not currency).

**Absent — do not write a criterion on these without building them first:**
expectancy per trade, Sharpe / Sortino / information ratio, any significance test
(no t-stat, bootstrap, p-value, permutation), train-vs-validation degradation,
exposure / time-in-market, drawdown duration or recovery time, max losing streak,
per-regime breakdown, walk-forward efficiency.

**One wording trap:** `avg_rr` is the ratio of average cash win to average cash
loss (`metrics.py:79`). It is **not** an R-multiple against the stop. A criterion
worded "average R > 1.5" would mean something the system does not measure.
