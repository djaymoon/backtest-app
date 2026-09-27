"""tools/dump_d1_fixture.py — the CSV the blind fixtures are marked from.

Two things here are guards rather than conveniences, and both are tested as
such: the column order (a label read as a trading day is wrong by a day) and
`--truncate-at` (a mark made with C4 on screen is not independent evidence about
the C4 guard).
"""

import importlib.util
import math

import pandas as pd
import pytest

from btlab.data.resample import resample_candles
from btlab.instruments import point_size
from btlab.paths import PROJECT_ROOT
from tests.test_session_store import make_m1

_spec = importlib.util.spec_from_file_location(
    "dump_d1_fixture", PROJECT_ROOT / "tools" / "dump_d1_fixture.py")
dfx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dfx)

PAIR = "EURUSD"          # must be a real entry in config/instruments.yaml


@pytest.fixture
def store(sandbox):
    """A synthetic D1NY store plus the M1 it was derived from."""
    m1 = make_m1("2021-10-31", 20)
    bars, _ = resample_candles(m1, "D1NY")
    dest = sandbox / "store" / PAIR
    dest.mkdir(parents=True, exist_ok=True)
    m1.to_parquet(dest / "M1.parquet", index=False)
    bars.to_parquet(dest / "D1NY.parquet", index=False)
    return bars


class TestShape:
    def test_column_order_puts_the_trading_day_first(self, store):
        out = dfx.dump(PAIR, "D1NY")
        assert list(out.columns) == [
            "session_date", "bin_label", "open", "high", "low", "close", "source_minutes"]
        assert out.columns[0] == "session_date" and out.columns[1] == "bin_label"

    def test_session_date_and_bin_label_are_a_day_apart(self, store):
        """The reason the order matters: the bin covering MONDAY's session is
        LABELLED Sunday, so a CSV led by the label invites marking it wrong."""
        out = dfx.dump(PAIR, "D1NY")
        session = pd.to_datetime(out["session_date"])
        label = pd.to_datetime(out["bin_label"])
        assert (session.dt.normalize() > label.dt.normalize()).all()
        assert (session.dt.dayofweek.isin([0, 1, 2, 3, 4])).all()      # Mon-Fri
        assert (label.dt.dayofweek.isin([6, 0, 1, 2, 3])).all()        # Sun-Thu

    def test_source_minutes_matches_the_bars(self, store):
        out = dfx.dump(PAIR, "D1NY")
        assert (out["source_minutes"] == 1440).all()

    def test_output_is_at_the_declared_precision(self, store):
        out = dfx.dump(PAIR, "D1NY")
        dp = dfx.quote_decimals(PAIR)
        for col in ("open", "high", "low", "close"):
            assert (out[col] == out[col].round(dp)).all()

    def test_float_noise_is_removed_so_an_exact_tie_stays_visible(self, sandbox):
        """The guard this rounding exists for.

        Two prices that are EQUAL as quoted can differ in their float
        representation and print differently, which hides a tie. Ties are what
        the strict-vs-inclusive rules in docs/definitions.md turn on, and §ME-C
        makes them a mandatory blind-fixture category — so the CSV must show
        them. NOTE the synthetic store here is deliberately off the instrument's
        half-point grid; the real stores sit on it to within 2.2e-16, which is
        measured in the tool's own docstring rather than asserted on a fixture
        that could not fail.
        """
        m1 = make_m1("2021-10-31", 4)
        bars, _ = resample_candles(m1, "D1NY")
        # One ULP apart — the same size as the 2.2e-16 deviation measured on the
        # real EURUSD store, and far below anything a 5-decimal quote expresses.
        clean = 1.13399
        noisy = math.nextafter(clean, 2.0)
        assert noisy != clean and abs(noisy - clean) < point_size(PAIR) / 1e6
        bars.loc[0, "high"] = noisy
        bars.loc[1, "high"] = clean
        dest = sandbox / "store" / PAIR
        dest.mkdir(parents=True, exist_ok=True)
        m1.to_parquet(dest / "M1.parquet", index=False)
        bars.to_parquet(dest / "D1NY.parquet", index=False)

        out = dfx.dump(PAIR, "D1NY")
        assert out["high"].iloc[0] == out["high"].iloc[1]      # the tie is now visible
        csv = out.to_csv(index=False).splitlines()
        assert csv[1].split(",")[3] == csv[2].split(",")[3] == "1.13399"

    def test_decimals_are_one_past_the_point(self):
        assert dfx.quote_decimals("EURUSD") == 6      # point 1e-05, mid on 5e-06
        assert dfx.quote_decimals("XAUUSD") == 4      # point 0.001, mid on 0.0005

    def test_an_undeclared_instrument_refuses(self, sandbox):
        with pytest.raises(Exception):
            dfx.quote_decimals("NOTAPAIR")


