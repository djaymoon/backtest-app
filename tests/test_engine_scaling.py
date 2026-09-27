"""Everything read once per bar must be O(1) in the length of the run.

This bug class has already landed twice — `Broker.closed_equity` re-summing the
whole trade list, and `MacroFeed.released()` rebuilding its frame with .take()
— and both times it looked exactly like correct code. Neither is a wrong answer,
so no correctness test catches it; both were invisible at D1's ~4k bars and made
M1's 3.2M bars simply never finish. The shape is always the same: an O(k) copy
or scan whose k grows monotonically through the run.

So this is a timing test, deliberately. It runs the real loop at two sizes an
octave apart and compares COST PER BAR, not total cost. A per-bar cost that is
flat is O(1); one that tracks the run length is the quadratic. The threshold is
loose (a genuine quadratic shows up as ~8x here, and the bound is 3x) because
the failure it exists to catch is catastrophic rather than marginal — anything
subtle enough to slip under 3x is not what makes a backtest never finish.

Timed on `time.process_time()`, not `perf_counter()`: process CPU time excludes
every interval this process spent descheduled, which removes the cheapest source
of false failures. It does NOT remove contention or frequency scaling — those
make the CPU itself slower, and no clock can see past that. Measured on this
machine, the identical ma_cross workload ran at 388 us/bar idle and 1,712 us/bar
under load, a 4.4x swing.

That swing is precisely why the assertion is on a RATIO. Both sizes are measured
back to back under whatever conditions prevail, so a slow machine scales both and
the ratio survives: at 4.4x slowdown the two sizes still came in at 1,711 and
1,728 us/bar. Absolute duration therefore tracks machine load; the pass/fail
does not. Do not "fix" a slow run here by loosening the bound, and do not mark
this slow to get it out of the way — a guard that does not run is not a guard,
and nothing else can see this bug class at all.

Best-of-two at each size. Measured idle, the ratio sits around 1.2x and per-bar
cost is flat from 500 bars to 16,000, so the 3x bound leaves well over a factor
of two of headroom above the noise band.
"""

import time

import numpy as np
import pandas as pd

from btlab.engine.broker import Broker
from btlab.engine.contract import EntrySignal, Strategy
from btlab.engine.costs import CostModel
from btlab.engine.engine import run_backtest
from btlab.engine.feed import Feed
from btlab.engine.macro_feed import MacroFeed
from btlab.macro.loader import MACRO_COLUMNS

SMALL, LARGE = 1_000, 8_000  # 8x apart: a quadratic shows up as ~8x per-bar cost
MAX_PER_BAR_GROWTH = 3.0

COSTS = CostModel(
    pair="TEST", contract_size=100.0, point=0.001, spread_mode="flat", flat_spread=0.3,
    sessions=(), default_spread=0.3, commission_per_lot=7.0,
    swap_long_per_lot_per_day=-5.0, swap_short_per_lot_per_day=-2.0, slippage=0.05,
)


class MacroReader(Strategy):
    """Reads both macro views and takes a trade now and then — the realistic
    hot path, not an empty loop that would optimise away the thing under test."""

    name = "scaling_probe"
    timeframes = ["M1"]
    uses_macro = True

    # Five minutes, not four hours. Events arrive every 20 minutes, so a 4-hour
    # window was ALWAYS non-empty: the blackout never lifted, the probe never
    # traded, and the "realistic hot path" had an empty trade list. Measured
    # 2026-09-27: with the original `closed_equity` re-sum reinstated, this
    # guard read 1.05x and passed. See test_probe_actually_trades below.
    AHEAD = pd.Timedelta(minutes=5)

    def on_bar(self, ctx):
        ctx.macro(scope="USD", n=5)
        blocked = len(ctx.macro_ahead(self.AHEAD, scope="USD"))
        if ctx.position is None and not blocked and ctx.i % 50 == 0:
            close = float(ctx.bars(n=1)["close"].iloc[0])
            return EntrySignal(direction=1, sl=close - 5.0, tp=close + 5.0)
        return None


def _candles(n: int) -> pd.DataFrame:
    times = pd.date_range("2020-01-01", periods=n, freq="min")
    # a deterministic zigzag, so trades open and close throughout the run
    wave = 100.0 + np.sin(np.arange(n) / 7.0) * 8.0
    return pd.DataFrame({
        "time": times, "open": wave, "high": wave + 1.0, "low": wave - 1.0,
        "close": wave, "tick_volume": 1, "real_volume": 0.0, "spread": 30,
    })


