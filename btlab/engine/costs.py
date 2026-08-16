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

from btlab.instruments import point_size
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
    # MT5 quote increment: the store's `spread` column is integer POINTS, and
    # this is what one point is worth. An explicit field rather than a lookup
    # inside the dataclass, so tests can construct a synthetic instrument; the
    # fail-loud path lives in `get_cost_model`, which resolves it via
    # `btlab.instruments.point_size` and raises for an unknown pair. It must
    # match the `spread_point` stamped in the store's .meta.json.
    point: float
    spread_mode: str  # "flat" | "session" | "measured"
    flat_spread: float
    sessions: tuple[SessionSpread, ...]
    default_spread: float
    commission_per_lot: float
    swap_long_per_lot_per_day: float
    swap_short_per_lot_per_day: float
    slippage: float
    # "measured" mode only — see spread_for().
    spread_scale: float = 1.0
    spread_floor: float = 0.0
    spread_fallback: float = 0.0
    # Rollovers charged per weekday, indexed Mon=0 .. Sun=6 (pandas dayofweek).
    # Defaults to one per calendar day, which is the behaviour every run before
    # this field existed had — so a pair that declares no schedule is unchanged.
    swap_schedule: tuple[float, ...] = (1.0,) * 7

    def spread_at(self, ts: pd.Timestamp) -> float:
        """Time-of-day spread. Used by flat/session, and as the `measured`
        fallback path is NOT routed here — see spread_for()."""
        if self.spread_mode == "flat":
            return self.flat_spread
        t = ts.time()
        for s in self.sessions:
            if s.start <= t < s.end:
                return s.spread
        return self.default_spread

    def spread_for(self, ts: pd.Timestamp, bar_spread_points=None) -> float:
        """Effective spread for a fill happening on this bar.

        `measured` mode charges the spread the market ACTUALLY showed at the
        moment of the fill, read from the candle's own `spread` column, scaled to
        the venue we would trade on. The store's spread comes from the data
        provider — Dukascopy for XAUUSD — which is not where the order would go,
        so `spread_scale` bridges the two (0.56 for gold, measured against
        Exness's own recorded spread over 2,817 overlapping days).

        This exists because the spread distribution is violently skewed: median
        $0.327 against a max of $14.740. A session or flat model charges a fill
        during an NFP print exactly what it charges a dead Asia minute, which
        flatters precisely the breakout and news-reactive strategies most likely
        to be illusory.

        A bar with no recorded spread (0 points — 26.8% of the Exness D1 store,
        all pre-2017) falls back to `spread_fallback` rather than trading free.
        `spread_floor` guards against a suspiciously tight quote.

        `self.point` converts the stored integer points back to price units, and
        is per instrument: 0.001 for gold's 3-decimal quote, 0.00001 for a
        5-decimal FX pair. It was a module constant of 0.001 until EURUSD
        arrived — see btlab/instruments.py.
        """
        if self.spread_mode != "measured":
            return self.spread_at(ts)
        if bar_spread_points is None or float(bar_spread_points) <= 0:
            return self.spread_fallback
        return max(float(bar_spread_points) * self.point * self.spread_scale, self.spread_floor)

    def rollovers_between(self, entry_time, exit_time) -> float:
        """Weighted count of swap rollovers charged between two timestamps.

        Brokers do not charge one swap per calendar day. The market is shut over
        the weekend so no rollover happens, and one weekday carries a TRIPLE
        charge to cover the weekend's T+2 settlement (Wednesday at Exness). The
        weights therefore sum to 7 across a week — the same total financing as a
        naive calendar count, but distributed completely differently.

        That distribution is the whole point. A flat calendar count charges a
        Friday->Monday hold 3 rollovers when the true answer is 1, and a
        Tuesday->Wednesday hold 1 when the true answer is 3. The weekly totals
        agree, so the error is invisible in aggregate and lands entirely on
        individual trades.

        Counts the midnights entering each date in (entry, exit]. O(1): whole
        weeks are multiplied, only the <7-day remainder is walked.
        """
        start = pd.Timestamp(entry_time).normalize()
        end = pd.Timestamp(exit_time).normalize()
        n_days = (end - start).days
        if n_days <= 0:
            return 0.0

        week = sum(self.swap_schedule)
        full_weeks, remainder = divmod(n_days, 7)
        total = full_weeks * week
        first = (start + pd.Timedelta(days=1)).dayofweek  # first midnight crossed
        for i in range(remainder):
            total += self.swap_schedule[(first + i) % 7]
        return float(total)

    def swap_for(self, direction: int, rollovers: float, lots: float) -> float:
        """Cash swap (negative = cost) for a position held over `rollovers`
        charged rollovers — see rollovers_between()."""
        per_day = (
            self.swap_long_per_lot_per_day if direction == 1 else self.swap_short_per_lot_per_day
        )
        return per_day * rollovers * lots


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
    if mode not in ("flat", "session", "measured"):
        raise ValueError(
            f"{pair}: unknown spread mode {mode!r}; expected 'flat', 'session' or 'measured'"
        )
    if mode == "session" and not sessions:
        raise ValueError(f"{pair}: spread mode 'session' but no sessions defined")
    if mode == "measured":
        # No silent scale=1.0 default: the store's spread is the DATA PROVIDER's,
        # not the execution venue's, and assuming they are the same is exactly the
        # mistake this mode exists to avoid.
        if "scale" not in spread_cfg:
            raise ValueError(
                f"{pair}: spread mode 'measured' requires an explicit 'scale' — the store's "
                "spread comes from the data provider, not the account you would trade on. "
                "Calibrate it against your broker's own recorded spread."
            )
        if "fallback" not in spread_cfg:
            raise ValueError(
                f"{pair}: spread mode 'measured' requires a 'fallback' for bars that record "
                "no spread, otherwise those fills would silently cost nothing."
            )
    return CostModel(
        pair=pair,
        contract_size=float(c["contract_size"]),
        # Raises for an instrument with no declared quote convention. This is
        # the fail-loud point: a defaulted value silently misprices every
        # measured spread by a power of ten and nothing else would notice.
        point=point_size(pair),
        spread_mode=mode,
        flat_spread=float(spread_cfg.get("flat", 0.0)),
        sessions=sessions,
        default_spread=float(spread_cfg.get("default", max((s.spread for s in sessions), default=0.0))),
        commission_per_lot=float(c["commission_per_lot"]),
        swap_long_per_lot_per_day=float(c["swap_long_per_lot_per_day"]),
        swap_short_per_lot_per_day=float(c["swap_short_per_lot_per_day"]),
        slippage=float(c["slippage"]),
        spread_scale=float(spread_cfg.get("scale", 1.0)),
        spread_floor=float(spread_cfg.get("floor", 0.0)),
        spread_fallback=float(spread_cfg.get("fallback", 0.0)),
        swap_schedule=_parse_swap_schedule(pair, c.get("swap_schedule")),
    )


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _parse_swap_schedule(pair: str, cfg) -> tuple[float, ...]:
    """Weekday -> rollovers charged, as a Mon..Sun tuple. Absent means one per
    calendar day, i.e. exactly what the model did before schedules existed."""
    if cfg is None:
        return (1.0,) * 7
    unknown = set(cfg) - set(_WEEKDAYS)
    if unknown:
        raise ValueError(f"{pair}: unknown swap_schedule days {sorted(unknown)}")
    schedule = tuple(float(cfg.get(day, 0.0)) for day in _WEEKDAYS)
    total = sum(schedule)
    if total != 7.0:
        # A week must still cost seven days of financing. A schedule that does not
        # sum to 7 is a typo, and it would silently scale every overnight cost.
        raise ValueError(
            f"{pair}: swap_schedule sums to {total:g} rollovers per week, expected 7. "
            "The triple-swap day exists to cover the weekend, so the week must "
            "still total seven days of financing."
        )
    return schedule
