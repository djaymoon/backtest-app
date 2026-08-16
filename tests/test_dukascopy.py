"""Dukascopy M1 import: layout, price side, closure bars, clock verification."""

import json

import numpy as np
import pandas as pd
import pytest

import btlab.data.dukascopy as dk
from btlab.data.dukascopy import (
    drop_closure_bars,
    import_dukascopy,
    is_dukascopy_filename,
    parse_filename,
    read_dukascopy_csv,
    to_mid,
    verify_clock,
)
from btlab.data.resample import bar_density, source_minute_counts
from btlab.data.importer import import_all


ASK_NAME = "XAUUSD_1 Min_Ask_2014.01.14_2026.07.17.csv"
BID_NAME = "XAUUSD_1 Min_Bid_2014.01.14_2026.07.17.csv"


def write_duka_csv(path, rows, header="Time (UTC),Open,High,Low,Close,Volume "):
    """rows: (ts_str, o, h, l, c, volume) tuples."""
    lines = [header] + [",".join(str(v) for v in r) for r in rows]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def _rows(times, price=2000.0, vol=0.01):
    """Gold-shaped rows: prices written to THREE decimals.

    The decimal count is load-bearing, not cosmetic. The importer derives the
    quote convention from the export's own text and refuses a file that does not
    quote like the instrument it claims to be — so a fixture writing `2000.5`
    would be a 1-decimal instrument, and correctly rejected as not-XAUUSD.
    """
    return [(ts.strftime("%Y.%m.%d %H:%M:%S"),
             f"{price:.3f}", f"{price + 0.5:.3f}", f"{price - 0.5:.3f}",
             f"{price + 0.2:.3f}", vol)
            for ts in times]


def ask_side(rows, offset=0.4):
    """The ask counterpart of a bid fixture, keeping the 3-decimal quote."""
    return [(t, f"{float(o) + offset:.3f}", f"{float(h) + offset:.3f}",
             f"{float(l) + offset:.3f}", f"{float(c) + offset:.3f}", v)
            for t, o, h, l, c, v in rows]


def week_of_minutes(price=2000.0, vol=0.01):
    """A realistically shaped gold week: Sunday 22:00 reopen, then Mon-Wed.

    The Sunday block is 120 minutes (22:00-23:59), which is what the real export
    actually contains and what `verify_clock` expects to see.
    """
    sun = pd.date_range("2024-03-10 22:00", periods=120, freq="1min")
    week = pd.date_range("2024-03-11 00:00", periods=60 * 24 * 3, freq="1min")
    return _rows(sun.append(week), price, vol)


def saturday_minutes(price=2000.0, vol=0.01):
    """Minutes stamped on a Saturday — impossible for spot gold under a UTC clock."""
    return _rows(pd.date_range("2024-03-16 00:00", periods=600, freq="1min"), price, vol)


class TestFilename:
    def test_parses_pair_and_side(self):
        assert parse_filename(ASK_NAME) == ("XAUUSD", "ask")
        assert parse_filename(BID_NAME) == ("XAUUSD", "bid")

    def test_recognises_dukascopy_names_only(self):
        assert is_dukascopy_filename(ASK_NAME)
        assert not is_dukascopy_filename("XAUUSDm_Daily_201401140000_202607170000.csv")

    def test_garbage_rejected(self):
        with pytest.raises(ValueError):
            parse_filename("gold.csv")


class TestReadCsv:
    def test_canonical_layout_and_trailing_space_header(self, sandbox):
        p = sandbox / "raw" / ASK_NAME
        write_duka_csv(p, [("2014.01.14 00:00:00", 1254.396, 1254.446, 1253.98, 1254.076, 0.0042)])
        df = read_dukascopy_csv(p)
        assert list(df.columns) == dk.CANONICAL_COLUMNS
        assert df["time"].iloc[0] == pd.Timestamp("2014-01-14 00:00:00")
        assert df["open"].iloc[0] == 1254.396

    def test_fractional_volume_survives_as_float(self, sandbox):
        # an int64 cast (what the MT5 importer does) would zero this entire column
        p = sandbox / "raw" / ASK_NAME
        write_duka_csv(p, [("2014.01.14 00:00:00", 1254.4, 1254.5, 1253.9, 1254.0, 0.0042)])
        df = read_dukascopy_csv(p)
        assert df["real_volume"].dtype == "float64"
        assert df["real_volume"].iloc[0] == pytest.approx(0.0042)

    def test_non_utc_time_column_is_refused(self, sandbox):
        p = sandbox / "raw" / ASK_NAME
        write_duka_csv(p, [("2014.01.14 00:00:00", 1, 1, 1, 1, 0.1)],
                       header="Time (EET),Open,High,Low,Close,Volume")
        with pytest.raises(ValueError, match="does not declare UTC"):
            read_dukascopy_csv(p)


