import json

import pandas as pd
import pytest

from btlab.data.importer import parse_filename, read_mt5_csv, import_csv
from btlab.data.validation import merge_sunday_into_monday
from tests.conftest import write_daily_csv, write_intraday_csv


class TestParseFilename:
    def test_daily(self):
        assert parse_filename("XAUUSDm_Daily_201401140000_202607170000.csv") == ("XAUUSDm", "D1")

    def test_intraday(self):
        assert parse_filename("EURUSDm_M15_202001010000_202601010000.csv") == ("EURUSDm", "M15")

    def test_h4(self):
        assert parse_filename("GBPUSDm_H4_202001010000_202601010000.csv") == ("GBPUSDm", "H4")

    def test_garbage_rejected(self):
        with pytest.raises(ValueError):
            parse_filename("random_file.csv")


class TestReadCsv:
    def test_daily_format(self, sandbox):
        p = sandbox / "raw" / "XAUUSDm_Daily_201401140000_202607170000.csv"
        write_daily_csv(p, [("2014.01.14", 1253.9, 1255.0, 1241.6, 1243.3)])
        df = read_mt5_csv(p)
        assert list(df.columns) == [
            "time", "open", "high", "low", "close", "tick_volume", "real_volume", "spread",
        ]
        assert df["time"].iloc[0] == pd.Timestamp("2014-01-14")
        assert df["open"].iloc[0] == 1253.9

    def test_intraday_format(self, sandbox):
        p = sandbox / "raw" / "XAUUSDm_M15_202401010000_202501010000.csv"
        write_intraday_csv(p, [("2024.01.02", "01:15:00", 2064.1, 2065.2, 2063.8, 2064.9)])
        df = read_mt5_csv(p)
        assert df["time"].iloc[0] == pd.Timestamp("2024-01-02 01:15:00")
        assert df["spread"].iloc[0] == 130


class TestImportValidation:
    def test_happy_path_writes_store_and_meta(self, sandbox):
        p = sandbox / "raw" / "XAUUSDm_Daily_201401140000_202607170000.csv"
        write_daily_csv(
            p,
            [
                ("2014.01.14", 1253.9, 1255.0, 1241.6, 1243.3),
                ("2014.01.15", 1243.3, 1243.9, 1234.2, 1240.9),
            ],
        )
        report = import_csv(p)
        assert report.status == "imported"
        assert report.rows == 2
        dest = sandbox / "store" / "XAUUSDm" / "D1.parquet"
        assert dest.exists()
        meta = json.loads(dest.with_suffix(".meta.json").read_text())
        assert meta["sha256"] == report.sha256 and len(report.sha256) == 64

    def test_duplicate_timestamps_quarantined(self, sandbox):
        p = sandbox / "raw" / "XAUUSDm_Daily_201401140000_202607170000.csv"
        write_daily_csv(
            p,
            [
                ("2014.01.14", 1253.9, 1255.0, 1241.6, 1243.3),
                ("2014.01.14", 1243.3, 1243.9, 1234.2, 1240.9),
            ],
        )
        report = import_csv(p)
        assert report.status == "quarantined"
        assert any("duplicate" in e for e in report.errors)
        assert not (sandbox / "store" / "XAUUSDm" / "D1.parquet").exists()
        assert (sandbox / "quarantine" / f"{p.name}.report.json").exists()

    def test_high_below_low_quarantined(self, sandbox):
        p = sandbox / "raw" / "XAUUSDm_Daily_201401140000_202607170000.csv"
        write_daily_csv(p, [("2014.01.14", 1250.0, 1240.0, 1255.0, 1250.0)])
        report = import_csv(p)
        assert report.status == "quarantined"

    def test_weekend_gap_no_warning(self, sandbox):
        # Fri 2024-01-05 -> Mon 2024-01-08 spans a Saturday: expected, no warning
        p = sandbox / "raw" / "XAUUSDm_Daily_202401050000_202401080000.csv"
        write_daily_csv(
            p,
            [
                ("2024.01.05", 2040, 2045, 2035, 2042),
                ("2024.01.08", 2042, 2050, 2040, 2048),
            ],
        )
        report = import_csv(p)
        assert report.status == "imported"
        assert report.warnings == []

    def test_midweek_gap_warns_but_imports(self, sandbox):
        # Tue -> Thu with no Saturday in between: flagged, still imported
        p = sandbox / "raw" / "XAUUSDm_Daily_202401020000_202401040000.csv"
        write_daily_csv(
            p,
            [
                ("2024.01.02", 2040, 2045, 2035, 2042),
                ("2024.01.04", 2042, 2050, 2040, 2048),
            ],
        )
        report = import_csv(p)
        assert report.status == "imported"
        assert any("non-weekend gap" in w for w in report.warnings)


class TestSundayMerge:
    def test_merge_into_monday(self):
        df = pd.DataFrame(
            {
                "time": pd.to_datetime(["2014-01-19", "2014-01-20"]),  # Sun, Mon
                "open": [1253.8, 1256.1],
                "high": [1260.7, 1258.0],
                "low": [1251.2, 1251.8],
                "close": [1256.1, 1255.1],
                "tick_volume": [3730, 30868],
                "real_volume": [0, 0],
                "spread": [0, 0],
            }
        )
        out = merge_sunday_into_monday(df)
        assert len(out) == 1
        row = out.iloc[0]
        assert row["time"] == pd.Timestamp("2014-01-20")
        assert row["open"] == 1253.8  # Sunday open
        assert row["high"] == 1260.7  # Sunday high extended
        assert row["close"] == 1255.1  # Monday close
        assert row["tick_volume"] == 3730 + 30868
