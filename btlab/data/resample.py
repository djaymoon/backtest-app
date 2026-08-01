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
