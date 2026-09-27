"""tools/data_quality_audit.py: the classification rules that the PCR brief reads.

The tool had no tests until D1NY joined it. What is pinned here is the one rule
that could not be carried over unchanged: a session-anchored bar is classified
by its TRADING DAY. Its label is a day earlier, so the label-based rules would
call every thin Monday session a "Sunday session" and every Christmas Day
session Christmas Eve.
"""

import importlib.util

import pandas as pd

from btlab.paths import PROJECT_ROOT

_spec = importlib.util.spec_from_file_location(
    "data_quality_audit", PROJECT_ROOT / "tools" / "data_quality_audit.py"
)
dq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dq)

YEARS = range(2019, 2021)
HOLIDAYS = dq.us_market_holidays(YEARS)
DST = dq.dst_transition_dates(YEARS)


def test_d1ny_is_audited():
    assert "D1NY" in dq.TIMEFRAMES


def test_a_christmas_day_session_is_a_holiday_by_its_session_date():
    # Labelled 2019-12-24 22:00 (Christmas Eve, 17:00 New York); the session is the 25th.
    assert dq.classify(pd.Timestamp("2019-12-25"), "D1NY", HOLIDAYS, DST) == "holiday: Christmas Day"


def test_a_thin_ordinary_monday_session_is_not_excused_as_sunday():
    """D1 would call a Sunday-dated bar a Sunday session. On D1NY the Sunday LABEL
    is Monday's full session, so a thin one must surface as unexplained."""
    monday = pd.Timestamp("2019-03-18")
    assert monday.dayofweek == 0
    assert dq.classify(monday, "D1NY", HOLIDAYS, DST) == "UNEXPLAINED"
    assert dq.classify(monday - pd.Timedelta(days=1), "D1", HOLIDAYS, DST).startswith("Sunday")


def test_session_boundary_hours_do_not_excuse_a_daily_session_bar():
    """The H1/H4 maintenance-hour rule keys on the label's hour; a D1NY label always
    sits at 21:00/22:00 UTC, which would excuse EVERY bar if the rule applied."""
    assert dq.classify(pd.Timestamp("2019-03-19"), "D1NY", HOLIDAYS, DST) == "UNEXPLAINED"
