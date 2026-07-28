"""Macro ingest: the MT5 TSV parser, the COT parser, and the idempotent merge."""

from datetime import datetime, timezone

import pandas as pd
import pytest

from btlab.macro.events import MacroEvent, to_frame
from btlab.macro.importer import merge
from btlab.macro.providers import cot, mt5_calendar
from tests.conftest import write_macro_tsv

UTC = timezone.utc


# --- MT5 calendar TSV --------------------------------------------------------

def test_tsv_parsed_into_canonical_events(tmp_path) -> None:
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("2020.01.15 13:30:00", "USD", "US", "high", "3.200000", "3.100000", "3.000000", "CPI m/m"),
        ("2020.01.16 10:00:00", "EUR", "DE", "low", "", "", "1.000000", "Buba Speech"),
    ])
    events = mt5_calendar.read_tsv(tsv, "Etc/UTC")

    assert [e.key for e in events] == ["CPI m/m", "Buba Speech"]
    cpi = events[0]
    assert cpi.event_ts_utc == datetime(2020, 1, 15, 13, 30, tzinfo=UTC)
    assert cpi.release_ts_utc == cpi.event_ts_utc  # scheduled release
    assert (cpi.actual, cpi.forecast, cpi.previous) == (3.2, 3.1, 3.0)
    assert cpi.country == "US"
    assert events[1].actual is None


def test_server_timezone_is_applied_with_dst(tmp_path) -> None:
    """A fixed offset would be right in one season and wrong in the other."""
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("2020.01.15 15:30:00", "USD", "US", "high", "1", "", "", "winter"),
        ("2020.07.15 16:30:00", "USD", "US", "high", "1", "", "", "summer"),
    ])
    events = mt5_calendar.read_tsv(tsv, "Europe/Athens")
    # both are 13:30 UTC despite differing local clock times
    assert events[0].event_ts_utc == datetime(2020, 1, 15, 13, 30, tzinfo=UTC)
    assert events[1].event_ts_utc == datetime(2020, 7, 15, 13, 30, tzinfo=UTC)


def test_mt5_importance_normalized(tmp_path) -> None:
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("2020.01.15 13:30:00", "USD", "US", "none", "1", "", "", "unrated"),
        ("2020.01.15 14:30:00", "USD", "US", "moderate", "1", "", "", "moderate"),
        ("2020.01.15 15:30:00", "USD", "US", "HIGH", "1", "", "", "shouty"),
    ])
    assert [e.impact for e in mt5_calendar.read_tsv(tsv, "Etc/UTC")] == [None, "medium", "high"]


def test_unparseable_timestamps_are_skipped_not_fatal(tmp_path) -> None:
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("not a date", "USD", "US", "high", "1", "", "", "junk"),
        ("2020.01.15 13:30:00", "USD", "US", "high", "1", "", "", "good"),
    ])
    assert [e.key for e in mt5_calendar.read_tsv(tsv, "Etc/UTC")] == ["good"]


def test_wrong_file_shape_is_rejected(tmp_path) -> None:
    bad = tmp_path / "bad.tsv"
    bad.write_text("a\tb\n1\t2\n")
    with pytest.raises(ValueError, match="missing columns"):
        mt5_calendar.read_tsv(bad, "Etc/UTC")


# --- merge -------------------------------------------------------------------

def _cal(key, when, scope="USD", country="US", actual=1.0):
    ts = datetime(*when, tzinfo=UTC)
    return MacroEvent(source="mt5_calendar", kind="calendar", scope=scope, key=key,
                      country=country, event_ts_utc=ts, release_ts_utc=ts,
                      impact="high", actual=actual)


def test_merge_is_idempotent() -> None:
    events = to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30))])
    assert len(merge(events, events)) == 1


def test_merge_takes_the_revision() -> None:
    """Re-importing a fresh export must UPDATE a revised figure, not duplicate it."""
    original = to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30), actual=3.2)])
    revised = to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30), actual=3.4)])
    merged = merge(revised, original)
    assert len(merged) == 1
    assert merged["actual"].iloc[0] == 3.4


def test_country_keeps_same_named_eurozone_events_apart() -> None:
    """`scope` is the CURRENCY, so every Eurozone member shares "EUR". Without
    country in the dedup key a German and a French release with the same name
    at the same instant collapse into one row, and the loss is invisible."""
    de = _cal("Manufacturing PMI", (2020, 1, 2, 8, 0), scope="EUR", country="DE")
    fr = _cal("Manufacturing PMI", (2020, 1, 2, 8, 0), scope="EUR", country="FR")
    assert len(merge(to_frame([de, fr]), None)) == 2