def _events(n_bars: int) -> pd.DataFrame:
    """One release every 20 minutes across the whole span, so the macro
    universe grows with the run exactly as the real store does."""
    stamps = pd.date_range("2020-01-01", periods=n_bars // 20 + 2, freq="20min")
    df = pd.DataFrame({"event_time": stamps, "release_time": stamps})
    df["source"] = "mt5_calendar"
    df["kind"] = "calendar"
    df["scope"] = "USD"
    df["key"] = [f"e{i}" for i in range(len(df))]
    df["country"] = "US"
    df["impact"] = "high"
    df["actual"] = 1.0
    df["forecast"] = 1.0
    df["previous"] = 1.0
    df["payload"] = "{}"
    return df[MACRO_COLUMNS]


def _seconds_per_bar(n: int) -> float:
    best = float("inf")
    for _ in range(2):
        candles = _candles(n)
        feed = Feed({"M1": candles}, entry_tf="M1")
        macro = MacroFeed(_events(n), feed)
        strategy = MacroReader({})
        # process CPU time: immune to whatever else the machine is doing
        start = time.process_time()
        run_backtest(strategy, feed, COSTS, macro_feed=macro)
        best = min(best, time.process_time() - start)
    return best / n


def test_per_bar_cost_does_not_grow_with_run_length() -> None:
    small = _seconds_per_bar(SMALL)
    large = _seconds_per_bar(LARGE)
    growth = large / small

    assert growth < MAX_PER_BAR_GROWTH, (
        f"per-bar cost grew {growth:.1f}x when the run grew "
        f"{LARGE // SMALL}x ({small * 1e6:.0f}us -> {large * 1e6:.0f}us per bar). "
        "Something read once per bar is scanning or copying a structure that "
        "grows with the run — see the module docstring for the two previous "
        "instances and their fixes."
    )


def test_probe_actually_trades() -> None:
    """The fixture must exercise what it claims to. A probe that never opens a
    position leaves the trade list empty, and a guard over an empty list cannot
    see anything that scales with it."""
    feed = Feed({"M1": _candles(LARGE)}, entry_tf="M1")
    result = run_backtest(MacroReader({}), feed, COSTS, macro_feed=MacroFeed(_events(LARGE), feed))
    assert len(result.trades) >= 100
    assert {"sl", "tp"} <= set(result.trades["exit_reason"])


class _Unreadable(list):
    """A trade list that refuses to be iterated or summed."""

    def __iter__(self):
        raise AssertionError("closed_equity read the whole trade list")


def test_closed_equity_does_not_read_the_trade_list() -> None:
    """The mechanism behind the first instance, pinned directly, like the two
    MacroFeed pins below.

    The ratio test cannot catch this one at any size a test can afford: the
    engine's baseline is ~400 us/bar, and summing even thousands of trades
    adds only a few percent until the run is M1-long. So assert the property
    itself: equity is a running total, never a re-sum of `trades`."""
    broker = Broker(costs=COSTS)
    broker.trades = _Unreadable()
    broker._realized_pnl = 123.0
    assert broker.closed_equity == broker.starting_equity + 123.0


def test_released_returns_a_slice_not_a_copy() -> None:
    """The specific mechanism behind the MacroFeed instance, pinned directly so
    a regression names itself instead of showing up as a slow test. `.take()`
    copies k rows and k grows every bar; `.iloc[lo:k]` does not copy at all."""
    feed = Feed({"M1": _candles(500)}, entry_tf="M1")
    macro = MacroFeed(_events(500), feed)

    view, _, _ = macro._view(None, None, None)
    got = macro.released(400)
    assert len(got) > 0
    assert got["actual"].to_numpy().base is not None, "released() copied its rows"
    assert np.shares_memory(got["actual"].to_numpy(), view["actual"].to_numpy())


def test_upcoming_returns_a_slice_not_a_copy() -> None:
    """The forward view has the same obligation, and it did NOT meet it: it
    copied its window and nulled `actual` on every bar. That was survivable
    while one column was being masked; masking the payload too would have added
    a json round-trip per bar. Both are now done once, at construction, so
    upcoming() is an iloc slice of a cached masked frame — same shape as
    released(), for the same reason."""
    feed = Feed({"M1": _candles(500)}, entry_tf="M1")
    macro = MacroFeed(_events(500), feed)

    _, ahead, _ = macro._view(None, None, None)
    got = macro.upcoming(100, pd.Timedelta(days=365))
    assert len(got) > 0
    assert np.shares_memory(got["forecast"].to_numpy(), ahead["forecast"].to_numpy())
