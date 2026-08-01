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
"""

import hashlib
import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from btlab.paths import RAW_DIR, STORE_DIR, QUARANTINE_DIR
from btlab.data.importer import store_path, _sha256
from btlab.data.resample import resample_candles, DERIVABLE
from btlab.data.validation import validate_candles

# XAUUSD_1 Min_Ask_2014.01.14_2026.07.17.csv
FILENAME_RE = re.compile(
    r"^(?P<pair>[A-Za-z0-9]+)_(?P<tf>1\s*Min|M1)_(?P<side>Ask|Bid)_"
    r"(?P<start>[\d.]+)_(?P<end>[\d.]+)\.csv$",
    re.IGNORECASE,
)

# quote increment, used to express the observed bid/ask gap in MT5-style points
_POINT = 0.001

CANONICAL_COLUMNS = ["time", "open", "high", "low", "close",
                     "tick_volume", "real_volume", "spread"]

_OHLC = ["open", "high", "low", "close"]

# Timeframes coarse enough that a per-gap list is genuinely readable: at H4 and
# above the only gaps left are real market closures (Christmas, New Year, Good
# Friday), which is exactly what you want to see spelled out.
_GAP_LIST_TIMEFRAMES = ("H4", "D1", "W1")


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


def drop_closure_bars(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove flat-OHLC AND zero-volume minutes — carried-forward dead ticks.

    Both conditions are required. Flat-OHLC minutes WITH volume are real thin
    trading and are kept.
    """
    flat = (df["open"] == df["high"]) & (df["high"] == df["low"]) & (df["low"] == df["close"])
    dead = flat & (df["real_volume"] == 0)
    return df[~dead].reset_index(drop=True), int(dead.sum())


def to_mid(bid: pd.DataFrame, ask: pd.DataFrame) -> tuple[pd.DataFrame, int, dict]:
    """Combine bid and ask M1 frames into a mid series on their common minutes.

    Mid OHLC is the per-field average of the two sides. That is an approximation
    — the true mid high need not be the mean of the bid and ask highs — but it is
    the only one the two files support, and it is unbiased where the spread is
    stable, which the observed spread stats let you check.

    The bid/ask gap is preserved in `spread` as MT5-style integer points, which
    is a MEASURED spread series and strictly better information than the
    session-averaged placeholders in config/costs.yaml.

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
    mid["spread"] = (gap / _POINT).round().astype("int64")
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
) -> DukascopyReport:
    """Import Dukascopy M1 export(s) and materialize every requested timeframe.

    Pass BOTH bid_path and ask_path for a mid series (the supported path). A
    single side requires allow_single_sided=True and is recorded as such.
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
        m1, unpaired, spread_stats = to_mid(cleaned["bid"], cleaned["ask"])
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
    for tf in timeframes:
        if tf == "M1":
            frame, dropped = m1, 0
        else:
            frame, dropped = resample_candles(m1, tf)
        tf_errors, tf_warnings = validate_candles(frame, tf)
        if tf not in _GAP_LIST_TIMEFRAMES:
            # Below H4 the daily maintenance break makes every session a "non-weekend
            # gap" — thousands of them, all expected. Summarize instead of listing, or
            # the genuine holiday gaps at H4/D1 get buried.
            tf_warnings = [w for w in tf_warnings if "non-weekend gap" not in w]
        if tf_errors:
            report.errors += [f"{tf}: {e}" for e in tf_errors]
            for path in written:  # all-or-nothing: never leave a half-built store
                path.unlink(missing_ok=True)
                path.with_suffix(".meta.json").unlink(missing_ok=True)
            _write_quarantine_report(report)
            return report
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
        )
        print(report.summary())
        if report.status != "imported":
            rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
