"""The canonical macro record — one shape, every source.

Every macro row carries TWO timestamps, and the distinction between them is the
whole point of this layer:

    event_ts_utc    what the number REFERS TO   (the week the COT report covers,
                                                 the month the CPI print measures)
    release_ts_utc  when it BECAME PUBLIC       (when a strategy could first
                                                 legally have known it)

release_ts_utc >= event_ts_utc always, and the gap between them is exactly where
look-ahead bias lives. For a scheduled calendar print the two are the same
instant. For CFTC COT they are four days apart: the report is dated Tuesday and
released the following Friday at 15:30 ET. A backtest that keys off event_ts
therefore trades Tuesday on numbers nobody had until Friday.

This module only DEFINES the record. Enforcement lives downstream:
btlab.macro.loader filters splits on release time, and btlab.engine.macro_feed
refuses to show a strategy anything not yet released as of the current candle.

Timestamps here are tz-aware UTC. They are converted to tz-naive broker time
exactly once, in the loader, at the boundary where macro meets candles.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from datetime import datetime
from typing import Any, Optional

import pandas as pd

# Impact vocabulary, weakest to strongest. Providers normalize into this.
IMPACT_LEVELS = ("low", "medium", "high", "holiday")

# Canonical column order of data/macro/events.parquet.
CANONICAL_COLUMNS = [
    "source",          # "mt5_calendar" | "cftc_cot"
    "kind",            # "calendar" | "cot"
    "scope",           # currency or contract: "USD", "EUR", "XAU", "WTI"
    "key",             # event name / contract name
    "country",         # ISO-ish country code; "" when not applicable
    "event_ts_utc",
    "release_ts_utc",
    "impact",
    "actual",
    "forecast",
    "previous",
    "payload",         # json string: everything source-specific
]

# Dedup identity for the store. `country` is a first-class column rather than a
# payload field precisely because it belongs here: `scope` is the CURRENCY, so
# every Eurozone member shares "EUR". Without country in the key, a German and a
# French release with the same name at the same instant collapse into one row and
# the loss is invisible. `source` is included so two providers describing the
# same event are kept side by side rather than one silently overwriting the other.
DEDUP_KEYS = ["source", "scope", "key", "country", "event_ts_utc"]


@dataclass
class MacroEvent:
    source: str
    kind: str
    scope: str
    key: str
    event_ts_utc: datetime
    release_ts_utc: datetime
    country: str = ""
    impact: Optional[str] = None
    actual: Optional[float] = None
    forecast: Optional[float] = None
    previous: Optional[float] = None
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.release_ts_utc < self.event_ts_utc:
            raise ValueError(
                f"release_ts_utc ({self.release_ts_utc}) precedes event_ts_utc "
                f"({self.event_ts_utc}) for {self.source}/{self.key} — a number "
                "cannot be published before the period it describes."
            )
        if self.impact is not None and self.impact not in IMPACT_LEVELS:
            raise ValueError(
                f"unknown impact {self.impact!r} for {self.source}/{self.key}; "
                f"providers must normalize into {IMPACT_LEVELS}"
            )

    def to_row(self) -> dict:
        """Flatten to a parquet-friendly dict (payload becomes a json string)."""
        row = asdict(self)
        row["payload"] = json.dumps(row["payload"], default=str)
        return row


def empty_frame() -> pd.DataFrame:
    """A correctly-typed zero-row frame — so 'no events' behaves like 'events'."""
    df = pd.DataFrame({c: pd.Series(dtype="object") for c in CANONICAL_COLUMNS})
    for col in ("event_ts_utc", "release_ts_utc"):
        df[col] = pd.Series(dtype="datetime64[ns, UTC]")
    for col in ("actual", "forecast", "previous"):
        df[col] = pd.Series(dtype="float64")
    return df


def to_frame(events: list[MacroEvent]) -> pd.DataFrame:
    """Canonical DataFrame from a list of MacroEvents, sorted by release time."""
    if not events:
        return empty_frame()
    df = pd.DataFrame([e.to_row() for e in events])[CANONICAL_COLUMNS]
    for col in ("event_ts_utc", "release_ts_utc"):
        df[col] = pd.to_datetime(df[col], utc=True)
    for col in ("actual", "forecast", "previous"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.sort_values("release_ts_utc").reset_index(drop=True)


def parse_number(x: Any) -> Optional[float]:
    """Parse a calendar figure: '3.2%', '-1.5K', '250,000', '', '-'.

    Note the suffix scaling: 'K'/'M'/'B'/'T' multiply, but '%' does NOT divide —
    a CPI print of '3.2%' is stored as 3.2, not 0.032. Percentages stay in the
    units the calendar quotes them in, so a stored value always reads the same
    as the number you would see on the calendar page.
    """
    if x is None:
        return None
    s = str(x).strip().replace(",", "")
    if s in ("", "-"):
        return None
    mult = 1.0
    if s[-1] in "KMBT%":
        mult = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12, "%": 1.0}[s[-1]]
        s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None
