"""The backtest event loop.

Order of operations per entry-TF candle i (all candles are CLOSED when seen):
  1. broker.process_bar(i)  — fill signals pending from candle i-1 at i's open,
                              then check SL/TP over i's range
  2. strategy.on_bar(ctx_i) — strategy sees candles up to and including i
  3. broker.submit(signal)  — queued; will fill at candle i+1's open

The strategy can therefore never trade on information from an unclosed candle,
and every fill happens at the worst reasonable moment (next open).

An optional MacroFeed extends the same guarantee to macro data: at candle i the
strategy sees only events already RELEASED as of that candle's close. It is
passed through untouched — the engine loop owns candles and fills; the MacroFeed
owns the release boundary.
"""

from dataclasses import dataclass, field

import pandas as pd

from btlab.engine.broker import Broker
from btlab.engine.contract import Context, Strategy
from btlab.engine.costs import CostModel
from btlab.engine.feed import Feed
from btlab.engine.metrics import compute_stats


@dataclass
class BacktestResult:
    trades: pd.DataFrame
    equity: pd.DataFrame  # columns: time, equity (mark-to-market at candle closes)
    stats: dict
    skipped_signals: int = 0
    meta: dict = field(default_factory=dict)


def run_backtest(
    strategy: Strategy,
    feed: Feed,
    costs: CostModel,
    starting_equity: float = 10_000.0,
    macro_feed=None,
) -> BacktestResult:
    broker = Broker(costs=costs, starting_equity=starting_equity)
    entry_frame = feed.frames[feed.entry_tf]

    times, equities = [], []
    # Warmup candles (i < start_index) are stepped over entirely: on_bar is never
    # called, so no signal can exist before the boundary and the broker needs no
    # guard of its own. They stay fully visible via feed.visible() — that is what
    # they are for. Skipping them also keeps them out of the equity curve, which
    # is where results/store.py reads data_start from.
    for i in range(feed.start_index, len(feed)):
        bar = feed.entry_bar(i)
        broker.process_bar(bar)
        signal = strategy.on_bar(Context(feed, i, broker, strategy.params, macro_feed))
        broker.submit(signal)
        times.append(feed.clock(i))
        equities.append(broker.closed_equity + broker.unrealized(float(bar["close"])))

    broker.close_at_end(entry_frame.iloc[-1])
    if times:  # refresh final mark after the forced close
        equities[-1] = broker.closed_equity

    trades = pd.DataFrame([vars(t) for t in broker.trades])
    equity = pd.DataFrame({"time": times, "equity": equities})
    stats = compute_stats(trades, equity, starting_equity)
    return BacktestResult(
        trades=trades,
        equity=equity,
        stats=stats,
        skipped_signals=broker.skipped_signals,
    )
