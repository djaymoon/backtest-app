"""Split-aware candle loader — the ONLY data API the engine and strategies use.

Modes:
    train      — development/tuning data. Hard-truncated at the train boundary;
                 validation and holdout rows never enter memory.
    validation — one-shot out-of-sample testing.
    holdout    — final untouched data. Refuses to load unless allow_holdout=True
                 (the runner exposes this as an explicit CLI flag).
    display    — full range, FOR THE READ-ONLY DASHBOARD ONLY. Never accepted
                 by the engine/runner for backtests.

A requested start/end that reaches outside the split window raises instead of
silently clamping — peeking should fail loudly, not succeed quietly.
"""

from functools import lru_cache

import pandas as pd
import yaml

from btlab.paths import SPLITS_FILE, FIXTURES_DIR
from btlab.data.importer import store_path

BACKTEST_MODES = ("train", "validation", "holdout")
MODES = BACKTEST_MODES + ("display",)


class HoldoutAccessError(RuntimeError):
    pass


class SplitBoundsError(ValueError):
    pass


@lru_cache(maxsize=1)
def get_splits() -> dict[str, tuple[pd.Timestamp | None, pd.Timestamp | None]]:
    """Load split boundaries from config/splits.yaml and sanity-check them."""
    raw = yaml.safe_load(SPLITS_FILE.read_text())["splits"]
    splits = {}
    for name in BACKTEST_MODES:
        if name not in raw:
            raise KeyError(f"splits.yaml is missing the '{name}' split")
        start = pd.Timestamp(raw[name]["start"]) if raw[name].get("start") else None
        end = pd.Timestamp(raw[name]["end"]) if raw[name].get("end") else None
        splits[name] = (start, end)

    # non-overlap sanity check: train < validation < holdout
    if not (splits["train"][1] and splits["validation"][0] and splits["train"][1] <= splits["validation"][0]):
        raise ValueError("splits.yaml: train.end must be <= validation.start")
    if not (splits["validation"][1] and splits["holdout"][0] and splits["validation"][1] <= splits["holdout"][0]):
        raise ValueError("splits.yaml: validation.end must be <= holdout.start")
    return splits


def load_candles(
    pair: str,
    timeframe: str,
    mode: str,
    start=None,
    end=None,
    allow_holdout: bool = False,
) -> pd.DataFrame:
    """Load canonical candles for one pair/timeframe restricted to a split.

    start/end (optional) narrow the window further; they may not widen it.
    Returns columns: time, open, high, low, close, tick_volume, real_volume, spread.
    """
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}; expected one of {MODES}")
    if mode == "holdout" and not allow_holdout:
        raise HoldoutAccessError(
            "Refusing to load holdout data. This is the final, untouched test set — "
            "pass allow_holdout=True (runner: --allow-holdout) only when you truly mean it."
        )

    path = store_path(pair, timeframe)
    if not path.exists():
        raise FileNotFoundError(
            f"No canonical data for {pair} {timeframe} at {path}. "
            "Run `python -m btlab.data.importer` after placing the CSV in data/raw/."
        )
    df = pd.read_parquet(path)

    if mode == "display":
        lo, hi = None, None
    else:
        lo, hi = get_splits()[mode]

    start = pd.Timestamp(start) if start is not None else None
    end = pd.Timestamp(end) if end is not None else None

    # requested range must sit inside the split window — no silent clamping
    if start is not None and lo is not None and start < lo:
        raise SplitBoundsError(f"requested start {start} is before {mode} split start {lo}")
    if end is not None and hi is not None and end > hi:
        raise SplitBoundsError(f"requested end {end} is after {mode} split end {hi}")

    lo = start if start is not None else lo
    hi = end if end is not None else hi

    if lo is not None:
        df = df[df["time"] >= lo]
    if hi is not None:
        df = df[df["time"] < hi]
    return df.reset_index(drop=True)


def load_fixture(name: str) -> pd.DataFrame:
    """Load a hand-checked fixture slice from data/fixtures/<name>.parquet."""
    path = FIXTURES_DIR / f"{name}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"fixture {name!r} not found at {path}")
    return pd.read_parquet(path)
