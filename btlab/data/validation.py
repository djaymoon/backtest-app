"""Validation for imported candle data.

Hard errors (duplicates, broken OHLC, unparseable rows) quarantine the file —
it is never silently accepted into the store. Gaps that are not weekend-shaped
(holidays, missing sessions) are surfaced as warnings in the import report.
"""

from datetime import timedelta

import pandas as pd

from btlab.timeframes import bar_duration


def _spans_saturday(gap_start: pd.Timestamp, gap_end: pd.Timestamp) -> bool:
    """True if the closed interval [gap_start, gap_end] contains any part of a Saturday."""
    day = gap_start.normalize()
    while day <= gap_end:
        if day.dayofweek == 5:  # Saturday
            return True
        day += timedelta(days=1)
    return False


def validate_candles(df: pd.DataFrame, timeframe: str) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for a canonical candle frame sorted by time."""
    errors: list[str] = []
    warnings: list[str] = []

    if df.empty:
        return ["file contains no candles"], []

    # -- hard errors ---------------------------------------------------------
    dupes = df["time"].duplicated()
    if dupes.any():
        errors.append(f"{int(dupes.sum())} duplicate timestamps (first: {df.loc[dupes, 'time'].iloc[0]})")

    if not df["time"].is_monotonic_increasing:
        errors.append("timestamps are not sorted ascending")

    for col in ("open", "high", "low", "close"):
        bad = df[col].isna() | (df[col] <= 0)
        if bad.any():
            errors.append(f"{int(bad.sum())} rows with missing/non-positive {col}")

    broken = df["high"] < df["low"]
    if broken.any():
        errors.append(f"{int(broken.sum())} rows with high < low")

    outside = (
        (df["open"] > df["high"]) | (df["open"] < df["low"])
        | (df["close"] > df["high"]) | (df["close"] < df["low"])
    )
    if outside.any():
        errors.append(f"{int(outside.sum())} rows with open/close outside [low, high]")

    if errors:
        return errors, warnings

    # -- gap warnings --------------------------------------------------------
    dur = bar_duration(timeframe)
    times = df["time"]
    deltas = times.diff().iloc[1:]
    gap_mask = deltas > dur
    n_reported = 0
    for idx in deltas.index[gap_mask]:
        prev_time = times.loc[idx - 1]
        curr_time = times.loc[idx]
        if _spans_saturday(prev_time + dur, curr_time):
            continue  # weekend-shaped gap: expected
        n_reported += 1
        if n_reported <= 20:
            warnings.append(f"non-weekend gap: {prev_time} -> {curr_time}")
    if n_reported > 20:
        warnings.append(f"... and {n_reported - 20} more non-weekend gaps")

    return errors, warnings


def merge_sunday_into_monday(df: pd.DataFrame) -> pd.DataFrame:
    """For D1 data: fold partial Sunday candles into the following candle.

    The merged candle keeps the following day's date, opens at the Sunday open,
    extends high/low, and sums volumes.
    """
    df = df.reset_index(drop=True)
    sunday_idx = df.index[df["time"].dt.dayofweek == 6]
    drop: list[int] = []
    for i in sunday_idx:
        if i + 1 >= len(df):
            drop.append(i)  # trailing Sunday with no Monday yet: drop
            continue
        df.loc[i + 1, "open"] = df.loc[i, "open"]
        df.loc[i + 1, "high"] = max(df.loc[i, "high"], df.loc[i + 1, "high"])
        df.loc[i + 1, "low"] = min(df.loc[i, "low"], df.loc[i + 1, "low"])
        for col in ("tick_volume", "real_volume"):
            df.loc[i + 1, col] = df.loc[i, col] + df.loc[i + 1, col]
        drop.append(i)
    return df.drop(index=drop).reset_index(drop=True)
