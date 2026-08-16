"""Split-aware macro loader — the ONLY macro API the engine and strategies use.

The candle equivalent is btlab.data.loader.load_candles, and this deliberately
mirrors it: same modes, same holdout guard, same refuse-to-clamp behaviour on
out-of-range requests. Two things are specific to macro.

1. SPLITS ARE FILTERED ON RELEASE TIME, NOT EVENT TIME.
   A split boundary is a knowledge boundary: it asks "what could a strategy have
   known by this date?", and the answer is governed by when a figure was
   PUBLISHED, not by what period it describes. So a COT report dated 2022-12-27
   but released 2023-01-06 is excluded from a train split ending 2023-01-01 —
   even though its event date sits comfortably inside the window. Filtering on
   event_ts would leak four days of future positioning into training.

2. TIMEZONE CONVERSION HAPPENS EXACTLY HERE, ONCE.
   The store is tz-aware UTC; candles are tz-naive broker time. This is the one
   place the two meet. The conversion uses config/macro.yaml's broker_timezone —
   see that file for why it is the most load-bearing value in the project, and
   run `python -m btlab.macro.verify` after ever changing it.

Returned frames carry `event_time` and `release_time` (both tz-naive broker
time) rather than the stored `*_ts_utc` columns, so nothing downstream can
accidentally compare a UTC instant against a broker-time candle.
"""

from __future__ import annotations

from functools import lru_cache

import pandas as pd
import yaml

from btlab.data.loader import (
    BACKTEST_MODES,
    MODES,
    HoldoutAccessError,
    SplitBoundsError,
    apply_warmup,
    get_splits,
)
from btlab.macro.events import CANONICAL_COLUMNS
from btlab.paths import MACRO_FILE, MACRO_STORE

# Columns as seen by strategies: broker-time, no *_utc suffixes to misuse.
MACRO_COLUMNS = [
    "event_time", "release_time", "source", "kind", "scope", "key",
    "country", "impact", "actual", "forecast", "previous", "payload",
]


class MacroStoreMissing(FileNotFoundError):
    pass


@lru_cache(maxsize=1)
def get_macro_config() -> dict:
    if not MACRO_FILE.exists():
        raise FileNotFoundError(
            f"missing {MACRO_FILE}. It declares broker_timezone, without which "
            "macro events cannot be aligned to broker-time candles."
        )
    return yaml.safe_load(MACRO_FILE.read_text(encoding="utf-8")) or {}


def broker_timezone() -> str:
    return get_macro_config().get("broker_timezone", "Etc/UTC")


def to_broker_time(series: pd.Series, tz: str | None = None) -> pd.Series:
    """tz-aware UTC -> tz-naive broker time. The single conversion point."""
    tz = tz or broker_timezone()
    utc = pd.to_datetime(series, utc=True)
    return utc.dt.tz_convert(tz).dt.tz_localize(None)


def load_macro(
    mode: str,
    *,
    scopes: list[str] | None = None,
    kinds: list[str] | None = None,
    impacts: list[str] | None = None,
    start=None,
    end=None,
    warmup=None,
    allow_holdout: bool = False,
    store=None,
) -> pd.DataFrame:
    """Load macro events restricted to a split, in broker time.

    scopes/kinds/impacts narrow the universe (a strategy should declare the
    smallest set it actually needs — see Strategy.macro_scopes). start/end
    narrow the window further but may never widen it past the split.

    warmup (a pandas-parseable duration) extends the window BACKWARD past the
    effective start, exactly as in load_candles — same helper, so the two can
    never disagree about how far back a run reaches. It matters here for the
    same reason it matters for indicators: without it `ctx.macro(n=1)` returns
    nothing at a split's opening bars, and positioning.py's week-over-week
    deltas are NaN on the first row, so a macro-aware strategy is blind over a
    stretch it is still being scored on. It extends the release-time filter,
    not the event-time one — a split boundary is a KNOWLEDGE boundary.

    Rows are sorted by release_time, which is the order the engine reveals them.
    """
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}; expected one of {MODES}")
    if mode == "holdout" and not allow_holdout:
        raise HoldoutAccessError(
            "Refusing to load holdout macro data. This is the final, untouched "
            "test set — pass allow_holdout=True (runner: --allow-holdout) only "
            "when you truly mean it."
        )

    store = store or MACRO_STORE
    if not store.exists():
        raise MacroStoreMissing(
            f"No macro store at {store}. Put an MT5 calendar export (*.tsv) in "
            "data/macro/raw/ and run `python -m btlab.macro.importer`."
        )

    df = pd.read_parquet(store)
    missing = set(CANONICAL_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"macro store is missing columns {sorted(missing)} — re-import it")

    tz = broker_timezone()
    out = pd.DataFrame({
        "event_time": to_broker_time(df["event_ts_utc"], tz),
        "release_time": to_broker_time(df["release_ts_utc"], tz),
    })
    for col in ("source", "kind", "scope", "key", "country", "impact",
                "actual", "forecast", "previous", "payload"):
        out[col] = df[col].to_numpy()

    if scopes:
        out = out[out["scope"].isin(scopes)]
    if kinds:
        out = out[out["kind"].isin(kinds)]
    if impacts:
        # IMPACT IS A CALENDAR CONCEPT, so it may only filter calendar rows.
        # Positioning data carries no impact rating — every COT row has a null
        # impact — so an unconditional isin() drops all of it. A strategy asking
        # for `impacts=["high"], kinds=["calendar", "cot"]` would then receive
        # zero positioning rows while believing it had declared them, which is
        # the silent-empty failure the whole declaration mechanism exists to
        # prevent. Non-calendar kinds pass the impact filter untouched.
        #
        # Calendar rows with a null impact still fail this filter, which is
        # correct: an unrated release genuinely does not satisfy "high".
        out = out[(out["kind"] != "calendar") | out["impact"].isin(impacts)]

    lo, hi = (None, None) if mode == "display" else get_splits()[mode]

    start = pd.Timestamp(start) if start is not None else None
    end = pd.Timestamp(end) if end is not None else None

    # a request reaching outside the split fails loudly rather than clamping
    if start is not None and lo is not None and start < lo:
        raise SplitBoundsError(f"requested start {start} is before {mode} split start {lo}")
    if end is not None and hi is not None and end > hi:
        raise SplitBoundsError(f"requested end {end} is after {mode} split end {hi}")

    lo = start if start is not None else lo
    hi = end if end is not None else hi
    lo = apply_warmup(lo, warmup, mode)

    # release_time, not event_time — see the module docstring
    if lo is not None:
        out = out[out["release_time"] >= lo]
    if hi is not None:
        out = out[out["release_time"] < hi]

    return out[MACRO_COLUMNS].sort_values("release_time").reset_index(drop=True)


__all__ = [
    "load_macro",
    "get_macro_config",
    "broker_timezone",
    "to_broker_time",
    "MacroStoreMissing",
    "HoldoutAccessError",
    "SplitBoundsError",
    "BACKTEST_MODES",
    "MACRO_COLUMNS",
]