class TestClosureBars:
    def test_flat_and_zero_volume_dropped(self):
        df = pd.DataFrame({
            "time": pd.date_range("2024-03-11", periods=3, freq="1min"),
            "open": [2000.0, 2001.0, 2002.0], "high": [2000.5, 2001.0, 2002.5],
            "low": [1999.5, 2001.0, 2001.5], "close": [2000.2, 2001.0, 2002.2],
            "tick_volume": 0, "real_volume": [0.01, 0.0, 0.02], "spread": 0,
        })
        out, n = drop_closure_bars(df)
        assert n == 1 and len(out) == 2

    def test_flat_but_traded_minutes_are_kept(self):
        # the conjunction matters: flat OHLC with real volume is thin trading, not a dead tick
        df = pd.DataFrame({
            "time": pd.date_range("2024-03-11", periods=2, freq="1min"),
            "open": [2000.0, 2001.0], "high": [2000.0, 2001.0],
            "low": [2000.0, 2001.0], "close": [2000.0, 2001.0],
            "tick_volume": 0, "real_volume": [0.004, 0.0], "spread": 0,
        })
        out, n = drop_closure_bars(df)
        assert n == 1
        assert out["real_volume"].tolist() == [0.004]


GOLD_POINT = 0.001
FX_POINT = 0.00001


class TestToMid:
    def _frame(self, offset, times=None, vol=0.01, base=2000.0):
        t = times if times is not None else pd.date_range("2024-03-11", periods=3, freq="1min")
        return pd.DataFrame({
            "time": t, "open": base + offset, "high": base + 1.0 + offset,
            "low": base - 1.0 + offset, "close": base + 0.5 + offset,
            "tick_volume": 0, "real_volume": vol, "spread": 0,
        })

    def test_mid_is_the_average_of_both_sides(self):
        mid, unpaired, stats = to_mid(self._frame(0.0), self._frame(0.4), GOLD_POINT)
        assert unpaired == 0
        assert mid["open"].iloc[0] == pytest.approx(2000.2)
        assert mid["close"].iloc[0] == pytest.approx(2000.7)

    def test_observed_spread_recorded_in_mt5_points(self):
        mid, _, stats = to_mid(self._frame(0.0), self._frame(0.4), GOLD_POINT)
        assert mid["spread"].iloc[0] == 400  # 0.400 / 0.001
        assert stats["median"] == pytest.approx(0.4)
        assert stats["negative_minutes"] == 0

    def test_minutes_present_on_only_one_side_are_dropped(self):
        bid = self._frame(0.0, pd.date_range("2024-03-11", periods=3, freq="1min"))
        ask = self._frame(0.4, pd.date_range("2024-03-11 00:01", periods=3, freq="1min"))
        mid, unpaired, _ = to_mid(bid, ask, GOLD_POINT)
        assert len(mid) == 2 and unpaired == 2

    def test_inverted_quote_is_clamped_and_counted(self):
        mid, _, stats = to_mid(self._frame(0.4), self._frame(0.0), GOLD_POINT)  # bid above ask
        assert stats["negative_minutes"] == 3
        assert (mid["spread"] == 0).all()


class TestDeclaredExclusions:
    """The shipped FEED_EXCLUSIONS entries. Not asserting the dates are RIGHT —
    that is a judgement recorded in each entry's reason — only that a typo
    cannot silently produce a window that cuts nothing or cuts everything."""

    def test_windows_are_well_formed(self):
        for pair, windows in dk.FEED_EXCLUSIONS.items():
            for start, end, reason in windows:
                assert pd.Timestamp(start) < pd.Timestamp(end), f"{pair} {start}"
                # A window wider than a month is almost certainly a slipped date;
                # these are provider defects, not missing history.
                assert pd.Timestamp(end) - pd.Timestamp(start) < pd.Timedelta(days=31), pair
                assert len(reason) > 80, f"{pair} {start}: state the evidence"

    def test_every_entry_names_an_instrument_we_can_price(self):
        from btlab.instruments import declared_instruments

        for pair in dk.FEED_EXCLUSIONS:
            assert pair in declared_instruments(), pair


