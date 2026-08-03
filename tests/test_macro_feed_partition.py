"""released() and upcoming() must partition the macro universe exactly.

Both views cut the SAME release_time ordering at the same cursor — released()
with a strict `<` against the clock, upcoming() from there forward — so every
event belongs to exactly one of the two at every bar. If that ever drifts, an
event either becomes invisible at some bar (a silent data hole) or visible twice
(double-counted by a strategy that reads both).

The partition is only interesting for events whose event_time and release_time
DIFFER, which is the whole reason the layer carries two timestamps. When the
forward view was indexed on event_time it looked correct against calendar rows
(where the two are equal) and silently dropped every COT report into the gap
between the Tuesday it is dated and the Friday it is published.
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


def _events(stamps, event_stamps=None):
    df = pd.DataFrame({"release_time": pd.to_datetime(stamps),
                       "event_time": pd.to_datetime(event_stamps or stamps)})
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


def test_lagged_releases_do_not_fall_between_the_two_views() -> None:
    """REGRESSION. COT is dated Tuesday and published the following Friday. The
    forward view used to be indexed on event_time, so between those two instants
    a report was neither released (its Friday had not arrived) nor upcoming (its
    Tuesday had passed) — invisible in both views for three whole days."""
    days = pd.date_range("2020-01-06", periods=10, freq="D")  # Mon .. Wed
    feed = Feed({"D1": _candles(days)}, entry_tf="D1")
    events = _events(
        # published Friday 20:30, dated the Tuesday before — the real COT shape
        ["2020-01-10 20:30", "2020-01-17 20:30"],
        event_stamps=["2020-01-07 00:00", "2020-01-14 00:00"],
    )
    mf = MacroFeed(events, feed)

    horizon = pd.Timedelta(days=365)
    for i in range(len(feed)):
        released = set(mf.released(i)["key"])
        upcoming = set(mf.upcoming(i, horizon)["key"])
        assert not (released & upcoming), f"bar {i}: event visible in both views"
        assert released | upcoming == set(events["key"]), f"bar {i}: event lost"


def test_a_lagged_release_is_upcoming_until_it_is_published() -> None:
    """The blackout question, stated directly: a Friday-published report must be
    'ahead' on the Wednesday in between, not four days in the past."""
    days = pd.date_range("2020-01-06", periods=10, freq="D")
    feed = Feed({"D1": _candles(days)}, entry_tf="D1")
    events = _events(["2020-01-10 20:30"], event_stamps=["2020-01-07 00:00"])
    mf = MacroFeed(events, feed)

    wednesday = list(feed.entry_closes).index(pd.Timestamp("2020-01-09").to_datetime64())
    assert len(mf.upcoming(wednesday, pd.Timedelta(days=2))) == 1
    assert mf.next_release(wednesday) == pd.Timestamp("2020-01-10 20:30")
    assert mf.released(wednesday).empty
