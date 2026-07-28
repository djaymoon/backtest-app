"""MacroFeed: the engine-side look-ahead guarantee.

Feed guarantees a strategy never sees an unclosed candle; MacroFeed guarantees
it never sees an unreleased number. These tests pin both edges of that boundary
and the masking of `actual` on scheduled-but-unreleased events.
"""

import numpy as np
import pandas as pd
import pytest

from btlab.engine.feed import Feed
from btlab.engine.macro_feed import MacroFeed
from btlab.macro.loader import MACRO_COLUMNS


def _candles(times):
    n = len(times)
    return pd.DataFrame({
        "time": pd.to_datetime(times),
        "open": np.full(n, 100.0), "high": np.full(n, 101.0),
        "low": np.full(n, 99.0), "close": np.full(n, 100.0),
        "tick_volume": 1, "real_volume": 0, "spread": 0,
    })


def _macro(rows):
    """rows: (release_time, event_time, scope, key, impact, actual) tuples."""
    df = pd.DataFrame(rows, columns=["release_time", "event_time", "scope", "key",
                                     "impact", "actual"])
    df["release_time"] = pd.to_datetime(df["release_time"])
    df["event_time"] = pd.to_datetime(df["event_time"])
    df["source"] = "mt5_calendar"
    df["kind"] = "calendar"
    df["country"] = "US"
    df["forecast"] = 1.0
    df["previous"] = 2.0
    df["payload"] = "{}"
    return df[MACRO_COLUMNS]


@pytest.fixture
def feed():
    # D1 candles; candle i closes at times[i] + 1 day
    return Feed({"D1": _candles(["2020-01-01", "2020-01-02", "2020-01-03"])}, entry_tf="D1")


def test_only_already_released_events_are_visible(feed) -> None:
    events = _macro([
        ("2020-01-01 12:00", "2020-01-01 12:00", "USD", "before", "high", 1.0),
        ("2020-01-02 12:00", "2020-01-02 12:00", "USD", "during", "high", 2.0),
        ("2020-01-09 12:00", "2020-01-09 12:00", "USD", "after", "high", 3.0),
    ])
    mf = MacroFeed(events, feed)

    # candle 0 closes 2020-01-02 00:00 -> only the Jan-1 release is public
    assert mf.released(0)["key"].tolist() == ["before"]
    # candle 1 closes 2020-01-03 00:00 -> Jan-2 release now public too
    assert mf.released(1)["key"].tolist() == ["before", "during"]
    # the Jan-9 release is never visible within this run
    assert "after" not in mf.released(2)["key"].tolist()


def test_release_exactly_on_the_clock_is_withheld(feed) -> None:
    """Strictly-before semantics. The engine fills at the NEXT candle's open,
    whose timestamp IS this candle's close — so an event released at exactly
    that instant would be tradeable at the very tick it printed. Resolved
    conservatively: it becomes visible on the following candle instead."""
    events = _macro([("2020-01-02 00:00", "2020-01-02 00:00", "USD", "on the boundary", "high", 1.0)])
    mf = MacroFeed(events, feed)

    assert mf.released(0).empty          # candle 0 closes at exactly 2020-01-02 00:00
    assert len(mf.released(1)) == 1      # public by the next candle


def test_upcoming_masks_the_actual_value(feed) -> None:
    """THE safety property of macro_ahead. The SCHEDULE is public in advance —
    everyone knows when NFP lands — but the NUMBER is not. Without masking,
    'avoid trading into NFP' silently becomes 'trade on NFP before it prints'."""
    events = _macro([("2020-01-03 12:00", "2020-01-03 12:00", "USD", "NFP", "high", 250.0)])
    mf = MacroFeed(events, feed)

    ahead = mf.upcoming(0, pd.Timedelta(days=2))
    assert ahead["key"].tolist() == ["NFP"]
    assert ahead["actual"].isna().all(), "an unreleased actual leaked through"
    # forecast/previous are genuinely public in advance and stay intact
    assert ahead["forecast"].notna().all()
    assert ahead["previous"].notna().all()


def test_upcoming_respects_the_window(feed) -> None:
    events = _macro([
        ("2020-01-02 12:00", "2020-01-02 12:00", "USD", "soon", "high", 1.0),
        ("2020-01-20 12:00", "2020-01-20 12:00", "USD", "far", "high", 2.0),
    ])
    mf = MacroFeed(events, feed)
    assert mf.upcoming(0, pd.Timedelta(days=1))["key"].tolist() == ["soon"]
    assert mf.upcoming(0, pd.Timedelta(days=30))["key"].tolist() == ["soon", "far"]


def test_masking_does_not_corrupt_the_released_view(feed) -> None:
    """upcoming() must not mutate the underlying frame — a later released()
    call has to still return the real number."""
    events = _macro([("2020-01-02 12:00", "2020-01-02 12:00", "USD", "NFP", "high", 250.0)])
    mf = MacroFeed(events, feed)

    assert mf.upcoming(0, pd.Timedelta(days=5))["actual"].isna().all()
    assert mf.released(2)["actual"].tolist() == [250.0]


def test_filters_and_n(feed) -> None:
    events = _macro([
        ("2020-01-01 08:00", "2020-01-01 08:00", "USD", "usd high", "high", 1.0),
        ("2020-01-01 09:00", "2020-01-01 09:00", "USD", "usd low", "low", 2.0),
        ("2020-01-01 10:00", "2020-01-01 10:00", "EUR", "eur high", "high", 3.0),
    ])
    mf = MacroFeed(events, feed)

    assert mf.released(1, scope="USD")["key"].tolist() == ["usd high", "usd low"]
    assert mf.released(1, impact="high")["key"].tolist() == ["usd high", "eur high"]
    assert mf.released(1, scope=["USD", "EUR"], impact="high", n=1)["key"].tolist() == ["eur high"]


def test_next_release(feed) -> None:
    events = _macro([
        ("2020-01-01 08:00", "2020-01-01 08:00", "USD", "past", "high", 1.0),
        ("2020-01-03 08:00", "2020-01-03 08:00", "USD", "next", "high", 2.0),
    ])
    mf = MacroFeed(events, feed)
    assert mf.next_release(0) == pd.Timestamp("2020-01-03 08:00")
    assert mf.next_release(2) is None  # nothing scheduled after the last candle


def test_empty_macro_universe_is_harmless(feed) -> None:
    mf = MacroFeed(_macro([]), feed)
    assert mf.released(0).empty
    assert mf.upcoming(0, pd.Timedelta(days=5)).empty
    assert mf.next_release(0) is None


def test_missing_columns_are_rejected(feed) -> None:
    bad = _macro([("2020-01-01", "2020-01-01", "USD", "x", "high", 1.0)]).drop(columns=["impact"])
    with pytest.raises(ValueError, match="missing columns"):
        MacroFeed(bad, feed)


def test_unsorted_input_is_still_correct(feed) -> None:
    """load_macro sorts, but MacroFeed must not silently depend on its caller."""
    events = _macro([
        ("2020-01-02 12:00", "2020-01-02 12:00", "USD", "second", "high", 2.0),
        ("2020-01-01 12:00", "2020-01-01 12:00", "USD", "first", "high", 1.0),
    ])
    mf = MacroFeed(events, feed)
    assert mf.released(0)["key"].tolist() == ["first"]
    assert mf.released(1)["key"].tolist() == ["first", "second"]
