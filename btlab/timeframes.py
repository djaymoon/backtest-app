"""Canonical timeframe names and durations.

MT5 export filenames use names like M15, H1, Daily, Weekly; we normalize to
the canonical MT5 codes below. Durations are *nominal* bar lengths used for
gap checking and close-time computation (a D1 bar dated 2024-01-15 is closed
once the clock reaches 2024-01-16 00:00 broker time).

D1NY is a SECOND daily timeframe, binned 17:00->17:00 America/New_York
(DST-aware) rather than midnight-to-midnight. It is a sibling of D1, never a
replacement: D1 keeps its exact current meaning and its store is untouched.
Its nominal duration is 24h like D1 — every bin really is exactly 24 hours,
because US clocks change at 02:00 local on a Sunday while the trading week
opens 17:00 local the same day, so the transition always precedes the open
and no trading week is ever split by one. See btlab/data/session_store.py.

The code names the ANCHOR semantically rather than by an hour, because the
UTC hour is not fixed: 22:00 UTC under EST, 21:00 UTC under EDT. It is
filename-safe and lands permanently in filenames, run rows and .meta.json.
"""

from datetime import timedelta

# canonical name -> nominal bar duration
TIMEFRAMES: dict[str, timedelta] = {
    "M1": timedelta(minutes=1),
    "M5": timedelta(minutes=5),
    "M15": timedelta(minutes=15),
    "M30": timedelta(minutes=30),
    "H1": timedelta(hours=1),
    "H4": timedelta(hours=4),
    "D1": timedelta(days=1),
    "D1NY": timedelta(days=1),
    "W1": timedelta(weeks=1),
}

# spellings seen in MT5 export filenames -> canonical
_ALIASES = {
    "DAILY": "D1",
    "WEEKLY": "W1",
    "M1": "M1",
    "M5": "M5",
    "M15": "M15",
    "M30": "M30",
    "H1": "H1",
    "H4": "H4",
    "D1": "D1",
    "D1NY": "D1NY",
    "W1": "W1",
}


def normalize_timeframe(name: str) -> str:
    """Map an MT5 filename timeframe spelling to its canonical code."""
    key = name.strip().upper()
    if key not in _ALIASES:
        raise ValueError(f"Unknown timeframe {name!r}; known: {sorted(set(_ALIASES))}")
    return _ALIASES[key]


def bar_duration(tf: str) -> timedelta:
    return TIMEFRAMES[normalize_timeframe(tf)]


def sort_key(tf: str) -> timedelta:
    """Sort timeframes smallest to largest."""
    return bar_duration(tf)
