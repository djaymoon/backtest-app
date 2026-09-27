# 2026-08-16 — Pre-strategy audit

**Headline:** A read-only sweep of the whole repo before the first real strategy
and the kill-criteria doc, which turned up one open hole in invariant 1 (`mode:
display` in a run config backtests the **holdout** with nothing raising), one
feature that does not do what three documents say it does (`warmup` never calls
`on_bar`, so it primes nothing for a stateful strategy), and the fact that
`btlab/engine/metrics.py` — the module every kill criterion will be enforced by —
has no test coverage whatsoever. No code changed; two false statements in
`PROJECT_CONTEXT.md` did.

## What changed

Nothing in `btlab/`, `strategies/`, `dashboard/`, `config/` or `tests/`. The
session produced `context/2026-08-16-pre-strategy-audit.md`, which is now the
standing list of loose ends and is pointed at from the top of Part 6.

Two corrections to `PROJECT_CONTEXT.md`, both cases of the document contradicting
itself rather than merely aging:

- The open-threads section still carried the **spliced-splits** plan as "decided
  2026-08-08, to be implemented next session". That design was implemented
  *differently* — chronologically — and the splice was explicitly **rejected** on
  2026-08-09, as Part 5 of the same document and `config/splits.yaml:20-27` both
  say. Anyone reading the open threads alone got the wrong plan, and the reason
  the splice was rejected (a position spanning a five-year seam is charged five
  years of swap, and swap is 97% of cost on a multi-week hold) is exactly the
  kind of thing that gets re-proposed once it is forgotten. Rewritten to record
  the rejection and its reason rather than the proposal.
- The runs inventory claimed "6 sample runs (XAUUSDm, XAUUSD, EURUSD — two
  each)". Queried directly: XAUUSDm ×2 and XAUUSD ×2 from `smoke.yaml`, plus
  XAUUSD ×2 from `smoke_warmup.yaml`. **There is no EURUSD run at all** —
  `smoke_eurusd.yaml` has not been run since the split redraw, which also means
  the pair has never been looked at in a rendered dashboard. That matters more
  than a miscount: EURUSD is the instrument that exists to prove the lab is not
  gold-shaped, and nothing in `results/` demonstrates it.

## Why the four blockers are blockers

**`mode: display`.** `run_batch` guards only `mode == "holdout"`, but `display`
is a legal mode that sets `lo, hi = None, None` — the full store — and
`split_start("display")` returns `None`, so `Feed.tradable_from` is `None` and
every bar is tradable. The run then saves with `mode="display"` into a column
whose own schema comment reads `train | validation | holdout`. `loader.py`'s
docstring already asserts display is "never accepted by the engine/runner for
backtests"; nothing enforces that assertion and no test covers it. This is the
same shape as every macro bug of the last three sessions — a rule that lives in
prose and not in code.

**Warmup and stateful strategies.** The engine loops `range(feed.start_index,
len(feed))`, so `on_bar` is never called on a warmup bar. That is correct and
sufficient for a look-back indicator recomputed from `ctx.bars()` each call,
which is what `ma_cross` does and therefore what the feature was tested against.
It does nothing for a strategy that accumulates state — an FVG registry, a
structure tracker, a rolling COT regime — which is the shape of every strategy
actually planned. There is no priming hook either. Decided this session: call
`on_bar` during warmup and have the broker refuse (and count) any signal before
`tradable_from`, rather than add a second entry point that could be primed with
data `on_bar` would never have seen. `tests/test_selftest_ma_cross.py` must pass
unchanged when that lands — invariant 4 is the check on it.

**Bankruptcy.** All six runs traded past zero, so `max_drawdown_pct` of 111-502%
is degenerate rather than large. Decided this session: the new strategy computes
`size` from `ctx.equity` and its stop distance. `EntrySignal.size` already
exists, so this needs no engine change and does not pre-empt the
portfolio-construction stage — it just stops the first real strategy producing
numbers that describe an account which could not exist. Worth noting `ctx.equity`
is realised-only and there is no `ctx.contract_size`, so the strategy carries
that itself.

**Untested metrics.** No test anywhere references `compute_stats`,
`profit_factor`, `max_drawdown` or `pf_strip_best3`. Several edge cases are
already visible by reading: `pf_strip_best3` is meaningless below ~10 trades
(both short runs report `0.0`), `win_rate` counts a breakeven trade as a loss
while `profit_factor` counts it as neither, and `max_drawdown_pct` is the
fraction at the largest *cash* drawdown rather than the maximum of the
drawdown-fraction series. Writing thresholds against arithmetic nobody has
pinned down is how a kill criterion ends up killing the wrong strategy.

Also found and worth having on record: the dashboard's "Costs paid" tile omits
`swap`, understating true cost by ~22× on the recorded runs (3,055 shown against
68,578 actual) — on a repo whose own config says swap is 97% of cost. And
`ctx.position` hands back the live mutable `Position`, so `ctx.position.sl = x`
is a working, undocumented, untested trailing stop that bypasses the "engine owns
positions" design.

**Tests:** 429 passed, unchanged (no code touched).

## Open after this session

- The four blockers above, none of them started.
- `docs/definitions.md` and `docs/kill_criteria.md` still empty; `btlab/concepts/`
  is still an empty directory.
- Per-instrument parameter bounds still absent; `ma_cross`'s widened
  `sl_distance.min` still catches nothing.
- 7 commits still off `main`, and the branch name no longer describes them.
- The macro layer still has zero production consumers.
- Stores are a month stale (end 2026-07-17); COT ~3 weeks behind.
- The split redraw remains a one-way door that is still open — all 6 runs are
  `mode=train`, and the first validation run closes it permanently.
