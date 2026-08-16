"""The split-aware macro loader.

The headline test here is test_split_filters_on_release_not_event: a split
boundary is a knowledge boundary, so a report dated inside the training window
but published after it must NOT appear in training data.
"""

from datetime import datetime, timezone

import pytest

from btlab.macro.events import MacroEvent
from btlab.macro.loader import load_macro, to_broker_time, MacroStoreMissing
from btlab.data.loader import HoldoutAccessError, SplitBoundsError
from tests.conftest import make_macro_store

UTC = timezone.utc

# sandbox splits: train < 2023-01-01 <= validation < 2025-01-01 <= holdout


def _cal(key, when, scope="USD", impact="high"):
    """A scheduled calendar release: refers-to instant == public instant."""
    return MacroEvent(source="mt5_calendar", kind="calendar", scope=scope, key=key,
                      country="US", event_ts_utc=when, release_ts_utc=when,
                      impact=impact, actual=1.0)


def _cot(key, event_when, release_when, scope="XAU"):
    return MacroEvent(source="cftc_cot", kind="cot", scope=scope, key=key,
                      country="US", event_ts_utc=event_when,
                      release_ts_utc=release_when)


def test_split_filters_on_release_not_event(sandbox) -> None:
    """The COT trap. A report DATED 2022-12-27 (inside train) but RELEASED
    2023-01-06 (after the train boundary) describes the training period, yet
    nobody could act on it until validation. Filtering on event_ts would leak
    ten days of future positioning into training; filtering on release_ts —
    what this loader does — correctly withholds it."""
    make_macro_store(sandbox, [
        _cot("GOLD", datetime(2022, 12, 27, tzinfo=UTC), datetime(2023, 1, 6, 20, 30, tzinfo=UTC)),
        _cot("GOLD", datetime(2022, 12, 6, tzinfo=UTC), datetime(2022, 12, 9, 20, 30, tzinfo=UTC)),
    ])

    train = load_macro("train")
    assert len(train) == 1
    assert train["event_time"].iloc[0] == datetime(2022, 12, 6)

    # the withheld report surfaces in validation, where it was actually public
    validation = load_macro("validation")
    assert len(validation) == 1
    assert validation["event_time"].iloc[0] == datetime(2022, 12, 27)


def test_holdout_refuses_without_explicit_flag(sandbox) -> None:
    make_macro_store(sandbox, [_cal("CPI m/m", datetime(2025, 6, 1, 13, 30, tzinfo=UTC))])
    with pytest.raises(HoldoutAccessError):
        load_macro("holdout")
    assert len(load_macro("holdout", allow_holdout=True)) == 1


def test_requested_range_may_not_widen_the_split(sandbox) -> None:
    """Mirrors load_candles: reaching outside the split fails loudly rather
    than being silently clamped back inside it."""
    make_macro_store(sandbox, [_cal("CPI m/m", datetime(2020, 6, 1, 13, 30, tzinfo=UTC))])
    with pytest.raises(SplitBoundsError):
        load_macro("validation", start="2022-01-01")
    with pytest.raises(SplitBoundsError):
        load_macro("train", end="2024-01-01")


def test_warmup_extends_backward_on_release_time(sandbox) -> None:
    """Macro warmup mirrors the candle loader's, and for the same reason: at a
    split's opening bars `ctx.macro(n=1)` otherwise returns nothing and
    positioning deltas are NaN, so a macro-aware strategy is blind over a
    stretch it is still being scored on.

    It must extend the RELEASE-time filter. The COT row below is dated well
    inside train but published after the boundary, so an event-time warmup
    would drag in a report that was already visible in validation anyway —
    while missing the genuinely-prior release the strategy needs.
    """
    make_macro_store(sandbox, [
        # published 40 days before the validation boundary — what warmup is for
        _cot("GOLD", datetime(2022, 11, 15, tzinfo=UTC), datetime(2022, 11, 22, 20, 30, tzinfo=UTC)),
        # published a year earlier: outside a 90-day warmup, must stay out
        _cot("GOLD", datetime(2021, 11, 15, tzinfo=UTC), datetime(2021, 11, 22, 20, 30, tzinfo=UTC)),
    ])

    assert len(load_macro("validation")) == 0
    warm = load_macro("validation", warmup="90D")
    assert len(warm) == 1
    assert warm["release_time"].iloc[0] == datetime(2022, 11, 22, 20, 30)


def test_warmup_does_not_bypass_the_bounds_check(sandbox) -> None:
    make_macro_store(sandbox, [_cal("CPI m/m", datetime(2022, 6, 1, 13, 30, tzinfo=UTC))])
    with pytest.raises(SplitBoundsError):
        load_macro("validation", start="2022-01-01", warmup="90D")


def test_display_mode_spans_everything(sandbox) -> None:
    """display is the dashboard's mode — full range, never used by a backtest."""
    make_macro_store(sandbox, [
        _cal("a", datetime(2015, 1, 1, tzinfo=UTC)),
        _cal("b", datetime(2024, 1, 1, tzinfo=UTC)),
        _cal("c", datetime(2026, 1, 1, tzinfo=UTC)),
    ])
    assert len(load_macro("display")) == 3


