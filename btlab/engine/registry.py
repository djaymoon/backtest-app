"""Strategy discovery and the parameter registry.

Each strategy lives in strategies/<name>/ as a self-contained package:
    strategy.py — defines exactly one Strategy subclass
    params.yaml — declares every tunable knob: default, min, max
    pages/      — optional custom dashboard pages (picked up by the dashboard)

The params registry is the overfitting audit trail: a run may only set
parameters that are declared, values must be inside [min, max], and the exact
values used are recorded on every run. A strategy that needs 12 knobs has to
declare 12 knobs — visibly.
"""

import importlib.util
import sys

import yaml

from btlab.engine.contract import Strategy
from btlab.paths import STRATEGIES_DIR


class ParamError(ValueError):
    pass


def list_strategies() -> list[str]:
    if not STRATEGIES_DIR.exists():
        return []
    return sorted(
        d.name for d in STRATEGIES_DIR.iterdir() if (d / "strategy.py").exists()
    )


def load_param_registry(name: str) -> dict:
    path = STRATEGIES_DIR / name / "params.yaml"
    if not path.exists():
        raise FileNotFoundError(f"strategy {name!r} has no params.yaml — every knob must be declared")
    reg = yaml.safe_load(path.read_text()) or {}
    return reg.get("params", {})


def resolve_params(name: str, overrides: dict | None = None) -> dict:
    """Merge overrides onto declared defaults, enforcing declaration and bounds."""
    registry = load_param_registry(name)
    overrides = overrides or {}

    unknown = set(overrides) - set(registry)
    if unknown:
        raise ParamError(
            f"strategy {name!r}: undeclared parameter(s) {sorted(unknown)} — "
            "declare them in params.yaml first"
        )

    params = {}
    for key, spec in registry.items():
        value = overrides.get(key, spec.get("default"))
        if value is None:
            raise ParamError(f"strategy {name!r}: parameter {key!r} has no value and no default")
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and value < lo:
            raise ParamError(f"strategy {name!r}: {key}={value} below declared min {lo}")
        if hi is not None and value > hi:
            raise ParamError(f"strategy {name!r}: {key}={value} above declared max {hi}")
        params[key] = value
    return params


def load_strategy_class(name: str) -> type[Strategy]:
    path = STRATEGIES_DIR / name / "strategy.py"
    if not path.exists():
        raise FileNotFoundError(f"no strategy at {path}")

    module_name = f"btlab_strategy_{name}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)

    classes = [
        obj
        for obj in vars(module).values()
        if isinstance(obj, type) and issubclass(obj, Strategy) and obj is not Strategy
    ]
    if len(classes) != 1:
        raise ValueError(
            f"strategy.py for {name!r} must define exactly one Strategy subclass, found {len(classes)}"
        )
    cls = classes[0]
    if not cls.name:
        cls.name = name
    if not cls.timeframes:
        raise ValueError(f"strategy {name!r} must declare its timeframes (first = entry TF)")
    return cls


def build_strategy(name: str, overrides: dict | None = None) -> Strategy:
    cls = load_strategy_class(name)
    return cls(resolve_params(name, overrides))
