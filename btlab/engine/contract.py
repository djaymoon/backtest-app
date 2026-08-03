"""The strategy contract.

A strategy is a class that declares its feeds and parameters and implements
one method: on_bar(ctx). It emits signals; the ENGINE owns fills, costs and
position tracking. Strategies never see an unclosed candle and never touch
raw data files.
"""

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd


@dataclass
class EntrySignal:
    """Emitted on a closed candle; the broker fills at the NEXT candle's open."""

    direction: int  # +1 long, -1 short
    sl: float  # stop-loss price (required — no stop, no trade)
    tp: Optional[float] = None  # take-profit price
    size: float = 1.0  # lots
    note: str = ""  # free text shown in the trade inspector
    overlays: dict = field(default_factory=dict)  # concept objects for the inspector
    # e.g. overlays={"fvg": {...bounds/times...}} — recorded on the trade, drawn later

    def __post_init__(self):
        if self.direction not in (1, -1):
            raise ValueError("direction must be +1 (long) or -1 (short)")
        if self.sl is None:
            raise ValueError("EntrySignal requires a stop-loss price")


@dataclass
class ExitSignal:
    """Close the open position at the next candle's open."""

    note: str = ""


class Context:
    """What a strategy is allowed to see on each closed entry-timeframe candle.

    Backed by the multi-timeframe Feed; every frame returned here contains only
    candles whose CLOSE time is <= the close time of the current entry candle.
    """

    def __init__(self, feed, i: int, broker, params: dict, macro=None):
        self._feed = feed
        self.i = i  # index of the current (just-closed) entry-TF candle
        self.time = feed.clock(i)  # close time of that candle
        self._broker = broker
        self._macro = macro  # MacroFeed, or None when the strategy declared no macro
        self.params = params

    def bars(self, timeframe: str | None = None, n: int | None = None) -> pd.DataFrame:
        """Visible candles for a timeframe (default: entry TF). Last n if given."""
        df = self._feed.visible(timeframe or self._feed.entry_tf, self.i)
        return df.iloc[-n:] if n is not None else df

    def macro(self, *, scope=None, impact=None, kind=None, n: int | None = None) -> pd.DataFrame:
        """Macro events ALREADY PUBLISHED as of this candle's close, oldest first.

        Only available to strategies that set `uses_macro = True`; the runner
        loads nothing otherwise, so asking here is an error rather than a silently
        empty frame that would make a broken strategy look merely unprofitable.
        """
        return self._require_macro().released(self.i, scope=scope, impact=impact,
                                              kind=kind, n=n)

    def macro_ahead(self, within, *, scope=None, impact=None, kind=None) -> pd.DataFrame:
        """Events due to be PUBLISHED within the given timedelta of now.

        The schedule is public in advance, so this is not look-ahead — but the
        `actual` column is masked to NaN, because the number is not. Use for
        release-avoidance ("don't open into high-impact USD news").

        The window is measured on release_time, not on the date the figure
        refers to: a COT report is dated Tuesday and published the following
        Friday, and the Friday is what a blackout rule needs to avoid.

        Every kind the strategy declared is in scope here. `macro_kinds` is
        applied when the universe is loaded, so a strategy that declared
        kinds=["calendar"] sees no positioning rows; one that declared no kinds
        gets all of them and should pass `kind="calendar"` if its blackout rule
        is only meant to dodge scheduled economic releases.
        """
        return self._require_macro().upcoming(self.i, within, scope=scope,
                                              impact=impact, kind=kind)

    def _require_macro(self):
        if self._macro is None:
            raise RuntimeError(
                "This strategy asked for macro data but did not declare it. "
                "Set `uses_macro = True` on the Strategy subclass (and narrow "
                "`macro_scopes` / `macro_impacts` to what it actually needs)."
            )
        return self._macro

    @property
    def position(self):
        """The open Position or None."""
        return self._broker.position

    @property
    def equity(self) -> float:
        return self._broker.closed_equity


class Strategy:
    """Base class. Subclasses set the class attributes and implement on_bar."""

    name: str = ""  # unique strategy name (matches its folder under strategies/)
    version: str = "0"  # bump when logic changes — recorded on every run
    timeframes: list[str] = []  # feeds needed; FIRST entry is the entry/clock TF

    # Macro universe. Declared like `timeframes`: the runner loads exactly this
    # and no more, and records it on the run. Keep the sets as narrow as the
    # strategy genuinely needs — a strategy that pulls all 132k calendar events
    # to look at USD prints is both slow and, more importantly, dishonest about
    # what it depends on.
    uses_macro: bool = False
    macro_scopes: list[str] = []  # e.g. ["USD", "XAU"]; empty = every scope
    macro_impacts: list[str] = []  # e.g. ["high"]; empty = every impact level
    macro_kinds: list[str] = []  # e.g. ["calendar"]; empty = every kind

    def __init__(self, params: dict):
        self.params = params

    @property
    def entry_tf(self) -> str:
        return self.timeframes[0]

    def on_bar(self, ctx: Context) -> EntrySignal | ExitSignal | None:
        raise NotImplementedError
