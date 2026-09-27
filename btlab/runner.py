"""Headless batch runner — the ONLY writer of the results store.

    python -m btlab.runner config/runs/smoke.yaml [--allow-holdout]

Config format (yaml):

    mode: train                  # train | validation | holdout — and ONLY these.
                                 # 'display' is a loader mode for the dashboard
                                 # and is refused here; see _require_backtest_mode.
    starting_equity: 10000
    warmup: 90D                  # optional batch-wide default; a run may override
    runs:
      - strategy: ma_cross
        pairs: [XAUUSDm]
        params: {fast: 10, slow: 30}     # single param set, and/or:
        param_sets:                      # multiple sets, one run each
          - {fast: 5,  slow: 20}
          - {fast: 10, slow: 40}
        timeframes: [D1]                 # optional override of the strategy default
        start: null                      # optional, must lie INSIDE the split
        end: null
        warmup: 90D                      # optional: load this much history from
                                         # BEFORE the split/start edge to prime
                                         # indicators and macro state. Those bars
                                         # are visible but never traded. Size it
                                         # for the SLOWEST timeframe the strategy
                                         # loads — 200 H1 bars is ~9 trading days,
                                         # but 200 D1 bars is ~10 months.

Every (strategy, pair, param_set) combination becomes one recorded run. The
dashboard is never involved.

Macro data is not configured here: a strategy declares its own macro universe
via `uses_macro` / `macro_scopes` / `macro_impacts` / `macro_kinds` (see
btlab.engine.contract). The runner loads exactly that, under the same split and
holdout rules as the candles, and records the resulting spec plus the macro
store's hash on the run row.
"""

import argparse
import dataclasses
import json
import sys

import yaml

from btlab.data.loader import BACKTEST_MODES, load_candles, split_start
from btlab.data.importer import store_path
from btlab.engine.costs import get_cost_model
from btlab.engine.engine import run_backtest
from btlab.engine.feed import Feed
from btlab.engine.macro_feed import MacroFeed
from btlab.engine.registry import load_strategy_class, resolve_params
from btlab.macro.importer import store_hash as macro_store_hash
from btlab.macro.loader import load_macro
from btlab.results.store import save_run


def _data_hash(pair: str, tf: str) -> str:
    meta = store_path(pair, tf).with_suffix(".meta.json")
    if meta.exists():
        return json.loads(meta.read_text()).get("sha256", "")
    return ""


def _build_macro(cls, feed, *, mode, start, end, warmup, allow_holdout):
    """Load the macro universe a strategy declared, or (None, None) if it
    declared none. Returns (MacroFeed, spec) where spec is recorded on the run."""
    if not getattr(cls, "uses_macro", False):
        return None, None

    events = load_macro(
        mode,
        scopes=list(cls.macro_scopes) or None,
        kinds=list(cls.macro_kinds) or None,
        impacts=list(cls.macro_impacts) or None,
        start=start,
        end=end,
        warmup=warmup,
        allow_holdout=allow_holdout,
    )
    if events.empty:
        # A declaration that matches nothing is a bug in the declaration, not a
        # market with no news. Left alone it produces a strategy whose macro
        # filters silently never fire — it runs, it trades, and it looks merely
        # unprofitable rather than broken. Same reasoning as ctx.macro() raising
        # when uses_macro was never set (see engine/contract.py).
        #
        # The common cause is a scope that carries only one kind: XAU and WTI
        # hold COT rows and no calendar rows, so pairing either with
        # kinds=["calendar"] empties the universe. Impacts do it too — those are
        # calendar-only by construction.
        raise ValueError(
            f"{cls.name}: declared macro universe matched no events in the "
            f"{mode!r} split (scopes={list(cls.macro_scopes) or 'ALL'}, "
            f"kinds={list(cls.macro_kinds) or 'ALL'}, "
            f"impacts={list(cls.macro_impacts) or 'ALL'}). Widen the "
            "declaration, or drop uses_macro if the strategy does not need it."
        )
    spec = {
        "scopes": list(cls.macro_scopes),
        "impacts": list(cls.macro_impacts),
        "kinds": list(cls.macro_kinds),
        "warmup": str(warmup) if warmup is not None else None,
        "rows": len(events),
        "sources": sorted(events["source"].unique().tolist()),
        "store_sha256": macro_store_hash(),
    }
    return MacroFeed(events, feed), spec