class TestTruncation:
    def test_later_trading_days_are_withheld(self, store):
        full = dfx.dump(PAIR, "D1NY")
        cut = full["session_date"].iloc[6]
        out = dfx.dump(PAIR, "D1NY", truncate_at=cut)
        assert out["session_date"].tolist() == full["session_date"].tolist()[:7]
        assert cut in set(out["session_date"])                 # the cut day is KEPT
        assert full["session_date"].iloc[7] not in set(out["session_date"])

    def test_cutting_at_c3_hides_c4(self, store):
        """The whole point: mark C1-C3 with C4 physically absent from the file."""
        full = dfx.dump(PAIR, "D1NY")
        c1, c2, c3, c4 = full["session_date"].iloc[2:6]
        out = dfx.dump(PAIR, "D1NY", truncate_at=c3)
        assert {c1, c2, c3} <= set(out["session_date"])
        assert c4 not in set(out["session_date"])

    def test_a_cut_before_the_window_raises_rather_than_writing_nothing(self, store):
        with pytest.raises(ValueError, match="before every trading day"):
            dfx.dump(PAIR, "D1NY", truncate_at="1999-01-01")

    def test_no_truncation_returns_everything(self, store):
        assert len(dfx.dump(PAIR, "D1NY")) == len(store)


class TestSplitDiscipline:
    def test_a_window_outside_the_split_raises(self, store):
        """Enforced by going through load_candles, not re-implemented here."""
        from btlab.data.loader import SplitBoundsError

        with pytest.raises(SplitBoundsError):
            dfx.dump(PAIR, "D1NY", mode="train", end="2024-01-01")   # sandbox train ends 2023

    def test_holdout_needs_the_explicit_flag(self, store):
        from btlab.data.loader import HoldoutAccessError

        with pytest.raises(HoldoutAccessError):
            dfx.dump(PAIR, "D1NY", mode="holdout")

    def test_default_mode_is_train(self, store):
        """Blind fixtures are train-only; the default must not have to be typed."""
        assert dfx.dump(PAIR, "D1NY").equals(dfx.dump(PAIR, "D1NY", mode="train"))


class TestCli:
    def test_writes_a_file_and_reports_to_stderr(self, store, sandbox, capsys):
        out = sandbox / "wk.csv"
        assert dfx.main(["--pair", PAIR, "--tf", "D1NY", "--out", str(out)]) == 0
        text = out.read_text(encoding="utf-8")
        assert text.splitlines()[0] == (
            "session_date,bin_label,open,high,low,close,source_minutes")
        err = capsys.readouterr().err
        assert "train split" in err and str(out) in err

    def test_truncation_is_announced(self, store, sandbox, capsys):
        full = dfx.dump(PAIR, "D1NY")
        cut = full["session_date"].iloc[3]
        dfx.main(["--pair", PAIR, "--tf", "D1NY", "--truncate-at", cut,
                  "--out", str(sandbox / "cut.csv")])
        assert "TRUNCATED" in capsys.readouterr().err

    def test_csv_goes_to_stdout_when_no_out_given(self, store, capsys):
        assert dfx.main(["--pair", PAIR, "--tf", "D1NY"]) == 0
        captured = capsys.readouterr()
        assert captured.out.startswith("session_date,bin_label,")
        assert "bars" in captured.err          # summary stays off stdout
