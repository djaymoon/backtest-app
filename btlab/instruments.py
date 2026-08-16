"""Per-instrument quote conventions, read from config/instruments.yaml.

A sibling of `timeframes.py`, and here for the same reason: a small table of
facts about an instrument that BOTH the data layer and the engine need, and
which therefore cannot live in either.

`btlab/data/` must not import from `btlab/engine/`, so the write side cannot
read the point off a cost model. And `config/costs.yaml` is *venue*
configuration — what your broker charges — whereas the point size is a property
of the instrument's own quote convention. The importer needs it before any cost
model exists.

**The point is what the store's integer `spread` column is denominated in.**
`btlab/data/dukascopy.py` divides the measured bid/ask gap by it on the way in,
and `btlab/engine/costs.py` multiplies it back on the way out. The two must
agree or the round trip silently misprices.

This module exists because that number was `0.001` — gold's — hardcoded in both
places. On gold it was right, so nothing exercised it until a 5-decimal pair
arrived, at which point it rounded every measured spread to zero and reported a
clean import. Hence two properties, both load-bearing:

1. **`point_size` raises for an undeclared instrument.** A default is how the
   bug happened, and a value nobody declared is exactly what invariant 5 is
   about. Adding an instrument is a config edit, not a code edit.
2. **`derive_point_size` lets the importer check the declaration against the
   data.** It is a cross-check, never a fallback — see the note on it.
"""

from decimal import Decimal
from functools import lru_cache

import yaml

from btlab.paths import INSTRUMENTS_FILE


@lru_cache(maxsize=1)
def _load() -> dict[str, dict]:
    cfg = yaml.safe_load(INSTRUMENTS_FILE.read_text()) or {}
    return cfg.get("instruments", {})


def declared_instruments() -> list[str]:
    return sorted(_load())


def point_size(pair: str) -> float:
    """Quote increment for `pair`, from config/instruments.yaml.

    Raises `KeyError` for an undeclared instrument. Deliberately not defaulted:
    a wrong point size does not fail, it silently misprices every spread by a
    power of ten.
    """
    entry = _load().get(pair)
    if entry is None or "point" not in entry:
        raise KeyError(
            f"No point size declared for {pair!r}. Add it to {INSTRUMENTS_FILE}:\n"
            f"  instruments:\n    {pair}:\n      point: 0.00001   # 5-decimal FX pair\n"
            "(0.001 for a 3-decimal quote like gold). This is not defaulted on "
            "purpose — the wrong value misprices every measured spread by a "
            "factor of ten and nothing raises."
        )
    return float(entry["point"])


def derive_point_size(prices) -> float:
    """Infer the quote increment from price TEXT, as 10^-(max decimal places).

    Takes strings, not floats: `1.0940` parsed to a float cannot tell you the
    export quoted four decimals, and binary rounding invents digits that were
    never there.

    This mirrors MT5's `digits`, which is the convention a broker specification
    means by "spread in points" and "swap in points" — so it is the right notion
    for the store's `spread` column even where it differs from the tradeable
    tick size (see `observed_tick_size`).

    Used to CHECK a declaration, never to replace one. A sample can be wrong: an
    export that happens to quote coarsely over its window would derive a
    tenfold-too-large point and be silently wrong downstream, which is the
    failure this whole module exists to prevent. `point_size` stays mandatory.
    """
    decimals = 0
    for text in prices:
        s = str(text).strip()
        if "." in s:
            decimals = max(decimals, len(s.split(".")[1].rstrip()))
    return float(Decimal(1).scaleb(-decimals))


def observed_tick_size(prices) -> float | None:
    """Smallest real price step in a sample — the GCD of the distinct levels.

    An independent read on the quote grid, and deliberately reported rather than
    enforced. For FX and metals it equals the point. For a futures-style CFD it
    does NOT: NQ ticks in 0.25 while quoting two decimals, so its point is 0.01
    and its tick is 0.25. That divergence is information about the instrument,
    not a fault, so the importer warns and carries on.

    Returns None if the sample has fewer than two distinct prices.
    """
    from math import gcd

    scaled = sorted({int(round(float(p) * 10**8)) for p in prices})
    if len(scaled) < 2:
        return None
    step = 0
    for a, b in zip(scaled, scaled[1:]):
        step = gcd(step, b - a)
    return step / 10**8 if step else None
