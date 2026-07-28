"""Macro providers — the ingest side of the macro layer.

Each provider exposes `fetch(config, raw_dir) -> list[MacroEvent]` and is
responsible for normalizing its own source into the canonical record. Providers
run at IMPORT time only, never during a backtest: the engine reads the frozen
data/macro/events.parquet, so a run can never depend on a website being up.

Two sources are carried:

    mt5_calendar  offline, no dependencies, 130k+ scheduled releases 2014->
    cftc_cot      network + optional `cot_reports`, positioning for gold/oil

Forex Factory scraping and GDELT coverage-volume were prototyped and dropped:
FF sits behind Cloudflare and its embedded-JSON parser never found an anchor
(its only output was a raw HTML dump), and GDELT describes itself as a coverage
proxy rather than a signal. Neither is worth the maintenance or the
reproducibility risk of a live scrape inside a backtest.

To add a provider: implement `fetch(config, raw_dir) -> list[MacroEvent]`,
register it here, and list it under `sources` in config/macro.yaml. Normalize
impact into btlab.macro.events.IMPACT_LEVELS and set release_ts_utc honestly —
if a figure is published later than it refers to, say so, because that gap is
what the engine's look-ahead guard runs on.
"""

from btlab.macro.providers import cot, mt5_calendar

# provider name (as written in config/macro.yaml `sources`) -> module
PROVIDERS = {
    "mt5_calendar": mt5_calendar,
    "cftc_cot": cot,
}

__all__ = ["PROVIDERS", "mt5_calendar", "cot"]
