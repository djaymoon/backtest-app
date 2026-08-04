"""MacroFeed: the engine-side look-ahead guarantee.

Feed guarantees a strategy never sees an unclosed candle; MacroFeed guarantees
it never sees an unreleased number. These tests pin both edges of that boundary
and the masking of `actual` on scheduled-but-unreleased events.
"""

import json

import numpy as np
import pandas as pd
import pytest

from btlab.engine.feed import Feed
from btlab.engine.macro_feed import MacroFeed
from btlab.macro.loader import MACRO_COLUMNS


def _candles(times):
    n = len(times)
    return pd.DataFrame({
        "time": pd.to_datetime(times),
        "open": np.full(n, 100.0), "high": np.full(n, 101.0),
        "low": np.full(n, 99.0), "close": np.full(n, 100.0),
        "tick_volume": 1, "real_volume": 0, "spread": 0,
    })


def _macro(rows, payload=None):
    """rows: (release_time, event_time, scope, key, impact, actual) tuples.

    The default payload carries BOTH halves of the distinction upcoming() has
    to make — `time_mode` is schedule metadata and survives the forward view,
    `revised_previous` is a published number and must not. This used to be a
    flat `"{}"`, and that is precisely why the payload leak went unnoticed for
    the life of the layer: a fixture that cannot express a distinction cannot
    guard it.
    """
    df = pd.DataFrame(rows, columns=["release_time", "event_time", "scope", "key",
                                     "impact", "actual"])
    df["release_time"] = pd.to_datetime(df["release_time"])
    df["event_time"] = pd.to_datetime(df["event_time"])
    df["source"] = "mt5_calendar"
    df["kind"] = "calendar"
    df["country"] = "US"
    df["forecast"] = 1.0
    df["previous"] = 2.0
    df["payload"] = payload or json.dumps({"time_mode": "fixed",
                                           "revised_previous": "1.9"})
    return df[MACRO_COLUMNS]


def _cot(rows):
    """The same, shaped like a real COT row: no `actual`, everything in payload.

    That shape IS the bug — masking `actual` alone leaves a COT report fully
    readable before the CFTC published it, because COT never populates
    `actual` in the first place.
    """
    df = _macro(rows, payload=json.dumps({"noncomm_net": 182070.0,
                                          "comm_net": -212309.0,
                                          "open_interest": 384603.0}))
    df["source"] = "cftc_cot"
    df["kind"] = "cot"
    df["actual"] = np.nan
    df["forecast"] = np.nan
    df["previous"] = np.nan
    return df


@pytest.fixture
def feed():
    # D1 candles; candle i closes at times[i] + 1 day
    return Feed({"D1": _candles(["2020-01-01", "2020-01-02", "2020-01-03"])}, entry_tf="D1")


def test_only_already_released_events_are_visible(feed) -> None:
    events = _macro([
        ("2020-01-01 12:00", "2020-01-01 12:00", "USD", "before", "high", 1.0),
        ("2020-01-02 12:00", "2020-01-02 12:00", "USD", "during", "high", 2.0),
        ("2020-01-09 12:00", "2020-01-09 12:00", "USD", "after", "high", 3.0),
    ])
    mf = MacroFeed(events, feed)

    # candle 0 closes 2020-01-02 00:00 -> only the Jan-1 release is public
    assert mf.released(0)["key"].tolist() == ["before"]
    # candle 1 closes 2020-01-03 00:00 -> Jan-2 release now public too
    assert mf.released(1)["key"].tolist() == ["before", "during"]
    # the Jan-9 release is never visible within this run
    assert "after" not in mf.released(2)["key"].tolist()


def test_release_exactly_on_the_clock_is_withheld(feed) -> None:
    """Strictly-before semantics. The engine fills at the NEXT candle's open,
    whose timestamp IS this candle's close — so an event released at exactly
    that instant would be tradeable at the very tick it printed. Resolved
    conservatively: it becomes visible on the following candle instead."""
    events = _macro([("2020-01-02 00:00", "2020-01-02 00:00", "USD", "on the boundary", "high", 1.0)])
    mf = MacroFeed(events, feed)

    assert mf.released(0).empty          # candle 0 closes at exactly 2020-01-02 00:00
    assert len(mf.released(1)) == 1      # public by the next candle


