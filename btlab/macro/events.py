"""The canonical macro record — one shape, every source.

Every macro row carries TWO timestamps, and the distinction between them is the
whole point of this layer:

    event_ts_utc    what the number REFERS TO   (the week the COT report covers,
                                                 the month the CPI print measures)
    release_ts_utc  when it BECAME PUBLIC       (when a strategy could first
                                                 legally have known it)

The gap between them is exactly where look-ahead bias lives. For CFTC COT they
are four days apart: the report is dated Tuesday and released the following
Friday at 15:30 ET. A backtest that keys off event_ts therefore trades Tuesday
on numbers nobody had until Friday. For the calendar the gap is whatever
separates a reference period from its publication — usually weeks.

release_ts_utc is USUALLY >= event_ts_utc, but not always: a FORECAST describes
a period that has not happened yet. Japan's "Industrial Production Forecast
2-month Ahead", Germany's GfK Consumer Climate (published late month for the
following month), Norges Bank's announced FX purchases for the coming month —
all legitimately carry an event_ts after their release_ts. 647 rows across six
series in the 2026-08 export, max lead 14 days.

That does NOT weaken the look-ahead guarantee, because nothing gates on
event_ts: the split filter, MacroFeed.released() and macro_ahead() all key on
release time, so a forecast published 30 January becomes visible on 30 January
and not an instant earlier. event_ts answers "which period is this about", and
nothing more. What IS still refused is a lead beyond MAX_FORECAST_LEAD — see
MacroEvent.__post_init__.

This module only DEFINES the record. Enforcement lives downstream:
btlab.macro.loader filters splits on release time, and btlab.engine.macro_feed
refuses to show a strategy anything not yet released as of the current candle.

Timestamps here are tz-aware UTC. They are converted to tz-naive broker time
exactly once, in the loader, at the boundary where macro meets candles.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from datetime import datetime, timedelta
from typing import Any, Optional

import pandas as pd

# Impact vocabulary, weakest to strongest. Providers normalize into this.
IMPACT_LEVELS = ("low", "medium", "high", "holiday")

# How far a figure's reference period may lead its publication before we call it
# a bug rather than a forecast.
#
# One quarter. The observed maximum across 13 years of MT5 calendar data is 14.1
# days (99th percentile 11.7), so this is ~6.5x headroom: a quarterly
# forward-looking indicator — Brazil's BNDES TJLP is set for the upcoming
# quarter — passes comfortably. What it still catches is the failure this check
# exists for: a misread date column, which lands YEARS out rather than weeks.
#
# Deliberately not unbounded. "Event may postdate release" without a limit would
# accept a period in 2087 as cheerfully as one in February. If a genuine annual
# forecast series ever appears, the import stops and somebody looks at it, which
# is the right outcome — a silent acceptance is not.
MAX_FORECAST_LEAD = timedelta(days=92)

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
# A datum is identified by WHAT IT DESCRIBES and WHEN IT WAS PUBLISHED. Both,
# and this key has held only one at a time until now:
#
#   release alone (before `period` existed) could not separate two reference
#   periods published at the same instant — the BEA's Feb+Mar 2019 PCE after
#   the shutdown. 94 rows destroyed per import.
#
#   period alone (the obvious fix) is worse: it cannot separate the FLASH from
#   the FINAL estimate of the same period. Spain's December 2013 HICP is
#   published on 3 January and again on 15 January; Korea's trade balance and
#   Singapore's GDP work the same way. 10,158 reference periods in the 2026-08
#   export carry more than one release, and keying on period alone would have
#   destroyed 10,573 rows — a hundred times the loss it was fixing.
#
# Both together take differing collisions from 10,162 to 4. The dedup contract
# is unchanged: re-importing an export produces identical keys and collapses,
# and a figure revised in place at the same instant still lets the later row
# win. A NEW release stage is genuinely new data and correctly becomes its own
# row rather than overwriting the estimate a strategy could actually have
# traded on at the earlier time.
DEDUP_KEYS = ["source", "scope", "key", "country", "event_ts_utc", "release_ts_utc"]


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
        lead = self.event_ts_utc - self.release_ts_utc
        if lead > MAX_FORECAST_LEAD:
            raise ValueError(
                f"{self.source}/{self.key}: reference period ({self.event_ts_utc}) "
                f"leads publication ({self.release_ts_utc}) by {lead.days} days, "
                f"beyond the {MAX_FORECAST_LEAD.days}-day limit.\n"
                "  A forecast legitimately describes a period that has not "
                "happened yet, which is why a lead is allowed at all — but only "
                "by weeks. A lead of months or years means the period column is "
                "being misread (wrong column, wrong date format), not that the "
                "source published a very long-range forecast."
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
