"""End-to-end: a macro-aware strategy through the runner.

Proves the whole path is wired — strategy declaration -> runner loads exactly
that macro universe -> MacroFeed enforces release time -> the run row records
what was used. The strategy lives in a sandboxed strategies/ dir so the real
one stays untouched.
"""

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

import btlab.engine.registry as registry_mod
from btlab.macro.events import MacroEvent
from btlab.results.store import load_run
from btlab.runner import run_batch
from tests.conftest import make_macro_store

UTC = timezone.utc

STRATEGY_SRC = '''
from btlab.engine import Strategy, EntrySignal

class MacroProbe(Strategy):
    name = "macro_probe"
    version = "1.0"
    timeframes = ["D1"]
    uses_macro = True
    macro_scopes = ["USD"]
    macro_impacts = ["high"]

    def on_bar(self, ctx):
        # record what macro looked like on every bar, for the test to inspect
        released = ctx.macro(scope="USD")
        ahead = ctx.macro_ahead(__import__("pandas").Timedelta(days=2), scope="USD")
        SEEN.append({
            "time": ctx.time,
            "released": released["key"].tolist(),
            "released_actuals": released["actual"].tolist(),
            "ahead": ahead["key"].tolist(),
            "ahead_actuals": ahead["actual"].tolist(),
        })
        return None

SEEN = []
'''

PARAMS_YAML = "name: macro_probe\nparams: {}\n"


@pytest.fixture
def macro_strategy(sandbox, monkeypatch):
    """A sandboxed strategies/ dir holding one macro-aware strategy."""
    strategies = sandbox / "strategies"
    pkg = strategies / "macro_probe"
    pkg.mkdir(parents=True)
    (pkg / "strategy.py").write_text(STRATEGY_SRC)
    (pkg / "params.yaml").write_text(PARAMS_YAML)
    monkeypatch.setattr(registry_mod, "STRATEGIES_DIR", strategies)

    times = pd.bdate_range("2020-01-01", "2020-01-10")
    wave = np.full(len(times), 1800.0)
    df = pd.DataFrame({
        "time": times, "open": wave, "high": wave + 2, "low": wave - 2,
        "close": wave + 1, "tick_volume": 100, "real_volume": 0, "spread": 0,
    })
    dest = sandbox / "store" / "XAUUSDm"
    dest.mkdir(parents=True)
    df.to_parquet(dest / "D1.parquet", index=False)
    return sandbox


def _cal(key, when, scope="USD", impact="high", actual=1.0):
    ts = datetime(*when, tzinfo=UTC)
    return MacroEvent(source="mt5_calendar", kind="calendar", scope=scope, key=key,
                      country="US", event_ts_utc=ts, release_ts_utc=ts,
                      impact=impact, actual=actual, forecast=0.5, previous=0.4)


CONFIG = {
    "mode": "train",
    "starting_equity": 10_000,
    "runs": [{"strategy": "macro_probe", "pairs": ["XAUUSDm"]}],
}


def _seen():
    return __import__("sys").modules["btlab_strategy_macro_probe"].SEEN


def test_macro_reaches_the_strategy_and_respects_release_time(macro_strategy) -> None:
    make_macro_store(macro_strategy, [
        _cal("NFP", (2020, 1, 3, 13, 30), actual=250.0),
        _cal("CPI m/m", (2020, 1, 8, 13, 30), actual=3.2),
    ])
    run_batch(CONFIG)
    seen = _seen()
    assert seen, "strategy never ran"

    # nothing is visible before the first release
    early = [s for s in seen if s["time"] <= pd.Timestamp("2020-01-03 13:30")]
    assert all(not s["released"] for s in early)

    # NFP becomes visible on the first candle closing strictly after its release
    after_nfp = next(s for s in seen if s["released"])
    assert after_nfp["released"] == ["NFP"]
    assert after_nfp["time"] > pd.Timestamp("2020-01-03 13:30")
    assert after_nfp["released_actuals"] == [250.0]


