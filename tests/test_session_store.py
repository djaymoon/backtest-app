"""Session-anchored daily store (D1NY): binning, anchor guard, split boundaries.

Everything here runs on synthetic minutes through the `sandbox` fixture, never
against data/store/.
"""

import json

import pandas as pd
import pytest

from btlab.data.loader import load_candles, get_splits
from btlab.data.resample import (
    DENSITY_THRESHOLDS,
    DERIVABLE,
    is_session_anchored,
    resample_candles,
    session_bin_labels,
    session_date,
    source_minute_counts,
)
import btlab.data.session_store as ss
from btlab.data.session_store import (
    ANCHOR_ABORT_MEDIAN_MIN,
    ANCHOR_ABORT_OPEN_SPREAD_MIN,
    build_session_store,
    check_session_anchor,
)
from btlab.timeframes import bar_duration, normalize_timeframe

NY = "America/New_York"
DAY = pd.Timedelta(hours=24)


# --- synthetic feeds ---------------------------------------------------------

def _weekly_sessions(first_sunday: str, weeks: int, *, fixed_utc_hour=None,
                     close_local_hour=17):
    """(session_start, session_end) in tz-naive UTC for `weeks` trading weeks.

    Default: a genuine 17:00->17:00 New York week, so the UTC boundary moves an
    hour across a DST transition. `fixed_utc_hour` instead pins the session to a
    constant UTC hour year-round — a fixed-offset feed, which is what the
    handoff spec's §ME-E ruled out and what the anchor guard must catch.
    """
    out = []
    sunday = pd.Timestamp(first_sunday)
    for w in range(weeks):
        sun = sunday + pd.Timedelta(weeks=w)
        if fixed_utc_hour is None:
            start = (sun + pd.Timedelta(hours=17)).tz_localize(NY).tz_convert("UTC")
            end = (sun + pd.Timedelta(days=5, hours=close_local_hour)
                   ).tz_localize(NY).tz_convert("UTC")
            start, end = start.tz_localize(None), end.tz_localize(None)
        else:
            start = sun + pd.Timedelta(hours=fixed_utc_hour)
            end = sun + pd.Timedelta(days=5, hours=fixed_utc_hour)
        out.append((start, end))
    return out


def make_m1(first_sunday="2021-10-31", weeks=30, *, fixed_utc_hour=None,
            close_local_hour=17, skip=()):
    """Minute candles for whole trading weeks. `skip` drops named session dates."""
    times = []
    for start, end in _weekly_sessions(first_sunday, weeks, fixed_utc_hour=fixed_utc_hour,
                                       close_local_hour=close_local_hour):
        times.append(pd.date_range(start, end, freq="min", inclusive="left"))
    t = pd.DatetimeIndex([]).append(times) if times else pd.DatetimeIndex([])
    t = pd.DatetimeIndex(sorted(set(t)))
    if skip:
        drop = {pd.Timestamp(d).date() for d in skip}
        t = t[~pd.Series(session_date(session_bin_labels(t, "D1NY"), "D1NY")).dt.date.isin(drop).values]
    n = len(t)
    base = 1.10 + pd.Series(range(n)) / 1e6
    return pd.DataFrame({
        "time": t,
        "open": base.values,
        "high": (base + 0.0004).values,
        "low": (base - 0.0003).values,
        "close": (base + 0.0001).values,
        "tick_volume": [1] * n,
        "real_volume": [2.0] * n,
        "spread": list(range(1, n + 1)),      # strictly increasing -> `first` is checkable
    })


@pytest.fixture
def m1():
    return make_m1()


# --- binning -----------------------------------------------------------------