def month_of_minutes(price=2000.0, vol=0.01, weeks=5, thin_days=(), thin_minutes=5):
    """Several realistically shaped gold weeks, so slot medians have samples.

    Shape matters as much as volume here: `verify_clock` runs on every import
    and rejects a week that does not close on Friday evening, so the Friday
    block stops at 20:59 UTC — which is also exactly why the real store's Friday
    slot median is 1,260 rather than 1,440, and therefore why the guard has to
    be slot-relative rather than flat.

    `thin_days` (date strings) keep only `thin_minutes` of their session: the
    December 2024 pathology, synthesized. Five weeks gives five samples per
    slot, the minimum that makes a median mean anything.
    """
    thin = {pd.Timestamp(d).date() for d in thin_days}
    session = {0: 1440, 1: 1440, 2: 1440, 3: 1440, 4: 1260}  # Mon..Thu full, Fri to 20:59
    times = []
    for w in range(weeks):
        base = pd.Timestamp("2024-03-10") + pd.Timedelta(weeks=w)  # a Sunday
        times.append(pd.date_range(base + pd.Timedelta(hours=22), periods=120, freq="1min"))
        for d in range(5):
            day = base + pd.Timedelta(days=1 + d)
            n = thin_minutes if day.date() in thin else session[d]
            times.append(pd.date_range(day, periods=n, freq="1min"))
    return _rows(pd.DatetimeIndex(np.concatenate([t.values for t in times])), price, vol)


