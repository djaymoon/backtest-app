"""Per-pair cost model, loaded from config/costs.yaml.

Model (deliberately simple and hand-checkable — see broker.py for how fills
use it): candle prices are taken as-is for fills/triggers; costs are charged
as explicit cash line items per trade:

    spread     — one crossing per round turn, at the spread of the ENTRY
                 session (session-dependent windows in broker time)
    commission — per lot, round turn
    swap       — per lot per broker-midnight crossed, sign depends on side
    slippage   — per side, only on market/stop fills (entries, stop-losses,
                 signal exits); limit fills (take-profit) pay none

A pair with no entry in costs.yaml refuses to run — costs are never zero by
accident.
"""

from dataclasses import dataclass
from datetime import time as dtime
from functools import lru_cache

import pandas as pd
import yaml

from btlab.paths import COSTS_FILE


@dataclass(frozen=True)
class SessionSpread:
    name: str
    start: dtime
    end: dtime  # exclusive; "24:00" means end of day
    spread: float


@dataclass(frozen=True)
class CostModel:
    pair: str
    contract_size: float
    spread_mode: str  # "flat" | "session"
    flat_spread: float
    sessions: tuple[SessionSpread, ...]
    default_spread: float
    commission_per_lot: float
    swap_long_per_lot_per_day: float
    swap_short_per_lot_per_day: float
    slippage: float

    def spread_at(self, ts: pd.Timestamp) -> float:
        if self.spread_mode == "flat":
            return self.flat_spread
        t = ts.time()
        for s in self.sessions:
            if s.start <= t < s.end:
                return s.spread
        return self.default_spread

    def swap_for(self, direction: int, nights: int, lots: float) -> float:
        """Cash swap (negative = cost) for a position held over `nights` midnights."""
        per_day = (
            self.swap_long_per_lot_per_day if direction == 1 else self.swap_short_per_lot_per_day
        )
        return per_day * nights * lots


def _parse_time(s: str) -> dtime:
    if s in ("24:00", "24:00:00"):
        return dtime(23, 59, 59, 999999)
    h, m = s.split(":")[:2]
    return dtime(int(h), int(m))


@lru_cache(maxsize=1)
def _load_config() -> dict:
    return yaml.safe_load(COSTS_FILE.read_text())


def get_cost_model(pair: str) -> CostModel:
    pairs = _load_config().get("pairs", {})
    if pair not in pairs:
        raise KeyError(
            f"No cost config for pair {pair!r} in {COSTS_FILE}. "
            "Refusing to backtest with unknown costs — add the pair first."
        )
    c = pairs[pair]
    spread_cfg = c["spread"]
    mode = spread_cfg["mode"]
    sessions = tuple(
        SessionSpread(
            name=s["name"],
            start=_parse_time(s["start"]),
            end=_parse_time(s["end"]),
            spread=float(s["spread"]),
        )
        for s in spread_cfg.get("sessions", [])
    )
    if mode == "session" and not sessions:
        raise ValueError(f"{pair}: spread mode 'session' but no sessions defined")
    return CostModel(
        pair=pair,
        contract_size=float(c["contract_size"]),
        spread_mode=mode,
        flat_spread=float(spread_cfg.get("flat", 0.0)),
        sessions=sessions,
        default_spread=float(spread_cfg.get("default", max((s.spread for s in sessions), default=0.0))),
        commission_per_lot=float(c["commission_per_lot"]),
        swap_long_per_lot_per_day=float(c["swap_long_per_lot_per_day"]),
        swap_short_per_lot_per_day=float(c["swap_short_per_lot_per_day"]),
        slippage=float(c["slippage"]),
    )
