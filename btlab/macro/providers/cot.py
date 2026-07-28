"""Provider: CFTC Commitments of Traders (network, official data).

COT is the reason this whole layer carries two timestamps. The report is dated
Tuesday but is not published until the following Friday at 15:30 ET. A backtest
that keys off the report date trades Wednesday and Thursday on positioning data
that did not exist yet — a three-day look-ahead that will flatter almost any
"smart money" strategy into looking profitable.

    event_ts_utc   = the Tuesday the report describes
    release_ts_utc = the Friday 15:30 ET it was published

Requires the optional `cot_reports` package and network access. Fetching happens
at IMPORT time only; a backtest never touches the network — it reads the frozen
data/macro/events.parquet like every other source.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import pandas as pd

from btlab.macro.events import MacroEvent

log = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
UTC = timezone.utc


def release_utc(report_tuesday: date) -> datetime:
    """The Friday 15:30 ET after `report_tuesday`, in UTC.

    Federal holidays occasionally push a release to the following Monday; that
    edge is not modelled. The effect is conservative in only one direction, so
    if you ever build a strategy that trades within hours of the COT release,
    verify the handful of holiday weeks by hand first.
    """
    friday = report_tuesday + timedelta(days=3)
    return datetime(friday.year, friday.month, friday.day, 15, 30, tzinfo=ET).astimezone(UTC)


def resolve_markets(names: set[str], contracts: list[str], scope: str) -> list[str]:
    """Map a scope's configured contract names onto actual CFTC market names.

    EXACT MATCH ONLY, deliberately. The obvious alternative — match the leading
    fragment as a substring, so the mapping survives an exchange rename — is a
    trap: "GOLD" also matches "MICRO GOLD - COMMODITY EXCHANGE INC." and
    "CRUDE OIL, LIGHT SWEET" also matches "CRUDE OIL, LIGHT SWEET-WTI - ICE
    FUTURES EUROPE". Those are genuinely different instruments with different
    contract sizes, and under substring matching both get stamped with the
    configured name — so they collide on the dedup key and one silently
    overwrites the other, the winner decided by row order. You would be reading
    micro-gold positioning from a row labelled COMEX gold, and nothing would
    complain.

    Renames are handled honestly instead: a scope may list SEVERAL exact names,
    which is what a contract's history actually looks like. NYMEX light sweet
    crude really was renamed to WTI-PHYSICAL in early 2022; listing both names
    is a truthful description of the series, whereas a fuzzy match is a guess.

    Only a scope with NO matching name at all is a problem, and it warns loudly.
    """
    found = [c for c in contracts if c in names]
    if not found:
        needle = contracts[0].split(" - ")[0].lower() if contracts else ""
        near = sorted(n for n in names if needle and needle in n.lower())
        log.warning(
            "COT %s: none of the configured contracts %s are present. %s. "
            "Update cot_contracts in config/macro.yaml with the exact market name.",
            scope, contracts,
            f"Near misses: {near}" if near else "No similar market names either",
        )
    return found


def events_from_frame(df: pd.DataFrame, contracts: dict[str, str]) -> list[MacroEvent]:
    """Pure parse step, split out from the network call so it can be unit-tested
    offline against a small hand-built frame."""
    # The raw CFTC file carries TWO date columns: one '...YYMMDD' and one
    # '...YYYY-MM-DD'. The ISO one is mandatory here — parsing the YYMMDD column
    # as a date silently yields 1970 for every single row, which would then make
    # every release date wrong by half a century without raising anything.
    date_col = _find_col(df, ["yyyy-mm-dd"]) or _find_col(df, ["report_date"])
    name_col = _find_col(df, ["market and exchange", "market_and_exchange"])
    if not date_col or not name_col:
        log.warning("COT: columns not recognised (got %s)", list(df.columns)[:6])
        return []

    # 'commercial' is a substring of 'noncommercial', so the commercial columns
    # MUST exclude 'noncommercial' or they quietly read the speculative numbers
    # instead — the two series move opposite ways, so the bug inverts the signal.
    cols = {
        "nc_long": _pick(df.columns, ["noncommercial positions-long"]),
        "nc_short": _pick(df.columns, ["noncommercial positions-short"]),
        "c_long": _pick(df.columns, ["commercial positions-long"], exclude=("noncommercial",)),
        "c_short": _pick(df.columns, ["commercial positions-short"], exclude=("noncommercial",)),
        "oi": _pick(df.columns, ["open interest"]),
    }
    report_dates = pd.to_datetime(df[date_col], errors="coerce").dt.date

    # The CFTC's older annual files pad market names with a TRAILING SPACE (the
    # 2014 file does; 2015 onwards does not). Without stripping, exact matching
    # drops that entire year and the gap looks like missing history rather than
    # a formatting quirk.
    market_col = df[name_col].astype(str).str.strip()
    market_names = set(market_col.unique())

    events: list[MacroEvent] = []
    for scope, configured in contracts.items():
        wanted = [configured] if isinstance(configured, str) else list(configured)
        for market in resolve_markets(market_names, wanted, scope):
            mask = market_col == market
            for idx in df.index[mask]:
                report_date = report_dates[idx]
                if report_date is None or pd.isna(report_date):
                    continue
                row = df.loc[idx]
                nc_long = _value(row, cols["nc_long"])
                nc_short = _value(row, cols["nc_short"])
                c_long = _value(row, cols["c_long"])
                c_short = _value(row, cols["c_short"])
                events.append(
                    MacroEvent(
                        source="cftc_cot",
                        kind="cot",
                        scope=scope,
                        key=market,  # the ACTUAL market name, never the configured one
                        country="US",
                        event_ts_utc=datetime(report_date.year, report_date.month,
                                              report_date.day, tzinfo=UTC),
                        release_ts_utc=release_utc(report_date),
                        impact=None,  # positioning is context, not a scheduled shock
                        payload={
                            "report_date": report_date.isoformat(),
                            "configured_as": configured,
                            "noncomm_net": _sub(nc_long, nc_short),
                            "noncomm_long": nc_long,
                            "noncomm_short": nc_short,
                            "comm_net": _sub(c_long, c_short),
                            "comm_long": c_long,
                            "comm_short": c_short,
                            "open_interest": _value(row, cols["oi"]),
                        },
                    )
                )
    return events


def fetch(config: dict, raw_dir: Path) -> list[MacroEvent]:
    """Importer entry point: pull legacy futures COT for the configured years."""
    try:
        import cot_reports
    except ImportError:
        log.warning("cot_reports not installed — skipping COT "
                    "(pip install cot_reports)")
        return []

    contracts = config.get("cot_contracts") or {}
    if not contracts:
        log.warning("COT: no cot_contracts configured in config/macro.yaml")
        return []

    start_year = int(config.get("cot_start_year", 2014))
    end_year = datetime.now(UTC).year

    frames = []
    for year in range(start_year, end_year + 1):
        try:
            frames.append(cot_reports.cot_year(year=year, cot_report_type="legacy_fut",
                                               store_txt=False, verbose=False))
        except Exception as exc:  # noqa: BLE001 — one bad year must not kill the import
            log.warning("COT %s fetch failed: %s", year, exc)
    if not frames:
        return []
    return events_from_frame(pd.concat(frames, ignore_index=True), contracts)


# --- column plumbing ---------------------------------------------------------

def _find_col(df: pd.DataFrame, needles: list[str]) -> Optional[str]:
    for c in df.columns:
        if any(n in str(c).lower() for n in needles):
            return c
    return None


def _pick(columns, include: list[str], exclude: tuple[str, ...] = ()) -> Optional[str]:
    """First column containing all `include` fragments and none of `exclude`."""
    for c in columns:
        cl = str(c).lower()
        if all(i in cl for i in include) and not any(x in cl for x in exclude):
            return c
    return None


def _value(row: pd.Series, col: Optional[str]) -> Optional[float]:
    if col is None:
        return None
    try:
        v = row[col]
        return None if pd.isna(v) else float(v)
    except (ValueError, TypeError):
        return None


def _sub(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return None if a is None or b is None else a - b