def test_upcoming_masks_the_actual_value(feed) -> None:
    """THE safety property of macro_ahead. The SCHEDULE is public in advance —
    everyone knows when NFP lands — but the NUMBER is not. Without masking,
    'avoid trading into NFP' silently becomes 'trade on NFP before it prints'."""
    events = _macro([("2020-01-03 12:00", "2020-01-03 12:00", "USD", "NFP", "high", 250.0)])
    mf = MacroFeed(events, feed)

    ahead = mf.upcoming(0, pd.Timedelta(days=2))
    assert ahead["key"].tolist() == ["NFP"]
    assert ahead["actual"].isna().all(), "an unreleased actual leaked through"
    # forecast/previous are genuinely public in advance and stay intact
    assert ahead["forecast"].notna().all()
    assert ahead["previous"].notna().all()


def _payload(frame, i=0) -> dict:
    return json.loads(frame["payload"].iloc[i])


def test_upcoming_masks_the_whole_cot_payload(feed) -> None:
    """REGRESSION, and the reason this whole guard needed widening.

    A COT row has NO `actual` — every number lives in `payload` — so masking
    `actual` alone was a complete no-op for positioning. `macro_ahead` returned
    noncomm_net, comm_net and open_interest for a report the CFTC had not yet
    published: a three-day look-ahead on the one series the two-timestamp
    layer exists for. The old fixture flattened every payload to "{}", so no
    test could see it.
    """
    events = _cot([("2020-01-03 20:30", "2019-12-31 00:00", "XAU", "COT", None, np.nan)])
    mf = MacroFeed(events, feed)

    ahead = mf.upcoming(0, pd.Timedelta(days=2))
    assert ahead["key"].tolist() == ["COT"]          # the SCHEDULE is public
    assert _payload(ahead) == {}, "unpublished positioning leaked through payload"

    # and the real numbers are still there once it has actually been released
    assert _payload(mf.released(2))["noncomm_net"] == 182070.0


def test_upcoming_keeps_schedule_metadata_but_not_published_values(feed) -> None:
    """The masking is a whitelist, not a blanket null: `time_mode` says whether
    a release clock is fixed or tentative, which a blackout rule legitimately
    needs BEFORE the release. `revised_previous` is a published number."""
    events = _macro([("2020-01-03 12:00", "2020-01-03 12:00", "USD", "NFP", "high", 250.0)])
    mf = MacroFeed(events, feed)

    ahead = _payload(mf.upcoming(0, pd.Timedelta(days=2)))
    assert ahead == {"time_mode": "fixed"}

    # released() is untouched — it returns the payload exactly as stored
    assert _payload(mf.released(2)) == {"time_mode": "fixed", "revised_previous": "1.9"}


def test_an_undeclared_kind_leaks_nothing(feed) -> None:
    """Fail-closed. A kind with no SCHEDULE_SAFE_PAYLOAD_KEYS entry loses its
    whole payload in the forward view, so a new provider cannot leak a measured
    field by nobody having thought about it yet."""
    events = _macro([("2020-01-03 12:00", "2020-01-03 12:00", "USD", "x", "high", 1.0)])
    events["kind"] = "something_new"
    mf = MacroFeed(events, feed)

    assert _payload(mf.upcoming(0, pd.Timedelta(days=2))) == {}


def test_masking_does_not_corrupt_the_stored_payload(feed) -> None:
    """The forward frame is a separate cached copy; the caller's frame and the
    released view must both survive a walk through the whole run."""
    events = _cot([("2020-01-03 20:30", "2019-12-31 00:00", "XAU", "COT", None, np.nan)])
    before = events["payload"].tolist()
    mf = MacroFeed(events, feed)

    for i in range(len(feed)):
        mf.upcoming(i, pd.Timedelta(days=5))
    assert events["payload"].tolist() == before          # caller's frame intact
    assert _payload(mf.released(2))["comm_net"] == -212309.0


def test_upcoming_respects_the_window(feed) -> None:
    events = _macro([
        ("2020-01-02 12:00", "2020-01-02 12:00", "USD", "soon", "high", 1.0),
        ("2020-01-20 12:00", "2020-01-20 12:00", "USD", "far", "high", 2.0),
    ])
    mf = MacroFeed(events, feed)
    assert mf.upcoming(0, pd.Timedelta(days=1))["key"].tolist() == ["soon"]
    assert mf.upcoming(0, pd.Timedelta(days=30))["key"].tolist() == ["soon", "far"]


def test_masking_does_not_corrupt_the_released_view(feed) -> None:
    """upcoming() must not mutate the underlying frame — a later released()
    call has to still return the real number."""
    events = _macro([("2020-01-02 12:00", "2020-01-02 12:00", "USD", "NFP", "high", 250.0)])
    mf = MacroFeed(events, feed)

    assert mf.upcoming(0, pd.Timedelta(days=5))["actual"].isna().all()
    assert mf.released(2)["actual"].tolist() == [250.0]


