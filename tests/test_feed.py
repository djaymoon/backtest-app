"""The closed-candle guarantee — the single most important engine invariant.

A higher-timeframe candle must never be visible to a strategy before its own
close time. This is where home-built engines classically leak the future.
"""

import pandas as pd
import pytest

from btlab.engine.feed import Feed


def frame(times, price=100.0):
    return pd.DataFrame(
        {
            "time": pd.to_datetime(times),
            "open": price,
            "high": price + 1,
            "low": price - 1,
            "close": price,
            "tick_volume": 1,
            "real_volume": 0,
            "spread": 0,
        }
    )


@pytest.fixture
def feed():
    m15 = frame(["2024-01-02 10:00", "2024-01-02 10:15", "2024-01-02 10:30", "2024-01-02 10:45"])
    h1 = frame(["2024-01-02 09:00", "2024-01-02 10:00"])
    return Feed({"M15": m15, "H1": h1}, entry_tf="M15")


class TestClosedCandleGuarantee:
    def test_forming_h1_candle_is_invisible(self, feed):
        # entry candle 10:30 closes at 10:45; the 10:00 H1 candle closes at 11:00
        # -> only the 09:00 H1 candle may be visible
        visible = feed.visible("H1", 2)
        assert len(visible) == 1
        assert visible["time"].iloc[-1] == pd.Timestamp("2024-01-02 09:00")

    def test_h1_candle_appears_exactly_at_its_close(self, feed):
        # entry candle 10:45 closes at 11:00 == close of the 10:00 H1 candle
        visible = feed.visible("H1", 3)
        assert len(visible) == 2
        assert visible["time"].iloc[-1] == pd.Timestamp("2024-01-02 10:00")

    def test_every_visible_bar_is_closed_at_every_step(self, feed):
        # exhaustive: at every entry step, every visible H1 bar has closed
        for i in range(len(feed)):
            clock = feed.clock(i)
            visible = feed.visible("H1", i)
            closes = visible["time"] + pd.Timedelta(hours=1)
            assert (closes <= clock).all(), f"unclosed H1 bar visible at step {i}"

    def test_entry_tf_includes_current_closed_bar(self, feed):
        for i in range(len(feed)):
            assert len(feed.visible("M15", i)) == i + 1

    def test_unloaded_timeframe_raises(self, feed):
        with pytest.raises(KeyError):
            feed.visible("H4", 0)

    def test_missing_entry_tf_rejected(self):
        with pytest.raises(ValueError):
            Feed({"H1": frame(["2024-01-02 09:00"])}, entry_tf="M15")


class TestTradableFrom:
    """The engine-side half of warmup (see btlab/data/loader.py). Bars before
    the boundary must be VISIBLE — indicators need them — but never stepped on.
    """

    def days(self):
        return frame(pd.date_range("2024-01-01", periods=10, freq="D"))

    def test_default_trades_from_the_first_bar(self):
        feed = Feed({"D1": self.days()}, entry_tf="D1")
        assert feed.start_index == 0
        assert feed.tradable_from is None

    def test_start_index_lands_on_the_boundary_bar(self):
        feed = Feed({"D1": self.days()}, entry_tf="D1", tradable_from="2024-01-04")
        # side="left": a bar opening exactly ON the boundary is tradable, which
        # matches the inclusive `start` used everywhere else.
        assert feed.start_index == 3
        assert feed.entry_bar(feed.start_index)["time"] == pd.Timestamp("2024-01-04")

    def test_boundary_between_bars_takes_the_next_one(self):
        feed = Feed({"D1": self.days()}, entry_tf="D1", tradable_from="2024-01-04 12:00")
        assert feed.entry_bar(feed.start_index)["time"] == pd.Timestamp("2024-01-05")

    def test_warmup_bars_stay_visible(self):
        feed = Feed({"D1": self.days()}, entry_tf="D1", tradable_from="2024-01-04")
        # at the first tradable step the strategy still sees all four bars —
        # that is the entire point of loading them.
        visible = feed.visible("D1", feed.start_index)
        assert len(visible) == 4
        assert visible["time"].iloc[0] == pd.Timestamp("2024-01-01")

    def test_boundary_past_the_last_bar_raises(self):
        # A silently empty run reads exactly like "the strategy never fired".
        with pytest.raises(ValueError, match="no bar is tradable"):
            Feed({"D1": self.days()}, entry_tf="D1", tradable_from="2025-01-01")
