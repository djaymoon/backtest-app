"""Engine known-answer self-test.

The MA-cross strategy runs on a hand-crafted 15-candle dataset. Every number
asserted below was calculated BY HAND from the rules in strategy.py + broker.py
— do not regenerate them from the engine's own output.

Hand calculation (fast=3, slow=5, closes below, open[i] = close[i-1]):

  closes: 100 100 100 100 100 100 110 120 130 140 130 120 110 100 100
  index:    0   1   2   3   4   5   6   7   8   9  10  11  12  13  14

  i6 : fast (100,100,110)/3 = 103.33 > slow (100*4+110)/5 = 102, prev equal
       -> CROSS UP  -> entry fills at open[7] = 110
  i12: fast (130,120,110)/3 = 120 < slow (130,140,130,120,110)/5 = 126,
       prev fast 130 >= prev slow 128
       -> CROSS DOWN -> exit fills at open[13] = 110

  Trade: long 1 lot, entry 110 (day 7 = 2024-01-08), exit 110 (day 13 = 2024-01-14)
    gross     = (110 - 110) * 100      =    0
    spread    = 0.5 * 100              =   50
    commission= 7.0                    =    7
    slippage  = 0.1 * 100 * 2 sides    =   20   (entry market + exit market)
    swap      = -30 * 6 nights         = -180
    net pnl   = 0 - 50 - 7 - 20 - 180  = -257
    MFE = 30 (high 140 on day 9 vs entry 110), MAE = 0 (never below 110)
"""

import pandas as pd
import pytest

from btlab.engine import run_backtest
from btlab.engine.feed import Feed
from btlab.engine.registry import build_strategy, resolve_params, ParamError
from tests.test_broker import FLAT

CLOSES = [100, 100, 100, 100, 100, 100, 110, 120, 130, 140, 130, 120, 110, 100, 100]


def make_frame():
    closes = pd.Series(CLOSES, dtype="float64")
    opens = closes.shift(1).fillna(100.0)
    return pd.DataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=len(closes), freq="D"),
            "open": opens,
            "high": pd.concat([opens, closes], axis=1).max(axis=1),  # no wicks
            "low": pd.concat([opens, closes], axis=1).min(axis=1),
            "close": closes,
            "tick_volume": 1,
            "real_volume": 0,
            "spread": 0,
        }
    )


@pytest.fixture(scope="module")
def result():
    strategy = build_strategy("ma_cross", {"fast": 3, "slow": 5, "sl_distance": 50.0})
    feed = Feed({"D1": make_frame()}, entry_tf="D1")
    return run_backtest(strategy, feed, FLAT, starting_equity=10_000.0)


class TestKnownAnswers:
    def test_exactly_one_trade(self, result):
        assert len(result.trades) == 1

    def test_entry(self, result):
        t = result.trades.iloc[0]
        assert t["direction"] == 1
        assert t["entry_price"] == pytest.approx(110.0)
        assert t["entry_time"] == pd.Timestamp("2024-01-08")

    def test_exit(self, result):
        t = result.trades.iloc[0]
        assert t["exit_price"] == pytest.approx(110.0)
        assert t["exit_time"] == pd.Timestamp("2024-01-14")
        assert t["exit_reason"] == "signal"

    def test_cost_breakdown(self, result):
        t = result.trades.iloc[0]
        assert t["gross_pnl"] == pytest.approx(0.0)
        assert t["spread_cost"] == pytest.approx(50.0)
        assert t["commission"] == pytest.approx(7.0)
        assert t["slippage_cost"] == pytest.approx(20.0)
        assert t["swap"] == pytest.approx(-180.0)
        assert t["pnl"] == pytest.approx(-257.0)

    def test_excursions(self, result):
        t = result.trades.iloc[0]
        assert t["mfe"] == pytest.approx(30.0)
        assert t["mae"] == pytest.approx(0.0)

    def test_final_equity(self, result):
        assert result.equity["equity"].iloc[-1] == pytest.approx(10_000.0 - 257.0)

    def test_stats(self, result):
        assert result.stats["trade_count"] == 1
        assert result.stats["net_profit"] == pytest.approx(-257.0)


class TestParamRegistry:
    def test_undeclared_param_rejected(self):
        with pytest.raises(ParamError, match="undeclared"):
            resolve_params("ma_cross", {"secret_knob": 42})

    def test_out_of_bounds_rejected(self):
        with pytest.raises(ParamError, match="below declared min"):
            resolve_params("ma_cross", {"fast": 1})

    def test_defaults_applied(self):
        params = resolve_params("ma_cross")
        assert params == {"fast": 3, "slow": 5, "sl_distance": 50.0}
