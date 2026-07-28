"""The canonical macro record: its invariants and its number parsing."""

from datetime import datetime, timezone

import pytest

from btlab.macro.events import MacroEvent, parse_number, to_frame, empty_frame, CANONICAL_COLUMNS

UTC = timezone.utc


def _event(**kw):
    base = dict(
        source="mt5_calendar", kind="calendar", scope="USD", key="CPI m/m",
        event_ts_utc=datetime(2020, 1, 10, 13, 30, tzinfo=UTC),
        release_ts_utc=datetime(2020, 1, 10, 13, 30, tzinfo=UTC),
    )
    return MacroEvent(**(base | kw))


def test_release_may_not_precede_event() -> None:
    """A number cannot be published before the period it describes. If a
    provider ever produces that, it has mixed up its two timestamps — which is
    exactly the confusion this layer exists to prevent."""
    with pytest.raises(ValueError, match="precedes"):
        _event(release_ts_utc=datetime(2020, 1, 9, tzinfo=UTC))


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
