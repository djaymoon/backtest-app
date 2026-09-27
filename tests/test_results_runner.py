"""Results store roundtrip + headless batch runner end-to-end (sandboxed)."""

import numpy as np
import pandas as pd
import pytest

from btlab.results.store import list_runs, load_run, delete_run
from btlab.runner import run_batch, run_one
from tests.conftest import make_store_parquet


@pytest.fixture
def trending_store(sandbox):
    """Store data with a visible up-then-down trend so ma_cross actually trades."""
    times = pd.bdate_range("2021-01-01", "2022-12-30")
    n = len(times)
    wave = 1800 + 200 * np.sin(np.arange(n) / 25.0)  # slow oscillation -> several crosses
    df = pd.DataFrame(
        {
            "time": times,
            "open": wave,
            "high": wave + 2,
            "low": wave - 2,
            "close": wave + 1,
            "tick_volume": 100,
            "real_volume": 0,
            "spread": 0,
        }
    )
    dest = sandbox / "store" / "XAUUSDm"
    dest.mkdir(parents=True)
    df.to_parquet(dest / "D1.parquet", index=False)
    return sandbox


@pytest.fixture
def spanning_store(sandbox):
    """Same wave, but spanning the train/validation boundary so warmup has
    something on the other side of it to reach back into."""
    times = pd.bdate_range("2021-01-01", "2024-12-31")
    n = len(times)
    wave = 1800 + 200 * np.sin(np.arange(n) / 25.0)
    df = pd.DataFrame(
        {
            "time": times,
            "open": wave,
            "high": wave + 2,
            "low": wave - 2,
            "close": wave + 1,
            "tick_volume": 100,
            "real_volume": 0,
            "spread": 0,
        }
    )
    dest = sandbox / "store" / "XAUUSDm"
    dest.mkdir(parents=True)
    df.to_parquet(dest / "D1.parquet", index=False)
    return sandbox


SMOKE = {
    "mode": "train",
    "starting_equity": 10_000,
    "runs": [
        {
            "strategy": "ma_cross",
            "pairs": ["XAUUSDm"],
            "param_sets": [
                {"fast": 5, "slow": 20, "sl_distance": 100.0},
                {"fast": 10, "slow": 30, "sl_distance": 100.0},
            ],
        }
    ],
}


class TestRunnerEndToEnd:
    def test_batch_produces_recorded_runs(self, trending_store):
        run_ids = run_batch(SMOKE)
        assert len(run_ids) == 2

        runs = list_runs()
        assert len(runs) == 2
        assert set(runs["strategy"]) == {"ma_cross"}
        assert set(runs["mode"]) == {"train"}

        record = load_run(run_ids[0])
        # reproducibility: exact params, costs, split mode all on the record
        assert record["meta"]["params"] == {"fast": 5, "slow": 20, "sl_distance": 100.0}
        assert record["meta"]["costs"]["pair"] == "XAUUSDm"
        assert record["meta"]["strategy_version"] == "1.0"
        assert "XAUUSDm/D1" in record["meta"]["data_hashes"]
        assert len(record["equity"]) > 0
        assert record["meta"]["trade_count"] == len(record["trades"])
        assert record["meta"]["trade_count"] > 0  # the wave data must actually trade

    def test_filters(self, trending_store):
        run_batch(SMOKE)
        assert len(list_runs(strategy="ma_cross", pair="XAUUSDm", mode="train")) == 2
        assert len(list_runs(strategy="nope")) == 0

    def test_delete_run(self, trending_store):
        run_ids = run_batch(SMOKE)
        delete_run(run_ids[0])
        assert len(list_runs()) == 1
        with pytest.raises(KeyError):
            load_run(run_ids[0])

    def test_holdout_config_refused_without_flag(self, trending_store):
        config = dict(SMOKE, mode="holdout")
        with pytest.raises(SystemExit):
            run_batch(config)

    def test_display_mode_config_refused(self, trending_store):
        """`display` loads the full store with no tradable boundary. The loader
        is right to offer it (the dashboard needs it); the runner must refuse
        it. Guards invariant 1 at the one point it was still open."""
        config = dict(SMOKE, mode="display")
        with pytest.raises(SystemExit, match="display"):
            run_batch(config)
        assert len(list_runs()) == 0  # refused BEFORE any run was written

    def test_display_mode_refused_even_with_allow_holdout(self, trending_store):
        """--allow-holdout unlocks holdout, not 'anything outside the splits'."""
        with pytest.raises(SystemExit, match="display"):
            run_batch(dict(SMOKE, mode="display"), allow_holdout=True)

    def test_unknown_mode_names_itself_and_the_permitted_set(self, trending_store):
        with pytest.raises(SystemExit, match="typo") as exc:
            run_batch(dict(SMOKE, mode="typo"))
        for permitted in ("train", "validation", "holdout"):
            assert permitted in str(exc.value)

    def test_run_one_refuses_display_directly(self, trending_store):
        """run_batch delegates here, but run_one is reachable without a config."""
        with pytest.raises(SystemExit, match="display"):
            run_one(
                strategy_name="ma_cross",
                pair="XAUUSDm",
                params={"fast": 5, "slow": 20, "sl_distance": 100.0},
                mode="display",
            )

    def test_undeclared_param_in_config_fails(self, trending_store):
        config = {
            "mode": "train",
            "runs": [
                {"strategy": "ma_cross", "pairs": ["XAUUSDm"], "params": {"mystery": 1}}
            ],
        }
        from btlab.engine.registry import ParamError

        with pytest.raises(ParamError):
            run_batch(config)


