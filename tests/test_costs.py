"""The cost model, and specifically the `measured` spread mode.

`measured` charges each fill the spread the market actually showed on that bar,
scaled from the data provider's quotes to the execution venue's. The tests that
matter here are the ones guarding the failure modes that would be INVISIBLE in a
backtest's P&L: a fill costing nothing because the bar recorded no spread, or the
provider's spread being charged as if it were the broker's.
"""

import pandas as pd
import pytest
import yaml

import btlab.engine.costs as costs_mod
from btlab.engine.costs import CostModel, POINT, get_cost_model


def write_costs(tmp_path, monkeypatch, pair="XAUUSD", **spread_cfg):
    """Point the cost loader at a throwaway costs.yaml."""
    cfg = {
        "pairs": {
            pair: {
                "contract_size": 100,
                "spread": spread_cfg,
                "commission_per_lot": 0.0,
                "swap_long_per_lot_per_day": -30.0,
                "swap_short_per_lot_per_day": 15.0,
                "slippage": 0.10,
            }
        }
    }
    path = tmp_path / "costs.yaml"
    path.write_text(yaml.safe_dump(cfg))
    monkeypatch.setattr(costs_mod, "COSTS_FILE", path)
    costs_mod._load_config.cache_clear()
    yield_model = get_cost_model(pair)
    costs_mod._load_config.cache_clear()
    return yield_model


def measured_model(scale=0.56, floor=0.10, fallback=0.35):
    return CostModel(
        pair="XAUUSD", contract_size=100, spread_mode="measured",
        flat_spread=0.0, sessions=(), default_spread=0.0,
        commission_per_lot=0.0, swap_long_per_lot_per_day=0.0,
        swap_short_per_lot_per_day=0.0, slippage=0.0,
        spread_scale=scale, spread_floor=floor, spread_fallback=fallback,
    )


TS = pd.Timestamp("2024-03-05 12:00")


class TestMeasuredMode:
    def test_points_are_converted_and_scaled(self):
        m = measured_model(scale=0.56, floor=0.0)
        # 327 points = $0.327 raw, the observed median; x0.56 -> the Exness level
        assert m.spread_for(TS, 327) == pytest.approx(327 * POINT * 0.56)
        assert m.spread_for(TS, 327) == pytest.approx(0.18312)

    def test_scale_is_what_bridges_provider_to_venue(self):
        """The store's spread is Dukascopy's; the order goes to Exness. Charging
        the raw number would overstate gold costs by ~1.8x."""
        raw = measured_model(scale=1.0, floor=0.0).spread_for(TS, 355)
        venue = measured_model(scale=0.56, floor=0.0).spread_for(TS, 355)
        assert raw == pytest.approx(0.355)
        assert venue == pytest.approx(0.1988)

    def test_the_tail_survives_scaling(self):
        """The whole point of `measured` is that a news spike costs more than a
        quiet minute. A static model collapses these two to the same number."""
        m = measured_model()
        quiet = m.spread_for(TS, 327)
        spike = m.spread_for(TS, 14740)  # the observed maximum
        assert spike / quiet == pytest.approx(14740 / 327, rel=1e-6)
        assert spike > 8.0

    def test_floor_is_enforced(self):
        m = measured_model(scale=0.56, floor=0.10)
        assert m.spread_for(TS, 1) == 0.10  # 1 point would scale to $0.00056

    def test_zero_spread_bar_uses_fallback_not_free(self):
        """26.8% of the Exness D1 store records spread 0 (all pre-2017-05).
        Those fills must not silently cost nothing."""
        m = measured_model(fallback=0.35)
        assert m.spread_for(TS, 0) == 0.35

    def test_missing_spread_column_uses_fallback(self):
        assert measured_model(fallback=0.35).spread_for(TS, None) == 0.35

    def test_negative_spread_uses_fallback(self):
        assert measured_model(fallback=0.35).spread_for(TS, -5) == 0.35


class TestOtherModesIgnoreBarSpread:
    def test_flat_ignores_a_passed_bar_spread(self):
        m = CostModel(
            pair="X", contract_size=100, spread_mode="flat", flat_spread=0.30,
            sessions=(), default_spread=0.0, commission_per_lot=0.0,
            swap_long_per_lot_per_day=0.0, swap_short_per_lot_per_day=0.0, slippage=0.0,
        )
        assert m.spread_for(TS, 9999) == 0.30
        assert m.spread_for(TS, None) == 0.30

    def test_session_still_resolves_by_time_of_day(self, tmp_path, monkeypatch):
        m = write_costs(
            tmp_path, monkeypatch, mode="session",
            sessions=[{"name": "london", "start": "10:00", "end": "16:00", "spread": 0.20}],
            default=0.45,
        )
        assert m.spread_for(pd.Timestamp("2024-03-05 12:00"), 9999) == 0.20
        assert m.spread_for(pd.Timestamp("2024-03-05 03:00"), 9999) == 0.45


class TestConfigValidation:
    def test_measured_without_scale_is_refused(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="requires an explicit 'scale'"):
            write_costs(tmp_path, monkeypatch, mode="measured", fallback=0.35)

    def test_measured_without_fallback_is_refused(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="requires a 'fallback'"):
            write_costs(tmp_path, monkeypatch, mode="measured", scale=0.56)

    def test_unknown_mode_is_refused(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="unknown spread mode"):
            write_costs(tmp_path, monkeypatch, mode="magic")

    def test_measured_config_round_trips(self, tmp_path, monkeypatch):
        m = write_costs(tmp_path, monkeypatch, mode="measured",
                        scale=0.56, floor=0.10, fallback=0.35)
        assert (m.spread_scale, m.spread_floor, m.spread_fallback) == (0.56, 0.10, 0.35)

    def test_knobs_are_dataclass_fields_so_runs_record_them(self):
        """runner.py snapshots the model with dataclasses.asdict; invariant 6
        requires a run row to answer 'which settings produced this?'."""
        import dataclasses

        snap = dataclasses.asdict(measured_model())
        assert snap["spread_scale"] == 0.56
        assert snap["spread_floor"] == 0.10
        assert snap["spread_fallback"] == 0.35


class TestRealConfig:
    def test_xauusd_is_measured_and_calibrated(self):
        m = get_cost_model("XAUUSD")
        assert m.spread_mode == "measured"
        assert m.spread_scale == 0.56
        assert m.spread_fallback > 0

    def test_xauusdm_stays_on_sessions(self):
        """The Exness store is a reconciliation reference, not a research pair;
        changing its model would perturb the one comparison baseline."""
        assert get_cost_model("XAUUSDm").spread_mode == "session"

    def test_unknown_pair_still_refuses(self):
        with pytest.raises(KeyError):
            get_cost_model("NOPEUSD")
