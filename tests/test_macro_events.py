"""The canonical macro record: its invariants and its number parsing."""

from datetime import datetime, timedelta, timezone

import pytest

from btlab.macro.events import (
    CANONICAL_COLUMNS,
    MAX_FORECAST_LEAD,
    MacroEvent,
    empty_frame,
    parse_number,
    to_frame,
)

UTC = timezone.utc


def _event(**kw):
    base = dict(
        source="mt5_calendar", kind="calendar", scope="USD", key="CPI m/m",
        event_ts_utc=datetime(2020, 1, 10, 13, 30, tzinfo=UTC),
        release_ts_utc=datetime(2020, 1, 10, 13, 30, tzinfo=UTC),
    )
    return MacroEvent(**(base | kw))


def test_a_forecast_may_describe_a_period_that_has_not_happened() -> None:
    """This used to be forbidden outright, on the reasoning that a number cannot
    be published before the period it describes. True of every BACKWARD-looking
    release — CPI, GDP, NFP all measure a period that has ended — and false of a
    forecast. Germany's GfK Consumer Climate is published in late month FOR the
    following month; Japan publishes a 2-month-ahead industrial production
    forecast. The rule could never fire while the calendar set
    event_ts == release_ts on every row, and the first real `period` data
    violated it immediately."""
    e = _event(release_ts_utc=datetime(2020, 1, 9, tzinfo=UTC))
    assert e.event_ts_utc > e.release_ts_utc


def test_a_period_far_beyond_publication_is_still_refused() -> None:
    """The bound is what keeps the rule worth having. A misread date column
    lands years out, not weeks, and that must stay an abort rather than pass as
    a very long-range forecast."""
    with pytest.raises(ValueError, match="beyond the"):
        _event(release_ts_utc=datetime(2019, 1, 9, tzinfo=UTC))


def test_the_forecast_bound_is_exactly_max_forecast_lead() -> None:
    """Pinned at the edge so the limit cannot drift silently."""
    event_ts = datetime(2020, 1, 10, 13, 30, tzinfo=UTC)
    _event(release_ts_utc=event_ts - MAX_FORECAST_LEAD)          # allowed
    with pytest.raises(ValueError, match="beyond the"):
        _event(release_ts_utc=event_ts - MAX_FORECAST_LEAD - timedelta(seconds=1))


def test_release_may_lag_event() -> None:
    """The COT shape: dated Tuesday, published Friday."""
    e = _event(
        source="cftc_cot", kind="cot",
        event_ts_utc=datetime(2020, 1, 7, tzinfo=UTC),
        release_ts_utc=datetime(2020, 1, 10, 20, 30, tzinfo=UTC),
    )
    assert e.release_ts_utc > e.event_ts_utc


def test_impact_must_use_the_canonical_vocabulary() -> None:
    """Providers normalize; the record refuses anything else, so a strategy
    filtering on impact="high" can never miss rows spelled "High" or "3"."""
    with pytest.raises(ValueError, match="unknown impact"):
        _event(impact="HIGH")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("3.2%", 3.2),        # percent does NOT divide — stays as quoted
        ("-1.5K", -1500.0),
        ("250,000", 250000.0),
        ("1.4M", 1_400_000.0),
        ("", None),
        ("-", None),
        (None, None),
        ("n/a", None),
    ],
)
def test_parse_number(raw, expected) -> None:
    assert parse_number(raw) == expected


def test_to_frame_sorts_by_release_and_keeps_schema() -> None:
    late = _event(key="late", event_ts_utc=datetime(2020, 6, 1, tzinfo=UTC),
                  release_ts_utc=datetime(2020, 6, 1, tzinfo=UTC))
    early = _event(key="early", event_ts_utc=datetime(2020, 1, 1, tzinfo=UTC),
                   release_ts_utc=datetime(2020, 1, 1, tzinfo=UTC))
    df = to_frame([late, early])
    assert list(df.columns) == CANONICAL_COLUMNS
    assert df["key"].tolist() == ["early", "late"]


def test_empty_frame_is_typed() -> None:
    """'No events' must behave like 'events' — same columns, same dtypes — so
    downstream code never needs a special case for an empty macro universe."""
    df = empty_frame()
    assert list(df.columns) == CANONICAL_COLUMNS
    assert df.empty
    assert str(df["release_ts_utc"].dtype) == "datetime64[ns, UTC]"
