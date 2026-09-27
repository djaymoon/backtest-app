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

# --- session-anchored timeframes ---------------------------------------------
#
# A second family of daily bars, binned on a LOCAL session boundary rather than
# on the fixed epoch grid `_RULES` uses. Deliberately kept OUT of `_RULES`, and
# therefore out of `DERIVABLE`: `import_dukascopy` iterates DERIVABLE, and this
# store is built separately from the already-imported M1 (see
# btlab/data/session_store.py) precisely so a raw re-import cannot rewrite it.
#
# timeframe -> (IANA zone, local hour of the bin edge)
_SESSION_ANCHORS: dict[str, tuple[str, int]] = {
    "D1NY": ("America/New_York", 17),
}


def is_session_anchored(timeframe: str) -> bool:
    return normalize_timeframe(timeframe) in _SESSION_ANCHORS


def session_bin_labels(times, timeframe: str) -> pd.DatetimeIndex:
    """Bin label (= bin OPEN, in tz-naive broker time) for each timestamp.

    Floors in NAIVE LOCAL WALL TIME, and that is load-bearing. Absolute-time
    arithmetic breaks on a transition day: a spring-forward local day is only 23
    absolute hours long, so `utc_ts - 17h -> floor -> + 17h` lands an hour off
    for every minute after the transition. Working in local wall clock and
    re-localizing afterwards is exact in both directions.

    17:00 local is never ambiguous and never nonexistent — US transitions happen
    at 02:00 — so `tz_localize` is passed no `ambiguous`/`nonexistent` policy and
    will RAISE if that ever stops being true, rather than silently picking one.
    """
    tf = normalize_timeframe(timeframe)
    zone, hour = _SESSION_ANCHORS[tf]
    offset = pd.Timedelta(hours=hour)
    idx = pd.DatetimeIndex(times)
    local = idx.tz_localize("UTC").tz_convert(zone).tz_localize(None)
    binned = (local - offset).floor("D") + offset
    return pd.DatetimeIndex(binned).tz_localize(zone).tz_convert("UTC").tz_localize(None)


def session_date(labels, timeframe: str) -> pd.DatetimeIndex:
    """The TRADING DAY a bin belongs to, as a tz-naive midnight timestamp.

    Open-labelling is forced on us — `Feed` computes a candle's close as
    `time + bar_duration(tf)` and nothing else — so the bin covering Monday's
    trading day OPENS on Sunday at 17:00 New York. The store therefore carries
    Sunday-dated labels, and reading a label as a weekday is wrong by one day.

    This is the mapping that fixes that, and it is why `session_date` is stored
    as a column: a hand-marked fixture names the day a chart shows, and nothing
    should have to re-derive the correspondence.

        label 2021-01-03 22:00 UTC  (Sun 17:00 NY)  ->  session_date 2021-01-04
    """
    tf = normalize_timeframe(timeframe)
    zone, _ = _SESSION_ANCHORS[tf]
    idx = pd.DatetimeIndex(labels)
    local = idx.tz_localize("UTC").tz_convert(zone).tz_localize(None)
    return pd.DatetimeIndex(local + pd.Timedelta(days=1)).normalize()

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
    # D1NY: same shape as D1 and measured the same way. Observed minimum on
    # the real EURUSD store, AFTER the declared-exclusion drop and the
    # incomplete-tail drop, is 14.2% (Christmas Eve 2025) — see the header
    # note above for why a threshold is read off the store, not picked.
    "D1NY": (0.50, 0.02),
    "W1": (0.70, 0.40),
}


def source_minute_counts(m1: pd.DataFrame, timeframe: str) -> pd.Series:
    """Source M1 minutes contributing to each derived bar, indexed by bar open."""
    tf = normalize_timeframe(timeframe)
    if tf in _SESSION_ANCHORS:
        labels = session_bin_labels(m1["time"], tf)
        return pd.Series(1, index=labels).groupby(level=0).size().sort_index()
    origin = _WEEK_ANCHOR if tf == "W1" else "epoch"
    counts = (
        m1.set_index("time")
        .resample(_RULES[tf], origin=origin, label="left", closed="left")
        .size()
    )
    return counts[counts > 0]


def _slot_of(index: pd.DatetimeIndex, timeframe: str) -> list[tuple[int, int]]:
    """The structural position that determines a bin's legitimate length.

    The hour is part of the slot only where it is STRUCTURAL — at H1 and H4 an
    18:00 bin and an 03:00 bin have genuinely different expected densities.

    D1NY is deliberately excluded even though its labels carry two distinct
    hours (22:00 UTC under EST, 21:00 under EDT). That hour encodes the DST
    regime, not a position in the trading week: both are the same 17:00 New York
    session edge and both bins are a full 24 hours. Folding them together gives
    five slots of ~650 samples each; splitting on hour would halve every sample
    and invent a seasonal difference that does not exist.
    """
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
    if tf not in _RULES and tf not in _SESSION_ANCHORS:
        raise ValueError(
            f"cannot derive {tf!r} from M1; derivable timeframes are "
            f"{sorted(set(_RULES) | set(_SESSION_ANCHORS))}"
        )
    if m1.empty:
        raise ValueError("cannot resample an empty M1 frame")

    if tf in _SESSION_ANCHORS:
        # Same three rules, different grid. groupby on a computed label cannot
        # emit an empty bin at all, so rule 1 ("an empty period yields NO bar")
        # holds by construction rather than by the dropna below.
        labels = session_bin_labels(m1["time"], tf)
        out = m1.drop(columns="time").set_index(labels).groupby(level=0).agg(**_AGG)
        out.index.name = "time"
    else:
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
    if tf in _SESSION_ANCHORS:
        # The one column outside CANONICAL_COLUMNS, and only on this family.
        # See session_date() for why a label cannot be read as a weekday.
        out["session_date"] = session_date(out["time"], tf)
    return out, dropped
