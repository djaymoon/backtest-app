"""btlab.macro — macro context as a first-class data layer.

Mirrors btlab.data exactly, one level up the information stack:

    data/macro/raw/*.tsv          raw exports              (data/raw/*.csv)
    btlab.macro.importer          ingest + validate        (btlab.data.importer)
    data/macro/events.parquet     canonical store          (data/store/*.parquet)
    btlab.macro.loader            split-aware read API     (btlab.data.loader)

Providers run at import time only. A backtest reads the frozen parquet store and
never touches the network, so a run stays reproducible and a website being down
can never change a result.

The look-ahead guarantee is enforced in two places, both outside this package's
read path so a strategy cannot opt out of it:
    - btlab.macro.loader     filters splits on RELEASE time, not event time
    - btlab.engine.MacroFeed reveals an event only once it was public
"""

from btlab.macro.events import MacroEvent, IMPACT_LEVELS
from btlab.macro.loader import load_macro, broker_timezone

__all__ = ["MacroEvent", "IMPACT_LEVELS", "load_macro", "broker_timezone"]
