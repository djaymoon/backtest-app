"""Exact broker mechanics: fills, SL-first worst case, cost line items."""

import pandas as pd
import pytest

from btlab.engine.broker import Broker
from btlab.engine.contract import EntrySignal, ExitSignal
from btlab.engine.costs import CostModel, SessionSpread
from datetime import time as dtime

FLAT = CostModel(
    pair="TEST",
    contract_size=100.0,
    point=0.001,
    spread_mode="flat",
    flat_spread=0.5,
    sessions=(),
    default_spread=0.5,
    commission_per_lot=7.0,
    swap_long_per_lot_per_day=-30.0,
    swap_short_per_lot_per_day=15.0,
    slippage=0.1,
)


def bar(time, o, h, l, c):
    return pd.Series({"time": pd.Timestamp(time), "open": o, "high": h, "low": l, "close": c})


def make_broker():
    return Broker(costs=FLAT, starting_equity=10_000.0)


class TestFills:
    def test_entry_fills_at_next_bar_open(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=90.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5))
        assert b.position is not None
        assert b.position.entry_price == 100.0
        assert b.position.entry_time == pd.Timestamp("2024-01-02 10:00")

    def test_entry_ignored_while_position_open(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=90.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5))
        b.submit(EntrySignal(direction=1, sl=90.0))
        b.process_bar(bar("2024-01-02 11:00", 100.5, 101.0, 99.5, 100.0))
        assert b.skipped_signals == 1
        assert len(b.trades) == 0

    def test_exit_signal_fills_at_open_before_intrabar_sl(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=95.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5))
        b.submit(ExitSignal())
        # this bar ALSO trades through the SL, but the queued exit fills first at the open
        b.process_bar(bar("2024-01-02 11:00", 100.5, 100.5, 94.0, 94.5))
        t = b.trades[0]
        assert t.exit_reason == "signal"
        assert t.exit_price == 100.5


class TestSlTp:
    def test_sl_assumed_first_when_candle_hits_both(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=95.0, tp=105.0))
        # fill at 100, candle spans both 95 and 105 -> worst case: SL
        b.process_bar(bar("2024-01-02 10:00", 100.0, 110.0, 90.0, 108.0))
        t = b.trades[0]
        assert t.exit_reason == "sl"
        assert t.exit_price == 95.0

    def test_tp_hit(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=95.0, tp=105.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 106.0, 99.0, 105.5))
        t = b.trades[0]
        assert t.exit_reason == "tp"
        assert t.exit_price == 105.0
        # TP is a limit fill: entry side pays slippage, exit side does not
        assert t.slippage_cost == pytest.approx(0.1 * 100 * 1.0)

    def test_short_sl_triggers_on_high(self):
        b = make_broker()
        b.submit(EntrySignal(direction=-1, sl=105.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 106.0, 99.0, 104.0))
        t = b.trades[0]
        assert t.exit_reason == "sl"
        assert t.gross_pnl == pytest.approx((100.0 - 105.0) * 100)  # short lost 5


class TestCostLineItems:
    def test_full_cost_breakdown_long_sl(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=95.0, tp=105.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 110.0, 90.0, 108.0))
        t = b.trades[0]
        assert t.gross_pnl == pytest.approx(-500.0)  # (95-100)*100
        assert t.spread_cost == pytest.approx(50.0)  # 0.5 * 100
        assert t.commission == pytest.approx(7.0)
        assert t.slippage_cost == pytest.approx(20.0)  # entry + stop exit
        assert t.swap == pytest.approx(0.0)  # same day
        assert t.pnl == pytest.approx(-500 - 50 - 7 - 20 + 0)

    def test_swap_nights_long(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=50.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.0))
        b.process_bar(bar("2024-01-03 10:00", 100.0, 101.0, 99.0, 100.0))
        b.submit(ExitSignal())
        b.process_bar(bar("2024-01-04 10:00", 100.0, 101.0, 99.0, 100.0))
        t = b.trades[0]
        assert t.swap == pytest.approx(-30.0 * 2)  # two midnights crossed, long pays

    def test_mae_mfe_tracked(self):
        b = make_broker()
        b.submit(EntrySignal(direction=1, sl=50.0))
        b.process_bar(bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.0))
        b.process_bar(bar("2024-01-02 11:00", 100.0, 108.0, 97.0, 107.0))
        b.submit(ExitSignal())
        b.process_bar(bar("2024-01-02 12:00", 107.0, 107.0, 106.0, 106.5))
        t = b.trades[0]
        assert t.mfe == pytest.approx(8.0)  # high 108 vs entry 100
        assert t.mae == pytest.approx(3.0)  # low 97 vs entry 100