def test_filters_narrow_the_universe(sandbox) -> None:
    make_macro_store(sandbox, [
        _cal("high usd", datetime(2020, 1, 1, tzinfo=UTC), scope="USD", impact="high"),
        _cal("low usd", datetime(2020, 1, 2, tzinfo=UTC), scope="USD", impact="low"),
        _cal("high eur", datetime(2020, 1, 3, tzinfo=UTC), scope="EUR", impact="high"),
    ])
    assert load_macro("train", scopes=["USD"])["key"].tolist() == ["high usd", "low usd"]
    assert load_macro("train", impacts=["high"])["key"].tolist() == ["high usd", "high eur"]
    assert load_macro("train", scopes=["USD"], impacts=["high"])["key"].tolist() == ["high usd"]


def test_impact_filter_does_not_silently_delete_positioning_data(sandbox) -> None:
    """Impact is a CALENDAR concept. Every COT row has a null impact, so an
    unconditional impact filter drops all of it — a strategy declaring
    impacts=["high"] alongside kinds=["calendar","cot"] would receive zero
    positioning rows while believing it had asked for them. Non-calendar kinds
    must pass the impact filter untouched."""
    make_macro_store(sandbox, [
        _cal("high usd", datetime(2020, 1, 1, tzinfo=UTC), scope="USD", impact="high"),
        _cal("low usd", datetime(2020, 1, 2, tzinfo=UTC), scope="USD", impact="low"),
        _cot("GOLD", datetime(2020, 1, 7, tzinfo=UTC), datetime(2020, 1, 10, tzinfo=UTC)),
    ])

    got = load_macro("train", impacts=["high"])
    assert got["key"].tolist() == ["high usd", "GOLD"]
    assert got[got["kind"] == "cot"]["impact"].isna().all()

    # and the calendar side is still filtered exactly as before
    assert load_macro("train", impacts=["high"], kinds=["calendar"])["key"].tolist() == ["high usd"]


def test_unrated_calendar_rows_still_fail_an_impact_filter(sandbox) -> None:
    """The exemption above is for kinds that have no impact concept, not a
    general 'nulls pass' rule: an unrated RELEASE genuinely does not satisfy
    a request for high-impact ones."""
    make_macro_store(sandbox, [
        _cal("rated", datetime(2020, 1, 1, tzinfo=UTC), impact="high"),
        _cal("unrated", datetime(2020, 1, 2, tzinfo=UTC), impact=None),
    ])
    assert load_macro("train", impacts=["high"])["key"].tolist() == ["rated"]


def test_output_is_broker_time_and_tz_naive(sandbox) -> None:
    """Candles are tz-naive broker time. If macro came back tz-aware, every
    comparison against a candle timestamp would raise or silently misalign."""
    make_macro_store(sandbox, [_cal("CPI m/m", datetime(2020, 6, 1, 13, 30, tzinfo=UTC))])
    df = load_macro("train")
    assert df["release_time"].dt.tz is None
    assert df["release_time"].iloc[0] == datetime(2020, 6, 1, 13, 30)  # Etc/UTC sandbox


def test_non_utc_broker_timezone_shifts_events(sandbox) -> None:
    """Guards the one conversion point. At UTC+2 a 13:30 UTC release must read
    15:30 in broker time — the failure mode if this is wrong is silent, so it
    gets an explicit test rather than trust."""
    (sandbox / "macro.yaml").write_text("broker_timezone: Europe/Athens\n")
    import btlab.macro.loader as macro_loader
    macro_loader.get_macro_config.cache_clear()

    make_macro_store(sandbox, [_cal("CPI m/m", datetime(2020, 1, 15, 13, 30, tzinfo=UTC))])
    df = load_macro("train")
    assert df["release_time"].iloc[0] == datetime(2020, 1, 15, 15, 30)  # EET = UTC+2


def test_missing_store_explains_the_fix(sandbox) -> None:
    with pytest.raises(MacroStoreMissing, match="btlab.macro.importer"):
        load_macro("train")


def test_rows_are_sorted_by_release_time(sandbox) -> None:
    """MacroFeed's searchsorted assumes this ordering."""
    make_macro_store(sandbox, [
        _cal("c", datetime(2020, 3, 1, tzinfo=UTC)),
        _cal("a", datetime(2020, 1, 1, tzinfo=UTC)),
        _cal("b", datetime(2020, 2, 1, tzinfo=UTC)),
    ])
    df = load_macro("train")
    assert df["release_time"].is_monotonic_increasing


def test_to_broker_time_handles_dst(sandbox) -> None:
    """A fixed offset would be wrong half the year; the IANA zone is not."""
    import pandas as pd
    winter_and_summer = pd.Series(pd.to_datetime(
        ["2020-01-15 13:30:00+00:00", "2020-07-15 13:30:00+00:00"], utc=True))
    out = to_broker_time(winter_and_summer, "Europe/Athens")
    assert out.iloc[0] == pd.Timestamp("2020-01-15 15:30")  # EET  UTC+2
    assert out.iloc[1] == pd.Timestamp("2020-07-15 16:30")  # EEST UTC+3
