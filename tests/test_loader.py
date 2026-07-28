import pandas as pd
import pytest

import btlab.data.loader as loader_mod
from btlab.data.loader import load_candles, HoldoutAccessError, SplitBoundsError
from tests.conftest import make_store_parquet

# Business days spanning all three splits (train <2023 | validation 2023-24 | holdout >=2025)
TIMES = pd.bdate_range("2021-01-01", "2026-06-30")


@pytest.fixture
def store(sandbox):
    make_store_parquet(sandbox / "store", "XAUUSDm", "D1", TIMES)
    return sandbox


class TestSplitEnforcement:
    def test_train_is_truncated(self, store):
        df = load_candles("XAUUSDm", "D1", mode="train")
        assert df["time"].max() < pd.Timestamp("2023-01-01")
        assert len(df) > 0

    def test_validation_window(self, store):
        df = load_candles("XAUUSDm", "D1", mode="validation")
        assert df["time"].min() >= pd.Timestamp("2023-01-01")
        assert df["time"].max() < pd.Timestamp("2025-01-01")

    def test_holdout_refused_by_default(self, store):
        with pytest.raises(HoldoutAccessError):
            load_candles("XAUUSDm", "D1", mode="holdout")

    def test_holdout_with_explicit_override(self, store):
        df = load_candles("XAUUSDm", "D1", mode="holdout", allow_holdout=True)
        assert df["time"].min() >= pd.Timestamp("2025-01-01")

    def test_peeking_past_boundary_raises(self, store):
        # asking train mode for data past the train boundary must fail loudly
        with pytest.raises(SplitBoundsError):
            load_candles("XAUUSDm", "D1", mode="train", end="2024-06-01")

    def test_peeking_before_boundary_raises(self, store):
        with pytest.raises(SplitBoundsError):
            load_candles("XAUUSDm", "D1", mode="validation", start="2022-01-01")

    def test_narrowing_inside_split_ok(self, store):
        df = load_candles("XAUUSDm", "D1", mode="train", start="2022-01-01", end="2022-07-01")
        assert df["time"].min() >= pd.Timestamp("2022-01-01")
        assert df["time"].max() < pd.Timestamp("2022-07-01")

    def test_display_mode_full_range(self, store):
        df = load_candles("XAUUSDm", "D1", mode="display")
        assert len(df) == len(TIMES)

    def test_unknown_mode_rejected(self, store):
        with pytest.raises(ValueError):
            load_candles("XAUUSDm", "D1", mode="everything")

    def test_missing_pair_helpful_error(self, store):
        with pytest.raises(FileNotFoundError):
            load_candles("EURUSDm", "D1", mode="train")


class TestSplitsConfig:
    def test_overlapping_splits_rejected(self, store, monkeypatch, tmp_path):
        bad = tmp_path / "bad_splits.yaml"
        bad.write_text(
            "splits:\n"
            "  train:\n    start: null\n    end: 2024-01-01\n"
            "  validation:\n    start: 2023-01-01\n    end: 2025-01-01\n"
            "  holdout:\n    start: 2025-01-01\n    end: null\n"
        )
        monkeypatch.setattr(loader_mod, "SPLITS_FILE", bad)
        loader_mod.get_splits.cache_clear()
        with pytest.raises(ValueError, match="train.end"):
            load_candles("XAUUSDm", "D1", mode="train")
