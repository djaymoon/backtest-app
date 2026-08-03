"""Macro events with a hard release-time guarantee.

The counterpart to Feed. Where Feed guarantees a strategy never sees an unclosed
candle, MacroFeed guarantees it never sees an unreleased number. Both work the
same way — one searchsorted over a sorted time array, computed once — so the
guarantee costs nothing per bar and cannot be forgotten by a strategy author.

Two distinct questions a strategy may ask, and only two:

    released(i)   what has ALREADY BEEN PUBLISHED as of entry candle i's close.
                  Full rows, actual values included.

    upcoming(i)   what is SCHEDULED TO BE PUBLISHED ahead of entry candle i's
                  close. The schedule is genuinely public in advance — everyone
                  knows NFP lands at 13:30 on Friday — so this is not
                  look-ahead. But the NUMBER is not public, so `actual` is
                  masked to NaN on every row this returns. That masking is the
                  entire safety property of this method: without it, "avoid
                  trading into NFP" quietly becomes "trade on NFP before it
                  prints".

`forecast` and `previous` are NOT masked on upcoming events: consensus forecasts
are published ahead of the release and the previous print is history. Only
`actual` is unknowable in advance.

BOTH VIEWS ARE INDEXED ON release_time, NEVER event_time
This is the whole reason the layer carries two timestamps, and the forward view
needs it just as much as the backward one. A calendar release has
event_time == release_time, so for that source the choice is invisible — which
is exactly how indexing the schedule on event_time survived. COT does not: a
report is DATED Tuesday 00:00 and PUBLISHED the following Friday 15:30 ET. Ask
"what prints in the next 4 hours?" against event_time and you are told about
Monday evening, four days after the only instant that matters and three days
before the number actually hits the tape. A GBP-declaring strategy with a news
blackout would then sit out Monday 20:00-24:00 every week and trade straight
through the real Friday release, forever, with nothing raising.

Indexing both views on release_time also makes the partition structural rather
than a coincidence of two comparison operators: released(i) is the rows before
the release cursor, upcoming(i) the rows from that same cursor forward. No row
can fall in the gap between them, whatever the source's event/release lag.
`event_time` stays on every returned row, so a strategy can still read WHICH
period a figure describes — it just cannot be used to decide when it was known.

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

        # ONE ordering, by release_time, serving both directions. `side="left"`
        # gives, for each candle, the count of events strictly before the clock
        # (see docstring) — which is simultaneously the end of the released view
        # and the start of the upcoming one, so the two partition the universe
        # by construction rather than by two operators agreeing.
        self._by_release = events.sort_values("release_time").reset_index(drop=True)
        self._release_times = self._by_release["release_time"].to_numpy()
        self._released_counts = np.searchsorted(
            self._release_times, self._entry_closes, side="left"
        )

        # released() is called once or twice per bar for the whole run, so the
        # filter must not cost O(events) each time. For a given filter we cache
        # the sorted row positions matching it; a second searchsorted then turns
        # "the released rows matching this filter" into a slice of that array.
        #
        # We cache the matching SUB-FRAME alongside those positions, so that
        # released() can hand back `view.iloc[lo:k]` rather than rebuilding a
        # frame with .take() on every call. take() copies k rows, and k grows
        # monotonically through a run, so the old form was quadratic in
        # bars x events: 5.7ms per bar at k~15k, which is ~5 hours over a 3.2M-bar
        # M1 split and invisible at the 3.8k bars of D1 this was first written
        # against. The iloc slice is flat in k (~75us) because it does not copy.
        # This mirrors Feed.visible(), which slices its cached frame the same way.
        #
        # upcoming() and next_release() answer from this same cache: with one
        # ordering there is one set of positions to maintain, and the forward
        # window is a rank slice of the same frame instead of a per-call
        # boolean filter over the whole forward tail.
        self._view_cache: dict[tuple, tuple[pd.DataFrame, np.ndarray]] = {}

    def __len__(self) -> int:
        return len(self._by_release)

    # --- the two questions ---------------------------------------------------

    def released(self, i: int, *, scope=None, impact=None, kind=None,
                 n: int | None = None) -> pd.DataFrame:
        """Events already public as of entry candle i's close, oldest first.

        The returned frame is a slice of a cached frame, exactly as
        Feed.visible() is — read it, do not mutate it.
        """
        count = int(self._released_counts[i])
        view, positions = self._view(scope, impact, kind)
        # positions is sorted, so this is the number of matching rows that are
        # also released — no scan over the prefix
        k = int(np.searchsorted(positions, count, side="left"))
        # view's rows are positions' rows in the same order, so slicing view by
        # rank is identical to taking positions[lo:k] out of _by_release
        lo = 0 if n is None else max(0, k - n)
        return view.iloc[lo:k]

    def upcoming(self, i: int, within: pd.Timedelta, *, scope=None, impact=None,
                 kind=None) -> pd.DataFrame:
        """Events due to be PUBLISHED in [clock, clock + within]. `actual` is masked.

        Use for release-avoidance filters: "is a high-impact USD print due in
        the next 4 hours?" — a question answerable in advance in real trading.
        The window is measured on release_time, because publication is the
        instant a strategy is trying to stay out of the way of; for COT that is
        the Friday, not the Tuesday the report is dated (see module docstring).

        The window is inclusive at the clock, which dovetails exactly with
        released()'s strict <: an event releasing precisely on the clock is not
        yet released but IS upcoming. Both views cut the same release_time
        ordering at the same cursor, so they partition every event with neither
        a gap nor a double count.

        `kind` narrows within the universe the strategy declared; the universe
        itself was already narrowed by `macro_kinds` at load time (runner.py),
        so a strategy that declared kinds=["calendar"] can never see COT here.
        """
        count = int(self._released_counts[i])
        # np.searchsorted needs a datetime64, not a pandas Timestamp — handed a
        # Timestamp it falls back to an object-array compare and raises.
        horizon = np.datetime64(self._clock_of(i) + pd.Timedelta(within))
        hi = int(np.searchsorted(self._release_times, horizon, side="right"))

        view, positions = self._view(scope, impact, kind)
        # positions is sorted and indexes _by_release, so converting the two
        # absolute bounds into ranks turns the window into a slice of the
        # cached frame — no filter pass over the forward tail per bar.
        lo_rank = int(np.searchsorted(positions, count, side="left"))
        hi_rank = int(np.searchsorted(positions, hi, side="left"))
        window = view.iloc[lo_rank:hi_rank]
        if window.empty:
            return window
        # the schedule is public; the number is not
        masked = window.copy()
        masked["actual"] = np.nan
        return masked

    def next_release(self, i: int, *, scope=None, impact=None, kind=None):
        """Release time of the next scheduled event, or None.

        Answers from the same per-filter cache as released()/upcoming(), not
        once per bar: the naive form re-filters the whole forward tail on every
        call, which is O(events) per bar and so the same quadratic released()
        used to carry — worse here, since the tail is longest at the start of
        a run.
        """
        count = int(self._released_counts[i])
        _, positions = self._view(scope, impact, kind)
        # positions index into _by_release (release-time order) and are sorted,
        # so the first one at or past the release cursor is the next one due
        j = int(np.searchsorted(positions, count, side="left"))
        if j >= len(positions):
            return None
        return pd.Timestamp(self._release_times[positions[j]])

    # --- internals -----------------------------------------------------------

    def _clock_of(self, i: int) -> pd.Timestamp:
        """Close time of entry candle i — 'now', same clock the Feed uses."""
        return pd.Timestamp(self._entry_closes[i])

    def _view(self, scope, impact, kind) -> tuple[pd.DataFrame, np.ndarray]:
        """The _by_release rows matching a filter, plus their sorted positions.

        Both are built once per distinct filter and reused for the rest of the
        run — the positions to locate the release boundary, the frame so that
        returning rows costs a slice rather than a copy. Backward and forward
        views share this, since both read the same release_time ordering.
        """
        key = (_key_of(scope), _key_of(impact), _key_of(kind))
        cached = self._view_cache.get(key)
        if cached is None:
            frame = self._by_release
            mask = np.ones(len(frame), dtype=bool)
            if scope is not None:
                mask &= frame["scope"].isin(_as_list(scope)).to_numpy()
            if impact is not None:
                # IMPACT IS A CALENDAR CONCEPT, so it may only filter calendar
                # rows — the same rule, and the same expression, as
                # btlab/macro/loader.py's impacts filter (see the long comment
                # there). Positioning carries no impact rating, so an
                # unconditional isin() drops 100% of COT: a strategy declaring
                # macro_impacts=["high"] would load its COT rows correctly and
                # then lose every one of them the moment it called
                # ctx.macro(impact="high"). Both layers filter, so both need it.
                mask &= (
                    (frame["kind"] != "calendar") | frame["impact"].isin(_as_list(impact))
                ).to_numpy()
            if kind is not None:
                mask &= frame["kind"].isin(_as_list(kind)).to_numpy()
            positions = np.flatnonzero(mask)
            cached = (frame.take(positions), positions)
            self._view_cache[key] = cached
        return cached


def _as_list(value) -> list:
    return [value] if isinstance(value, str) else list(value)


def _key_of(value) -> tuple | None:
    """Hashable, order-insensitive cache key for a filter argument."""
    return None if value is None else tuple(sorted(_as_list(value)))