class TestSessionSpread:
    def test_session_windows(self):
        cm = CostModel(
            pair="TEST",
            contract_size=100.0,
            point=0.001,
            spread_mode="session",
            flat_spread=0.0,
            sessions=(
                SessionSpread("asia", dtime(1, 0), dtime(10, 0), 0.35),
                SessionSpread("london", dtime(10, 0), dtime(16, 0), 0.20),
            ),
            default_spread=0.45,
            commission_per_lot=0.0,
            swap_long_per_lot_per_day=0.0,
            swap_short_per_lot_per_day=0.0,
            slippage=0.0,
        )
        assert cm.spread_at(pd.Timestamp("2024-01-02 05:00")) == 0.35
        assert cm.spread_at(pd.Timestamp("2024-01-02 10:00")) == 0.20
        assert cm.spread_at(pd.Timestamp("2024-01-02 23:30")) == 0.45  # rollover -> default


MEASURED = CostModel(
    pair="TEST",
    contract_size=100.0,
    point=0.001,
    spread_mode="measured",
    flat_spread=0.0,
    sessions=(),
    default_spread=0.0,
    commission_per_lot=0.0,
    swap_long_per_lot_per_day=0.0,
    swap_short_per_lot_per_day=0.0,
    slippage=0.0,
    spread_scale=0.5,
    spread_floor=0.0,
    spread_fallback=0.40,
)


def spread_bar(time, o, h, l, c, spread):
    s = bar(time, o, h, l, c)
    s["spread"] = spread
    return s


class TestMeasuredSpreadThroughTheBroker:
    """The bar carrying the fill is the one whose spread gets charged."""

    def _round_turn(self, entry_bar):
        b = Broker(costs=MEASURED, starting_equity=10_000.0)
        b.submit(EntrySignal(direction=1, sl=50.0))
        b.process_bar(entry_bar)
        b.submit(ExitSignal())
        b.process_bar(spread_bar("2024-01-02 11:00", 101.0, 101.0, 100.0, 100.5, 9999))
        return b.trades[0]

    def test_entry_bar_spread_is_charged(self):
        t = self._round_turn(spread_bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5, 400))
        # 400 pts * 0.001 * 0.5 scale = 0.20, on 100 units * 1 lot
        assert t.spread_cost == pytest.approx(20.0)

    def test_a_wider_bar_costs_proportionally_more(self):
        tight = self._round_turn(spread_bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5, 300))
        wide = self._round_turn(spread_bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5, 3000))
        assert wide.spread_cost == pytest.approx(10 * tight.spread_cost)

    def test_exit_bar_spread_is_not_charged(self):
        """Documented limitation: one crossing, at the ENTRY spread. A position
        entered calm and stopped out during a spike is charged the calm spread.
        Pinned so the behaviour is a recorded decision, not an accident."""
        t = self._round_turn(spread_bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5, 400))
        assert t.spread_cost == pytest.approx(20.0)  # not affected by the 9999 exit bar

    def test_bar_without_spread_column_falls_back(self):
        # bar() omits `spread` entirely — must not become a free trade
        t = self._round_turn(bar("2024-01-02 10:00", 100.0, 101.0, 99.0, 100.5))
        assert t.spread_cost == pytest.approx(40.0)  # 0.40 fallback * 100


GOLD_SWAP = CostModel(
    pair="XAUUSD",
    contract_size=100.0,
    point=0.001,
    spread_mode="flat",
    flat_spread=0.0,
    sessions=(),
    default_spread=0.0,
    commission_per_lot=0.0,
    swap_long_per_lot_per_day=-48.25,
    swap_short_per_lot_per_day=0.0,
    slippage=0.0,
    swap_schedule=(1.0, 1.0, 3.0, 1.0, 1.0, 0.0, 0.0),  # Exness: Wednesday triple
)


class TestSwapScheduleThroughTheBroker:
    def _hold(self, open_day, close_day, direction=1):
        b = Broker(costs=GOLD_SWAP, starting_equity=10_000.0)
        b.submit(EntrySignal(direction=direction, sl=50.0 if direction == 1 else 150.0))
        b.process_bar(bar(f"{open_day} 10:00", 100.0, 101.0, 99.0, 100.0))
        b.submit(ExitSignal())
        b.process_bar(bar(f"{close_day} 10:00", 100.0, 101.0, 99.0, 100.0))
        return b.trades[0]

    def test_weekend_hold_charges_one_rollover_not_three(self):
        """Fri -> Mon crosses three calendar midnights. The market is shut for
        two of them, so only one rollover is charged."""
        assert self._hold("2024-03-08", "2024-03-11").swap == pytest.approx(-48.25)

    def test_wednesday_hold_charges_triple(self):
        assert self._hold("2024-03-05", "2024-03-06").swap == pytest.approx(-48.25 * 3)

    def test_a_full_week_costs_seven_days(self):
        assert self._hold("2024-03-04", "2024-03-11").swap == pytest.approx(-48.25 * 7)

    def test_short_gold_is_never_credited(self):
        assert self._hold("2024-03-04", "2024-03-11", direction=-1).swap == 0.0
