"""Canonical timeframe names and durations.

MT5 export filenames use names like M15, H1, Daily, Weekly; we normalize to
the canonical MT5 codes below. Durations are *nominal* bar lengths used for
gap checking and close-time computation (a D1 bar dated 2024-01-15 is closed
once the clock reaches 2024-01-16 00:00 broker time).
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
