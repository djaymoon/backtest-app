"""Dukascopy M1 CSV -> canonical parquet store (M1 + every derived timeframe).

Deliberately a sibling of `importer.py`, not an extension of it: the file layout,
the clock, the volume units and the price side are all different, and pretending
otherwise is how a feed quietly ends up mislabelled.

    Time (UTC),Open,High,Low,Close,Volume
    2014.01.14 00:00:00,1254.396,1254.446,1253.98,1254.076,0.0042

Four things this module exists to get right:

**The clock.** Dukascopy stamps genuine UTC. Verified against this export, not
assumed: the week opens Sun 22:00 UTC Apr-Oct and Sun 23:00 UTC Nov-Mar, and
closes Fri 20:59 / 21:59 respectively — i.e. a fixed 18:00-to-16:59 New York
week whose UTC hour tracks US DST across every boundary in 12 years. The store's
broker timezone is `Etc/UTC` (see config/macro.yaml), so the two coincide and
NOTHING is converted. If a future export is stamped in some other zone, this
assumption is wrong and every candle lands on the wrong day — hence
`verify_clock()`, which is run on every import.

**The price side.** Dukascopy publishes Bid and Ask as separate exports. The
engine takes candle prices as-is for fills AND for SL/TP triggers, charging
spread separately as cash (see engine/costs.py). Feeding it one-sided prices is
therefore not neutral: on ask candles every long stop sits a full spread too far
away and every long take-profit a full spread too close — a bias that is small
per trade, always favourable, and invisible in the P&L accounting. So the
supported path is BOTH sides -> mid. Single-sided import is allowed but must be
asked for explicitly and is stamped `price_side` in the meta so it can never be
mistaken for mid later.

**Closure bars.** ~0.29% of minutes are flat-OHLC *and* zero-volume: dead ticks
where the last price was simply carried forward. Those are dropped. Note the
conjunction — a further ~0.28% are flat-OHLC with real volume, which are
genuinely thin traded minutes and are KEPT. Dropping on flatness alone would
delete real data.

**Volume units.** Dukascopy volume is a float in its own units (median ~0.03),
not an MT5 integer tick count. It goes to `real_volume` as a float; `tick_volume`
stays 0 because we do not have tick counts. Casting it to int64 like the MT5
importer does would silently zero the entire column.

**The point size is per instrument, never assumed.** The measured bid/ask gap is
stored as integer points, so the divisor is what that column MEANS. It used to
be a module constant of 0.001 — gold's — which was correct for the only pair
this importer had ever seen. EURUSD quotes five decimals and its median gap is
0.00003: divided by 0.001 that rounds to zero on 99.78% of bars, and the import
still succeeds, still validates, still backtests, with every trade silently
free. It now comes from `btlab.instruments.point_size`, which raises for an
unknown instrument.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

from btlab.paths import RAW_DIR, STORE_DIR, QUARANTINE_DIR
from btlab.instruments import observed_tick_size, point_size
from btlab.data.importer import store_path, _sha256
from btlab.timeframes import bar_duration
from btlab.data.resample import (
    DENSITY_THRESHOLDS,
    DERIVABLE,
    bar_density,
    resample_candles,
    source_minute_counts,
)
from btlab.data.validation import validate_candles

# XAUUSD_1 Min_Ask_2014.01.14_2026.07.17.csv
FILENAME_RE = re.compile(
    r"^(?P<pair>[A-Za-z0-9]+)_(?P<tf>1\s*Min|M1)_(?P<side>Ask|Bid)_"
    r"(?P<start>[\d.]+)_(?P<end>[\d.]+)\.csv$",
    re.IGNORECASE,
)

CANONICAL_COLUMNS = ["time", "open", "high", "low", "close",
                     "tick_volume", "real_volume", "spread"]

_OHLC = ["open", "high", "low", "close"]

# Timeframes coarse enough that a per-gap list is genuinely readable: at H4 and
# above the only gaps left are real market closures (Christmas, New Year, Good
# Friday), which is exactly what you want to see spelled out.
_GAP_LIST_TIMEFRAMES = ("H4", "D1", "W1")


# Verified defects in the provider's own archive, as (start, end, reason) with
# end EXCLUSIVE. Cut from the mid series before validation.
#
# Deliberately a named window per instrument rather than a general "drop rows
# that fail validation" rule. Broken OHLC is a HARD error that quarantines the
# file, and that guarantee is worth keeping: a generic drop would turn every
# future import's corruption into silent data loss, which is the failure class
# this repo aborts on everywhere else. Excluding a specific window says "we
# looked at this one, here is what it was" — the same bargain as
# `cot_release_overrides` in config/macro.yaml.
#
# Adding an entry here is a claim you must be able to defend. State the evidence.
FEED_EXCLUSIONS: dict[str, list[tuple[str, str, str]]] = {
    "EURUSD": [
        (
            "2024-10-09 23:00",
            "2024-10-11 00:00",
            "Dukascopy archive defect: 213 minutes have open/close outside "
            "[low, high] (one has high < low). Three signals agree the whole "
            "window is stale-tick junk rather than scattered noise — zero-volume "
            "minutes run 1.91% inside against a 0.24% baseline (8x); 155 of the "
            "export's 156 ask<bid minutes fall in it, leaving 1 outside; and a "
            "fresh re-download of the span is byte-identical (max OHLC diff 0.0 "
            "over 2,870 common minutes), so the corruption is upstream and "
            "re-pulling does not help. Drops 1,492 of 4,653,561 M1 rows (0.032%), "
            "inside the validation split. Evidence in data/reference/.",
        ),
        (
            "2024-12-01 22:00",
            "2024-12-07",
            "Dukascopy archive outage: the feed published nothing but a frozen "
            "last price for an entire trading week. 7,195 of the 7,200 minutes "
            "are flat-OHLC AND zero-volume (10 distinct prices in five days) and "
            "drop_closure_bars already removes them correctly — the reason to "
            "exclude is the RESIDUE. Five stray live minutes survive (one per "
            "day, e.g. Tue 19:30, Wed 04:01), and at D1 each becomes a daily "
            "candle built from a single minute: a bar a strategy cannot "
            "distinguish from a real day's trading, which is what invariant 8 "
            "exists to prevent. Starts at the Sunday 22:00 REOPEN, not Monday "
            "00:00, and that costs 119 genuinely live minutes deliberately: the "
            "W1 bin is Sunday-anchored, so ending the window at Monday left one "
            "weekly bar built from that Sunday evening alone — 119 source "
            "minutes against a store median of 7,183 and a 5th percentile of "
            "7,084 (gold's thinnest week is 5,279, so this is not a holiday "
            "shape). Two hours presented as a week is the same defect as one "
            "minute presented as a day, one timeframe up. With the reopen "
            "included the bin has no source minutes and correctly yields NO bar. "
            "Gold is unaffected over the same window (1,380 minutes/day), so "
            "this is EURUSD-specific, not a provider-wide outage.",
        ),
    ],
}


def apply_feed_exclusions(m1: pd.DataFrame, pair: str) -> tuple[pd.DataFrame, list[dict]]:
    """Cut any declared bad windows for `pair` out of an M1 frame.

    Returns (frame, applied) where `applied` records what was removed, so the
    import report and the stored meta can both name the hole. A gap nobody
    declared is indistinguishable from missing history.
    """
    applied: list[dict] = []
    for start, end, reason in FEED_EXCLUSIONS.get(pair, []):
        mask = (m1["time"] >= pd.Timestamp(start)) & (m1["time"] < pd.Timestamp(end))
        n = int(mask.sum())
        applied.append({"start": start, "end": end, "reason": reason, "rows_dropped": n})
        if n:
            m1 = m1[~mask].reset_index(drop=True)
    return m1, applied


def drop_bins_thinned_by_exclusions(
    frame: pd.DataFrame, ratio: pd.Series, timeframe: str, pair: str
) -> tuple[pd.DataFrame, list[str]]:
    """Remove derived bars a declared exclusion window left too thin to be real.

    An exclusion is applied to M1, so which BINS it damages depends on the
    resample grid — and that grid is not fixed forever. Measured on the real
    October window, under four different daily anchors:

        anchor   bin A    bin B
          +0h    95.8%     0.0%
          +5h    74.9%    20.9%
         +12h    45.7%    50.2%
         +17h    24.8%    71.2%

    At every anchor the window leaves one healthy bin and one degenerate one.
    So the criterion is DENSITY, not intersection: dropping every bin the window
    touches would delete a 95.8%-dense daily bar and a 79.1%-dense weekly bar on
    the current grid — real data, for nothing — and at W1 a future five-minute
    exclusion would destroy an entire week.

    Density is anchor-independent by construction. It removes exactly the
    degenerate bin at each anchor above and keeps every healthy one.

    These are dropped SILENTLY rather than warned about: the window is declared,
    with its evidence, so the thinness is already accounted for. Anything thin
    for a reason nobody declared still goes through the normal warn/abort path.
    """
    warn_below, _ = DENSITY_THRESHOLDS.get(timeframe, (None, None))
    if warn_below is None or not FEED_EXCLUSIONS.get(pair):
        return frame, []

    dur = bar_duration(timeframe)
    windows = [(pd.Timestamp(s), pd.Timestamp(e)) for s, e, _ in FEED_EXCLUSIONS[pair]]
    times = frame["time"]
    touched = pd.Series(False, index=frame.index)
    for s, e in windows:
        touched |= (times < e) & (times + dur > s)

    thin = pd.Series(ratio.reindex(times).values < warn_below, index=frame.index).fillna(False)
    drop = touched & thin
    notes = [
        f"{timeframe}: dropped bar {t} — a declared exclusion left it at "
        f"{ratio.get(t, float('nan')):.1%} of its slot median"
        for t in times[drop]
    ]
    return frame[~drop].reset_index(drop=True), notes


@dataclass
class DukascopyReport:
    source: dict[str, str]  # side -> filename
    pair: str
    price_side: str  # "mid" | "ask" | "bid"
    status: str  # "imported" | "quarantined"
    m1_rows_read: int = 0
    m1_rows_stored: int = 0
    closure_bars_dropped: int = 0
    unpaired_minutes_dropped: int = 0
    exclusions_applied: list[dict] = field(default_factory=list)
    point_derived: dict[str, float] = field(default_factory=dict)  # side -> derived point
    density: dict[str, dict] = field(default_factory=dict)  # tf -> thresholds + slot medians
    exclusion_bars_dropped: dict[str, int] = field(default_factory=dict)  # tf -> bars
    start: str | None = None
    end: str | None = None
    sha256: dict[str, str] = field(default_factory=dict)
    timeframes: dict[str, dict] = field(default_factory=dict)
    spread_points: dict[str, float] = field(default_factory=dict)
    m1_gaps: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        head = (f"[{self.status.upper()}] {self.pair} ({self.price_side}) "
                f"{self.m1_rows_stored:,} M1 rows, {self.start} -> {self.end}")
        lines = [head]
        for tf, info in self.timeframes.items():
            lines.append(f"  {tf:<3} {info['rows']:>10,} bars  {info['start']} -> {info['end']}")
        if self.closure_bars_dropped:
            lines.append(f"  dropped {self.closure_bars_dropped:,} closure bars "
                         f"(flat OHLC + zero volume)")
        for ex in self.exclusions_applied:
            lines.append(f"  EXCLUDED {ex['start']} -> {ex['end']} "
                         f"({ex['rows_dropped']:,} M1 rows): {ex['reason']}")
        if any(self.exclusion_bars_dropped.values()):
            per_tf = ", ".join(f"{tf} {n}" for tf, n in self.exclusion_bars_dropped.items() if n)
            lines.append(f"  exclusions also removed derived bars left too thin: {per_tf}")
        if self.density:
            worst = ", ".join(
                f"{tf} min {d['min_ratio']:.0%} ({d['bars_below_warn']} thin)"
                for tf, d in self.density.items() if d.get("min_ratio") is not None
            )
            lines.append(f"  bar density vs slot median: {worst}")
        if self.m1_gaps:
            g = self.m1_gaps
            lines.append(f"  M1 gaps: {g['total']:,} total — {g['daily_break_55_to_70min']:,} "
                         f"daily break, {g['thin_ticks_under_10min']:,} thin, "
                         f"{g['weekend_or_holiday_over_12h']:,} weekend/holiday, {g['other']:,} other")
        if self.spread_points:
            s = self.spread_points
            lines.append(f"  observed spread: median {s['median']}, p95 {s['p95']}, max {s['max']}")
        lines += [f"  ERROR: {e}" for e in self.errors]
        lines += [f"  warn : {w}" for w in self.warnings]
        return "\n".join(lines)


def parse_filename(name: str) -> tuple[str, str]:
    """Return (pair, side) for a Dukascopy M1 export filename."""
    m = FILENAME_RE.match(name)
    if not m:
        raise ValueError(
            f"Cannot parse a Dukascopy M1 export from filename {name!r}; expected e.g. "
            "'XAUUSD_1 Min_Ask_2014.01.14_2026.07.17.csv'"
        )
    return m.group("pair"), m.group("side").lower()


def is_dukascopy_filename(name: str) -> bool:
    return FILENAME_RE.match(name) is not None


def read_dukascopy_csv(path) -> pd.DataFrame:
    """Read one Dukascopy M1 export into the canonical layout (unvalidated)."""
    df = pd.read_csv(path)
    df.columns = [c.strip() for c in df.columns]  # the export ships 'Volume ' with a trailing space

    time_col = next((c for c in df.columns if c.lower().startswith("time")), None)
    required = {"Open", "High", "Low", "Close"}
    missing = required - set(df.columns)
    if time_col is None or missing:
        raise ValueError(
            f"{path}: expected 'Time (UTC),Open,High,Low,Close,Volume'; found {list(df.columns)}"
        )
    if "utc" not in time_col.lower():
        raise ValueError(
            f"{path}: time column is {time_col!r}, which does not declare UTC. The store's "
            "broker time is Etc/UTC and this importer converts nothing — refusing to guess."
        )

    out = pd.DataFrame(
        {
            "time": pd.to_datetime(df[time_col], format="%Y.%m.%d %H:%M:%S"),
            "open": df["Open"].astype("float64"),
            "high": df["High"].astype("float64"),
            "low": df["Low"].astype("float64"),
            "close": df["Close"].astype("float64"),
            "tick_volume": 0,
            "real_volume": df.get("Volume", 0.0).astype("float64"),
            "spread": 0,
        }
    )
    out["tick_volume"] = out["tick_volume"].astype("int64")
    out["spread"] = out["spread"].astype("int64")
    return out.sort_values("time").reset_index(drop=True)


def derive_point_from_export(path, sample_rows: int = 250_000) -> tuple[float, float | None]:
    """Read the quote convention off the export itself: (point, observed_tick).

    Streams the `Close` column as TEXT — parsed floats cannot tell you how many
    decimals were written, and binary rounding invents digits that were never
    in the file. Decimals are counted over the WHOLE file (cheap, and exact:
    a single finer-quoted row anywhere changes the answer). The tick GCD is
    computed on a bounded sample because it is warn-only.

    Used to check `config/instruments.yaml`, never to replace it — see
    btlab.instruments.derive_point_size.
    """
    decimals = 0
    sample: list[str] = []
    for chunk in pd.read_csv(path, usecols=lambda c: c.strip() == "Close",
                             dtype=str, chunksize=500_000):
        col = chunk.iloc[:, 0].dropna()
        d = col.str.split(".").str[1].fillna("").str.len().max()
        decimals = max(decimals, int(d or 0))
        if len(sample) < sample_rows:
            sample.extend(col.head(sample_rows - len(sample)).tolist())
    point = float(Decimal(1).scaleb(-decimals))
    return point, observed_tick_size(sample)


def drop_closure_bars(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove flat-OHLC AND zero-volume minutes — carried-forward dead ticks.

    Both conditions are required. Flat-OHLC minutes WITH volume are real thin
    trading and are kept.
    """
    flat = (df["open"] == df["high"]) & (df["high"] == df["low"]) & (df["low"] == df["close"])
    dead = flat & (df["real_volume"] == 0)
    return df[~dead].reset_index(drop=True), int(dead.sum())


