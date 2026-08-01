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
from btlab.data.importer import import_all


ASK_NAME = "XAUUSD_1 Min_Ask_2014.01.14_2026.07.17.csv"
BID_NAME = "XAUUSD_1 Min_Bid_2014.01.14_2026.07.17.csv"


def write_duka_csv(path, rows, header="Time (UTC),Open,High,Low,Close,Volume "):
    """rows: (ts_str, o, h, l, c, volume) tuples."""
    lines = [header] + [",".join(str(v) for v in r) for r in rows]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def _rows(times, price=2000.0, vol=0.01):
    return [(ts.strftime("%Y.%m.%d %H:%M:%S"), price, price + 0.5, price - 0.5, price + 0.2, vol)
            for ts in times]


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


class TestToMid:
    def _frame(self, offset, times=None, vol=0.01):
        t = times if times is not None else pd.date_range("2024-03-11", periods=3, freq="1min")
        return pd.DataFrame({
            "time": t, "open": 2000.0 + offset, "high": 2001.0 + offset,
            "low": 1999.0 + offset, "close": 2000.5 + offset,
            "tick_volume": 0, "real_volume": vol, "spread": 0,
        })

    def test_mid_is_the_average_of_both_sides(self):
        mid, unpaired, stats = to_mid(self._frame(0.0), self._frame(0.4))
        assert unpaired == 0
        assert mid["open"].iloc[0] == pytest.approx(2000.2)
        assert mid["close"].iloc[0] == pytest.approx(2000.7)

    def test_observed_spread_recorded_in_mt5_points(self):
        mid, _, stats = to_mid(self._frame(0.0), self._frame(0.4))
        assert mid["spread"].iloc[0] == 400  # 0.400 / 0.001
        assert stats["median"] == pytest.approx(0.4)
        assert stats["negative_minutes"] == 0

    def test_minutes_present_on_only_one_side_are_dropped(self):
        bid = self._frame(0.0, pd.date_range("2024-03-11", periods=3, freq="1min"))
        ask = self._frame(0.4, pd.date_range("2024-03-11 00:01", periods=3, freq="1min"))
        mid, unpaired, _ = to_mid(bid, ask)
        assert len(mid) == 2 and unpaired == 2

    def test_inverted_quote_is_clamped_and_counted(self):
        mid, _, stats = to_mid(self._frame(0.4), self._frame(0.0))  # bid above ask
        assert stats["negative_minutes"] == 3
        assert (mid["spread"] == 0).all()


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
                       [(t, o + .4, h + .4, l + .4, c + .4, v) for t, o, h, l, c, v in rows])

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
                       [(t, o + .4, h + .4, l + .4, c + .4, v) for t, o, h, l, c, v in rows])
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