def test_upcoming_events_never_leak_their_actual(macro_strategy) -> None:
    """The property that makes news-avoidance safe rather than a look-ahead."""
    make_macro_store(macro_strategy, [_cal("NFP", (2020, 1, 8, 13, 30), actual=250.0)])
    run_batch(CONFIG)

    saw_it_ahead = [s for s in seen_ahead() if s["ahead"]]
    assert saw_it_ahead, "the scheduled event was never seen in advance"
    for s in saw_it_ahead:
        assert all(pd.isna(a) for a in s["ahead_actuals"]), "an unreleased actual leaked"


def seen_ahead():
    return _seen()


def test_declared_universe_is_recorded_on_the_run(macro_strategy) -> None:
    """Invariant 6: the run row must stay sufficient to answer 'which settings
    produced this?' — which now includes which macro data was in scope."""
    make_macro_store(macro_strategy, [_cal("NFP", (2020, 1, 3, 13, 30))])
    (run_id,) = run_batch(CONFIG)

    spec = load_run(run_id)["meta"]["macro_spec"]
    assert spec["scopes"] == ["USD"]
    assert spec["impacts"] == ["high"]
    assert spec["rows"] == 1
    assert spec["sources"] == ["mt5_calendar"]


def test_runs_without_macro_record_nothing(trending_store) -> None:
    """A strategy that never declared macro must not gain a macro_spec — and
    must still run with no macro store on disk at all."""
    from tests.test_results_runner import SMOKE

    (run_id, _) = run_batch(SMOKE)
    assert load_run(run_id)["meta"]["macro_spec"] is None


def test_holdout_macro_refused_without_flag(macro_strategy) -> None:
    make_macro_store(macro_strategy, [_cal("NFP", (2020, 1, 3, 13, 30))])
    with pytest.raises(SystemExit):
        run_batch(dict(CONFIG, mode="holdout"))


def test_declaration_matching_nothing_fails_loudly(macro_strategy) -> None:
    """The sibling of test_undeclared_macro_use_fails_loudly. A universe that
    resolves to zero rows is a bug in the declaration, not a quiet market: left
    alone the strategy runs, trades, and looks unprofitable rather than broken.

    macro_probe declares scopes=["USD"], impacts=["high"]; a store holding only
    low-impact EUR events matches none of it."""
    make_macro_store(macro_strategy, [
        _cal("EUR retail", (2020, 1, 3, 13, 30), scope="EUR", impact="low"),
    ])
    with pytest.raises(ValueError, match="matched no events"):
        run_batch(CONFIG)


def test_cot_only_scope_survives_an_impact_declaration(macro_strategy) -> None:
    """The concrete case the impact/kind fix exists for. XAU and WTI carry COT
    rows and no calendar rows, so pairing either with an impact declaration
    used to empty the universe — now caught by the raise above if it ever
    regresses, and here proven to load."""
    from btlab.macro.loader import load_macro

    make_macro_store(macro_strategy, [
        MacroEvent(source="cftc_cot", kind="cot", scope="XAU", key="GOLD",
                   country="US", event_ts_utc=datetime(2020, 1, 7, tzinfo=UTC),
                   release_ts_utc=datetime(2020, 1, 10, 20, 30, tzinfo=UTC)),
    ])
    got = load_macro("train", scopes=["XAU"], impacts=["high"])
    assert got["key"].tolist() == ["GOLD"]


def test_undeclared_macro_use_fails_loudly() -> None:
    """Asking for macro without declaring it raises, rather than handing back a
    silently empty frame that would make a broken strategy merely look flat."""
    from btlab.engine.contract import Context
    from btlab.engine.feed import Feed

    bars = pd.DataFrame({
        "time": pd.to_datetime(["2020-01-01"]), "open": 1.0, "high": 1.0,
        "low": 1.0, "close": 1.0, "tick_volume": 0, "real_volume": 0, "spread": 0,
    })
    ctx = Context(Feed({"D1": bars}, entry_tf="D1"), 0, broker=None, params={}, macro=None)

    with pytest.raises(RuntimeError, match="uses_macro"):
        ctx.macro()
    with pytest.raises(RuntimeError, match="uses_macro"):
        ctx.macro_ahead(pd.Timedelta(days=1))


# reuse the candle fixture from the runner tests
from tests.test_results_runner import trending_store  # noqa: E402,F401