def to_mid(bid: pd.DataFrame, ask: pd.DataFrame, point: float) -> tuple[pd.DataFrame, int, dict]:
    """Combine bid and ask M1 frames into a mid series on their common minutes.

    Mid OHLC is the per-field average of the two sides. That is an approximation
    — the true mid high need not be the mean of the bid and ask highs — but it is
    the only one the two files support, and it is unbiased where the spread is
    stable, which the observed spread stats let you check.

    The bid/ask gap is preserved in `spread` as MT5-style integer points, which
    is a MEASURED spread series and strictly better information than the
    session-averaged placeholders in config/costs.yaml.

    `point` is the instrument's quote increment and is REQUIRED — it is the unit
    the `spread` column is denominated in, and `engine/costs.py` multiplies by
    the same number to get back to cash. See btlab/instruments.py for why it is
    not defaulted.

    Returns (mid, n_unpaired_minutes_dropped, spread_stats).
    """
    b = bid.set_index("time")
    a = ask.set_index("time")
    common = b.index.intersection(a.index)
    unpaired = (len(b) - len(common)) + (len(a) - len(common))
    b, a = b.loc[common], a.loc[common]

    mid = pd.DataFrame(index=common)
    for col in _OHLC:
        mid[col] = (b[col] + a[col]) / 2.0
    mid["tick_volume"] = 0
    mid["real_volume"] = (b["real_volume"] + a["real_volume"]) / 2.0

    gap = (a["close"] - b["close"]).clip(lower=0.0)
    mid["spread"] = (gap / point).round().astype("int64")
    mid["tick_volume"] = mid["tick_volume"].astype("int64")

    stats = {
        "median": round(float(gap.median()), 5),
        "mean": round(float(gap.mean()), 5),
        "p95": round(float(gap.quantile(0.95)), 5),
        "max": round(float(gap.max()), 5),
        "negative_minutes": int((a["close"] < b["close"]).sum()),
    }
    mid = mid.reset_index().rename(columns={"index": "time"})
    return mid[CANONICAL_COLUMNS], int(unpaired), stats


