import pandas as pd
import pytest

import btlab.data.loader as loader_mod
from btlab.data.loader import load_candles, split_start, HoldoutAccessError, SplitBoundsError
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


class TestWarmup:
    """Warmup is the ONE sanctioned backward read past a split boundary: it
    primes indicators with history the strategy would genuinely have had in real
    time. The bars it loads must never be tradable — that half is enforced by
    Feed/engine (see TestWarmupIsNotTradable in tests/test_feed.py)."""

    def test_extends_window_backward_by_exactly_the_duration(self, store):
        cold = load_candles("XAUUSDm", "D1", mode="validation")
        warm = load_candles("XAUUSDm", "D1", mode="validation", warmup="90D")
        assert cold["time"].min() >= pd.Timestamp("2023-01-01")
        assert warm["time"].min() < pd.Timestamp("2023-01-01")
        # nothing earlier than the boundary minus the warmup ever appears
        assert warm["time"].min() >= pd.Timestamp("2023-01-01") - pd.Timedelta("90D")
        assert len(warm) > len(cold)

    def test_does_not_extend_forward(self, store):
        warm = load_candles("XAUUSDm", "D1", mode="validation", warmup="90D")
        assert warm["time"].max() < pd.Timestamp("2025-01-01")

    def test_anchors_to_the_start_override_not_the_split_edge(self, store):
        # This is the bug the split_start() helper exists to prevent: anchoring
        # warmup (and tradable_from) to the split edge when the caller narrowed
        # the window would reach back a year instead of 90 days.
        warm = load_candles(
            "XAUUSDm", "D1", mode="validation", start="2024-01-01", warmup="90D"
        )
        assert warm["time"].min() >= pd.Timestamp("2024-01-01") - pd.Timedelta("90D")
        assert warm["time"].min() < pd.Timestamp("2024-01-01")
        assert split_start("validation", "2024-01-01") == pd.Timestamp("2024-01-01")

    def test_noop_when_the_split_has_no_left_edge(self, store):
        # train starts at null: there is nothing to warm up from.
        cold = load_candles("XAUUSDm", "D1", mode="train")
        warm = load_candles("XAUUSDm", "D1", mode="train", warmup="90D")
        assert len(warm) == len(cold)
        assert split_start("train") is None

    def test_rejected_in_display_mode(self, store):
        with pytest.raises(ValueError, match="display"):
            load_candles("XAUUSDm", "D1", mode="display", warmup="90D")

    def test_negative_warmup_rejected(self, store):
        with pytest.raises(ValueError, match="non-negative"):
            load_candles("XAUUSDm", "D1", mode="validation", warmup="-30D")

    def test_does_not_bypass_the_bounds_check(self, store):
        # warmup relaxes the RESULT of the bounds check, never the check itself:
        # an out-of-split request still fails loudly.
        with pytest.raises(SplitBoundsError):
            load_candles("XAUUSDm", "D1", mode="validation", start="2022-01-01", warmup="90D")

    def test_split_start_returns_the_split_edge_by_default(self, store):
        assert split_start("validation") == pd.Timestamp("2023-01-01")
        assert split_start("holdout") == pd.Timestamp("2025-01-01")
        assert split_start("display") is None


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
