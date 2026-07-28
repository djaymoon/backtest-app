"""Multi-timeframe feed with a hard closed-candle guarantee.

The event loop steps on the entry timeframe. At entry candle i the clock is
that candle's CLOSE time; a candle of ANY timeframe is visible iff its own
close time is <= the clock. A higher-timeframe candle therefore appears only
after it has fully closed — never mid-formation. This is an engine invariant
(tested in tests/test_feed.py), not a strategy responsibility.
"""

import numpy as np
import pandas as pd

from btlab.timeframes import bar_duration


class Feed:
    def __init__(self, frames: dict[str, pd.DataFrame], entry_tf: str):
        """frames: canonical candle DataFrames keyed by timeframe."""
        if entry_tf not in frames:
            raise ValueError(f"entry timeframe {entry_tf!r} missing from frames {list(frames)}")
        self.entry_tf = entry_tf
        self.frames = frames

        # close time of every candle = open time + nominal bar duration
        self._close_times = {
            tf: (df["time"] + bar_duration(tf)).to_numpy() for tf, df in frames.items()
        }
        entry_closes = self._close_times[entry_tf]
        if len(entry_closes) == 0:
            raise ValueError("entry timeframe has no candles")

        # visible[tf][i] = number of tf-candles closed by the time entry candle i closes
        self._visible_counts = {
            tf: np.searchsorted(closes, entry_closes, side="right")
            for tf, closes in self._close_times.items()
        }

    def __len__(self) -> int:
        return len(self.frames[self.entry_tf])

    @property
    def entry_closes(self) -> np.ndarray:
        """Close time of every entry candle — the run's clock, as an array.
        MacroFeed aligns against this to decide what was public when."""
        return self._close_times[self.entry_tf]

    def clock(self, i: int) -> pd.Timestamp:
        """Close time of entry candle i — 'now' for the strategy."""
        return pd.Timestamp(self._close_times[self.entry_tf][i])

    def visible(self, timeframe: str, i: int) -> pd.DataFrame:
        """All candles of `timeframe` that have CLOSED as of entry candle i's close."""
        if timeframe not in self.frames:
            raise KeyError(
                f"timeframe {timeframe!r} not loaded for this run (have {list(self.frames)})"
            )
        return self.frames[timeframe].iloc[: self._visible_counts[timeframe][i]]

    def entry_bar(self, i: int) -> pd.Series:
        return self.frames[self.entry_tf].iloc[i]
