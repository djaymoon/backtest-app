"""M1 -> higher-timeframe resampling for tick-derived sources.

MT5 convention, which the whole store obeys: a candle is LABELLED BY ITS OPEN
TIME and covers [label, label + bar_duration). `Feed` computes close time as
`time + bar_duration(tf)` and nothing else, so a bar written here must line up
with that exactly or the closed-candle invariant silently breaks.

Three rules carry the correctness of this module:

1. **Never forward-fill.** A period containing no source minutes produces NO
   bar. Weekends, holidays and the daily maintenance break must stay absent
   from the store; a synthetic flat candle there would be indistinguishable
   from a real one to a strategy, and would let it "trade" a closed market.
2. **Drop an incomplete tail.** The source file ends mid-period, so the last
   bin's high/low/close are partial. A partial bar is a look-ahead hazard the
   moment a strategy sees it as closed, and it is exactly the bar an engine
   would treat as most recent. Only the final bin can be judged this way — for
   any earlier bin, "no more minutes" means the market was shut, not that the
   data ran out.
3. **Anchor the grid to a fixed epoch, not to the data.** Bins must not move
   when the import range changes, otherwise re-importing a longer export
   silently renumbers every historical candle.

Volumes sum; `spread` takes the period's FIRST value, because that is the spread
quoted at the bar's open — the moment the engine actually fills. See `_AGG`.
"""

import pandas as pd

from btlab.timeframes import bar_duration, normalize_timeframe

# pandas offset alias per canonical timeframe. M1 is the source, never a target.
_RULES: dict[str, str] = {
    "M5": "5min",
    "M15": "15min",
    "M30": "30min",
    "H1": "1h",
    "H4": "4h",
    "D1": "1D",
    "W1": "7D",
}

# MT5 weeks open on Sunday. 1970-01-04 is a Sunday, so anchoring the 7D grid
# there puts every W1 bar on a Sunday for all time, independent of the data.
_WEEK_ANCHOR = pd.Timestamp("1970-01-04")

_AGG = {
    "open": ("open", "first"),
    "high": ("high", "max"),
    "low": ("low", "min"),
    "close": ("close", "last"),
    "tick_volume": ("tick_volume", "sum"),
    "real_volume": ("real_volume", "sum"),
    # `first`, not `max`: the engine fills at the bar's OPEN, so the spread of the
    # first source minute is the one quoted at the moment of the fill. The period
    # maximum would charge every trade the worst spread that occurred anywhere in
    # the bar, which at D1 means the whole day.
    #
    # This makes a real effect visible rather than smearing it: D1 bars open at
    # 00:00 UTC, immediately after the 22:00-23:00 rollover window where gold
    # spreads are widest, so a daily-open strategy genuinely does fill near the
    # worst spread of the day. `max` said "the day was expensive"; `first` says
    # "your fill moment was", which is the thing a backtest needs to charge for.
    "spread": ("spread", "first"),
}

DERIVABLE = tuple(_RULES)


# --- density: the second half of invariant 8 ---------------------------------
#
# Rule 1 above stops a bar being INVENTED. It says nothing about a bar being
# built from almost nothing, which is indistinguishable from a real one in
# exactly the same way. EURUSD's 2024-12-02 week produced five D1 candles from
# one minute each; every validator passed them.
#
# The measurement that shapes this: a bar is compared against the median of its
# OWN SLOT IN THE WEEK — (dayofweek, hour-of-bin) — not against a global median.
# The Sunday session legitimately holds ~120 minutes against a weekday's ~1,440,
# so a flat median flags every Sunday bar: 666 of EURUSD's 3,904 D1 bars and 662
# of gold's. Slot-relative, that falls to 21 and 45, and those are the holiday
# calendar. A guard with 660 false positives per pair is a guard that gets
# switched off.
#
# Thresholds are read off the two real stores (see docs/data_quality.md), NOT
# picked from 1,440. The lowest LEGITIMATE ratio observed per timeframe:
#
#     H1   1.7%   gold holidays — a single stray minute in a 60-minute bin,
#                 on Memorial Day, Columbus Day, Thanksgiving
#     H4   5.8%   EURUSD 2023-12-24
#     D1   4.1%   gold Christmas Day
#     W1  76.5%   gold 2014-04-13 (Good Friday week)
#
# So H1 gets NO abort threshold: 1/60 is the smallest non-zero ratio expressible
# there, and it occurs legitimately, so no abort can separate signal from
# holiday. It warns and nothing more. Coarser timeframes abort well below their
# observed legitimate floor — D1 at 2% still catches the December pathology,
# which sat at 0.35%.
#
# `warn_below` doubles as the DROP threshold for declared FEED_EXCLUSIONS: a bin
# a declared window thinned past this point is removed rather than warned about,
# because it is already accounted for. See dukascopy.apply_feed_exclusions.
DENSITY_THRESHOLDS: dict[str, tuple[float, float | None]] = {
    # timeframe: (warn_below, abort_below) as a fraction of the slot median
    "H1": (0.50, None),
    "H4": (0.50, 0.025),
    "D1": (0.50, 0.02),
    "W1": (0.70, 0.40),
}