def test_filters_and_n(feed) -> None:
    events = _macro([
        ("2020-01-01 08:00", "2020-01-01 08:00", "USD", "usd high", "high", 1.0),
        ("2020-01-01 09:00", "2020-01-01 09:00", "USD", "usd low", "low", 2.0),
        ("2020-01-01 10:00", "2020-01-01 10:00", "EUR", "eur high", "high", 3.0),
    ])
    mf = MacroFeed(events, feed)

    assert mf.released(1, scope="USD")["key"].tolist() == ["usd high", "usd low"]
    assert mf.released(1, impact="high")["key"].tolist() == ["usd high", "eur high"]
    assert mf.released(1, scope=["USD", "EUR"], impact="high", n=1)["key"].tolist() == ["eur high"]


def test_impact_filter_does_not_delete_positioning_rows(feed) -> None:
    """REGRESSION. Impact is a CALENDAR concept — every COT row carries a null
    impact by construction. A bare .isin() therefore drops 100% of positioning,
    so a strategy declaring macro_impacts=["high"] loads its COT rows correctly
    (loader.py gets this right) and then loses every one of them at
    ctx.macro(impact="high"). Both layers filter, so both need the rule."""
    events = _macro([
        ("2020-01-01 08:00", "2020-01-01 08:00", "GBP", "cal high", "high", 1.0),
        ("2020-01-01 09:00", "2020-01-01 09:00", "GBP", "cal low", "low", 2.0),
        ("2020-01-01 10:00", "2019-12-31 00:00", "GBP", "positioning", None, 3.0),
    ])
    events.loc[events["key"] == "positioning", "kind"] = "cot"
    mf = MacroFeed(events, feed)

    assert mf.released(1, impact="high")["key"].tolist() == ["cal high", "positioning"]
    # the unrated CALENDAR row is still correctly excluded — an unrated release
    # genuinely does not satisfy "high"
    assert "cal low" not in mf.released(1, impact="high")["key"].tolist()


def test_impact_filter_keeps_positioning_in_the_forward_view(feed) -> None:
    """The blackout direction of the same bug: upcoming() reads the same cached
    view, so an impact-filtered forward window must still see a COT release
    coming. Otherwise a high-impact-only strategy never blacks out for one."""
    events = _macro([("2020-01-03 20:30", "2019-12-31 00:00", "GBP", "COT", None, 5.0)])
    events["kind"] = "cot"
    mf = MacroFeed(events, feed)

    ahead = mf.upcoming(0, pd.Timedelta(days=2), impact="high")
    assert ahead["key"].tolist() == ["COT"]
    assert ahead["actual"].isna().all()
    assert mf.next_release(0, impact="high") == pd.Timestamp("2020-01-03 20:30")


def test_next_release(feed) -> None:
    events = _macro([
        ("2020-01-01 08:00", "2020-01-01 08:00", "USD", "past", "high", 1.0),
        ("2020-01-03 08:00", "2020-01-03 08:00", "USD", "next", "high", 2.0),
    ])
    mf = MacroFeed(events, feed)
    assert mf.next_release(0) == pd.Timestamp("2020-01-03 08:00")
    assert mf.next_release(2) is None  # nothing scheduled after the last candle


def test_empty_macro_universe_is_harmless(feed) -> None:
    mf = MacroFeed(_macro([]), feed)
    assert mf.released(0).empty
    assert mf.upcoming(0, pd.Timedelta(days=5)).empty
    assert mf.next_release(0) is None


def test_missing_columns_are_rejected(feed) -> None:
    bad = _macro([("2020-01-01", "2020-01-01", "USD", "x", "high", 1.0)]).drop(columns=["impact"])
    with pytest.raises(ValueError, match="missing columns"):
        MacroFeed(bad, feed)


def test_unsorted_input_is_still_correct(feed) -> None:
    """load_macro sorts, but MacroFeed must not silently depend on its caller."""
    events = _macro([
        ("2020-01-02 12:00", "2020-01-02 12:00", "USD", "second", "high", 2.0),
        ("2020-01-01 12:00", "2020-01-01 12:00", "USD", "first", "high", 1.0),
    ])
    mf = MacroFeed(events, feed)
    assert mf.released(0)["key"].tolist() == ["first"]
    assert mf.released(1)["key"].tolist() == ["first", "second"]