# Months safely inside one US DST regime (March and November contain the
# transitions themselves, so they are excluded from the seasonal comparison).
_US_DAYLIGHT = (4, 5, 6, 7, 8, 9, 10)
_US_STANDARD = (12, 1, 2)


def _session_boundaries(t: pd.Series, dayofweek: int, edge: str) -> pd.Series:
    """First (edge='open') or last (edge='close') minute of each session, by date."""
    day = t[t.dt.dayofweek == dayofweek]
    if not len(day):
        return pd.Series(dtype="datetime64[ns]")
    grouped = day.groupby(day.dt.date)
    return grouped.min() if edge == "open" else grouped.max()


def _modal_hour(times: pd.Series) -> int | None:
    if not len(times):
        return None
    mode = times.dt.hour.mode()
    return int(mode.iloc[0]) if len(mode) else None


def verify_clock(m1: pd.DataFrame) -> tuple[list[str], list[str]]:
    """Check the UTC claim against the shape of the trading week.

    Spot gold runs 18:00 Sunday -> 17:00 Friday New York. Stamped in genuine UTC
    that is Sun 22:00 / Fri 20:59 under US daylight time and Sun 23:00 / Fri
    21:59 under standard time — and crucially the boundary MOVES BY EXACTLY ONE
    HOUR between the two regimes. That seasonal shift is the discriminating test:
    a feed stamped in New York time would show a constant 18:00 open, and a
    fixed-offset feed would shift but sit at different absolute hours.

    Deliberately measured on MODAL boundaries, not outlier counts. A wrong
    timezone displaces every session uniformly; holiday half-days (Thanksgiving
    Friday, Christmas Eve, July 3rd, Good Friday) displace a handful and always
    earlier. Counting outliers confuses the two — this export has 16 such early
    Fridays and a perfectly correct clock.

    Nothing else in the import raises if the zone is wrong; every candle just
    lands silently on the wrong day. Hence this guard.

    Returns (errors, warnings).
    """
    errors: list[str] = []
    warnings: list[str] = []
    t = m1["time"]

    n_sat = int((t.dt.dayofweek == 5).sum())
    if n_sat:
        errors.append(f"{n_sat} Saturday minutes — the market is shut; timestamps are not UTC")

    opens = _session_boundaries(t, 6, "open")
    closes = _session_boundaries(t, 4, "close")

    open_hour = _modal_hour(opens)
    if open_hour is None:
        warnings.append("no Sunday minutes — cannot check the week open")
    elif open_hour not in (21, 22, 23):
        errors.append(
            f"Sunday sessions typically open at {open_hour:02d}:00 UTC; spot gold opens "
            "21:00-23:00 UTC. Timestamps are not UTC."
        )

    close_hour = _modal_hour(closes)
    if close_hour is None:
        warnings.append("no Friday minutes — cannot check the week close")
    elif close_hour not in (19, 20, 21):
        errors.append(
            f"Friday sessions typically close at {close_hour:02d}:59 UTC; spot gold closes "
            "19:00-21:59 UTC. Timestamps are not UTC."
        )

    # the seasonal shift — the part that genuinely proves UTC rather than a
    # New-York-stamped or fixed-offset feed
    for label, edge in (("Sunday open", opens), ("Friday close", closes)):
        if not len(edge):
            continue
        months = pd.DatetimeIndex(edge.index).month
        summer = _modal_hour(edge[months.isin(_US_DAYLIGHT)])
        winter = _modal_hour(edge[months.isin(_US_STANDARD)])
        n_summer = int(months.isin(_US_DAYLIGHT).sum())
        n_winter = int(months.isin(_US_STANDARD).sum())
        if summer is None or winter is None or min(n_summer, n_winter) < 20:
            continue  # too little history to judge; not an error
        if winter - summer != 1:
            errors.append(
                f"{label} sits at {summer:02d}:00 UTC Apr-Oct and {winter:02d}:00 UTC Dec-Feb; "
                "a genuine UTC stamp shifts by exactly 1 hour across US DST. "
                "Timestamps are not UTC."
            )

    # holiday half-days: real, expected, and worth surfacing as information
    early = closes[closes.dt.hour < (close_hour or 0)] if close_hour is not None else []
    if len(early):
        sample = ", ".join(str(d) for d in list(early.index)[:4])
        warnings.append(
            f"{len(early)} Fridays close early (holiday half-days, e.g. {sample}) — expected"
        )
    return errors, warnings


