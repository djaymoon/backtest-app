"""verify.py check 8: a COT release must not precede the calendar's own record of it.

Check 7 asks whether the "Friday after the report" rule was APPLIED. It cannot
ask whether the rule is TRUE, and for 41 of 656 weeks it is not: federal-holiday
weeks publish on Monday, and the Feb 2023 ION incident postponed reports by up
to three weeks. Check 7 passed every one of them. These tests pin the second
source's verdict, so the store has to AGREE with it rather than with itself.
"""

import re

import pandas as pd

from btlab.macro.verify import check_cot_release_vs_calendar


def _ts(s):
    return pd.Timestamp(s, tz="UTC")


def _cot(report, release, scopes=("XAU", "EUR")):
    return [
        {"kind": "cot", "key": f"{s} CONTRACT", "scope": s,
         "event_ts_utc": _ts(report), "release_ts_utc": _ts(release)}
        for s in scopes
    ]


def _cftc(report, release, scopes=("Gold", "EUR", "GBP")):
    return [
        {"kind": "calendar", "key": f"CFTC {s} Non-Commercial Net Positions", "scope": "USD",
         "event_ts_utc": _ts(report), "release_ts_utc": _ts(release)}
        for s in scopes
    ]


def _store(*groups):
    return pd.DataFrame([row for g in groups for row in g])


NORMAL = ("2021-11-02", "2021-11-05 19:30")          # Tuesday report, Friday print
HOLIDAY_WEEK = ("2021-11-09", "2021-11-12 20:30")     # derived Friday
HOLIDAY_ACTUAL = "2021-11-15 20:30"                   # Veterans Day: printed MONDAY


def test_an_agreeing_store_passes(capsys):
    df = _store(_cot(*NORMAL), _cftc(*NORMAL))
    assert check_cot_release_vs_calendar(df) == 0


def test_a_holiday_week_friday_is_caught_as_look_ahead(capsys):
    """The shape check 7 approved: a derived Friday for a report that printed Monday."""
    df = _store(_cot(*NORMAL), _cftc(*NORMAL),
                _cot(*HOLIDAY_WEEK), _cftc(HOLIDAY_WEEK[0], HOLIDAY_ACTUAL))
    assert check_cot_release_vs_calendar(df) == 1
    assert "2021-11-09" in capsys.readouterr().out


def test_failures_count_reports_not_scopes(capsys):
    """Every scope in a report shares its release; seven scopes are one error."""
    df = _store(_cot(*HOLIDAY_WEEK, scopes=("XAU", "EUR", "GBP", "SPX", "NDX", "WTI", "DXY")),
                _cftc(HOLIDAY_WEEK[0], HOLIDAY_ACTUAL))
    assert check_cot_release_vs_calendar(df) == 1


def test_a_later_store_release_is_reported_but_does_not_fail(capsys):
    """Withholding a report longer than reality costs timeliness; it leaks nothing."""
    df = _store(_cot(HOLIDAY_WEEK[0], HOLIDAY_ACTUAL), _cftc(*HOLIDAY_WEEK))
    assert check_cot_release_vs_calendar(df) == 0
    assert re.search(r"released LATE in store\s+: 1", capsys.readouterr().out)


def test_a_period_the_calendar_lacks_is_listed_not_passed_silently(capsys):
    df = _store(_cot(*NORMAL), _cot(*HOLIDAY_WEEK), _cftc(*NORMAL))
    assert check_cot_release_vs_calendar(df) == 0
    out = capsys.readouterr().out
    assert re.search(r"no calendar row to check\s+: 1", out)
    assert "2021-11-09" in out


def test_a_store_with_no_calendar_says_the_check_did_not_run(capsys):
    df = _store(_cot(*HOLIDAY_WEEK))
    assert check_cot_release_vs_calendar(df) == 0
    assert "did NOT run" in capsys.readouterr().out


def test_within_tolerance_is_agreement(capsys):
    """A DST-edge or rounding difference under an hour is not a finding."""
    df = _store(_cot("2021-11-02", "2021-11-05 19:30"), _cftc("2021-11-02", "2021-11-05 20:00"))
    assert check_cot_release_vs_calendar(df) == 0