class TestDensityGuard:
    """Invariant 8's second half. These tests exist because the guard is silent
    on all current data BY DESIGN — a guard verified only where it stays quiet
    is the false-confidence pattern this repo keeps getting bitten by, so every
    one of these makes it actually fire."""

    def _write(self, sandbox, rows):
        write_duka_csv(sandbox / "raw" / BID_NAME, rows)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(rows))
        return dict(bid_path=sandbox / "raw" / BID_NAME, ask_path=sandbox / "raw" / ASK_NAME)

    def _sandboxed(self, sandbox, monkeypatch):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        monkeypatch.setitem(dk.FEED_EXCLUSIONS, "XAUUSD", [])

    def test_a_five_minute_day_aborts_the_import(self, sandbox, monkeypatch):
        """THE test. Five source minutes presented as a daily candle is exactly
        what EURUSD's 2024-12-02 week produced, and every validator passed it."""
        self._sandboxed(sandbox, monkeypatch)
        paths = self._write(sandbox, month_of_minutes(thin_days=["2024-03-19"]))
        report = import_dukascopy(**paths, timeframes=("M1", "D1"))

        assert report.status == "quarantined", report.warnings
        assert any("built from almost no source data" in e for e in report.errors)
        assert any("2024-03-19" in e for e in report.errors)
        assert not (sandbox / "store" / "XAUUSD").exists()

    def test_the_override_flag_lets_it_through(self, sandbox, monkeypatch):
        """An abort with no escape hatch gets worked around by lowering the
        threshold, which is strictly worse than an explicit, recorded override."""
        self._sandboxed(sandbox, monkeypatch)
        paths = self._write(sandbox, month_of_minutes(thin_days=["2024-03-19"]))
        report = import_dukascopy(**paths, timeframes=("M1", "D1"), allow_thin_bars=True)

        assert report.status == "imported", report.errors
        assert any("ACCEPTED via --allow-thin-bars" in w for w in report.warnings)
        stored = pd.read_parquet(sandbox / "store" / "XAUUSD" / "D1.parquet")
        assert (stored["time"] == pd.Timestamp("2024-03-19")).any()

    def test_a_normal_month_passes_untouched(self, sandbox, monkeypatch):
        """The false-positive check. A flat-median rule would flag every Sunday
        bar here — 5 of 30 — because a Sunday session is 120 minutes against a
        weekday's 1,440."""
        self._sandboxed(sandbox, monkeypatch)
        paths = self._write(sandbox, month_of_minutes())
        report = import_dukascopy(**paths, timeframes=("M1", "D1"))

        assert report.status == "imported", report.errors
        assert report.density["D1"]["bars_below_warn"] == 0
        assert not any("almost no source data" in w for w in report.warnings)

    def test_sunday_bars_are_judged_against_sunday(self, sandbox, monkeypatch):
        """Directly pins the slot-relative rule: the Sunday bar holds ~8% of a
        weekday's minutes and must still read as 100% of its own slot."""
        self._sandboxed(sandbox, monkeypatch)
        paths = self._write(sandbox, month_of_minutes())
        import_dukascopy(**paths, timeframes=("M1", "D1"))

        m1 = pd.read_parquet(sandbox / "store" / "XAUUSD" / "M1.parquet")
        counts = source_minute_counts(m1, "D1")
        ratio, medians = bar_density(counts, "D1")
        sundays = ratio[pd.DatetimeIndex(ratio.index).dayofweek == 6]
        assert len(sundays) >= 4
        assert (sundays == 1.0).all()          # each Sunday is its slot's median
        assert medians["6:0"] < medians["0:0"] / 5   # and that slot is genuinely short

    def test_thresholds_and_slot_medians_are_stamped(self, sandbox, monkeypatch):
        """Stored medians are what make GRADUAL degradation visible. A localized
        defect cannot hide from a slot median computed alongside it; a provider
        halving tick density over years would move the median with the data and
        this guard would stay silent. A later import can compare."""
        self._sandboxed(sandbox, monkeypatch)
        paths = self._write(sandbox, month_of_minutes())
        import_dukascopy(**paths, timeframes=("M1", "D1"))

        meta = json.loads((sandbox / "store" / "XAUUSD" / "D1.meta.json").read_text())
        d = meta["density"]["D1"]
        assert d["warn_below"] == 0.50 and d["abort_below"] == 0.02
        assert d["slot_medians"]["0:0"] == 1440      # Monday
        assert d["slot_medians"]["6:0"] == 120       # Sunday

    def test_m5_is_not_guarded(self, sandbox, monkeypatch):
        """At M5 a thin bar is an ordinary thin-tick minute — EURUSD's real M5
        median is 5 with a minimum of 1 across 933k bars. Guarding there is
        noise, and noise is how a guard gets switched off."""
        assert "M5" not in dk.DENSITY_THRESHOLDS
        assert "M15" not in dk.DENSITY_THRESHOLDS

    def test_h1_warns_but_never_aborts(self):
        """Gold's H1 legitimately reaches 1/60 = 1.7% on Memorial Day, Columbus
        Day and Thanksgiving. 1/60 is also the smallest non-zero ratio H1 can
        express, so no abort threshold there can separate defect from holiday."""
        warn, abort = dk.DENSITY_THRESHOLDS["H1"]
        assert warn > 0 and abort is None

    def test_abort_thresholds_sit_below_every_observed_holiday(self):
        """The thresholds are read off the two real stores, not picked. Lowest
        legitimate ratio seen per timeframe: H4 5.8%, D1 4.1%, W1 76.5%."""
        observed_floor = {"H4": 0.058, "D1": 0.041, "W1": 0.765}
        for tf, floor in observed_floor.items():
            _, abort = dk.DENSITY_THRESHOLDS[tf]
            assert abort is not None and abort < floor, tf


