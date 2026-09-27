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

`warmup` is the ONE sanctioned backward read. A split's opening bars otherwise
start cold: a 200-period MA is undefined for its first 200 bars, so the strategy
is blind over a stretch it is nonetheless being scored on. `warmup` loads
history from BEFORE the split start; the engine then refuses to trade on those
bars (`Feed(tradable_from=...)`, which the runner sets from `split_start()`).
That is causally legitimate — in real time you would have had that history — and
it only ever reaches BACKWARD, never toward data the strategy could not have
seen. It does read bytes belonging to the preceding split, which is why it is
explicit, bounded, and recorded on every run row rather than applied silently.
"""

import json
import warnings
from functools import lru_cache

import pandas as pd
import yaml

from btlab.paths import SPLITS_FILE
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


@lru_cache(maxsize=32)
def _sha256_cached(path_str: str, mtime_ns: int, size: int) -> str:
    """sha256 of a file, memoized on (path, mtime, size).

    Keyed on the stat rather than the path alone so a rebuilt store is re-hashed
    rather than served stale. ~0.1s for a 98 MB M1 parquet, paid once per
    process — a backtest loads each store once, and the dashboard is long-lived.
    """
    import hashlib

    h = hashlib.sha256()
    with open(path_str, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _warn_if_source_drifted(path) -> None:
    """Warn when a derived store no longer matches the M1 it was built from.

    Session-anchored stores (D1NY) are built by btlab/data/session_store.py from
    the STORE's M1, not by the raw importer — which is what makes "the existing
    D1 is byte-identical" a fact rather than a claim about pipeline determinism.
    The price is that re-running `python -m btlab.data.dukascopy` refreshes M1
    and every epoch-anchored timeframe, but silently leaves this one behind.

    A warning, never a raise: the store is not corrupt, it is stale, and the
    caller may legitimately be reading history that predates the re-import. But
    it must not be SILENT — a daily store quietly describing a superseded M1 is
    the same shape as the five representation defects already in the register.
    """
    meta_path = path.with_suffix(".meta.json")
    if not meta_path.exists():
        return
    try:
        recorded = json.loads(meta_path.read_text()).get("source_m1_sha256")
    except (ValueError, OSError):
        return
    if not recorded:
        return
    m1 = path.parent / "M1.parquet"
    if not m1.exists():
        return
    st = m1.stat()
    if _sha256_cached(str(m1), st.st_mtime_ns, st.st_size) != recorded:
        warnings.warn(
            f"{path.name} was derived from an M1 store whose sha256 no longer matches "
            f"{m1}. The M1 store has been re-imported since; rebuild with "
            f"`python -m btlab.data.session_store --pair {path.parent.name}`.",
            stacklevel=3,
        )


def apply_warmup(lo, warmup, mode: str):
    """Extend an already-resolved lower bound BACKWARD by `warmup`.

    Shared by the candle and macro loaders so the two can never disagree about
    how far back a run reaches. Call it LAST — after the SplitBoundsError checks
    and after `start` has overridden the split edge. Those checks validate what
    the CALLER asked for; warmup is a separate, sanctioned relaxation of the
    result, so running it earlier would make the checks reject their own output.

    `lo` here is the EFFECTIVE start (the caller's `start` if given, else the
    split edge), which is what makes `start=` and `warmup=` compose: a run
    narrowed to 2023-06-01 warms from 2023-03-03, not from the split edge.
    """
    if warmup is None:
        return lo
    if mode == "display":
        raise ValueError(
            "warmup is meaningless in display mode, which already loads the full "
            "range — pass a backtest mode or drop warmup."
        )
    delta = pd.Timedelta(warmup)
    if delta < pd.Timedelta(0):
        raise ValueError(f"warmup must be a non-negative duration, got {warmup!r}")
    # lo is None only for train-with-no-start, which has no left edge to warm.
    return lo if lo is None else lo - delta


def split_start(mode: str, start=None) -> pd.Timestamp | None:
    """The first TRADABLE instant of a run — the split's left edge, or the
    caller's own `start` when it narrows the window further.

    This is what `Feed(tradable_from=...)` needs, and it is deliberately
    computed from the same two inputs `load_candles` uses, so a run with
    `warmup` cannot end up trading on its warmup bars. `None` means "no left
    edge" (train with no explicit start), i.e. trade from the first bar.
    """
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}; expected one of {MODES}")
    if start is not None:
        return pd.Timestamp(start)
    if mode == "display":
        return None
    return get_splits()[mode][0]


def load_candles(
    pair: str,
    timeframe: str,
    mode: str,
    start=None,
    end=None,
    warmup=None,
    allow_holdout: bool = False,
) -> pd.DataFrame:
    """Load canonical candles for one pair/timeframe restricted to a split.

    start/end (optional) narrow the window further; they may not widen it.
    warmup (optional, a pandas-parseable duration such as "90D") extends the
    loaded window BACKWARD past the effective start so indicators have history —
    see the module docstring. The extra bars are not tradable; pair it with
    `Feed(tradable_from=split_start(mode, start))`.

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
    _warn_if_source_drifted(path)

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
    lo = apply_warmup(lo, warmup, mode)

    if lo is not None:
        df = df[df["time"] >= lo]
    if hi is not None:
        df = df[df["time"] < hi]
    return df.reset_index(drop=True)
