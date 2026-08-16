"""Per-instrument quote conventions.

Small module, but it guards a failure that produces no error at any layer: the
import succeeds, the parquet validates, the backtest runs, and every fill is
charged a spread that is wrong by a power of ten. The tests below are mostly
about the ABSENCE of a default, not about the numbers.
"""

import pytest

from btlab.instruments import (
    declared_instruments,
    derive_point_size,
    observed_tick_size,
    point_size,
)


class TestPointSize:
    def test_gold_is_three_decimals(self):
        assert point_size("XAUUSD") == 0.001
        assert point_size("XAUUSDm") == 0.001

    def test_fx_is_five_decimals(self):
        assert point_size("EURUSD") == 0.00001

    def test_unknown_instrument_raises_rather_than_defaulting(self):
        """The whole reason this module exists. A default of 0.001 was in the
        importer and the cost model, and on gold it was right — so nothing
        exercised it until a 5-decimal pair arrived, at which point it rounded
        every measured spread to zero and reported a clean import."""
        with pytest.raises(KeyError, match="No point size declared"):
            point_size("NOPEUSD")

    def test_the_error_says_where_to_declare_it(self):
        with pytest.raises(KeyError, match="instruments.yaml"):
            point_size("GBPUSD")

    def test_every_declared_instrument_is_a_sane_power_of_ten(self):
        for pair in declared_instruments():
            p = point_size(pair)
            assert 0 < p <= 0.01, pair


class TestDerivation:
    """Derivation checks a declaration; it never replaces one. A sample can be
    wrong — an export that happens to quote coarsely over its window would
    derive a tenfold-too-large point — which is the exact failure this module
    exists to prevent, so `point_size` stays mandatory."""

    def test_reads_the_finest_quote_in_the_sample(self):
        assert derive_point_size(["1.0940", "1.09405"]) == 0.00001
        assert derive_point_size(["1254.396", "1254.4"]) == 0.001

    def test_works_on_text_because_floats_cannot_carry_it(self):
        """`1.0940` parsed to a float cannot tell you the export wrote four
        decimals, and binary rounding invents digits that were never there."""
        assert derive_point_size(["1.0940"]) == 0.0001
        assert derive_point_size(["1.09400"]) == 0.00001

    def test_an_integer_quote_derives_a_point_of_one(self):
        assert derive_point_size(["21000", "21001"]) == 1.0


class TestTickSizeIsNotThePoint:
    """They coincide for FX and metals and diverge for futures. Reported, never
    enforced — an NQ CFD ticking 0.25 on a 2-decimal quote is a fact about the
    instrument, not a fault in the export."""

    def test_fx_tick_equals_its_point(self):
        prices = ["1.09400", "1.09401", "1.09402"]
        assert observed_tick_size(prices) == pytest.approx(derive_point_size(prices))

    def test_futures_tick_is_coarser_than_its_point(self):
        prices = ["21000.25", "21000.50", "21000.75"]
        assert derive_point_size(prices) == 0.01
        assert observed_tick_size(prices) == pytest.approx(0.25)

    def test_a_single_price_has_no_measurable_tick(self):
        assert observed_tick_size(["1.09400"]) is None


class TestAgreementAcrossLayers:
    def test_writer_and_reader_use_the_same_number(self):
        """`dukascopy.to_mid` divides the measured gap by the point on the way
        in; `CostModel.spread_for` multiplies by it on the way out. If those two
        disagree the round trip silently misprices."""
        from btlab.engine.costs import get_cost_model

        for pair in ("XAUUSD", "EURUSD"):
            assert get_cost_model(pair).point == point_size(pair), pair

    def test_a_costed_pair_cannot_lack_a_point(self):
        """A pair in costs.yaml with no declared quote convention would load a
        cost model whose `measured` spreads are meaningless. `get_cost_model`
        resolves the point at config load so that fails there, not mid-backtest."""
        import yaml

        from btlab.paths import COSTS_FILE

        for pair in yaml.safe_load(COSTS_FILE.read_text())["pairs"]:
            assert pair in declared_instruments(), f"{pair} is costed but has no point size"

    def test_the_store_agrees_with_the_declaration(self):
        """Each `.meta.json` records the point that actually WROTE its spread
        column. If the declaration were later edited without re-importing, the
        stored column would silently mean something else."""
        import json

        from btlab.paths import STORE_DIR

        checked = 0
        for meta in STORE_DIR.glob("*/*.meta.json"):
            m = json.loads(meta.read_text())
            if "spread_point" not in m:
                continue  # MT5-sourced stores predate the stamp
            assert m["spread_point"] == point_size(m["pair"]), meta
            checked += 1
        assert checked, "no Dukascopy store found to check"
