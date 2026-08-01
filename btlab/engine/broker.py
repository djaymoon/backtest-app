"""Broker simulation: fills, SL/TP, position tracking, trade log.

Fill rules (worst-case bias, hand-checkable):
- A signal emitted on closed candle i fills at candle i+1's OPEN.
- SL/TP are checked against each candle's high/low while a position is open,
  including the fill candle itself (after the open fill).
- If one candle's range covers BOTH the SL and the TP, the SL is assumed to
  have been hit FIRST (worst case).
- Exit priority within a candle: pending ExitSignal (at open) -> SL -> TP.
- MAE/MFE are tracked candle-by-candle in price units relative to entry.

One position at a time. An EntrySignal while a position is open is ignored
(recorded as a skipped signal on the engine result).

Cost accounting is cash-based — see costs.py.
"""

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

from btlab.engine.contract import EntrySignal, ExitSignal
from btlab.engine.costs import CostModel


@dataclass
class Position:
    direction: int
    size: float
    entry_time: pd.Timestamp
    entry_price: float
    sl: float
    tp: Optional[float]
    note: str
    overlays: dict
    spread_at_entry: float
    mae: float = 0.0  # most adverse excursion, price units (>= 0)
    mfe: float = 0.0  # most favorable excursion, price units (>= 0)


@dataclass
class ClosedTrade:
    direction: int
    size: float
    entry_time: pd.Timestamp
    entry_price: float
    exit_time: pd.Timestamp
    exit_price: float
    exit_reason: str  # "sl" | "tp" | "signal" | "end_of_data"
    sl: float
    tp: Optional[float]
    mae: float
    mfe: float
    gross_pnl: float
    spread_cost: float
    commission: float
    swap: float
    slippage_cost: float
    pnl: float  # net, after all costs
    note: str
    overlays: dict


@dataclass
class Broker:
    costs: CostModel
    starting_equity: float = 10_000.0
    position: Optional[Position] = None
    trades: list[ClosedTrade] = field(default_factory=list)
    skipped_signals: int = 0
    _pending: EntrySignal | ExitSignal | None = None
    # Running total of realised P&L, accumulated in _close() in trade order.
    # This used to be `sum(t.pnl for t in self.trades)` computed on every access,
    # which the engine loop reads once per bar — O(bars x trades). Harmless at D1
    # (~4k bars), but at M1 (4.4M bars) it dominates everything and a backtest
    # never finishes. Accumulation order is unchanged, so results are unchanged;
    # tests/test_selftest_ma_cross.py is the guarantee of that.
    _realized_pnl: float = 0.0

    @property
    def closed_equity(self) -> float:
        return self.starting_equity + self._realized_pnl

    def submit(self, signal: EntrySignal | ExitSignal | None) -> None:
        """Called by the engine with the strategy's signal for the just-closed bar."""
        if signal is None:
            return
        if isinstance(signal, EntrySignal) and self.position is not None:
            self.skipped_signals += 1
            return
        if isinstance(signal, ExitSignal) and self.position is None:
            return
        self._pending = signal

    def process_bar(self, bar: pd.Series) -> None:
        """Apply one new entry-TF candle: fill pending signals at its open,
        then run SL/TP checks over its range."""
        open_, high, low = float(bar["open"]), float(bar["high"]), float(bar["low"])
        time = bar["time"]

        # 1) pending exit fills at the open (market order, pays slippage)
        if isinstance(self._pending, ExitSignal):
            self._close(time, open_, "signal", pay_slippage=True)
            self._pending = None

        # 2) pending entry fills at the open
        if isinstance(self._pending, EntrySignal):
            sig = self._pending
            self._pending = None
            self.position = Position(
                direction=sig.direction,
                size=sig.size,
                entry_time=time,
                entry_price=open_,
                sl=sig.sl,
                tp=sig.tp,
                note=sig.note,
                overlays=sig.overlays,
                # The fill happens at THIS bar's open, so this bar's recorded
                # spread is the one the market actually showed at that moment.
                # flat/session modes ignore it and fall back to time-of-day.
                spread_at_entry=self.costs.spread_for(time, bar.get("spread")),
            )

        # 3) SL/TP against this candle's range (includes the fill candle)
        pos = self.position
        if pos is None:
            return

        if pos.direction == 1:
            sl_hit = low <= pos.sl
            tp_hit = pos.tp is not None and high >= pos.tp
        else:
            sl_hit = high >= pos.sl
            tp_hit = pos.tp is not None and low <= pos.tp

        if sl_hit:  # worst case: SL first even if TP also inside the candle
            self._close(time, pos.sl, "sl", pay_slippage=True)
        elif tp_hit:
            self._close(time, pos.tp, "tp", pay_slippage=False)
        else:
            adverse = pos.entry_price - low if pos.direction == 1 else high - pos.entry_price
            favorable = high - pos.entry_price if pos.direction == 1 else pos.entry_price - low
            pos.mae = max(pos.mae, adverse)
            pos.mfe = max(pos.mfe, favorable)

    def close_at_end(self, bar: pd.Series) -> None:
        """Force-close an open position at the last candle's close."""
        if self.position is not None:
            self._close(bar["time"], float(bar["close"]), "end_of_data", pay_slippage=True)

    def _close(self, time, price: float, reason: str, pay_slippage: bool) -> None:
        pos = self.position
        cs, lots = self.costs.contract_size, pos.size

        gross = (price - pos.entry_price) * pos.direction * cs * lots
        spread_cost = pos.spread_at_entry * cs * lots  # one crossing per round turn
        commission = self.costs.commission_per_lot * lots
        # Not a raw calendar-day count: no rollover happens while the market is
        # shut, and one weekday carries a triple charge. See rollovers_between().
        rollovers = self.costs.rollovers_between(pos.entry_time, time)
        swap = self.costs.swap_for(pos.direction, rollovers, lots)  # signed: + is credit
        slip_sides = 1 + (1 if pay_slippage else 0)  # entry always pays; exit if market/stop
        slippage_cost = self.costs.slippage * cs * lots * slip_sides

        # final MAE/MFE update with the exit price itself
        adverse = (pos.entry_price - price) * pos.direction
        pos.mae = max(pos.mae, adverse)
        pos.mfe = max(pos.mfe, -adverse)

        self.trades.append(
            ClosedTrade(
                direction=pos.direction,
                size=lots,
                entry_time=pos.entry_time,
                entry_price=pos.entry_price,
                exit_time=pd.Timestamp(time),
                exit_price=price,
                exit_reason=reason,
                sl=pos.sl,
                tp=pos.tp,
                mae=pos.mae,
                mfe=pos.mfe,
                gross_pnl=gross,
                spread_cost=spread_cost,
                commission=commission,
                swap=swap,
                slippage_cost=slippage_cost,
                pnl=gross - spread_cost - commission - slippage_cost + swap,
                note=pos.note,
                overlays=pos.overlays,
            )
        )
        self._realized_pnl += self.trades[-1].pnl
        self.position = None

    def unrealized(self, close_price: float) -> float:
        """Mark-to-market of the open position at a close price (gross, no costs)."""
        if self.position is None:
            return 0.0
        pos = self.position
        return (close_price - pos.entry_price) * pos.direction * self.costs.contract_size * pos.size
