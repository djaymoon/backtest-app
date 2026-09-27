"""Dump a slice of a daily store as CSV for hand-marking.

    python tools/dump_d1_fixture.py --pair EURUSD --tf D1NY \
        --start 2019-03-01 --end 2019-04-01 --out week.csv

This is the input side of the blind-fixture mechanism: the marks made from this
CSV become `marks.json`, and `btlab/data/fixtures.py` is what reads them back.
It writes nothing into the repo — the output path is wherever you point it.

**Column order is deliberate, and it is the whole reason this tool exists.**
`session_date` comes first and `bin_label` second, because on a session-anchored
store they are a day apart and the label is the one that misleads: the bin
covering MONDAY's session opens Sunday 17:00 New York, so it is *labelled*
Sunday. Marking is done in trading-day terms, so the trading day is the first
thing on the row and the label is carried alongside for traceability rather than
for reading. Nine EURUSD bars are labelled Dec 24 and are Christmas *Day*
sessions; a CSV that led with the label would invite marking all nine wrong.

**`--truncate-at` is a blindness tool, not a convenience.** It cuts the CSV at a
trading day so C1-C3 can be marked without C4 ever being visible. The C4 guard
is a rule the source does not state (interpretation log entry 11), so a mark
made while its outcome was on screen is not independent evidence about it. Being
able to say "the file I marked from physically ended at C3" is the difference
between a claim and a record.

Splits are enforced by going through `load_candles`, the only data API: a window
reaching outside the requested split raises rather than clamping, and holdout
needs `--allow-holdout`. Blind fixtures are train-only; the video's worked
examples fall in validation and are a recorded withdrawal from its budget.
"""

import argparse
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd

from btlab.data.importer import store_path
from btlab.data.loader import BACKTEST_MODES, load_candles
from btlab.data.resample import is_session_anchored
from btlab.instruments import point_size
from btlab.timeframes import bar_duration, normalize_timeframe

# session_date first, bin_label second — see the module docstring.
COLUMNS = ["session_date", "bin_label", "open", "high", "low", "close", "source_minutes"]


def quote_decimals(pair: str) -> int:
    """Decimals needed to write this instrument's prices EXACTLY.

    One more than the point, because a mid series is the mean of two prices on
    the point grid and therefore sits on the HALF-point grid: EURUSD quotes
    1e-05 and its mid lands on 5e-06, so six decimals are exact and five would
    round real data.

Rounding here is not cosmetic, and it is lossless in the only sense
    available to a float. A value that should read 1.13399 is stored as
    1.1339899999999998, and two values that are genuinely EQUAL can print
    differently — which HIDES an exact tie. Ties are exactly what the
    strict-vs-inclusive rules in docs/definitions.md turn on, and §ME-C makes
    them a mandatory blind-fixture category, so the CSV must surface them rather
    than bury them in representation noise.

    Measured on the real stores: every stored price sits on its instrument's
    half-point grid to within 2.2e-16 (EURUSD) and 9.1e-13 (gold) — i.e.
    4.4e-11 and 1.8e-09 of a half-point. Rounding therefore recovers the exact
    decimal the venue quoted and moves no value by anything a price could
    express.

    `point_size` raises for an instrument missing from config/instruments.yaml,
    which is the same refusal invariant 5 applies everywhere else.
    """
    return -Decimal(str(point_size(pair))).as_tuple().exponent + 1


def source_minutes_for(pair: str, bars: pd.DataFrame, timeframe: str) -> pd.Series:
    """Source M1 minutes behind each bar, aligned to `bars`.

    Read straight off `M1.parquet` rather than through `load_candles`, and
    bounded to the span the bars already cover. That is not a split escape: a
    bar's own OHLC is built from exactly these minutes, so counting them
    discloses nothing the bar has not already aggregated. Going through the
    split loader would instead truncate the last bar's minutes at the boundary
    and report a real bar as thin.
    """
    tf = normalize_timeframe(timeframe)
    path = store_path(pair, "M1")
    if not path.exists() or bars.empty:
        return pd.Series([pd.NA] * len(bars), index=bars.index, dtype="Int64")

    lo = bars["time"].iloc[0]
    hi = bars["time"].iloc[-1] + bar_duration(tf)
    m1 = pd.read_parquet(path, columns=["time"])
    m1 = m1[(m1["time"] >= lo) & (m1["time"] < hi)]

    edges = list(bars["time"]) + [hi]
    counts = pd.cut(m1["time"], bins=pd.DatetimeIndex(edges), right=False).value_counts()
    counts.index = bars["time"].values
    return counts.reindex(bars["time"].values).fillna(0).astype("Int64").reset_index(drop=True)


