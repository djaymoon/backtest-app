"""released() and upcoming() must partition the macro universe exactly.

released() uses a strict `<` against the clock and upcoming() an inclusive `>=`,
so every event belongs to exactly one of the two views at every bar. If that
ever drifts, an event either becomes invisible at some bar (a silent data hole)
or visible twice (double-counted by a strategy that reads both).
"""

import numpy as np
import pandas as pd

from btlab.engine.feed import Feed
from btlab.engine.macro_feed import MacroFeed
from btlab.macro.loader import MACRO_COLUMNS


def _candles(times):
    n = len(times)
    return pd.DataFrame({
        "time": pd.to_datetime(times), "open": np.full(n, 100.0),
        "high": np.full(n, 101.0), "low": np.full(n, 99.0),
        "close": np.full(n, 100.0), "tick_volume": 1, "real_volume": 0, "spread": 0,
    })


def _events(stamps):
    df = pd.DataFrame({"release_time": pd.to_datetime(stamps),
                       "event_time": pd.to_datetime(stamps)})
    df["scope"] = "USD"
    df["key"] = [f"e{i}" for i in range(len(df))]
    df["impact"] = "high"
    df["actual"] = 1.0
    df["source"] = "mt5_calendar"
    df["kind"] = "calendar"
    df["country"] = "US"
    df["forecast"] = 1.0
    df["previous"] = 1.0
    df["payload"] = "{}"
    return df[MACRO_COLUMNS]


def test_every_event_is_in_exactly_one_view_at_every_bar() -> None:
    feed = Feed({"D1": _candles(["2020-01-01", "2020-01-02", "2020-01-03"])}, entry_tf="D1")
    # includes events landing exactly on candle closes (00:00), the tricky case
    events = _events([
        "2020-01-01 00:00", "2020-01-01 12:00", "2020-01-02 00:00",
        "2020-01-02 12:00", "2020-01-03 00:00", "2020-01-04 00:00",
    ])
    mf = MacroFeed(events, feed)

    horizon = pd.Timedelta(days=365)
    for i in range(len(feed)):
        released = set(mf.released(i)["key"])
        upcoming = set(mf.upcoming(i, horizon)["key"])
        assert not (released & upcoming), f"bar {i}: event visible in both views"
        assert released | upcoming == set(events["key"]), f"bar {i}: event lost"
