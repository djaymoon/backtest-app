"""Provider: MT5 economic calendar (offline).

Pipeline:
    tools/export_calendar.mq5  (run once inside MT5)  ->  data/macro/raw/*.tsv
    this provider                                     ->  canonical MacroEvents
    btlab.macro.importer                              ->  data/macro/events.parquet

No network, no optional dependencies, no scraping — this is the workhorse
source and the only one a backtest genuinely depends on.

The MQL5 export writes times in TRADE SERVER timezone. They are converted to UTC
using an IANA zone (config/macro.yaml: broker_timezone), which handles DST
correctly across the whole history. A single fixed offset would be wrong across
every summer/winter boundary — and wrong silently.

TWO TIMESTAMPS, NOT ONE
This provider used to set `release_ts == event_ts`, on the reasoning that a
scheduled release is published at the moment it refers to. That is wrong, and
the calendar is no more exempt from the layer's two-timestamp discipline than
COT is: a figure published at 12:30 on 29 April describes a month that ENDED
weeks earlier.

    event_ts_utc   = `period`      — the start of the interval described
    release_ts_utc = `server_time` — when the figure became public

Most of the time the distinction is inert, because split filtering and
`MacroFeed` both key on release time. It stops being inert when one agency
publishes TWO reference periods at the same instant. The BEA released February
AND March 2019 PCE together at 2019-04-29 12:30 after the shutdown; Japan's MOF
publishes two holiday weeks at once. With a single timestamp those rows are
identical on the importer's dedup key, so one is destroyed — 94 rows in the
2026-08 export, silently, on every import.

`period` is therefore what disambiguates them, and it needs no change to
DEDUP_KEYS: the key was always right, the column feeding it was wrong.

An export without `period` still imports — it just warns once and falls back to
the old equal-timestamps behaviour, so upgrading the code and re-running the
MQL5 script need not happen in the same sitting.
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

    has_period = "period" in df.columns
    if not has_period:
        log.warning(
            "%s: no `period` column — falling back to event_ts == release_ts. "
            "Two reference periods published at the same instant (BEA's 2019-04-29 "
            "PCE catch-up, Japan's holiday double-weeks) are indistinguishable "
            "that way and one will be dropped on the dedup key. Re-run "
            "tools/export_calendar.mq5 and re-import with --replace.",
            path,
        )

    events: list[MacroEvent] = []
    skipped = 0
    no_period = 0
    for _, r in df.iterrows():
        release = _parse_stamp(r.get("server_time", ""), tz)
        if release is None:
            skipped += 1
            continue
        # `period` is the interval the figure DESCRIBES. Some events genuinely
        # have none (a speech, a holiday), and those legitimately refer to the
        # instant they happen — so an empty period falls back to the release
        # time rather than being dropped.
        event_ts = _parse_stamp(r.get("period", ""), tz) if has_period else None
        if event_ts is None:
            no_period += 1
            event_ts = release
        scope = (r.get("currency") or r.get("country") or "GLOBAL").strip() or "GLOBAL"
        events.append(
            MacroEvent(
                source="mt5_calendar",
                kind="calendar",
                scope=scope,
                key=(r.get("event_name") or "?").strip() or "?",
                country=(r.get("country") or "").strip(),
                event_ts_utc=event_ts,
                release_ts_utc=release,
                impact=_IMPACT.get(str(r.get("importance", "")).strip().lower()),
                actual=parse_number(r.get("actual")),
                forecast=parse_number(r.get("forecast")),
                previous=parse_number(r.get("previous")),
                payload=_payload(r),
            )
        )

    if not events:
        raise ValueError(f"{path}: no parseable rows found")
    log.info("mt5_calendar: parsed %d rows, skipped %d, no period %d (tz %s -> UTC)",
             len(events), skipped, no_period, server_tz)
    _report_forecasts(events)
    return events


def _report_forecasts(events: list[MacroEvent]) -> None:
    """Say how many rows describe a period that has not happened yet, and which.

    Forward-looking entries are legitimate — a forecast is exactly that — and
    MacroEvent permits them within MAX_FORECAST_LEAD. But permitting them
    SILENTLY would throw away the only cheap signal that the period mapping is
    sound. A handful of named series (2026-08: 647 rows over six — Japan's
    2-month-ahead IP forecast, Germany's GfK, Korea's BOK BSI, Norges Bank's FX
    purchases, Brazil's TJLP, South Africa's FNB/BER) is what correct looks
    like. The same count smeared across hundreds of series would mean `period`
    is being read off the wrong column, and that has to be visible on the import
    that introduces it rather than discovered months later.
    """
    ahead = [e for e in events if e.event_ts_utc > e.release_ts_utc]
    if not ahead:
        return
    series = sorted({e.key for e in ahead})
    worst = max(e.event_ts_utc - e.release_ts_utc for e in ahead)
    shown = ", ".join(series[:6]) + (f", +{len(series) - 6} more" if len(series) > 6 else "")
    log.warning(
        "mt5_calendar: %d row(s) describe a period AFTER their release across "
        "%d series (max lead %d days) — forecasts, allowed: %s",
        len(ahead), len(series), worst.days, shown,
    )


def _parse_stamp(raw, tz) -> datetime | None:
    """MT5 stamp in server time -> UTC, or None if absent/unparseable."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y.%m.%d %H:%M:%S").replace(tzinfo=tz).astimezone(UTC)
    except ValueError:
        pass
    # the export writes a date-only period for events with no intraday period
    try:
        return datetime.strptime(text, "%Y.%m.%d").replace(tzinfo=tz).astimezone(UTC)
    except ValueError:
        return None


# Columns the newer export carries that have no home in the canonical schema.
# They ride along in `payload` rather than being discarded: `revision` and
# `revised_previous` are what a future session would need to tell an original
# print from a restatement, and `time_mode` says whether the release clock is
# fixed at all — a tentative event's release_ts is an estimate, and a blackout
# rule built on one should be able to know that.
_PAYLOAD_COLUMNS = ("revision", "revised_previous", "time_mode", "event_id", "value_id")


def _payload(row) -> dict:
    out = {}
    for col in _PAYLOAD_COLUMNS:
        value = str(row.get(col, "") or "").strip()
        if value:
            out[col] = value
    return out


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
