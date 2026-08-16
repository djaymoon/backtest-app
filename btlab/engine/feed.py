"""Multi-timeframe feed with a hard closed-candle guarantee.

The event loop steps on the entry timeframe. At entry candle i the clock is
that candle's CLOSE time; a candle of ANY timeframe is visible iff its own
close time is <= the clock. A higher-timeframe candle therefore appears only
after it has fully closed — never mid-formation. This is an engine invariant
(tested in tests/test_feed.py), not a strategy responsibility.

`tradable_from` is the second half of the warmup mechanism (see
btlab/data/loader.py). When a run loads history from before its split's left
edge, those bars must be VISIBLE — that is the whole point, indicators need them
— but must never carry a trade. So warmup shows up here as a starting INDEX for
the event loop, not as a filter on `visible()`.
"""

import numpy as np
import pandas as pd

from btlab.timeframes import bar_duration


class Feed:
    def __init__(
        self,
        frames: dict[str, pd.DataFrame],
        entry_tf: str,
        tradable_from: pd.Timestamp | None = None,
    ):
        """frames: canonical candle DataFrames keyed by timeframe.

        tradable_from: first entry-candle OPEN time the engine may trade on.
        Entry candles before it are warmup — fully visible to the strategy,
        never stepped on. None (the default) means trade from the first candle.
        """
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

        # First tradable index. side="left" so a candle opening exactly ON the
        # boundary is tradable — split starts are inclusive everywhere else.
        self.tradable_from = pd.Timestamp(tradable_from) if tradable_from is not None else None
        if self.tradable_from is None:
            self.start_index = 0
        else:
            entry_opens = frames[entry_tf]["time"].to_numpy()
            self.start_index = int(
                np.searchsorted(entry_opens, np.datetime64(self.tradable_from), side="left")
            )
            if self.start_index >= len(entry_opens):
                # Warmup swallowed the whole window. Left alone this produces a
                # run with zero bars, zero trades and a clean exit — a result
                # indistinguishable from "the strategy never fired".
                raise ValueError(
                    f"tradable_from {self.tradable_from} is at or after the last "
                    f"{entry_tf} candle ({pd.Timestamp(entry_opens[-1])}): no bar is "
                    "tradable. Check the warmup/start window."
                )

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