class TestExclusionsDropByDensity:
    """Part D. An exclusion is applied to M1, so WHICH bins it damages depends
    on the resample grid — which is not fixed forever. Density is the
    anchor-independent criterion; 'any bin the window touches' is not, and would
    delete healthy bars."""

    def _import_with_window(self, sandbox, monkeypatch, window):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        rows = month_of_minutes()
        write_duka_csv(sandbox / "raw" / BID_NAME, rows)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(rows))
        monkeypatch.setitem(dk.FEED_EXCLUSIONS, "XAUUSD", [window])
        return import_dukascopy(bid_path=sandbox / "raw" / BID_NAME,
                                ask_path=sandbox / "raw" / ASK_NAME,
                                timeframes=("M1", "D1"))

    def test_a_window_gutting_a_day_removes_that_bar(self, sandbox, monkeypatch):
        """23 of 24 hours excluded leaves a 4% bar — dropped, not published."""
        report = self._import_with_window(
            sandbox, monkeypatch, ("2024-03-19 01:00", "2024-03-20 00:00", "synthetic " * 20)
        )
        assert report.status == "imported", report.errors
        stored = pd.read_parquet(sandbox / "store" / "XAUUSD" / "D1.parquet")
        assert not (stored["time"] == pd.Timestamp("2024-03-19")).any()
        assert report.exclusion_bars_dropped["D1"] == 1

    def test_a_window_grazing_a_day_keeps_it(self, sandbox, monkeypatch):
        """One hour excluded leaves a 96%-dense bar. The intersection rule would
        destroy it; density keeps it, which is the whole argument."""
        report = self._import_with_window(
            sandbox, monkeypatch, ("2024-03-19 23:00", "2024-03-20 00:00", "synthetic " * 20)
        )
        assert report.status == "imported", report.errors
        stored = pd.read_parquet(sandbox / "store" / "XAUUSD" / "D1.parquet")
        assert (stored["time"] == pd.Timestamp("2024-03-19")).any()
        assert report.exclusion_bars_dropped.get("D1", 0) == 0

    def test_dropped_bars_are_reported_per_timeframe(self, sandbox, monkeypatch):
        """A weekly bar vanishing must be visible in the report, not discovered
        later as a missing row."""
        report = self._import_with_window(
            sandbox, monkeypatch, ("2024-03-19 01:00", "2024-03-20 00:00", "synthetic " * 20)
        )
        assert any("D1: dropped bar" in w for w in report.warnings)
        assert "D1" in report.exclusion_bars_dropped

    def test_declared_thinning_does_not_trip_the_abort(self, sandbox, monkeypatch):
        """A declared window is already accounted for — its bins are removed
        silently. Only UNdeclared thinness aborts, or the two mechanisms would
        fight and every exclusion would need the override flag."""
        report = self._import_with_window(
            sandbox, monkeypatch, ("2024-03-19 01:00", "2024-03-20 00:00", "synthetic " * 20)
        )
        assert report.status == "imported"
        assert not any("almost no source data" in e for e in report.errors)


class TestPointSizeIsPerInstrument:
    """The regression that shipped: `_POINT` was a module constant fixed at
    gold's 0.001. On a 5-decimal FX pair every measured spread rounded to zero,
    and NOTHING failed — the import reported success, the parquet validated, and
    backtests charged nothing for crossing the spread."""

    def _fx_frame(self, offset, times=None):
        t = times if times is not None else pd.date_range("2024-03-11", periods=3, freq="1min")
        return pd.DataFrame({
            "time": t, "open": 1.09400 + offset, "high": 1.09450 + offset,
            "low": 1.09350 + offset, "close": 1.09400 + offset,
            "tick_volume": 0, "real_volume": 20.0, "spread": 0,
        })

    def test_one_fx_point_records_as_one_point_not_zero(self):
        mid, _, stats = to_mid(self._fx_frame(0.0), self._fx_frame(0.00001), FX_POINT)
        assert mid["spread"].iloc[0] == 1
        assert stats["median"] == pytest.approx(0.00001)

    def test_a_typical_eurusd_gap_survives(self):
        """EURUSD's real median gap is 3 points (0.00003)."""
        mid, _, _ = to_mid(self._fx_frame(0.0), self._fx_frame(0.00003), FX_POINT)
        assert mid["spread"].iloc[0] == 3

    def test_golds_point_would_have_destroyed_it(self):
        """Pins the actual bug, so nobody reintroduces a shared constant: the
        same data through gold's point is a spread column of zeros."""
        mid, _, _ = to_mid(self._fx_frame(0.0), self._fx_frame(0.00003), GOLD_POINT)
        assert (mid["spread"] == 0).all()

    def test_import_refuses_an_instrument_with_no_declared_point(self, sandbox):
        """Resolved before anything is read: we cannot write a `spread` column
        whose unit is unknown."""
        times = pd.date_range("2024-03-11", periods=3, freq="1min")
        for side in ("Ask", "Bid"):
            write_duka_csv(
                sandbox / "raw" / f"NOPEUSD_1 Min_{side}_2024.03.11_2024.03.11.csv",
                _rows(times),
            )
        with pytest.raises(KeyError, match="No point size declared"):
            import_dukascopy(
                bid_path=sandbox / "raw" / "NOPEUSD_1 Min_Bid_2024.03.11_2024.03.11.csv",
                ask_path=sandbox / "raw" / "NOPEUSD_1 Min_Ask_2024.03.11_2024.03.11.csv",
            )


