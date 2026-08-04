"""Reading positioning out of the macro store.

This logic used to live in dashboard/common.py, where only the read-only viewer
could reach it. It moved to btlab/macro/positioning.py so the engine reads the
same numbers the dashboard draws — a strategy scoring a positioning regime and
a page plotting one must not be two implementations that can disagree.
"""

import json

import numpy as np
import pandas as pd

from btlab.macro import positioning
from btlab.macro.loader import MACRO_COLUMNS


def _rows(specs):
    """specs: (event_time, scope, key, payload dict) tuples -> a macro frame."""
    df = pd.DataFrame(
        [(pd.Timestamp(t), s, k, json.dumps(p)) for t, s, k, p in specs],
        columns=["event_time", "scope", "key", "payload"],
    )
    # COT is dated Tuesday and published the Friday after; nothing here reads
    # release_time, but the frame must be shaped like the real thing.
    df["release_time"] = df["event_time"] + pd.Timedelta(days=3, hours=20, minutes=30)
    df["source"] = "cftc_cot"
    df["kind"] = "cot"
    df["country"] = "US"
    df["impact"] = None
    df["actual"] = np.nan
    df["forecast"] = np.nan
    df["previous"] = np.nan
    return df[MACRO_COLUMNS]


def _report(net_nc, net_c, oi=400_000.0):
    return {"noncomm_net": net_nc, "noncomm_long": net_nc, "noncomm_short": 0.0,
            "comm_net": net_c, "comm_long": 0.0, "comm_short": -net_c,
            "nonrept_net": -(net_nc + net_c), "nonrept_long": 0.0, "nonrept_short": 0.0,
            "open_interest": oi}


def test_payload_is_expanded_into_numeric_columns() -> None:
    out = positioning.expand_payload(_rows([
        ("2020-01-07", "XAU", "GOLD", _report(200_000.0, -250_000.0)),
    ]))
    assert out["noncomm_net"].tolist() == [200_000.0]
    assert out["comm_net"].tolist() == [-250_000.0]
    assert out["open_interest"].tolist() == [400_000.0]
    # every declared field gets a column, even ones this payload happens to have
    assert set(positioning.COT_FIELDS) <= set(out.columns)


def test_a_missing_field_is_nan_not_zero() -> None:
    """A position nobody reported is not a flat position. Zero would read as
    'the specs are square', which is a statement the data did not make."""
    out = positioning.expand_payload(_rows([
        ("2020-01-07", "XAU", "GOLD", {"noncomm_net": 1.0}),
    ]))
    assert out["noncomm_net"].tolist() == [1.0]
    assert out["comm_net"].isna().all()
    assert out["nonrept_net"].isna().all()


def test_expand_does_not_mutate_the_input() -> None:
    events = _rows([("2020-01-07", "XAU", "GOLD", _report(1.0, -2.0))])
    positioning.expand_payload(events)
    assert "noncomm_net" not in events.columns


def test_weekly_deltas_are_the_change_since_the_previous_report() -> None:
    out = positioning.with_deltas(_rows([
        ("2020-01-07", "XAU", "GOLD", _report(200_000.0, -250_000.0)),
        ("2020-01-14", "XAU", "GOLD", _report(210_000.0, -260_000.0)),
        ("2020-01-21", "XAU", "GOLD", _report(190_000.0, -240_000.0)),
    ]))
    assert out["d_noncomm_net"].tolist()[1:] == [10_000.0, -20_000.0]
    assert out["d_comm_net"].tolist()[1:] == [-10_000.0, 20_000.0]
    # the first report of a series has no predecessor to diff against
    assert pd.isna(out["d_noncomm_net"].iloc[0])


def test_the_delta_spans_a_contract_rename() -> None:
    """REGRESSION-SHAPED. Series identity is the SCOPE, not the market name.

    NYMEX "CRUDE OIL, LIGHT SWEET" was renamed to "WTI-PHYSICAL" in Feb 2022,
    and config/macro.yaml declares both names under the one scope precisely
    because it is one continuous series. Grouping by `key` would start the new
    name from nothing — a fabricated jump to zero in the middle of twelve years
    of positioning, on a week where nothing actually happened.
    """
    old = "CRUDE OIL, LIGHT SWEET - NEW YORK MERCANTILE EXCHANGE"
    new = "WTI-PHYSICAL - NEW YORK MERCANTILE EXCHANGE"
    out = positioning.with_deltas(_rows([
        ("2022-02-01", "WTI", old, _report(300_000.0, -320_000.0)),
        ("2022-02-08", "WTI", new, _report(305_000.0, -325_000.0)),
    ]))
    assert out["d_noncomm_net"].tolist()[1:] == [5_000.0]