def dump(
    pair: str,
    timeframe: str = "D1NY",
    *,
    mode: str = "train",
    start=None,
    end=None,
    truncate_at=None,
    allow_holdout: bool = False,
) -> pd.DataFrame:
    """The marking frame: one row per bar, trading day first."""
    tf = normalize_timeframe(timeframe)
    bars = load_candles(pair, tf, mode=mode, start=start, end=end, allow_holdout=allow_holdout)

    if "session_date" in bars.columns:
        session = pd.to_datetime(bars["session_date"])
    elif is_session_anchored(tf):
        raise ValueError(
            f"{pair} {tf} has no session_date column; rebuild it with "
            f"`python -m btlab.data.session_store --pair {pair}`"
        )
    else:
        # A midnight-anchored store has no separate trading day; the label IS it.
        session = pd.to_datetime(bars["time"]).dt.normalize()

    dp = quote_decimals(pair)
    out = pd.DataFrame({
        "session_date": session.dt.strftime("%Y-%m-%d"),
        "bin_label": pd.to_datetime(bars["time"]).dt.strftime("%Y-%m-%d %H:%M"),
        "open": bars["open"].round(dp),
        "high": bars["high"].round(dp),
        "low": bars["low"].round(dp),
        "close": bars["close"].round(dp),
        "source_minutes": source_minutes_for(pair, bars, tf),
    })

    if truncate_at is not None:
        cut = pd.Timestamp(truncate_at).normalize()
        keep = session.dt.normalize() <= cut
        if not keep.any():
            raise ValueError(
                f"--truncate-at {cut.date()} is before every trading day in the window "
                f"({out['session_date'].iloc[0]} .. {out['session_date'].iloc[-1]}) — "
                "nothing would be written"
            )
        out = out[keep.values]
    return out.reset_index(drop=True)[COLUMNS]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Dump a daily-store slice as CSV for hand-marking.")
    ap.add_argument("--pair", required=True, help="instrument, e.g. EURUSD")
    ap.add_argument("--tf", default="D1NY", help="timeframe code (default D1NY)")
    ap.add_argument("--start", help="inclusive, YYYY-MM-DD; must lie inside the split")
    ap.add_argument("--end", help="EXCLUSIVE, YYYY-MM-DD; must lie inside the split")
    ap.add_argument("--mode", default="train", choices=list(BACKTEST_MODES),
                    help="split to read (default train — blind fixtures are train-only)")
    ap.add_argument("--truncate-at", metavar="SESSION_DATE",
                    help="drop every trading day AFTER this one, so C1-C3 can be marked "
                         "without C4 being visible")
    ap.add_argument("--allow-holdout", action="store_true",
                    help="explicitly permit reading the final holdout split")
    ap.add_argument("--out", type=Path, help="write here instead of stdout")
    args = ap.parse_args(argv)

    frame = dump(
        args.pair, args.tf,
        mode=args.mode, start=args.start, end=args.end,
        truncate_at=args.truncate_at, allow_holdout=args.allow_holdout,
    )
    if frame.empty:
        print("no bars in that window", file=sys.stderr)
        return 1

    csv = frame.to_csv(index=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(csv, encoding="utf-8", newline="")
    else:
        sys.stdout.write(csv)

    # Summary to stderr so stdout stays pipeable CSV.
    first, last = frame["session_date"].iloc[0], frame["session_date"].iloc[-1]
    note = f"  TRUNCATED at {args.truncate_at} — later days withheld" if args.truncate_at else ""
    print(f"{len(frame)} bars  {first} -> {last}  ({args.pair} {args.tf}, {args.mode} split)"
          f"{note}", file=sys.stderr)
    if args.out:
        print(f"wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