def utc_gold_calendar(years=("2022", "2023", "2024"), shift_hours=0, dst_aware=True):
    """Synthesize the minute grid of a real gold calendar.

    Sessions run Sun 22:00 -> Fri 20:59 UTC under US daylight time and
    Sun 23:00 -> Fri 21:59 under standard time. `shift_hours` displaces the whole
    calendar (a wrong timezone); `dst_aware=False` freezes the boundary (a feed
    stamped in New York time, which does not shift on a UTC axis).
    """
    out = []
    for year in years:
        days = pd.date_range(f"{year}-01-01", f"{year}-12-31", freq="D")
        for day in days:
            if day.dayofweek == 5:
                continue
            daylight = 3 < day.month < 11
            offset = 0 if (daylight and dst_aware) else 1
            if day.dayofweek == 6:      # Sunday: the 2-hour reopen block
                start, n = day + pd.Timedelta(hours=22 + offset), 60 * (2 - offset)
            elif day.dayofweek == 4:    # Friday: midnight to the early close
                start, n = day, 60 * (21 + offset)
            else:
                start, n = day, 60 * 24
            if n <= 0:
                continue
            out.append(pd.date_range(start + pd.Timedelta(hours=shift_hours),
                                     periods=n, freq="1min"))
    return pd.DataFrame({"time": pd.DatetimeIndex(np.concatenate([x.values for x in out]))})


class TestVerifyClock:
    def test_genuine_utc_calendar_passes(self):
        errors, _ = verify_clock(utc_gold_calendar())
        assert errors == []

    def test_saturday_minutes_are_rejected(self):
        t = pd.date_range("2024-03-16 10:00", periods=60, freq="1min")  # a Saturday
        errors, _ = verify_clock(pd.DataFrame({"time": t}))
        assert any("Saturday" in e for e in errors)

    def test_shifted_zone_is_caught(self):
        errors, _ = verify_clock(utc_gold_calendar(shift_hours=-6))
        assert any("not UTC" in e for e in errors)

    def test_new_york_stamped_feed_is_caught_by_the_dst_shift(self):
        """The check that actually matters: a NY-stamped feed has a CONSTANT week
        boundary, where genuine UTC moves an hour across US DST. Absolute hours
        alone would not catch this."""
        errors, _ = verify_clock(utc_gold_calendar(dst_aware=False))
        assert any("shifts by exactly 1 hour" in e for e in errors)

    def test_holiday_half_days_warn_but_do_not_fail(self):
        """Regression: an outlier-count threshold failed the real export on 16
        early Fridays (Thanksgiving, Christmas Eve, July 3rd) despite a correct
        clock. Early closes are information, not a zone error."""
        cal = utc_gold_calendar()
        fridays = cal["time"].dt.dayofweek == 4
        early = fridays & (cal["time"].dt.date.astype(str).isin(["2024-11-29", "2023-11-24"]))
        cal = cal[~(early & (cal["time"].dt.hour >= 18))]
        errors, warnings = verify_clock(cal)
        assert errors == []
        assert any("close early" in w for w in warnings)


class TestGapSummary:
    def test_gaps_classified_by_shape(self):
        from btlab.data.dukascopy import summarize_m1_gaps

        t = (list(pd.date_range("2024-03-11 00:00", periods=60, freq="1min"))
             + list(pd.date_range("2024-03-11 01:02", periods=60, freq="1min"))   # 2min thin
             + list(pd.date_range("2024-03-11 03:02", periods=60, freq="1min")))  # 61min break
        g = summarize_m1_gaps(pd.DataFrame({"time": pd.DatetimeIndex(t)}))
        assert g["total"] == 2
        assert g["thin_ticks_under_10min"] == 1
        assert g["daily_break_55_to_70min"] == 1