def test_scopes_do_not_diff_against_each_other() -> None:
    out = positioning.with_deltas(_rows([
        ("2020-01-07", "XAU", "GOLD", _report(200_000.0, -250_000.0)),
        ("2020-01-07", "WTI", "CRUDE", _report(500_000.0, -520_000.0)),
        ("2020-01-14", "XAU", "GOLD", _report(210_000.0, -260_000.0)),
        ("2020-01-14", "WTI", "CRUDE", _report(490_000.0, -510_000.0)),
    ]))
    by_scope = out.set_index(["scope", "event_time"])["d_noncomm_net"]
    assert by_scope[("XAU", pd.Timestamp("2020-01-14"))] == 10_000.0
    assert by_scope[("WTI", pd.Timestamp("2020-01-14"))] == -10_000.0


def test_step_days_distinguishes_a_shifted_week_from_a_missing_one() -> None:
    """A holiday moves a report by a day, so 6- and 8-day steps are normal. A
    genuinely absent report looks like an ordinary weekly change that is really
    two weeks of activity, and only step_days says so."""
    out = positioning.with_deltas(_rows([
        ("2018-12-18", "XAU", "GOLD", _report(200_000.0, -250_000.0)),
        ("2018-12-24", "XAU", "GOLD", _report(205_000.0, -255_000.0)),  # holiday: 6 days
        ("2019-01-08", "XAU", "GOLD", _report(215_000.0, -265_000.0)),  # 15 days: a gap
    ]))
    assert out["step_days"].tolist()[1:] == [6.0, 15.0]


def test_ordering_is_by_the_week_described_not_the_week_published() -> None:
    """A shutdown backlog publishes several reports days apart, so release order
    and report order come apart exactly when the deltas matter most. Diffing on
    release order would compare weeks adjacent on the tape rather than in the
    data."""
    events = _rows([
        ("2018-12-24", "XAU", "GOLD", _report(205_000.0, -255_000.0)),
        ("2019-01-08", "XAU", "GOLD", _report(215_000.0, -265_000.0)),
    ])
    # the 2018-12-24 report was not published until 2019-02-01 — AFTER the
    # 2019-01-08 report's own (also delayed) release would suggest
    events.loc[0, "release_time"] = pd.Timestamp("2019-02-01 20:30")
    events.loc[1, "release_time"] = pd.Timestamp("2019-02-08 20:30")

    out = positioning.with_deltas(events.iloc[::-1].reset_index(drop=True))
    assert out["event_time"].tolist() == [pd.Timestamp("2018-12-24"),
                                          pd.Timestamp("2019-01-08")]
    assert out["d_noncomm_net"].tolist()[1:] == [10_000.0]


def test_an_empty_frame_still_has_the_columns() -> None:
    """'No positioning' has to behave like positioning, or every caller needs a
    special case and one of them will forget."""
    out = positioning.with_deltas(_rows([]).iloc[0:0])
    for name in positioning.COT_FIELDS:
        assert name in out.columns
        assert f"d_{name}" in out.columns
    assert "step_days" in out.columns
    assert out.empty


def test_dashboard_and_engine_read_identical_numbers(sandbox) -> None:
    """The whole reason this moved out of dashboard/common.py: both sides must
    be the same code path, not two readings of one payload."""
    from dashboard import common

    events = _rows([
        ("2020-01-07", "XAU", "GOLD", _report(200_000.0, -250_000.0)),
        ("2020-01-14", "XAU", "GOLD", _report(210_000.0, -260_000.0)),
    ])
    direct = positioning.with_deltas(events)

    common.macro_df.clear()
    common.cot_df.clear()
    try:
        common.macro_df = lambda: events
        via_dashboard = common.cot_df.__wrapped__()
    finally:
        common.cot_df.clear()

    for name in positioning.COT_FIELDS:
        pd.testing.assert_series_equal(via_dashboard[f"d_{name}"], direct[f"d_{name}"])
