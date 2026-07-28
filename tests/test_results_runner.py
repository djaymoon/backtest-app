"""Results store roundtrip + headless batch runner end-to-end (sandboxed)."""

import numpy as np
import pandas as pd
import pytest

from btlab.results.store import list_runs, load_run, delete_run
from btlab.runner import run_batch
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