def test_sources_do_not_overwrite_each_other() -> None:
    """Two providers describing the same instant stay side by side."""
    a = _cal("CPI m/m", (2020, 1, 15, 13, 30))
    b = MacroEvent(source="cftc_cot", kind="cot", scope="USD", key="CPI m/m", country="US",
                   event_ts_utc=datetime(2020, 1, 15, 13, 30, tzinfo=UTC),
                   release_ts_utc=datetime(2020, 1, 15, 13, 30, tzinfo=UTC))
    assert len(merge(to_frame([a, b]), None)) == 2


# --- COT ---------------------------------------------------------------------

def _cot_frame(rows):
    """Minimal stand-in for a CFTC legacy_fut annual file."""
    return pd.DataFrame(rows, columns=[
        "Market and Exchange Names",
        "As of Date in Form YYMMDD",
        "As of Date in Form YYYY-MM-DD",
        "Open Interest (All)",
        "Noncommercial Positions-Long (All)",
        "Noncommercial Positions-Short (All)",
        "Commercial Positions-Long (All)",
        "Commercial Positions-Short (All)",
    ])


GOLD = "GOLD - COMMODITY EXCHANGE INC."
CONTRACTS = {"XAU": [GOLD]}


def test_cot_release_is_the_friday_after_the_tuesday_report() -> None:
    """The three-day gap that makes COT the reason this layer exists."""
    frame = _cot_frame([(GOLD, "200107", "2020-01-07", 500000, 300, 100, 150, 400)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)

    assert event.event_ts_utc == datetime(2020, 1, 7, tzinfo=UTC)      # Tuesday
    assert event.release_ts_utc == datetime(2020, 1, 10, 20, 30, tzinfo=UTC)  # Fri 15:30 ET
    assert (event.release_ts_utc - event.event_ts_utc).days == 3


def test_cot_commercial_columns_are_not_read_as_noncommercial() -> None:
    """'commercial' is a substring of 'noncommercial'. Reading the wrong pair
    inverts the signal, because the two series move opposite ways."""
    frame = _cot_frame([(GOLD, "200107", "2020-01-07", 500000, 300, 100, 150, 400)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)

    assert event.payload["noncomm_net"] == 200.0   # 300 - 100
    assert event.payload["comm_net"] == -250.0     # 150 - 400
    assert event.payload["open_interest"] == 500000


def test_cot_exact_match_excludes_micro_contracts() -> None:
    """REGRESSION: a substring match on "GOLD" also catches "MICRO GOLD", a
    genuinely different instrument. Both would be stamped with the configured
    name, collide on the dedup key, and one would silently overwrite the other."""
    frame = _cot_frame([
        (GOLD, "200107", "2020-01-07", 500000, 300, 100, 150, 400),
        ("MICRO GOLD - COMMODITY EXCHANGE INC.", "200107", "2020-01-07", 9, 9, 9, 9, 9),
    ])
    events = cot.events_from_frame(frame, CONTRACTS)
    assert len(events) == 1
    assert events[0].payload["open_interest"] == 500000


def test_cot_tolerates_trailing_whitespace_in_market_names() -> None:
    """REGRESSION: the CFTC's 2014 annual file pads market names with a trailing
    space. Unstripped, exact matching drops that entire year and the gap reads
    as missing history rather than a formatting quirk."""
    frame = _cot_frame([(GOLD + " ", "140107", "2014-01-07", 1, 2, 1, 1, 2)])
    assert len(cot.events_from_frame(frame, CONTRACTS)) == 1


def test_cot_accepts_several_names_for_one_scope() -> None:
    """A renamed contract lists both names — NYMEX light sweet crude really did
    become WTI-PHYSICAL in early 2022, and without the alias the series stops."""
    old = "CRUDE OIL, LIGHT SWEET - NEW YORK MERCANTILE EXCHANGE"
    new = "WTI-PHYSICAL - NEW YORK MERCANTILE EXCHANGE"
    frame = _cot_frame([
        (old, "220104", "2022-01-04", 1, 2, 1, 1, 2),
        (new, "230103", "2023-01-03", 1, 2, 1, 1, 2),
    ])
    events = cot.events_from_frame(frame, {"WTI": [old, new]})
    assert len(events) == 2
    assert {e.key for e in events} == {old, new}  # each keeps its REAL market name


def test_cot_warns_and_skips_when_nothing_matches(caplog) -> None:
    frame = _cot_frame([("SOMETHING ELSE", "200107", "2020-01-07", 1, 2, 1, 1, 2)])
    assert cot.events_from_frame(frame, CONTRACTS) == []
    assert "config/macro.yaml" in caplog.text


def test_cot_ignores_the_yymmdd_date_column() -> None:
    """Parsing 'YYMMDD' as a date yields 1970 for every row, which would put
    every release half a century early without raising anything."""
    frame = _cot_frame([(GOLD, "200107", "2020-01-07", 1, 2, 1, 1, 2)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)
    assert event.event_ts_utc.year == 2020
