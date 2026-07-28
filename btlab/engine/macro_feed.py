"""Macro events with a hard release-time guarantee.

The counterpart to Feed. Where Feed guarantees a strategy never sees an unclosed
candle, MacroFeed guarantees it never sees an unreleased number. Both work the
same way — one searchsorted over a sorted time array, computed once — so the
guarantee costs nothing per bar and cannot be forgotten by a strategy author.

Two distinct questions a strategy may ask, and only two:

    released(i)   what has ALREADY BEEN PUBLISHED as of entry candle i's close.
                  Full rows, actual values included.

    upcoming(i)   what is SCHEDULED ahead of entry candle i's close. The
                  schedule is genuinely public in advance — everyone knows NFP
                  lands at 13:30 on Friday — so this is not look-ahead. But the
                  NUMBER is not public, so `actual` is masked to NaN on every
                  row this returns. That masking is the entire safety property
                  of this method: without it, "avoid trading into NFP" quietly
                  becomes "trade on NFP before it prints".

`forecast` and `previous` are NOT masked on upcoming events: consensus forecasts
are published ahead of the release and the previous print is history. Only
`actual` is unknowable in advance.

STRICTLY-BEFORE SEMANTICS
An event is treated as released at candle i only if release_time < clock(i),
not <=. The engine fills at the NEXT candle's open, whose timestamp equals
clock(i) — so an event released at exactly clock(i) would otherwise be tradeable
at the very instant it printed, at a price stamped that same instant. Requiring
strict inequality means a strategy always had the number before the bar it
trades on began. Feed uses <= for candles because a candle closing at the clock
is genuinely complete; a release landing exactly on the clock is genuinely a
coin-flip, so it is resolved conservatively.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from btlab.macro.loader import MACRO_COLUMNS


class MacroFeed:
    """Release-time-aware view over a macro event frame, aligned to a Feed."""

    def __init__(self, events: pd.DataFrame, feed):
        """events: a frame from btlab.macro.loader.load_macro (broker time)."""
        missing = set(MACRO_COLUMNS) - set(events.columns)
        if missing:
            raise ValueError(f"macro frame is missing columns {sorted(missing)}")

        self._entry_closes = np.asarray(feed.entry_closes)

        # Released view: sorted by release_time. `side="left"` gives, for each
        # candle, the count of events strictly before the clock (see docstring).
        self._by_release = events.sort_values("release_time").reset_index(drop=True)
        release_times = self._by_release["release_time"].to_numpy()
        self._released_counts = np.searchsorted(release_times, self._entry_closes, side="left")

        # Scheduled view: sorted by event_time, for looking forward.
        self._by_event = events.sort_values("event_time").reset_index(drop=True)
        self._event_times = self._by_event["event_time"].to_numpy()
        self._ahead_starts = np.searchsorted(self._event_times, self._entry_closes, side="left")

        # released() is called once or twice per bar for the whole run, so the
        # filter must not cost O(events) each time. For a given filter we cache
        # the sorted row positions matching it; a second searchsorted then turns
        # "the released rows matching this filter" into a slice of that array.
        self._positions_cache: dict[tuple, np.ndarray] = {}

    def __len__(self) -> int:
        return len(self._by_release)

    # --- the two questions ---------------------------------------------------

    def released(self, i: int, *, scope=None, impact=None, kind=None,
                 n: int | None = None) -> pd.DataFrame:
        """Events already public as of entry candle i's close, oldest first."""
        count = int(self._released_counts[i])
        positions = self._positions(scope, impact, kind)
        # positions is sorted, so this is the number of matching rows that are
        # also released — no scan over the prefix
        k = int(np.searchsorted(positions, count, side="left"))
        selected = positions[:k] if n is None else positions[max(0, k - n):k]
        return self._by_release.take(selected)

    def upcoming(self, i: int, within: pd.Timedelta, *, scope=None, impact=None,
                 kind=None) -> pd.DataFrame:
        """Events SCHEDULED in [clock, clock + within]. `actual` is masked.

        Use for release-avoidance filters: "is a high-impact USD print due in
        the next 4 hours?" — a question answerable in advance in real trading.

        The window is inclusive at the clock, which dovetails exactly with
        released()'s strict <: an event landing precisely on the clock is not
        yet released but IS upcoming. So the two views partition every event
        with neither a gap nor a double count.
        """
        clock = self._clock_of(i)
        lo = int(self._ahead_starts[i])
        # np.searchsorted needs a datetime64, not a pandas Timestamp — handed a
        # Timestamp it falls back to an object-array compare and raises.
        horizon = np.datetime64(clock + pd.Timedelta(within))
        hi = int(np.searchsorted(self._event_times, horizon, side="right"))
        window = self._by_event.iloc[lo:hi]
        window = self._apply_filters(window, scope, impact, kind)
        if window.empty:
            return window
        # the schedule is public; the number is not
        masked = window.copy()
        masked["actual"] = np.nan
        return masked

    def next_release(self, i: int, *, scope=None, impact=None, kind=None):
        """Time of the next scheduled event, or None. Convenience over upcoming()."""
        lo = int(self._ahead_starts[i])
        tail = self._apply_filters(self._by_event.iloc[lo:], scope, impact, kind)
        return None if tail.empty else tail["event_time"].iloc[0]

    # --- internals -----------------------------------------------------------

    def _clock_of(self, i: int) -> pd.Timestamp:
        """Close time of entry candle i — 'now', same clock the Feed uses."""
        return pd.Timestamp(self._entry_closes[i])

    def _positions(self, scope, impact, kind) -> np.ndarray:
        """Sorted row positions in _by_release matching a filter, memoized."""
        key = (_key_of(scope), _key_of(impact), _key_of(kind))
        cached = self._positions_cache.get(key)
        if cached is None:
            frame = self._by_release
            mask = np.ones(len(frame), dtype=bool)
            if scope is not None:
                mask &= frame["scope"].isin(_as_list(scope)).to_numpy()
            if impact is not None:
                mask &= frame["impact"].isin(_as_list(impact)).to_numpy()
            if kind is not None:
                mask &= frame["kind"].isin(_as_list(kind)).to_numpy()
            cached = np.flatnonzero(mask)
            self._positions_cache[key] = cached
        return cached

    @staticmethod
    def _apply_filters(frame: pd.DataFrame, scope, impact, kind) -> pd.DataFrame:
        if scope is not None:
            frame = frame[frame["scope"].isin(_as_list(scope))]
        if impact is not None:
            frame = frame[frame["impact"].isin(_as_list(impact))]
        if kind is not None:
            frame = frame[frame["kind"].isin(_as_list(kind))]
        return frame


def _as_list(value) -> list:
    return [value] if isinstance(value, str) else list(value)


def _key_of(value) -> tuple | None:
    """Hashable, order-insensitive cache key for a filter argument."""
    return None if value is None else tuple(sorted(_as_list(value)))