class TestWarmup:
    """End-to-end: warmup must buy indicator history WITHOUT buying trades.

    The loader half is tested in test_loader.py and the Feed half in
    test_feed.py; this is the property that actually matters, asserted on the
    recorded artifacts a person would go on to read.
    """

    CONFIG = {
        "mode": "validation",
        "starting_equity": 10_000,
        "runs": [
            {
                "strategy": "ma_cross",
                "pairs": ["XAUUSDm"],
                "params": {"fast": 5, "slow": 20, "sl_distance": 100.0},
            }
        ],
    }

    def test_no_trade_opens_before_the_split_boundary(self, spanning_store):
        config = dict(self.CONFIG, warmup="200D")
        record = load_run(run_batch(config)[0])
        assert len(record["trades"]) > 0
        assert record["trades"]["entry_time"].min() >= pd.Timestamp("2023-01-01")

    def test_no_trade_opens_before_a_start_override(self, spanning_store):
        # The composition case: warmup anchors to `start`, not the split edge,
        # so trading begins at the override and not 200 days earlier.
        config = {
            **self.CONFIG,
            "warmup": "200D",
            "runs": [dict(self.CONFIG["runs"][0], start="2024-01-01")],
        }
        record = load_run(run_batch(config)[0])
        assert len(record["trades"]) > 0
        assert record["trades"]["entry_time"].min() >= pd.Timestamp("2024-01-01")

    def test_equity_curve_and_data_start_exclude_warmup_bars(self, spanning_store):
        record = load_run(run_batch(dict(self.CONFIG, warmup="200D"))[0])
        assert record["equity"]["time"].min() >= pd.Timestamp("2023-01-01")
        assert pd.Timestamp(record["meta"]["data_start"]) >= pd.Timestamp("2023-01-01")

    def test_warmup_removes_the_cold_start_dead_zone(self, spanning_store):
        # The reason the feature exists. ma_cross returns None until it has
        # `slow + 1` bars, so a 200-period MA costs a cold run ~10 months of the
        # split it is being scored on. Warmed, those bars are spent BEFORE the
        # boundary and the strategy is live from the first tradable candle.
        slow = {
            "mode": "validation",
            "starting_equity": 10_000,
            "runs": [
                {
                    "strategy": "ma_cross",
                    "pairs": ["XAUUSDm"],
                    "params": {"fast": 20, "slow": 200, "sl_distance": 100.0},
                }
            ],
        }
        cold = load_run(run_batch(slow)[0])
        warm = load_run(run_batch(dict(slow, warmup="400D"))[0])
        assert warm["trades"]["entry_time"].min() < cold["trades"]["entry_time"].min()
        # and the warmed run still respects the boundary
        assert warm["trades"]["entry_time"].min() >= pd.Timestamp("2023-01-01")

    def test_warmup_is_recorded_on_the_run_row(self, spanning_store):
        cold = load_run(run_batch(self.CONFIG)[0])
        warm = load_run(run_batch(dict(self.CONFIG, warmup="200D"))[0])
        assert cold["meta"]["warmup"] is None
        assert warm["meta"]["warmup"] == "200D"