def _require_backtest_mode(mode: str) -> None:
    """Refuse any mode that is not one of the three split modes.

    `display` is the one that matters. It is a legal mode in the loader and it
    is CORRECT there — it returns the full store, and the read-only dashboard is
    its only legitimate consumer, so truncating it would break the legitimate
    caller in order to stop an illegitimate one. The guard therefore belongs
    here, at the runner.

    Left open, `mode: display` in a run config backtests train, validation AND
    holdout in one pass: `load_candles` sets `lo, hi = None, None`, and
    `split_start("display")` returns None so `Feed.tradable_from` is None and
    every bar — including every warmup bar — is tradable. The run then records
    `mode="display"` in a column whose schema comment reads
    `train | validation | holdout`, so the contamination is filed as an oddity
    rather than an alarm.
    """
    if mode not in BACKTEST_MODES:
        raise SystemExit(
            f"Config requests mode {mode!r}, which is not a backtest mode. "
            f"Permitted: {', '.join(BACKTEST_MODES)}. "
            "'display' loads the FULL store — train, validation and holdout — "
            "with no tradable_from boundary; it exists for the read-only "
            "dashboard only, never for a backtest."
        )


def run_one(
    *,
    strategy_name: str,
    pair: str,
    params: dict | None,
    mode: str,
    timeframes: list[str] | None = None,
    start=None,
    end=None,
    warmup=None,
    starting_equity: float = 10_000.0,
    allow_holdout: bool = False,
) -> str:
    """Execute a single backtest and persist it. Returns the run_id."""
    _require_backtest_mode(mode)
    cls = load_strategy_class(strategy_name)
    resolved = resolve_params(strategy_name, params)
    strategy = cls(resolved)

    tfs = timeframes or cls.timeframes
    entry_tf = tfs[0]
    frames = {
        tf: load_candles(
            pair, tf, mode=mode, start=start, end=end, warmup=warmup, allow_holdout=allow_holdout
        )
        for tf in tfs
    }
    # The boundary is computed from the SAME (mode, start) the loader used, not
    # from the split alone: a run narrowed with `start=` inside its split must
    # begin trading at that start, not at the split edge — otherwise
    # tradable_from lands before the frame's first bar, searchsorted returns 0,
    # and the warmup bars silently become tradable.
    feed = Feed(frames, entry_tf=entry_tf, tradable_from=split_start(mode, start))
    costs = get_cost_model(pair)
    macro_feed, macro_spec = _build_macro(
        cls, feed, mode=mode, start=start, end=end, warmup=warmup, allow_holdout=allow_holdout
    )

    result = run_backtest(
        strategy, feed, costs, starting_equity=starting_equity, macro_feed=macro_feed
    )

    return save_run(
        strategy=cls.name,
        strategy_version=cls.version,
        pair=pair,
        entry_tf=entry_tf,
        timeframes=tfs,
        mode=mode,
        params=resolved,
        costs=dataclasses.asdict(costs),
        data_hashes={f"{pair}/{tf}": _data_hash(pair, tf) for tf in tfs},
        starting_equity=starting_equity,
        result=result,
        macro_spec=macro_spec,
        warmup=warmup,
    )


def run_batch(config: dict, allow_holdout: bool = False) -> list[str]:
    mode = config.get("mode", "train")
    _require_backtest_mode(mode)
    if mode == "holdout" and not allow_holdout:
        # loader would refuse anyway; fail before doing any work
        raise SystemExit("Config requests holdout data: re-run with --allow-holdout if you truly mean it.")
    starting_equity = float(config.get("starting_equity", 10_000.0))

    run_ids = []
    for spec in config["runs"]:
        param_sets = list(spec.get("param_sets", []))
        if "params" in spec or not param_sets:
            param_sets.insert(0, spec.get("params"))
        for pair in spec["pairs"]:
            for params in param_sets:
                run_id = run_one(
                    strategy_name=spec["strategy"],
                    pair=pair,
                    params=params,
                    mode=mode,
                    timeframes=spec.get("timeframes"),
                    start=spec.get("start"),
                    end=spec.get("end"),
                    warmup=spec.get("warmup", config.get("warmup")),
                    starting_equity=starting_equity,
                    allow_holdout=allow_holdout,
                )
                run_ids.append(run_id)
                print(f"done: {run_id}")
    return run_ids


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Run a batch of backtests from a yaml config.")
    parser.add_argument("config", help="path to a run config yaml (see config/runs/)")
    parser.add_argument(
        "--allow-holdout",
        action="store_true",
        help="explicitly permit loading the final holdout data split",
    )
    args = parser.parse_args(argv)

    config = yaml.safe_load(open(args.config, encoding="utf-8"))
    run_ids = run_batch(config, allow_holdout=args.allow_holdout)
    print(f"\n{len(run_ids)} run(s) completed -> results/runs.sqlite")


if __name__ == "__main__":
    sys.exit(main())