class TestSessionBinning:
    def test_registered_but_not_derivable_by_the_raw_importer(self):
        assert is_session_anchored("D1NY") and not is_session_anchored("D1")
        assert normalize_timeframe("d1ny") == "D1NY"
        assert bar_duration("D1NY") == pd.Timedelta(days=1)
        # import_dukascopy iterates DERIVABLE; D1NY must stay out of it so a raw
        # re-import cannot rewrite this store (or the D1 store beside it).
        assert "D1NY" not in DERIVABLE
        assert "D1NY" in DENSITY_THRESHOLDS

    def test_every_bin_is_exactly_24_absolute_hours(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        loc = pd.DatetimeIndex(bars["time"]).tz_localize("UTC").tz_convert(NY)
        nxt = (loc.tz_localize(None) + DAY).tz_localize(NY)
        widths = set(nxt.tz_convert("UTC") - loc.tz_convert("UTC"))
        assert widths == {DAY}

    def test_no_bin_contains_a_dst_transition(self, m1):
        """The spec's stated property, asserted rather than assumed: US clocks
        change 02:00 local Sunday and the week opens 17:00 local the same day,
        so a transition always lands inside the weekend closure."""
        bars, _ = resample_candles(m1, "D1NY")
        tz = pd.Timestamp("2021-01-01", tz=NY).tzinfo
        for t in bars["time"]:
            a = t.tz_localize("UTC").tz_convert(NY).utcoffset()
            b = (t + DAY).tz_localize("UTC").tz_convert(NY).utcoffset()
            assert a == b, f"bin {t} spans a DST transition"

    def test_labels_track_dst_and_the_week_has_five_bars(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        hours = set(pd.DatetimeIndex(bars["time"]).hour)
        assert hours == {21, 22}, hours
        loc = pd.DatetimeIndex(bars["time"]).tz_localize("UTC").tz_convert(NY)
        assert set(loc.hour) == {17}                      # always 17:00 local
        assert set(loc.dayofweek) == {6, 0, 1, 2, 3}      # Sun..Thu labels
        week = (loc.dayofweek == 6).cumsum()
        assert set(pd.Series(1, index=week).groupby(level=0).size()) == {5}

    def test_sunday_label_is_mondays_session(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        first = bars.iloc[0]
        assert first["time"].dayofweek == 6                       # labelled Sunday
        assert first["session_date"].dayofweek == 0               # IS Monday's session
        assert first["session_date"] == (
            first["time"].tz_localize("UTC").tz_convert(NY).tz_localize(None)
            + pd.Timedelta(days=1)
        ).normalize()
        assert set(pd.DatetimeIndex(bars["session_date"]).dayofweek) == {0, 1, 2, 3, 4}

    def test_aggregation_follows_the_existing_rules(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        labels = session_bin_labels(m1["time"], "D1NY")
        for t in (bars["time"].iloc[0], bars["time"].iloc[7]):
            src = m1[labels == t]
            row = bars[bars["time"] == t].iloc[0]
            assert row["open"] == src["open"].iloc[0]
            assert row["close"] == src["close"].iloc[-1]
            assert row["high"] == src["high"].max()
            assert row["low"] == src["low"].min()
            assert row["real_volume"] == pytest.approx(src["real_volume"].sum())
            # `first`, not `max`: the engine fills at the bar's OPEN
            assert row["spread"] == src["spread"].iloc[0]

    def test_an_empty_period_yields_no_bar(self):
        """Never forward-fill. A skipped session must be ABSENT, not flat."""
        bars, _ = resample_candles(make_m1(weeks=4, skip=["2021-11-11"]), "D1NY")
        assert pd.Timestamp("2021-11-11") not in set(bars["session_date"])
        assert len(bars) == 4 * 5 - 1

    def test_incomplete_final_bin_is_dropped(self, m1):
        truncated = m1[m1["time"] < m1["time"].iloc[-1] - pd.Timedelta(hours=6)]
        full, _ = resample_candles(m1, "D1NY")
        bars, dropped = resample_candles(truncated, "D1NY")
        assert dropped == 1
        assert len(bars) == len(full) - 1

    def test_source_minute_counts_matches_the_bars(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        counts = source_minute_counts(m1, "D1NY")
        assert set(counts.index) == set(bars["time"])
        assert set(counts.values) == {1440}


# --- the anchor guard --------------------------------------------------------

class TestAnchorGuard:
    def test_a_correct_anchor_passes_in_both_dst_regimes(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        errors, _, stats = check_session_anchor(m1["time"], bars["time"], "D1NY")
        assert errors == []
        assert set(stats["by_regime"]) == {"UTC-04:00", "UTC-05:00"}
        for st in stats["by_regime"].values():
            assert st["open_median"] == 0.0 and st["close_median"] == 0.0

    def test_a_fixed_utc_GRID_over_a_correct_feed_trips_every_check(self, monkeypatch):
        """The §ME-E alternative, tested the right way round.

        The question was never "what if the FEED is fixed-offset" — it is "what
        if we BUILD the grid on a fixed UTC hour". An earlier version of this
        test had it inverted (fixed feed, correct grid), which produced a
        degenerate geometry and appeared to show the offset checks were blind.
        They are not: a correct 17:00 NY feed on a fixed 21:00Z grid trips all
        four checks, and on the real EURUSD store reads close 1380 in EST.
        """
        def fixed21(times, tf):
            t = pd.DatetimeIndex(times)
            return pd.DatetimeIndex((t - pd.Timedelta(hours=21)).floor("D")
                                    + pd.Timedelta(hours=21))

        feed = make_m1("2021-09-05", 45)          # long enough for 4 (regime x year) cells
        monkeypatch.setattr(ss, "session_bin_labels", fixed21)
        bars = pd.DatetimeIndex(sorted(set(fixed21(feed["time"], "D1NY"))))
        errors, _, stats = ss.check_session_anchor(feed["time"], bars, "D1NY")

        # summer: the two grids coincide, so nothing is wrong there
        assert stats["by_regime"]["UTC-04:00"]["close_median"] == 0.0
        # winter: the week ends 23 hours before the bin it landed in does
        assert stats["by_regime"]["UTC-05:00"]["close_median"] == 1380.0
        # the open offset MOVES between regimes — that is the fault, not its level
        assert stats["open_offset_spread_minutes"] == 60.0
        assert stats["non_trading_session_dates"] > 0
        assert max(stats["bins_per_week"]) == 6

        fired = " ".join(errors)
        assert "week-CLOSE offset" in fired
        assert "not a trading day" in fired
        assert "week-OPEN offset varies" in fired
        assert "more than the modal" in fired

    def test_a_pooled_median_would_have_missed_it(self, monkeypatch):
        """Why the stratification is load-bearing: EDT weeks outnumber EST, so
        a winter-only fault sits below the midpoint of a pooled sample."""
        def fixed21(times, tf):
            t = pd.DatetimeIndex(times)
            return pd.DatetimeIndex((t - pd.Timedelta(hours=21)).floor("D")
                                    + pd.Timedelta(hours=21))

        feed = make_m1("2021-09-05", 45)
        monkeypatch.setattr(ss, "session_bin_labels", fixed21)
        bars = pd.DatetimeIndex(sorted(set(fixed21(feed["time"], "D1NY"))))
        _, _, stats = ss.check_session_anchor(feed["time"], bars, "D1NY")
        assert stats["overall"]["close_median"] == 0.0        # pooled: invisible
        assert stats["by_regime"]["UTC-05:00"]["close_median"] == 1380.0

    def test_a_correct_store_has_no_non_trading_session_dates(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        _, _, stats = check_session_anchor(m1["time"], bars["time"], "D1NY")
        assert stats["non_trading_session_dates"] == 0
        assert stats["bins_per_week"] == {5: stats["weeks_measured"]}

    def test_per_year_medians_are_reported(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        _, _, stats = check_session_anchor(m1["time"], bars["time"], "D1NY")
        assert set(stats["by_year"]) == {"2021", "2022"}
        for st in stats["by_year"].values():
            assert st["open_median"] == 0.0

    def test_a_UNIFORMLY_late_week_open_does_not_abort(self, m1):
        """A venue may legitimately reopen after the daily boundary, and spot
        gold does — 18:00 New York against EURUSD's 17:00, on 645 of 645 weeks,
        with a close offset of 0.0 throughout. Its LEVEL must not abort."""
        labels = session_bin_labels(m1["time"], "D1NY")
        loc = pd.DatetimeIndex(labels).tz_localize("UTC").tz_convert(NY)
        week_open_bin = pd.Series(loc.dayofweek == 6).values
        within30 = (m1["time"].values - pd.Series(labels).values) < pd.Timedelta(minutes=30)
        late = m1[~(week_open_bin & within30)]

        errors, _, stats = check_session_anchor(late["time"], late.pipe(
            lambda d: pd.DatetimeIndex(sorted(set(session_bin_labels(d["time"], "D1NY"))))),
            "D1NY")
        for st in stats["by_regime"].values():
            assert st["open_median"] == 30.0      # every regime, same value
            assert st["close_median"] == 0.0
        assert stats["open_offset_spread_minutes"] == 0.0
        assert stats["weekly_open_offset_minutes"] == 30.0
        assert errors == []

    def test_an_open_offset_that_MOVES_between_regimes_aborts(self, m1):
        """The same 30 minutes, but winter only. A level is structure; a level
        that changes with the season is a grid on the wrong clock."""
        labels = session_bin_labels(m1["time"], "D1NY")
        loc = pd.DatetimeIndex(labels).tz_localize("UTC").tz_convert(NY)
        winter = pd.Series([o == pd.Timedelta(hours=-5)
                            for o in loc.map(lambda x: x.utcoffset())]).values
        week_open_bin = pd.Series(loc.dayofweek == 6).values
        within30 = (m1["time"].values - pd.Series(labels).values) < pd.Timedelta(minutes=30)
        late = m1[~(winter & week_open_bin & within30)]

        errors, _, stats = check_session_anchor(late["time"], pd.DatetimeIndex(
            sorted(set(session_bin_labels(late["time"], "D1NY")))), "D1NY")
        assert stats["open_offset_spread_minutes"] == 30.0
        assert errors and "week-OPEN offset varies" in errors[0]

    def test_a_shifted_week_close_aborts(self):
        """The close IS the claim the anchor makes: the grid boundary is the
        market's own daily close. A week ending an hour early, every week, means
        the grid is not sitting on it."""
        feed = make_m1("2021-10-31", 30, close_local_hour=16)
        bars, _ = resample_candles(feed, "D1NY")
        errors, _, stats = check_session_anchor(feed["time"], bars["time"], "D1NY")
        for st in stats["by_regime"].values():
            assert st["close_median"] == 60.0
        assert errors and "week-CLOSE offset" in errors[0]

    def test_a_constancy_check_with_no_power_says_so(self):
        """A store shorter than one DST cycle, a fixture, or an anchor zone with
        no DST leaves the constancy check with nothing to compare. It must
        REPORT that it passed vacuously rather than read as green."""
        short = make_m1("2021-11-14", 6)          # entirely inside EST
        bars, _ = resample_candles(short, "D1NY")
        errors, warns, stats = check_session_anchor(short["time"], bars["time"], "D1NY")
        assert errors == []
        assert len(stats["open_offset_cells"]) < 2
        assert any("NO POWER" in w for w in warns)

    def test_the_per_week_warning_is_measured_against_its_own_regime(self, m1):
        """Against zero this fired on 645 of 645 gold weeks under the CORRECT
        anchor and 645 of 645 under a wrong one — saturated, and therefore
        carrying no information while burying the real holiday list."""
        labels = session_bin_labels(m1["time"], "D1NY")
        loc = pd.DatetimeIndex(labels).tz_localize("UTC").tz_convert(NY)
        week_open_bin = pd.Series(loc.dayofweek == 6).values
        within30 = (m1["time"].values - pd.Series(labels).values) < pd.Timedelta(minutes=30)
        late = m1[~(week_open_bin & within30)]
        _, warns, _ = check_session_anchor(late["time"], pd.DatetimeIndex(
            sorted(set(session_bin_labels(late["time"], "D1NY")))), "D1NY")
        # every week is 30 min late, so no week deviates from its regime median
        assert not any("from their own regime" in w for w in warns)

    def test_weekly_open_offset_is_recorded_as_instrument_structure(self, m1):
        bars, _ = resample_candles(m1, "D1NY")
        _, _, stats = check_session_anchor(m1["time"], bars["time"], "D1NY")
        assert stats["weekly_open_offset_minutes"] == 0.0


# --- store build + split boundaries -----------------------------------------

class TestBuildAndSplits:
    def _seed_m1(self, sandbox, pair="TESTFX", **kw):
        dest = sandbox / "store" / pair
        dest.mkdir(parents=True, exist_ok=True)
        frame = make_m1(**kw)
        frame.to_parquet(dest / "M1.parquet", index=False)
        (dest / "M1.meta.json").write_text(json.dumps(
            {"pair": pair, "price_side": "mid", "spread_point": 1e-05,
             "provider": "synthetic", "sha256": {"bid": "aa", "ask": "bb"}}))
        return frame

    def test_build_writes_store_and_meta(self, sandbox):
        self._seed_m1(sandbox)
        report = build_session_store("TESTFX")
        assert report.status == "built", report.summary()

        bars = pd.read_parquet(sandbox / "store" / "TESTFX" / "D1NY.parquet")
        assert "session_date" in bars.columns
        assert len(bars) == report.bars

        meta = json.loads((sandbox / "store" / "TESTFX" / "D1NY.meta.json").read_text())
        assert meta["resample_rule"] == "session:America/New_York@17:00"
        assert meta["derived_from"] == "M1.parquet"
        assert meta["source_m1_sha256"]
        assert meta["price_side"] == "mid"          # inherited from M1's meta
        assert meta["sha256"] == {"bid": "aa", "ask": "bb"}
        assert meta["density"]["slot_medians"]      # recomputed from THIS store's slots
        assert meta["session_anchor"]["by_regime"]
        assert meta["session_anchor"]["by_year"]
        assert meta["anchor_policy"]["local_hour"] == 17

    def test_rebuild_is_byte_identical(self, sandbox):
        self._seed_m1(sandbox)
        path = sandbox / "store" / "TESTFX" / "D1NY.parquet"
        build_session_store("TESTFX")
        first = path.read_bytes()
        build_session_store("TESTFX")
        assert path.read_bytes() == first

    def test_build_leaves_a_sibling_d1_store_untouched(self, sandbox):
        self._seed_m1(sandbox)
        d1 = sandbox / "store" / "TESTFX" / "D1.parquet"
        resample_candles(make_m1(), "D1")[0].to_parquet(d1, index=False)
        before = d1.read_bytes()
        build_session_store("TESTFX")
        assert d1.read_bytes() == before

    def test_slot_medians_fold_est_and_edt_into_one_slot(self, sandbox):
        """The label hour encodes the DST regime, not a position in the week."""
        self._seed_m1(sandbox)
        build_session_store("TESTFX")
        meta = json.loads((sandbox / "store" / "TESTFX" / "D1NY.meta.json").read_text())
        assert set(meta["density"]["slot_medians"]) == {"6:0", "0:0", "1:0", "2:0", "3:0"}

    def test_the_bars_label_decides_which_split_it_is_in(self, sandbox):
        """A bin straddling a boundary belongs to the split its LABEL names.

        Real EURUSD has no straddling bar at either boundary — both fall inside
        a market closure — so this is deliberately synthetic. The rule needs no
        new code: `load_candles` filters on `time`, and `time` IS the label.
        """
        # The validation/holdout edge, not the train/validation one: sandbox's
        # 2023-01-01 is a Sunday and lands inside the weekend closure, so no bar
        # straddles it — the same reason real EURUSD has none at either edge.
        # 2025-01-01 is a Wednesday and sits mid-session.
        boundary = get_splits()["holdout"][0]          # sandbox: 2025-01-01, a Wednesday
        self._seed_m1(sandbox, first_sunday="2024-12-01", weeks=10)
        build_session_store("TESTFX")

        bars = pd.read_parquet(sandbox / "store" / "TESTFX" / "D1NY.parquet")
        straddling = bars[(bars["time"] < boundary) & (bars["time"] + DAY > boundary)]
        assert len(straddling) == 1, "the fixture must actually straddle the boundary"
        label = straddling["time"].iloc[0]
        assert label < boundary < label + DAY

        validation = load_candles("TESTFX", "D1NY", mode="validation")
        holdout = load_candles("TESTFX", "D1NY", mode="holdout", allow_holdout=True)
        assert label in set(validation["time"])       # label before boundary -> validation
        assert label not in set(holdout["time"])      # ...even though it runs past it
        assert len(validation) + len(holdout) == len(bars)  # partition: no gap, no overlap

    def test_load_warns_when_the_m1_source_has_drifted(self, sandbox):
        self._seed_m1(sandbox)
        build_session_store("TESTFX")
        # re-import M1 with different content; D1NY now describes a superseded M1
        make_m1(weeks=20).to_parquet(sandbox / "store" / "TESTFX" / "M1.parquet", index=False)
        with pytest.warns(UserWarning, match="sha256 no longer matches"):
            load_candles("TESTFX", "D1NY", mode="train")

    def test_load_is_quiet_when_the_source_still_matches(self, sandbox):
        self._seed_m1(sandbox)
        build_session_store("TESTFX")
        import warnings as _w

        with _w.catch_warnings():
            _w.simplefilter("error")
            load_candles("TESTFX", "D1NY", mode="train")