class TestImport:
    def test_bid_ask_pair_materializes_every_timeframe(self, sandbox, monkeypatch):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        rows = week_of_minutes()
        write_duka_csv(sandbox / "raw" / BID_NAME, rows)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(rows))

        report = import_dukascopy(
            bid_path=sandbox / "raw" / BID_NAME,
            ask_path=sandbox / "raw" / ASK_NAME,
            timeframes=("M1", "M15", "H1", "H4", "D1"),
        )
        assert report.status == "imported", report.errors
        assert report.price_side == "mid"
        for tf in ("M1", "M15", "H1", "H4", "D1"):
            assert (sandbox / "store" / "XAUUSD" / f"{tf}.parquet").exists()
        assert report.timeframes["H1"]["derived_from"] == "M1"
        assert report.timeframes["H1"]["resample_rule"] == "1h"

    def test_meta_records_provenance_and_price_side(self, sandbox, monkeypatch):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        rows = week_of_minutes()
        write_duka_csv(sandbox / "raw" / BID_NAME, rows)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(rows))
        import_dukascopy(bid_path=sandbox / "raw" / BID_NAME,
                         ask_path=sandbox / "raw" / ASK_NAME, timeframes=("M1", "H1"))

        meta = json.loads((sandbox / "store" / "XAUUSD" / "H1.meta.json").read_text())
        assert meta["provider"] == "dukascopy"
        assert meta["price_side"] == "mid"
        assert set(meta["sha256"]) == {"bid", "ask"}
        assert all(len(h) == 64 for h in meta["sha256"].values())
        assert meta["spread_points"]["median"] == pytest.approx(0.4)

    def test_single_sided_is_refused_by_default(self, sandbox, monkeypatch):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        write_duka_csv(sandbox / "raw" / ASK_NAME, week_of_minutes())
        report = import_dukascopy(ask_path=sandbox / "raw" / ASK_NAME)
        assert report.status == "quarantined"
        assert any("one-sided" in e.lower() or "other side" in e for e in report.errors)
        assert not (sandbox / "store" / "XAUUSD").exists()

    def test_single_sided_allowed_explicitly_is_stamped_and_warned(self, sandbox, monkeypatch):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        write_duka_csv(sandbox / "raw" / ASK_NAME, week_of_minutes())
        report = import_dukascopy(ask_path=sandbox / "raw" / ASK_NAME,
                                  timeframes=("M1", "H1"), allow_single_sided=True)
        assert report.status == "imported", report.errors
        assert report.price_side == "ask"
        assert any("ONE-SIDED" in w for w in report.warnings)
        meta = json.loads((sandbox / "store" / "XAUUSD" / "H1.meta.json").read_text())
        assert meta["price_side"] == "ask"

    def test_bad_clock_quarantines_and_writes_nothing(self, sandbox, monkeypatch):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        write_duka_csv(sandbox / "raw" / ASK_NAME, saturday_minutes())
        report = import_dukascopy(ask_path=sandbox / "raw" / ASK_NAME, allow_single_sided=True)
        assert report.status == "quarantined"
        assert any("Saturday" in e for e in report.errors)
        assert not (sandbox / "store" / "XAUUSD").exists()

    def test_broken_ohlc_still_quarantines_when_undeclared(self, sandbox, monkeypatch):
        """The guarantee FEED_EXCLUSIONS must not weaken. Corruption outside a
        declared window is a hard error, not something quietly dropped."""
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        rows = week_of_minutes()
        broken = list(rows)
        t, o, h, l, c, v = broken[500]
        broken[500] = (t, o, l, h, c, v)  # high and low swapped
        write_duka_csv(sandbox / "raw" / BID_NAME, broken)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(broken))

        report = import_dukascopy(bid_path=sandbox / "raw" / BID_NAME,
                                  ask_path=sandbox / "raw" / ASK_NAME)
        assert report.status == "quarantined"
        assert any("high < low" in e for e in report.errors)
        assert not (sandbox / "store" / "XAUUSD").exists()

    def test_declared_exclusion_window_is_cut_reported_and_stamped(self, sandbox, monkeypatch):
        """A declared window turns a would-be quarantine into a documented hole.
        It must be cut BEFORE validation, counted, and named in the meta — a gap
        nobody declared is indistinguishable from missing history."""
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        rows = week_of_minutes()
        broken = list(rows)
        for i in range(600, 660):  # inside 2024-03-11 08:00-09:00
            t, o, h, l, c, v = broken[i]
            broken[i] = (t, o, l, h, c, v)  # high/low swapped: hard error
        write_duka_csv(sandbox / "raw" / BID_NAME, broken)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(broken))

        monkeypatch.setitem(
            dk.FEED_EXCLUSIONS, "XAUUSD",
            [("2024-03-11 08:00", "2024-03-11 09:00", "synthetic defect for this test")],
        )
        report = import_dukascopy(bid_path=sandbox / "raw" / BID_NAME,
                                  ask_path=sandbox / "raw" / ASK_NAME,
                                  timeframes=("M1", "H1"))

        assert report.status == "imported", report.errors
        assert len(report.exclusions_applied) == 1
        applied = report.exclusions_applied[0]
        assert applied["rows_dropped"] == 60
        assert "synthetic defect" in applied["reason"]
        assert "EXCLUDED" in report.summary()

        stored = pd.read_parquet(sandbox / "store" / "XAUUSD" / "M1.parquet")
        window = stored["time"].between(pd.Timestamp("2024-03-11 08:00"),
                                        pd.Timestamp("2024-03-11 08:59"))
        assert not window.any()
        meta = json.loads((sandbox / "store" / "XAUUSD" / "M1.meta.json").read_text())
        assert meta["exclusions_applied"][0]["rows_dropped"] == 60

    def test_exclusion_leaves_a_real_gap_rather_than_inventing_bars(self, sandbox, monkeypatch):
        """Invariant 8: a period with no source minutes produces NO bar. The
        excluded hour must not come back as a forward-filled flat candle."""
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        rows = week_of_minutes()
        write_duka_csv(sandbox / "raw" / BID_NAME, rows)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(rows))
        monkeypatch.setitem(
            dk.FEED_EXCLUSIONS, "XAUUSD",
            [("2024-03-11 08:00", "2024-03-11 09:00", "synthetic defect for this test")],
        )
        import_dukascopy(bid_path=sandbox / "raw" / BID_NAME,
                         ask_path=sandbox / "raw" / ASK_NAME, timeframes=("M1", "H1"))

        h1 = pd.read_parquet(sandbox / "store" / "XAUUSD" / "H1.parquet")
        assert not (h1["time"] == pd.Timestamp("2024-03-11 08:00")).any()
        assert (h1["time"] == pd.Timestamp("2024-03-11 09:00")).any()

    def test_meta_stamps_the_point_the_spread_was_written_with(self, sandbox, monkeypatch):
        """Reading the spread column back correctly must not depend on a lookup
        table that could later be edited."""
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        monkeypatch.setattr(dk, "QUARANTINE_DIR", sandbox / "quarantine")
        rows = week_of_minutes()
        write_duka_csv(sandbox / "raw" / BID_NAME, rows)
        write_duka_csv(sandbox / "raw" / ASK_NAME,
                       ask_side(rows))
        import_dukascopy(bid_path=sandbox / "raw" / BID_NAME,
                         ask_path=sandbox / "raw" / ASK_NAME, timeframes=("M1",))

        meta = json.loads((sandbox / "store" / "XAUUSD" / "M1.meta.json").read_text())
        assert meta["spread_point"] == 0.001
        stored = pd.read_parquet(sandbox / "store" / "XAUUSD" / "M1.parquet")
        assert stored["spread"].iloc[0] * meta["spread_point"] == pytest.approx(0.4)

    def test_mismatched_instruments_refused(self, sandbox, monkeypatch):
        monkeypatch.setattr(dk, "RAW_DIR", sandbox / "raw")
        bid = sandbox / "raw" / "EURUSD_1 Min_Bid_2014.01.14_2026.07.17.csv"
        write_duka_csv(bid, week_of_minutes())
        write_duka_csv(sandbox / "raw" / ASK_NAME, week_of_minutes())
        with pytest.raises(ValueError, match="different instruments"):
            import_dukascopy(bid_path=bid, ask_path=sandbox / "raw" / ASK_NAME)


class TestMt5ImporterCoexistence:
    def test_import_all_skips_dukascopy_instead_of_crashing(self, sandbox, capsys):
        """Regression: parse_filename ran outside import_csv's try, so a Dukascopy
        file in data/raw/ aborted the whole MT5 batch with an uncaught ValueError."""
        from tests.conftest import write_daily_csv

        write_duka_csv(sandbox / "raw" / ASK_NAME, week_of_minutes())
        write_daily_csv(sandbox / "raw" / "XAUUSDm_Daily_201401140000_202607170000.csv",
                        [("2014.01.14", 1253.9, 1255.0, 1241.6, 1243.3)])

        reports = import_all(raw_dir=sandbox / "raw")
        assert [r.pair for r in reports] == ["XAUUSDm"]
        assert reports[0].status == "imported"
        assert "Dukascopy" in capsys.readouterr().out