def summarize_m1_gaps(m1: pd.DataFrame) -> dict:
    """Classify holes in the minute grid. At M1 a per-gap list is meaningless
    (this export has ~4,300), so the report carries shapes and counts instead."""
    deltas = m1["time"].diff().iloc[1:]
    gaps = deltas[deltas > pd.Timedelta(minutes=1)]
    mins = gaps.dt.total_seconds() / 60
    return {
        "total": int(len(gaps)),
        "thin_ticks_under_10min": int((mins < 10).sum()),
        "daily_break_55_to_70min": int(((mins >= 55) & (mins <= 70)).sum()),
        "weekend_or_holiday_over_12h": int((mins > 720).sum()),
        "other": int(((mins >= 10) & (mins < 55)).sum() + ((mins > 70) & (mins <= 720)).sum()),
        "largest": str(gaps.max()) if len(gaps) else None,
    }


def import_dukascopy(
    bid_path=None,
    ask_path=None,
    *,
    pair: str | None = None,
    timeframes=("M1",) + DERIVABLE,
    allow_single_sided: bool = False,
    allow_thin_bars: bool = False,
) -> DukascopyReport:
    """Import Dukascopy M1 export(s) and materialize every requested timeframe.

    Pass BOTH bid_path and ask_path for a mid series (the supported path). A
    single side requires allow_single_sided=True and is recorded as such.

    `allow_thin_bars` accepts derived bars built from almost no source data —
    see DENSITY_THRESHOLDS. An escape hatch on purpose: a hard abort with no
    flag gets worked around by lowering the threshold, which is strictly worse
    than an explicit, recorded override.
    """
    paths = {"bid": bid_path, "ask": ask_path}
    paths = {side: _resolve(p) for side, p in paths.items() if p is not None}
    if not paths:
        raise ValueError("import_dukascopy needs at least one of bid_path / ask_path")

    pairs_seen = {}
    for side, p in paths.items():
        file_pair, file_side = parse_filename(p.name)
        if file_side != side:
            raise ValueError(f"{p.name} is a {file_side!r} export but was passed as {side!r}")
        pairs_seen[side] = file_pair
    if len(set(pairs_seen.values())) > 1:
        raise ValueError(f"bid and ask are different instruments: {pairs_seen}")
    pair = pair or next(iter(pairs_seen.values()))
    # Resolved up front, and deliberately allowed to raise before anything is
    # read: an unknown instrument means we do not know what its `spread` column
    # would mean, and a store written with the wrong point is silently wrong.
    point = point_size(pair)

    price_side = "mid" if len(paths) == 2 else next(iter(paths))
    report = DukascopyReport(
        source={s: p.name for s, p in paths.items()},
        pair=pair,
        price_side=price_side,
        status="quarantined",
        sha256={s: _sha256(p) for s, p in paths.items()},
    )

    if price_side != "mid" and not allow_single_sided:
        report.errors.append(
            f"only the {price_side} side was supplied. One-sided candles bias every SL/TP "
            "trigger by a full spread, always in the strategy's favour. Supply the other "
            "side, or pass allow_single_sided=True to accept the bias deliberately."
        )
        _write_quarantine_report(report)
        return report

    # Check the declared quote convention against the export's own decimals
    # BEFORE reading 275 MB of prices. A mismatch means either the declaration
    # is a typo or this file is not the instrument it claims to be; both make
    # every stored spread wrong by a power of ten, and neither would raise
    # anywhere downstream.
    for side, p in paths.items():
        derived, tick = derive_point_from_export(p)
        report.point_derived[side] = derived
        if derived != point:
            report.errors.append(
                f"{p.name} quotes to a point of {derived:g}, but config/instruments.yaml "
                f"declares {point:g} for {pair}. One of them is wrong, and the store's "
                "`spread` column is denominated in this unit — a tenfold error here "
                "misprices every measured fill and nothing downstream would notice."
            )
        if tick is not None and tick != derived:
            report.warnings.append(
                f"{p.name}: observed tick {tick:g} differs from the point {derived:g}. "
                "Expected for a futures-style instrument (NQ ticks 0.25 but quotes 2 "
                "decimals); investigate if this is meant to be spot FX or a metal."
            )
    if report.errors:
        _write_quarantine_report(report)
        return report

    try:
        frames = {side: read_dukascopy_csv(p) for side, p in paths.items()}
    except Exception as exc:
        report.errors.append(f"parse failure: {exc}")
        _write_quarantine_report(report)
        return report

    report.m1_rows_read = sum(len(f) for f in frames.values())

    cleaned = {}
    for side, f in frames.items():
        f, n = drop_closure_bars(f)
        report.closure_bars_dropped += n
        cleaned[side] = f

    if price_side == "mid":
        m1, unpaired, spread_stats = to_mid(cleaned["bid"], cleaned["ask"], point)
        report.unpaired_minutes_dropped = unpaired
        report.spread_points = spread_stats
        if spread_stats["negative_minutes"]:
            report.warnings.append(
                f"{spread_stats['negative_minutes']} minutes where ask < bid (clamped to zero "
                "spread) — check the two exports are the same instrument and period"
            )
    else:
        m1 = cleaned[price_side][CANONICAL_COLUMNS]
        report.warnings.append(
            f"ONE-SIDED ({price_side}) prices: SL/TP triggers carry a systematic "
            "~half-spread bias in the strategy's favour. Not mid data."
        )

    # Declared provider defects come out BEFORE validation — they are known-bad
    # windows, and leaving them in would quarantine the whole export over a
    # documented hole. See FEED_EXCLUSIONS for why this is a named window and
    # not a general rule.
    m1, report.exclusions_applied = apply_feed_exclusions(m1, pair)

    # M1 gap warnings are summarized rather than listed: validate_candles emits one
    # per gap, and this export has ~4,300 legitimate ones (daily maintenance break,
    # thin minutes, holidays). A wall of those buries the errors that matter.
    errors, _ = validate_candles(m1, "M1")
    report.errors += errors
    report.m1_gaps = summarize_m1_gaps(m1)

    clock_errors, clock_warnings = verify_clock(m1)
    report.errors += clock_errors
    report.warnings += clock_warnings
    if report.errors:
        _write_quarantine_report(report)
        return report

    written: list[Path] = []

    def _abandon() -> DukascopyReport:
        """All-or-nothing: never leave a half-built store behind.

        Timeframes are written as they are derived, so a failure at D1 has
        already put M1 on disk. Removing the files is not enough — an empty
        `store/{PAIR}/` directory reads as "this pair exists, it is just empty",
        which is the ambiguity the quarantine is supposed to remove.
        """
        parents = set()
        for path in written:
            path.unlink(missing_ok=True)
            path.with_suffix(".meta.json").unlink(missing_ok=True)
            parents.add(path.parent)
        for d in parents:
            if d.exists() and not any(d.iterdir()):
                d.rmdir()
        _write_quarantine_report(report)
        return report

    for tf in timeframes:
        if tf == "M1":
            frame, dropped = m1, 0
        else:
            frame, dropped = resample_candles(m1, tf)

        # --- density: invariant 8's second half ---------------------------
        # Every bar is measured against its own slot-in-week. Bins a DECLARED
        # exclusion thinned are removed silently (already accounted for); what
        # is left thin for any other reason warns, or aborts if it is below
        # anything legitimate ever observed for this timeframe.
        if tf in DENSITY_THRESHOLDS:
            counts = source_minute_counts(m1, tf)
            ratio, medians = bar_density(counts, tf)
            frame, ex_notes = drop_bins_thinned_by_exclusions(frame, ratio, tf, pair)
            report.exclusion_bars_dropped[tf] = len(ex_notes)
            report.warnings += ex_notes

            warn_below, abort_below = DENSITY_THRESHOLDS[tf]
            r = ratio.reindex(frame["time"]).dropna()
            thin = r[r < warn_below]
            report.density[tf] = {
                "warn_below": warn_below,
                "abort_below": abort_below,
                "slot_medians": medians,
                "bars_below_warn": int(len(thin)),
                "min_ratio": float(r.min()) if len(r) else None,
            }
            if len(thin):
                shown = ", ".join(f"{t:%Y-%m-%d %H:%M}={v:.1%}" for t, v in thin.head(8).items())
                report.warnings.append(
                    f"{tf}: {len(thin)} bars below {warn_below:.0%} of their slot median "
                    f"(expected on holidays) — {shown}"
                    + (f", +{len(thin) - 8} more" if len(thin) > 8 else "")
                )
            if abort_below is not None:
                degenerate = r[r < abort_below]
                if len(degenerate) and not allow_thin_bars:
                    listed = ", ".join(f"{t:%Y-%m-%d %H:%M}={v:.1%}" for t, v in degenerate.head(6).items())
                    report.errors.append(
                        f"{tf}: {len(degenerate)} bars built from almost no source data "
                        f"(below {abort_below:.1%} of their slot median): {listed}. Nothing "
                        f"legitimate observed at {tf} goes this low — the thinnest real bar "
                        "in either store is a Christmas session. A bar like this is "
                        "indistinguishable from a real one to a strategy. Declare a "
                        "FEED_EXCLUSIONS window if it is a known provider defect, or pass "
                        "--allow-thin-bars to accept it deliberately."
                    )
                    return _abandon()
                elif len(degenerate):
                    report.warnings.append(
                        f"{tf}: {len(degenerate)} degenerate bars ACCEPTED via --allow-thin-bars"
                    )

        tf_errors, tf_warnings = validate_candles(frame, tf)
        if tf not in _GAP_LIST_TIMEFRAMES:
            # Below H4 the daily maintenance break makes every session a "non-weekend
            # gap" — thousands of them, all expected. Summarize instead of listing, or
            # the genuine holiday gaps at H4/D1 get buried.
            tf_warnings = [w for w in tf_warnings if "non-weekend gap" not in w]
        if tf_errors:
            report.errors += [f"{tf}: {e}" for e in tf_errors]
            return _abandon()
        report.warnings += [f"{tf}: {w}" for w in tf_warnings]

        dest = store_path(pair, tf)
        dest.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(dest, index=False)
        written.append(dest)
        report.timeframes[tf] = {
            "rows": len(frame),
            "start": str(frame["time"].iloc[0]),
            "end": str(frame["time"].iloc[-1]),
            "derived_from": None if tf == "M1" else "M1",
            "resample_rule": None if tf == "M1" else _rule_for(tf),
            "incomplete_tail_bars_dropped": dropped,
        }

    report.status = "imported"
    report.m1_rows_stored = len(m1)
    report.start = str(m1["time"].iloc[0])
    report.end = str(m1["time"].iloc[-1])

    meta = asdict(report) | {
        "provider": "dukascopy",
        "clock": "UTC (verified by session-boundary check; store broker time is Etc/UTC)",
        "volume_units": "dukascopy native float in real_volume; tick_volume is 0 (not available)",
        # Stamped so the stored `spread` column is self-describing. Reading it
        # back correctly must not depend on a lookup table that could later be
        # edited — the number that WROTE this file is recorded in it.
        "spread_point": point,
        "spread_units": f"integer points of {point} price units (measured bid/ask gap)",
        "imported_at": datetime.now().isoformat(),
    }
    for tf in report.timeframes:
        store_path(pair, tf).with_suffix(".meta.json").write_text(json.dumps(meta, indent=2))
    return report


