"""COT release instants: the one field the CFTC's data does not contain.

The report's as-of date IS in the source file; when it was published is not, so
release_ts_utc is derived from it. That makes this the one place in the macro
layer where a look-ahead can be introduced by arithmetic rather than by a bug in
the gate — and neither of the two failures below leaves any trace on the rows
themselves, which all remain individually perfect.
"""

from datetime import date, datetime, timezone

import pandas as pd
import pytest

from btlab.macro.providers import cot

UTC = timezone.utc


def test_tuesday_report_releases_the_friday_after() -> None:
    """The normal week, and the three-day gap that makes COT the reason this
    whole layer carries two timestamps."""
    assert cot.release_utc(date(2020, 1, 7)) == datetime(2020, 1, 10, 20, 30, tzinfo=UTC)


def test_monday_report_still_releases_on_the_friday() -> None:
    """REGRESSION. A holiday in the reporting week moves the CFTC's snapshot back
    to Monday; publication stays on the same Friday. The old rule was
    `report + 3 days`, which put those on a THURSDAY — the data became visible
    to a backtest a full day before it existed. 42 rows in the 2026-08 store,
    silently, and only on the holiday weeks."""
    # 2018-12-24: Christmas Eve, the week of the 2018-19 shutdown lapse
    assert cot.release_utc(date(2018, 12, 24)) == datetime(2018, 12, 28, 20, 30, tzinfo=UTC)
    assert cot.release_utc(date(2018, 12, 24)).weekday() == 4
    # and 2025-11-10, ahead of Veterans Day
    assert cot.release_utc(date(2025, 11, 10)).date() == date(2025, 11, 14)


@pytest.mark.parametrize("bad", [
    date(2020, 1, 8),   # Wednesday
    date(2020, 1, 9),   # Thursday
    date(2020, 1, 10),  # Friday
    date(2020, 1, 11),  # Saturday
    date(2020, 1, 12),  # Sunday
])
def test_a_report_dated_any_other_weekday_raises(bad) -> None:
    """A misread date column shifts the ENTIRE series, not 42 rows of it, so it
    stops the import rather than quietly producing a plausible schedule."""
    with pytest.raises(ValueError, match="misread date column"):
        cot.release_utc(bad)


def test_an_override_replaces_the_derived_release() -> None:
    """The rule computes when the CFTC NORMALLY publishes. It cannot know about
    a week the agency was shut, so a verified real date comes from config."""
    overrides = {date(2018, 12, 24): datetime(2019, 2, 1, 15, 30)}

    release, derived = cot.resolve_release(date(2018, 12, 24), overrides)
    assert release == datetime(2019, 2, 1, 20, 30, tzinfo=UTC)  # 15:30 ET
    assert derived is False

    # a week with no override falls back to the rule, and says so
    release, derived = cot.resolve_release(date(2020, 1, 7), overrides)
    assert release == datetime(2020, 1, 10, 20, 30, tzinfo=UTC)
    assert derived is True


def test_an_override_can_be_a_bare_date_or_a_string() -> None:
    """yaml hands back dates, datetimes or strings depending on how the value is
    written; all three mean an ET wall-clock instant, and a bare date means the
    standard 15:30 release."""
    want = datetime(2019, 2, 1, 20, 30, tzinfo=UTC)
    for value in (date(2019, 2, 1), datetime(2019, 2, 1), "2019-02-01 15:30:00"):
        assert cot.resolve_release(date(2018, 12, 24), {date(2018, 12, 24): value})[0] == want


def test_shutdown_overrides_move_the_release_out_of_look_ahead() -> None:
    """The failure the overrides exist for, stated as a number.

    The 2018-12-24 report was published 2019-02-01 (CFTC press release
    7864-19). The derived rule claims 2018-12-28. Without the override a
    backtest reads that week's positioning 35 days early — in the middle of the
    TRAINING split, on the one series a regime system is built from.
    """
    derived, _ = cot.resolve_release(date(2018, 12, 24), None)
    declared, _ = cot.resolve_release(
        date(2018, 12, 24), {date(2018, 12, 24): datetime(2019, 2, 1, 15, 30)}
    )
    assert (declared - derived).days == 35


def test_the_configured_overrides_match_the_store(tmp_path) -> None:
    """The overrides in config/macro.yaml must key on report dates that actually
    exist, or they silently correct nothing.

    Both shutdown windows are covered: 2018-12-22..2019-01-25 and
    2025-10-01..2025-11-12. A typo'd key is not an error anywhere else — the
    rule just quietly keeps producing the wrong release instant for that week.
    """
    from btlab.macro.loader import get_macro_config

    raw = get_macro_config().get("cot_release_overrides") or {}
    overrides = cot._normalize_overrides(raw)
    assert overrides, "no shutdown overrides configured"

    for report_date, value in overrides.items():
        assert report_date.weekday() in (0, 1), f"{report_date} is not a Mon/Tue report date"
        declared = cot._et_stamp(value)
        assert declared > cot.release_utc(report_date), (
            f"override for {report_date} is not LATER than the normal Friday — an "
            "override is a correction for a delayed release, never a restatement"
        )


def test_events_from_frame_stamps_release_provenance() -> None:
    """`release_derived` rides in the payload for the same reason
    `nonrept_derived` does: a computed value cannot corroborate anything, and a
    reader weighing a positioning timestamp should know which kind it is."""
    frame = pd.DataFrame([{
        "Market and Exchange Names": "GOLD - COMMODITY EXCHANGE INC.",
        "As of Date in Form YYYY-MM-DD": "2018-12-24",
        "Open Interest (All)": 500000,
        "Noncommercial Positions-Long (All)": 300,
        "Noncommercial Positions-Short (All)": 100,
        "Commercial Positions-Long (All)": 150,
        "Commercial Positions-Short (All)": 400,
        "Nonreportable Positions-Long (All)": 300,
        "Nonreportable Positions-Short (All)": 250,
    }])
    contracts = {"XAU": ["GOLD - COMMODITY EXCHANGE INC."]}

    (derived,) = cot.events_from_frame(frame, contracts)
    assert derived.payload["release_derived"] is True
    assert derived.release_ts_utc == datetime(2018, 12, 28, 20, 30, tzinfo=UTC)

    (declared,) = cot.events_from_frame(
        frame, contracts, {date(2018, 12, 24): datetime(2019, 2, 1, 15, 30)}
    )
    assert declared.payload["release_derived"] is False
    assert declared.release_ts_utc == datetime(2019, 2, 1, 20, 30, tzinfo=UTC)