# --- the cached-view refactor -------------------------------------------------
#
# released() and next_release() answer from a per-filter cached frame rather
# than rebuilding one per call, because the rebuild was quadratic in
# bars x events and made M1 runs impossible. These pin the answers against a
# naive implementation so the optimisation cannot drift from the meaning.

def _naive_released(events, feed, i, *, scope=None, impact=None, n=None):
    """Obviously-correct reference: filter, cut at the clock, take the tail."""
    clock = pd.Timestamp(feed.entry_closes[i])
    out = events.sort_values("release_time").reset_index(drop=True)
    out = out[out["release_time"] < clock]          # strictly before, as documented
    if scope is not None:
        out = out[out["scope"].isin([scope] if isinstance(scope, str) else scope)]
    if impact is not None:
        out = out[out["impact"].isin([impact] if isinstance(impact, str) else impact)]
    return out if n is None else out.iloc[len(out) - min(n, len(out)):]


@pytest.fixture
def busy():
    """Enough bars and events that a per-filter cache is actually exercised."""
    days = pd.date_range("2020-01-01", periods=30, freq="D")
    feed = Feed({"D1": _candles(days)}, entry_tf="D1")
    rows = []
    for n, day in enumerate(days):
        for scope, impact in (("USD", "high"), ("USD", "low"), ("EUR", "high")):
            ts = (day + pd.Timedelta(hours=12)).strftime("%Y-%m-%d %H:%M")
            rows.append((ts, ts, scope, f"{scope}-{impact}-{n}", impact, float(n)))
    return _macro(rows), feed


@pytest.mark.parametrize("kwargs", [
    {},
    {"scope": "USD"},
    {"impact": "high"},
    {"scope": ["USD", "EUR"], "impact": "high"},
    {"scope": "USD", "n": 1},
    {"scope": "USD", "n": 5},
    {"n": 100},                       # n larger than the released set
    {"scope": "GBP"},                 # filter that matches nothing
])
def test_released_matches_a_naive_implementation_at_every_bar(busy, kwargs) -> None:
    events, feed = busy
    mf = MacroFeed(events, feed)
    for i in range(len(feed)):
        got = mf.released(i, **kwargs)
        want = _naive_released(events, feed, i, **kwargs)
        assert got["key"].tolist() == want["key"].tolist(), f"bar {i}, {kwargs}"
        assert got["actual"].tolist() == want["actual"].tolist(), f"bar {i}, {kwargs}"


def test_released_view_is_not_corrupted_by_repeated_calls(busy) -> None:
    """The cached frame is reused for the whole run, so any accidental mutation
    would poison every later bar rather than one call."""
    events, feed = busy
    mf = MacroFeed(events, feed)

    first = mf.released(20, scope="USD")["actual"].tolist()
    for i in range(len(feed)):                     # walk the whole run
        mf.released(i, scope="USD")
        mf.upcoming(i, pd.Timedelta(days=3), scope="USD")
    assert mf.released(20, scope="USD")["actual"].tolist() == first


def test_next_release_matches_a_naive_scan_at_every_bar(busy) -> None:
    events, feed = busy
    mf = MacroFeed(events, feed)
    # release_time, not event_time — the busy fixture sets them equal, so only
    # a scan written against the column the method actually promises is a check
    ordered = events.sort_values("release_time").reset_index(drop=True)
    for i in range(len(feed)):
        clock = pd.Timestamp(feed.entry_closes[i])
        ahead = ordered[(ordered["release_time"] >= clock) & (ordered["scope"] == "USD")]
        want = None if ahead.empty else ahead["release_time"].iloc[0]
        assert mf.next_release(i, scope="USD") == want, f"bar {i}"


def test_upcoming_windows_on_release_time_not_event_time(feed) -> None:
    """REGRESSION: the forward view used to index event_time. For COT — dated
    Tuesday, published the Friday after — that answers about the wrong instant
    in both directions: it reports a blackout days before the report exists and
    none at all when it actually prints."""
    events = _macro([("2020-01-03 20:30", "2019-12-31 00:00", "GBP", "COT", None, 5.0)])
    mf = MacroFeed(events, feed)

    # candle 0 closes 2020-01-02 00:00; the report is published 2020-01-03 20:30
    assert mf.upcoming(0, pd.Timedelta(hours=12)).empty       # still >12h away
    assert mf.upcoming(0, pd.Timedelta(days=2))["key"].tolist() == ["COT"]
    assert mf.next_release(0) == pd.Timestamp("2020-01-03 20:30")
    # and it is never treated as already released while it sits in that gap
    assert mf.released(0).empty
    assert mf.released(1).empty
