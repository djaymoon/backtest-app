"""Provider: MT5 economic calendar (offline).

Pipeline:
    export_calendar.mq5  (run once inside MT5)  ->  data/macro/raw/*.tsv
    this provider                               ->  canonical MacroEvents
    btlab.macro.importer                        ->  data/macro/events.parquet

No network, no optional dependencies, no scraping — this is the workhorse
source and the only one a backtest genuinely depends on.

The MQL5 export writes times in TRADE SERVER timezone. They are converted to UTC
using an IANA zone (config/macro.yaml: broker_timezone), which handles DST
correctly across the whole history. A single fixed offset would be wrong across
every summer/winter boundary — and wrong silently.

Calendar releases are scheduled, so release_ts == event_ts: the moment the
figure is published is the moment it refers to.
"""

from __future__ import annotations

import logging
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd

from btlab.macro.events import MacroEvent, parse_number

log = logging.getLogger(__name__)

UTC = timezone.utc

# MT5 spells importance a few ways depending on build/locale; normalize them all
# into the canonical vocabulary. "none" is a real MT5 value (~1% of rows) and
# means the event carries no impact rating — not that it is missing.
_IMPACT = {
    "none": None, "": None,
    "low": "low", "1": "low",
    "medium": "medium", "moderate": "medium", "2": "medium",
    "high": "high", "3": "high",
    "holiday": "holiday",
}

REQUIRED_COLUMNS = {"server_time", "currency", "event_name"}


def read_tsv(path: str | Path, server_tz: str) -> list[MacroEvent]:
    """Parse one MT5 calendar TSV export into canonical MacroEvents."""
    try:
        tz = ZoneInfo(server_tz)
    except ZoneInfoNotFoundError:
        raise ValueError(
            f"unknown broker_timezone {server_tz!r} — use an IANA name like "
            "Etc/UTC or Europe/Athens (see config/macro.yaml)"
        ) from None

    df = pd.read_csv(path, sep="\t", dtype=str, encoding="utf-8",
                     encoding_errors="replace").fillna("")
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(
            f"{path}: missing columns {sorted(missing)}; found {list(df.columns)}. "
            "Is this the TSV that export_calendar.mq5 produced?"
        )

    events: list[MacroEvent] = []
    skipped = 0
    for _, r in df.iterrows():
        stamp = r.get("server_time", "").strip()
        try:
            local = datetime.strptime(stamp, "%Y.%m.%d %H:%M:%S").replace(tzinfo=tz)
        except ValueError:
            skipped += 1
            continue
        ts = local.astimezone(UTC)
        scope = (r.get("currency") or r.get("country") or "GLOBAL").strip() or "GLOBAL"
        events.append(
            MacroEvent(
                source="mt5_calendar",
                kind="calendar",
                scope=scope,
                key=(r.get("event_name") or "?").strip() or "?",
                country=(r.get("country") or "").strip(),
                event_ts_utc=ts,
                release_ts_utc=ts,  # scheduled: refers-to instant == public instant
                impact=_IMPACT.get(str(r.get("importance", "")).strip().lower()),
                actual=parse_number(r.get("actual")),
                forecast=parse_number(r.get("forecast")),
                previous=parse_number(r.get("previous")),
                payload={},
            )
        )

    if not events:
        raise ValueError(f"{path}: no parseable rows found")
    log.info("mt5_calendar: parsed %d rows, skipped %d (tz %s -> UTC)",
             len(events), skipped, server_tz)
    return events


def fetch(config: dict, raw_dir: Path) -> list[MacroEvent]:
    """Importer entry point: parse every TSV in data/macro/raw/."""
    tsvs = sorted(raw_dir.glob("*.tsv"))
    if not tsvs:
        log.warning("mt5_calendar: no .tsv exports in %s — nothing to import", raw_dir)
        return []
    events: list[MacroEvent] = []
    for tsv in tsvs:
        events.extend(read_tsv(tsv, config.get("broker_timezone", "Etc/UTC")))
    return events
