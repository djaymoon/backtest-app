"""M1 -> higher-timeframe resampling.

These tests pin the three properties the store depends on: bars are labelled by
OPEN time (so `Feed`'s `time + bar_duration` close is right), empty periods
produce no bar at all, and an incomplete final period is dropped.
"""

import pandas as pd
import pytest

from btlab.data.resample import resample_candles
from btlab.timeframes import bar_duration


def m1(times, opens=None, highs=None, lows=None, closes=None, vol=1.0):
    """Build a canonical M1 frame from explicit timestamps."""
    t = pd.to_datetime(list(times))
    n = len(t)
    base = list(range(100, 100 + n)) if opens is None else opens
    return pd.DataFrame(
        {
            "time": t,
            "open": [float(x) for x in base],
            "high": [float(x) + 1 for x in base] if highs is None else highs,
            "low": [float(x) - 1 for x in base] if lows is None else lows,
            "close": [float(x) + 0.5 for x in base] if closes is None else closes,
            "tick_volume": 0,
            "real_volume": vol,
            "spread": 0,
        }
    )


def minutes(start, n):
    return pd.date_range(start, periods=n, freq="1min")


class TestOhlcAggregation:
    def test_h1_from_60_minutes(self):
        df = m1(minutes("2024-03-05 09:00", 120))
        out, dropped = resample_candles(df, "H1")
        assert dropped == 0
        assert len(out) == 2
        first = out.iloc[0]
        assert first["time"] == pd.Timestamp("2024-03-05 09:00")
        assert first["open"] == df["open"].iloc[0]
        assert first["high"] == df["high"].iloc[:60].max()
        assert first["low"] == df["low"].iloc[:60].min()
        assert first["close"] == df["close"].iloc[59]

    def test_volume_sums(self):
        df = m1(minutes("2024-03-05 09:00", 60))
        df["real_volume"] = 2.5
        out, _ = resample_candles(df, "H1")
        assert out["real_volume"].iloc[0] == pytest.approx(60 * 2.5)

    def test_spread_is_the_value_at_the_bar_open_not_the_period_worst(self):
        """The engine fills at the bar's OPEN, so the opening spread is the one
        actually quoted at the moment of the fill. Taking the period max would
        charge every trade the worst spread that occurred anywhere in the bar —
        at D1, the worst spread of the entire day."""
        df = m1(minutes("2024-03-05 09:00", 60))
        df["spread"] = [12] + [400] * 58 + [30]
        out, _ = resample_candles(df, "H1")
        assert out["spread"].iloc[0] == 12

    def test_labels_are_open_times_so_feed_close_math_holds(self):
        # Feed derives close as time + bar_duration; that must land on the next label.
        df = m1(minutes("2024-03-05 00:00", 60 * 24))
        out, _ = resample_candles(df, "H4")
        assert out["time"].iloc[0] == pd.Timestamp("2024-03-05 00:00")
        deltas = out["time"].diff().dropna().unique()
        assert list(deltas) == [pd.Timedelta(bar_duration("H4"))]


class TestGapsAreNeverFilled:
    def test_weekend_produces_no_bars(self):
        # the real shape of a gold weekend: Friday tail, nothing at all on Saturday,
        # Sunday reopening at 22:00 and running to 23:59 (120 minutes, as observed)
        fri = minutes("2024-03-08 20:00", 60)
        sun = minutes("2024-03-10 22:00", 120)
        out, _ = resample_candles(m1(fri.append(sun)), "D1")
        days = set(out["time"].dt.date.astype(str))
        assert "2024-03-09" not in days  # Saturday: no source minutes, no bar
        assert days == {"2024-03-08", "2024-03-10"}

    def test_midweek_hole_produces_no_bar(self):
        a = minutes("2024-03-05 09:00", 60)
        b = minutes("2024-03-05 12:00", 60)  # 10:00 and 11:00 missing entirely
        out, _ = resample_candles(m1(a.append(b)), "H1")
        assert list(out["time"].dt.hour) == [9, 12]
        assert not out[["open", "high", "low", "close"]].isna().any().any()


class TestIncompleteTail:
    def test_partial_final_bar_is_dropped(self):
        # 90 minutes: 09:00 H1 is complete, 10:00 H1 has only 30 minutes
        out, dropped = resample_candles(m1(minutes("2024-03-05 09:00", 90)), "H1")
        assert dropped == 1
        assert list(out["time"].dt.hour) == [9]

    def test_exactly_complete_final_bar_is_kept(self):
        out, dropped = resample_candles(m1(minutes("2024-03-05 09:00", 120)), "H1")
        assert dropped == 0
        assert list(out["time"].dt.hour) == [9, 10]

    def test_single_minute_tail_day_is_dropped(self):
        # the real shape of this export: a lone 00:00 minute on the last day
        full = minutes("2024-03-05 00:00", 60 * 24)
        stub = pd.DatetimeIndex([pd.Timestamp("2024-03-06 00:00")])
        out, dropped = resample_candles(m1(full.append(stub)), "D1")
        assert dropped == 1
        assert list(out["time"]) == [pd.Timestamp("2024-03-05 00:00")]


class TestGridIsAnchoredNotDataRelative:
    def test_h4_bins_start_at_midnight_regardless_of_first_candle(self):
        out, _ = resample_candles(m1(minutes("2024-03-05 09:30", 60 * 12)), "H4")
        assert list(out["time"].dt.hour) == [8, 12, 16]  # 08:00 grid, not 09:30

    def test_w1_bars_land_on_sunday(self):
        out, _ = resample_candles(m1(minutes("2024-03-04 00:00", 60 * 24 * 21)), "W1")
        assert set(out["time"].dt.dayofweek) == {6}

    def test_grid_does_not_shift_when_the_export_starts_earlier(self):
        late = m1(minutes("2024-03-05 09:30", 60 * 8))
        early = m1(minutes("2024-03-05 02:10", 60 * 16))
        a, _ = resample_candles(late, "H4")
        b, _ = resample_candles(early, "H4")
        overlap = set(a["time"]) & set(b["time"])
        assert overlap  # same absolute grid; re-importing a longer file cannot renumber bars


class TestRejections:
    def test_m1_target_is_rejected(self):
        with pytest.raises(ValueError, match="cannot derive"):
            resample_candles(m1(minutes("2024-03-05 09:00", 10)), "M1")

    def test_empty_frame_is_rejected(self):
        with pytest.raises(ValueError, match="empty"):
            resample_candles(m1([]), "H1")