def source_minute_counts(m1: pd.DataFrame, timeframe: str) -> pd.Series:
    """Source M1 minutes contributing to each derived bar, indexed by bar open."""
    tf = normalize_timeframe(timeframe)
    origin = _WEEK_ANCHOR if tf == "W1" else "epoch"
    counts = (
        m1.set_index("time")
        .resample(_RULES[tf], origin=origin, label="left", closed="left")
        .size()
    )
    return counts[counts > 0]


def _slot_of(index: pd.DatetimeIndex, timeframe: str) -> list[tuple[int, int]]:
    """The structural position that determines a bin's legitimate length."""
    hours = index.hour if timeframe in ("H1", "H4") else [0] * len(index)
    return list(zip(index.dayofweek, hours))


def bar_density(counts: pd.Series, timeframe: str) -> tuple[pd.Series, dict]:
    """Each bar's source-minute count as a fraction of its slot's median.

    Returns (ratio indexed like `counts`, {slot: median}).

    The medians are computed from the store being imported, which is
    self-referential — but with ~650 samples per slot it is stable, and the
    alternative (a hardcoded expectation) is exactly the kind of assumption that
    goes stale. The medians are stamped into `.meta.json` so a LATER import can
    compare against them: a localized defect cannot hide from a slot median, but
    a systemic one can — a provider halving tick density from some year onward
    would degrade the median alongside the data and this guard would stay silent
    throughout. Stored medians are what make that visible.
    """
    idx = pd.DatetimeIndex(counts.index)
    slots = _slot_of(idx, timeframe)
    by_slot = pd.Series(counts.values, index=pd.MultiIndex.from_tuples(slots))
    medians = by_slot.groupby(level=[0, 1]).median()
    expected = by_slot.groupby(level=[0, 1]).transform("median")
    ratio = pd.Series(counts.values / expected.values, index=idx)
    return ratio, {f"{d}:{h}": float(v) for (d, h), v in medians.items()}


def resample_candles(m1: pd.DataFrame, timeframe: str) -> tuple[pd.DataFrame, int]:
    """Aggregate canonical M1 candles up to `timeframe`.

    Returns (frame, n_incomplete_tail_bars_dropped). The frame carries the
    canonical column layout and is sorted, gap-preserving and open-labelled.
    """
    tf = normalize_timeframe(timeframe)
    if tf not in _RULES:
        raise ValueError(
            f"cannot derive {tf!r} from M1; derivable timeframes are {sorted(_RULES)}"
        )
    if m1.empty:
        raise ValueError("cannot resample an empty M1 frame")

    origin = _WEEK_ANCHOR if tf == "W1" else "epoch"
    out = (
        m1.set_index("time")
        .resample(_RULES[tf], origin=origin, label="left", closed="left")
        .agg(**_AGG)
        .dropna(subset=["open"])  # rule 1: empty periods vanish, never fill
    )

    # rule 2 — the final bin is the only one whose emptiness is ambiguous
    dropped = 0
    if len(out):
        last_source_close = m1["time"].iloc[-1] + bar_duration("M1")
        final_bin_close = out.index[-1] + bar_duration(tf)
        if last_source_close < final_bin_close:
            out = out.iloc[:-1]
            dropped = 1

    out = out.reset_index()
    out["tick_volume"] = out["tick_volume"].astype("int64")
    out["spread"] = out["spread"].astype("int64")
    return out, dropped