def _rule_for(tf: str) -> str:
    from btlab.data.resample import _RULES

    return _RULES[tf]


def _resolve(p) -> Path:
    p = Path(p)
    if not p.is_absolute() and not p.exists():
        p = RAW_DIR / p
    return p


def _write_quarantine_report(report: DukascopyReport) -> None:
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    stem = "+".join(sorted(report.source.values())) or report.pair
    (QUARANTINE_DIR / f"{stem}.report.json").write_text(json.dumps(asdict(report), indent=2))


def discover(raw_dir=None) -> dict[str, dict[str, Path]]:
    """Group Dukascopy exports in data/raw by pair -> {side: path}."""
    raw_dir = Path(raw_dir or RAW_DIR)
    found: dict[str, dict[str, Path]] = {}
    for csv in sorted(raw_dir.glob("*.csv")):
        if not is_dukascopy_filename(csv.name):
            continue
        pair, side = parse_filename(csv.name)
        found.setdefault(pair, {})[side] = csv
    return found


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Import Dukascopy M1 exports from data/raw/.")
    ap.add_argument("--pair", help="only import this pair")
    ap.add_argument(
        "--allow-single-sided",
        action="store_true",
        help="accept a bid-only or ask-only import, with its SL/TP trigger bias",
    )
    ap.add_argument(
        "--allow-thin-bars",
        action="store_true",
        help="accept derived bars built from almost no source minutes (see DENSITY_THRESHOLDS)",
    )
    args = ap.parse_args(argv)

    found = discover()
    if args.pair:
        found = {k: v for k, v in found.items() if k == args.pair}
    if not found:
        print(f"No Dukascopy M1 exports found in {RAW_DIR}")
        return 1

    rc = 0
    for pair, sides in found.items():
        report = import_dukascopy(
            bid_path=sides.get("bid"),
            ask_path=sides.get("ask"),
            pair=pair,
            allow_single_sided=args.allow_single_sided,
            allow_thin_bars=args.allow_thin_bars,
        )
        print(report.summary())
        if report.status != "imported":
            rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
