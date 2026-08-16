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
from btlab.engine.costs import CostModel, get_cost_model
from btlab.instruments import point_size

# The store's `spread` column is integer points, and one point is worth a
# different amount per instrument. These used to be one module-level constant
# fixed at gold's value — see tests/test_instruments.py for what that cost.
POINT = point_size("XAUUSD")      # 0.001, 3-decimal quote
FX_POINT = point_size("EURUSD")   # 0.00001, 5-decimal quote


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


def measured_model(scale=0.56, floor=0.10, fallback=0.35, pair="XAUUSD", point=POINT):
    return CostModel(
        pair=pair, contract_size=100, point=point, spread_mode="measured",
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
            pair="X", contract_size=100, point=POINT, spread_mode="flat", flat_spread=0.30,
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


EXNESS = (1.0, 1.0, 3.0, 1.0, 1.0, 0.0, 0.0)  # Mon..Sun, Wednesday triple


def swap_model(schedule=EXNESS, long=-48.25, short=0.0):
    return CostModel(
        pair="XAUUSD", contract_size=100, point=POINT, spread_mode="flat", flat_spread=0.0,
        sessions=(), default_spread=0.0, commission_per_lot=0.0,
        swap_long_per_lot_per_day=long, swap_short_per_lot_per_day=short,
        slippage=0.0, swap_schedule=schedule,
    )


def naive_rollovers(model, a, b):
    """Reference implementation: walk every midnight one at a time. The real one
    is closed-form for O(1), so it is checked against this rather than trusted."""
    a, b = pd.Timestamp(a).normalize(), pd.Timestamp(b).normalize()
    total, d = 0.0, a + pd.Timedelta(days=1)
    while d <= b:
        total += model.swap_schedule[d.dayofweek]
        d += pd.Timedelta(days=1)
    return total


class TestRolloverSchedule:
    M = swap_model()

    def test_same_day_costs_nothing(self):
        assert self.M.rollovers_between("2024-03-05 09:00", "2024-03-05 17:00") == 0.0

    def test_weekend_charges_nothing(self):
        """Fri -> Mon crosses 3 calendar midnights but only ONE rollover: the
        market is shut on Saturday and Sunday. A calendar count triples this."""
        assert self.M.rollovers_between("2024-03-08", "2024-03-11") == 1.0

    def test_wednesday_is_triple(self):
        # Tue -> Wed is one midnight, but it is Wednesday's, so it carries 3
        assert self.M.rollovers_between("2024-03-05", "2024-03-06") == 3.0

    def test_ordinary_weeknight_is_single(self):
        assert self.M.rollovers_between("2024-03-06", "2024-03-07") == 1.0

    def test_a_full_week_is_seven_days_of_financing(self):
        """The triple exists to cover the weekend, so a week must still cost 7 —
        the same as a calendar count. That equality is why the error this fixes
        is invisible in aggregate and shows up only per trade."""
        assert self.M.rollovers_between("2024-03-04", "2024-03-11") == 7.0

    def test_four_weeks_scales(self):
        assert self.M.rollovers_between("2024-03-04", "2024-04-01") == 28.0

    @pytest.mark.parametrize("start_dow", range(7))
    @pytest.mark.parametrize("held", [1, 2, 3, 5, 6, 7, 8, 13, 21, 34, 100])
    def test_closed_form_matches_naive_reference(self, start_dow, held):
        start = pd.Timestamp("2024-03-04") + pd.Timedelta(days=start_dow)  # 03-04 is a Monday
        end = start + pd.Timedelta(days=held)
        assert self.M.rollovers_between(start, end) == naive_rollovers(self.M, start, end)

    def test_default_schedule_reproduces_calendar_days(self):
        """Every pair that declares no schedule must behave exactly as before —
        this is what keeps the known-answer self-test valid."""
        flat = swap_model(schedule=(1.0,) * 7)
        for held in (1, 3, 7, 30):
            a = pd.Timestamp("2024-03-08")
            assert flat.rollovers_between(a, a + pd.Timedelta(days=held)) == held


class TestSwapCash:
    def test_long_pays_and_short_earns_nothing(self):
        m = swap_model()
        assert m.swap_for(1, 3.0, 1.0) == pytest.approx(-48.25 * 3)
        assert m.swap_for(-1, 3.0, 1.0) == 0.0

    def test_points_to_cash_conversion(self):
        """-482.5 points x 0.001 $/pt x 100 oz/lot."""
        assert -482.5 * 0.001 * 100 == pytest.approx(-48.25)

    def test_scales_with_lots(self):
        assert swap_model().swap_for(1, 1.0, 2.5) == pytest.approx(-48.25 * 2.5)


class TestSwapScheduleConfig:
    def test_schedule_must_sum_to_seven(self, tmp_path, monkeypatch):
        # A real instrument name: get_cost_model resolves the quote convention
        # while building the model, so a made-up pair now fails on that first
        # and would never reach the schedule check this test is about.
        cfg = {"pairs": {"XAUUSD": {
            "contract_size": 100, "spread": {"mode": "flat", "flat": 0.2},
            "commission_per_lot": 0.0, "swap_long_per_lot_per_day": -48.25,
            "swap_short_per_lot_per_day": 0.0, "slippage": 0.0,
            "swap_schedule": {"monday": 1, "tuesday": 1, "wednesday": 1,
                              "thursday": 1, "friday": 1, "saturday": 0, "sunday": 0},
        }}}
        path = tmp_path / "costs.yaml"
        path.write_text(yaml.safe_dump(cfg))
        monkeypatch.setattr(costs_mod, "COSTS_FILE", path)
        costs_mod._load_config.cache_clear()
        with pytest.raises(ValueError, match="sums to 5"):
            get_cost_model("XAUUSD")
        costs_mod._load_config.cache_clear()

    def test_absent_schedule_defaults_to_calendar_days(self, tmp_path, monkeypatch):
        m = write_costs(tmp_path, monkeypatch, mode="flat", flat=0.2)
        assert m.swap_schedule == (1.0,) * 7


class TestRealConfig:
    def test_gold_swap_matches_the_exness_specification(self):
        for pair in ("XAUUSD", "XAUUSDm"):
            m = get_cost_model(pair)
            assert m.swap_long_per_lot_per_day == pytest.approx(-48.25), pair
            assert m.swap_short_per_lot_per_day == 0.0, pair
            assert m.swap_schedule == EXNESS, pair
            assert m.contract_size == 100

    def test_short_gold_earns_no_credit(self):
        """The placeholder paid +15/night to hold shorts, which would have
        manufactured a financing income stream that does not exist."""
        assert get_cost_model("XAUUSD").swap_for(-1, 30.0, 1.0) == 0.0

    def test_zero_commission_is_a_decision_not_an_omission(self):
        """Invariant 5 says costs are never zero by accident. Commission is the
        one input that is legitimately zero: the target account is Exness
        Standard, which is spread-only, so the dealing cost already sits inside
        the spread and charging again would double-count it.

        Pinned so that a zero here always reads as 'Standard account' rather than
        'nobody filled this in'. If the account ever moves to Raw Spread or Zero,
        this test fails and asks the question."""
        for pair in ("XAUUSD", "XAUUSDm"):
            assert get_cost_model(pair).commission_per_lot == 0.0, pair

    def test_measured_spread_level_is_consistent_with_a_standard_account(self):
        """Cross-check on `scale`. It was calibrated against Exness's own recorded
        spread (median $0.200), and $0.200 on gold is Standard-account pricing —
        Raw Spread quotes roughly half that and bills the difference as
        commission. So scale=0.56 and commission=0 describe the SAME account,
        which is the consistency that makes the pair of them trustworthy."""
        m = get_cost_model("XAUUSD")
        typical = 327 * POINT * m.spread_scale  # the observed median minute
        assert 0.15 < typical < 0.25
        assert m.commission_per_lot == 0.0

    def test_xauusd_is_measured_and_calibrated(self):
        m = get_cost_model("XAUUSD")
        assert m.spread_mode == "measured"
        assert m.spread_scale == 0.56
        assert m.spread_fallback > 0

    def test_xauusdm_stays_on_sessions(self):
        """The Exness store is a reconciliation reference, not a research pair;
        changing its model would perturb the one comparison baseline."""
        assert get_cost_model("XAUUSDm").spread_mode == "session"

    def test_eurusd_swap_matches_the_exness_specification(self):
        """Spec quotes swap IN POINTS: -5.9 long, 0 short. The conversion to cash
        is points x point_size x contract_size, which is the same arithmetic that
        produces gold's -48.25 from -482.5 points."""
        m = get_cost_model("EURUSD")
        assert m.swap_long_per_lot_per_day == pytest.approx(-5.9 * FX_POINT * 100_000)
        assert m.swap_long_per_lot_per_day == pytest.approx(-5.90)
        assert m.swap_short_per_lot_per_day == 0.0
        assert m.swap_schedule == EXNESS
        assert m.contract_size == 100_000

    def test_eurusd_reads_its_spread_through_the_fx_point(self):
        """THE regression this whole change exists for. EURUSD's median bar
        records 3 points; at gold's 0.001 that would be charged as 0.008 — a
        hundredfold overcharge on the read side, on top of a spread column the
        importer had already flattened to zero on the write side."""
        m = get_cost_model("EURUSD")
        assert m.point == 0.00001
        typical = m.spread_for(TS, 3)
        assert typical == pytest.approx(3 * FX_POINT * 2.667)
        # ~0.8 pip, which is what a Standard-account EURUSD quote looks like.
        assert 0.00005 < typical < 0.00012

    def test_eurusd_floor_is_reachable(self):
        """The floor never binds on current data BY DESIGN — the tightest real
        EURUSD bar is 1 point, charging 0.000027 against a 0.00002 floor. A guard
        only ever verified where it stays silent is the false-confidence pattern
        this repo keeps getting bitten by, so prove it can fire: a quote tighter
        than anything yet seen must be lifted, not charged.

        `spread_for` routes <= 0 to `fallback`, so the floor is reached by
        scaling, which is what a re-calibrated `scale` would do to real data."""
        m = get_cost_model("EURUSD")
        tight = CostModel(**{**m.__dict__, "spread_scale": 0.001})
        assert tight.spread_for(TS, 1) == m.spread_floor
        assert 1 * FX_POINT * 0.001 < m.spread_floor  # unfloored, it would be 100x cheaper

    def test_eurusd_floor_does_not_override_real_tight_quotes(self):
        """The floor guards an implausible quote, not a merely tight one. A
        1-point bar is 7.4% of EURUSD minutes — real data. If the floor bound
        there it would silently overwrite ~30% of the measured series with a
        constant, which is the flat model this mode exists to avoid."""
        m = get_cost_model("EURUSD")
        assert m.spread_for(TS, 1) > m.spread_floor
        assert m.spread_for(TS, 1) == pytest.approx(1 * FX_POINT * m.spread_scale)

    def test_eurusd_zero_spread_bar_is_not_free(self):
        m = get_cost_model("EURUSD")
        assert m.spread_for(TS, 0) == m.spread_fallback > 0

    def test_gold_and_fx_points_did_not_get_crossed(self):
        """The two live measured pairs must not share a point. Cheap, but this is
        exactly the confusion that shipped: one constant serving both."""
        assert get_cost_model("XAUUSD").point == 0.001
        assert get_cost_model("EURUSD").point == 0.00001

    def test_unknown_pair_still_refuses(self):
        with pytest.raises(KeyError):
            get_cost_model("NOPEUSD")
