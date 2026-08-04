"""Provider: CFTC Commitments of Traders (network, official data).

COT is the reason this whole layer carries two timestamps. The report is dated
Tuesday but is not published until the following Friday at 15:30 ET. A backtest
that keys off the report date trades Wednesday and Thursday on positioning data
that did not exist yet — a three-day look-ahead that will flatter almost any
"smart money" strategy into looking profitable.

    event_ts_utc   = the Tuesday the report describes
    release_ts_utc = the Friday 15:30 ET it was published

THE RELEASE INSTANT IS NOT IN THE SOURCE DATA
The CFTC's files record the report's as-of date and nothing about when it was
published, so release_ts_utc is DERIVED from it. That is fine for the ~98% of
weeks the agency publishes on schedule, and wrong by weeks when it does not:
during a federal appropriations lapse COT goes dark and the backlog is released
later, in order. Two such lapses fall inside this store's range (2018-19,
2025). `cot_release_overrides` in config/macro.yaml carries the verified real
dates; `resolve_release()` applies them and stamps `release_derived` on every
row so a computed instant is distinguishable from a declared one.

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


# Report dates the CFTC dates to something other than a Tuesday. A holiday in
# the reporting week moves the snapshot back to the Monday; the release still
# lands on the same Friday.
_VALID_REPORT_WEEKDAYS = {0: "Monday", 1: "Tuesday"}


def release_utc(report_date: date) -> datetime:
    """The Friday 15:30 ET of the week following `report_date`, in UTC.

    NOT `report_date + 3 days`, which is what this used to be. That silently
    assumes every report is dated Tuesday, and 42 rows in the 2026-08 store are
    dated MONDAY — holiday weeks, where the CFTC moves the snapshot back a day
    but still publishes on the same Friday. Adding three days to those put the
    "release" on a Thursday: the data became visible to a backtest a full day
    before it existed, on exactly the weeks around a holiday when a positioning
    strategy is most likely to behave oddly anyway.

    Advancing to the next Friday handles both: Tuesday +3, Monday +4, one
    correct answer. Anything other than a Monday or Tuesday raises — the CFTC
    does not date reports on other weekdays, so that is a misread date column,
    and a misread column would shift the ENTIRE series rather than 42 rows.
    """
    weekday = report_date.weekday()
    if weekday not in _VALID_REPORT_WEEKDAYS:
        raise ValueError(
            f"COT report dated {report_date} is a {report_date.strftime('%A')}. "
            "CFTC reports are dated Tuesday, or Monday when a holiday falls in "
            "the reporting week — never anything else. This is a misread date "
            "column, not a scheduling quirk, and it would shift every release "
            "instant in the series."
        )
    friday = report_date + timedelta(days=(4 - weekday) % 7)
    return datetime(friday.year, friday.month, friday.day, 15, 30, tzinfo=ET).astimezone(UTC)


def resolve_release(report_date: date, overrides: dict | None) -> tuple[datetime, bool]:
    """(release instant, whether it was DERIVED rather than observed).

    The next-Friday rule above computes when the CFTC *normally* publishes. It
    cannot know when the CFTC did not publish at all: during the 2018-19 federal
    shutdown COT went dark for weeks and the backlog was released later, but the
    rule happily stamps each of those reports three days after its own date. The
    store then asserts that a strategy could have read January's positioning in
    January, in the middle of the TRAINING split, when nobody saw it until
    March.

    `cot_release_overrides` in config/macro.yaml is where a verified real
    release date goes. Values are ET wall-clock, the same clock as the rule, so
    an override reads exactly like the release it replaces.

    `release_derived` then rides in the payload for the same reason
    `nonrept_derived` does: a computed value cannot corroborate anything, and a
    reader deciding whether to trust a positioning timestamp should be able to
    tell one that was observed from one that was assumed.
    """
    override = (overrides or {}).get(report_date)
    if override is None:
        return release_utc(report_date), True
    return _et_stamp(override), False


def _et_stamp(value) -> datetime:
    """An override value (date, datetime or string) as a UTC instant.

    Interpreted in ET, because that is the clock the CFTC publishes on and the
    clock the rule above uses; a bare date means the standard 15:30 release.
    """
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        naive = value.replace(tzinfo=None)
        if naive == datetime(naive.year, naive.month, naive.day):
            naive = naive.replace(hour=15, minute=30)
    elif isinstance(value, date):
        naive = datetime(value.year, value.month, value.day, 15, 30)
    else:
        raise ValueError(
            f"cot_release_overrides value {value!r} is not a date or timestamp"
        )
    return naive.replace(tzinfo=ET).astimezone(UTC)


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


def events_from_frame(df: pd.DataFrame, contracts: dict[str, str],
                      overrides: dict | None = None) -> list[MacroEvent]:
    """Pure parse step, split out from the network call so it can be unit-tested
    offline against a small hand-built frame.

    `overrides` is config/macro.yaml's `cot_release_overrides` — report dates
    whose real publication instant is known and differs from the normal Friday.
    """
    # The raw CFTC file carries TWO date columns: one '...YYMMDD' and one
    # '...YYYY-MM-DD'. The ISO one is mandatory here — parsing the YYMMDD column
    # as a date silently yields 1970 for every single row, which would then make
    # every release date wrong by half a century without raising anything.
    date_col = _find_col(df, ["yyyy-mm-dd"]) or _find_col(df, ["report_date"])
    name_col = _find_col(df, ["market and exchange", "market_and_exchange"])
    if not date_col or not name_col:
        log.warning("COT: columns not recognised (got %s)", list(df.columns)[:6])
        return []

    # Two independent ways to grab the wrong series here, both silent:
    #
    # 1. 'commercial' is a substring of 'noncommercial', so the commercial
    #    columns MUST exclude 'noncommercial' or they quietly read the
    #    speculative numbers instead — the two move opposite ways, so the bug
    #    inverts the signal.
    # 2. Every column exists three times, suffixed (All), (Old) and (Other) —
    #    the whole market, and its old-crop/other-crop split. Those are
    #    different series, not different formats. Matching on the fragment alone
    #    returns whichever comes first in the file, which is (All) today purely
    #    because of column order. Pin it: a reordered export must not silently
    #    reinterpret twelve years of positioning as one crop year.
    #
    # check_zero_sum() below is the backstop for both — a wrong pick breaks the
    # accounting identity on essentially every row.
    cols = {
        "nc_long": _pick(df.columns, ["noncommercial positions-long", "(all)"]),
        "nc_short": _pick(df.columns, ["noncommercial positions-short", "(all)"]),
        "c_long": _pick(df.columns, ["commercial positions-long", "(all)"],
                        exclude=("noncommercial",)),
        "c_short": _pick(df.columns, ["commercial positions-short", "(all)"],
                         exclude=("noncommercial",)),
        # "nonreportable" is not a substring of "total reportable", so these are
        # unambiguous; the (all) pin is for the crop-year reason above.
        "nr_long": _pick(df.columns, ["nonreportable positions-long", "(all)"]),
        "nr_short": _pick(df.columns, ["nonreportable positions-short", "(all)"]),
        "oi": _pick(df.columns, ["open interest", "(all)"],
                    exclude=("change in", "% of")),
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
                nr_long = _value(row, cols["nr_long"])
                nr_short = _value(row, cols["nr_short"])
                nr_net, nr_derived = _nonreportable_net(
                    nr_long, nr_short, _sub(nc_long, nc_short), _sub(c_long, c_short)
                )
                release, release_derived = resolve_release(report_date, overrides)
                events.append(
                    MacroEvent(
                        source="cftc_cot",
                        kind="cot",
                        scope=scope,
                        key=market,  # the ACTUAL market name, never the configured one
                        country="US",
                        event_ts_utc=datetime(report_date.year, report_date.month,
                                              report_date.day, tzinfo=UTC),
                        release_ts_utc=release,
                        impact=None,  # positioning is context, not a scheduled shock
                        payload={
                            "report_date": report_date.isoformat(),
                            "configured_as": configured,
                            # True = computed from the next-Friday rule, so it
                            # cannot know about a week the CFTC did not publish.
                            # See resolve_release().
                            "release_derived": release_derived,
                            "noncomm_net": _sub(nc_long, nc_short),
                            "noncomm_long": nc_long,
                            "noncomm_short": nc_short,
                            "comm_net": _sub(c_long, c_short),
                            "comm_long": c_long,
                            "comm_short": c_short,
                            # The third leg. Small traders are the counterparty
                            # that closes the book, so without them "commercials
                            # are short" has no denominator — reportable
                            # positioning alone cannot say who is on the other
                            # side. Recorded even when the source file omits the
                            # columns, because the identity below determines it.
                            "nonrept_net": nr_net,
                            "nonrept_long": nr_long,
                            "nonrept_short": nr_short,
                            "nonrept_derived": nr_derived,
                            "open_interest": _value(row, cols["oi"]),
                        },
                    )
                )
    check_zero_sum(events)
    return events


def _nonreportable_net(nr_long, nr_short, nc_net, comm_net) -> tuple[Optional[float], bool]:
    """Small-trader net position, and whether it had to be derived.

    Prefer the reported columns. When they are absent, fall back to the
    accounting identity — every contract has a long and a short side, and the
    three trader categories are exhaustive, so:

        noncommercial_net + commercial_net + nonreportable_net == 0

    (Noncommercial SPREADING is long and short in equal size, so it nets to zero
    and drops out; that is why the identity holds on nets but not on either side
    alone.) The flag is stored rather than assumed because a derived value
    carries no independent information — it cannot corroborate the other two
    legs, and a reader computing a positioning extreme should know whether it is
    looking at a measured series or at arithmetic.
    """
    if nr_long is not None and nr_short is not None:
        return nr_long - nr_short, False
    if nc_net is None or comm_net is None:
        return None, False
    return -(nc_net + comm_net), True


# CFTC publishes whole contracts, and the three legs are rounded independently,
# so the identity lands within a couple of contracts rather than exactly on zero
# (measured across 2014-2026: max deviation 2, ~0.5% of rows non-zero). Ten is
# generous slack for that and still nowhere near a mis-picked column, which puts
# the deviation in the thousands on essentially every row.
ZERO_SUM_TOLERANCE = 10.0
ZERO_SUM_MAX_VIOLATION_RATE = 0.01


def check_zero_sum(events: list[MacroEvent]) -> None:
    """Validate noncomm + comm + nonreportable == 0 across parsed events.

    This is the parse check the column-picking above cannot do for itself. Every
    way of grabbing the wrong series — commercial matched under noncommercial,
    an (Old)/(Other) crop-year column matched under (All), a long column matched
    under short — produces numbers that are individually plausible, monotonic
    and correctly dated. Nothing about the row looks wrong. But the categories
    are exhaustive, so the wrong series breaks the accounting identity, and it
    breaks it on nearly every row at a magnitude rounding cannot explain.

    A handful of violations is the source's own rounding and only warns. A
    systematic failure raises, because the alternative is a positioning series
    that silently describes a different set of traders than its column names
    claim — and a strategy reading "commercials are net short" off it would be
    trading the opposite of what it thinks.
    """
    checked = violations = 0
    worst = 0.0
    for e in events:
        p = e.payload
        if p.get("nonrept_derived", True):
            continue  # derived from the identity — checking it is circular
        legs = (p.get("noncomm_net"), p.get("comm_net"), p.get("nonrept_net"))
        if any(v is None for v in legs):
            continue
        checked += 1
        deviation = abs(sum(legs))
        worst = max(worst, deviation)
        if deviation > ZERO_SUM_TOLERANCE:
            violations += 1

    if not checked:
        if events:
            # The check just disabled itself. Every row took the derived path,
            # which means the nonreportable columns were not found at all — and
            # a CFTC column rename does exactly that: it silences this guard in
            # the same instant it introduces the mis-parse the guard exists to
            # catch. Real annual files always carry the columns, so at import
            # time this is never legitimate; a minimal hand-built test frame is
            # the only honest way to reach it, which is why it warns instead of
            # raising. btlab/macro/verify.py asserts the stronger condition
            # against the real store.
            log.warning(
                "COT: zero-sum identity check is INACTIVE — none of %d events "
                "carried reported nonreportable columns, so every row fell back "
                "to deriving the third leg from the identity itself. If this is "
                "a real CFTC import, the column names have changed; check "
                "events_from_frame()'s picks before trusting the positioning.",
                len(events),
            )
        return
    rate = violations / checked
    if rate > ZERO_SUM_MAX_VIOLATION_RATE:
        raise ValueError(
            f"COT zero-sum identity failed on {violations}/{checked} rows "
            f"({100 * rate:.1f}%, worst deviation {worst:,.0f} contracts). "
            "noncommercial + commercial + nonreportable net positions must sum "
            "to zero; a systematic failure means the column picking in "
            "events_from_frame() has latched onto the wrong series (commercial "
            "read as noncommercial, or an (Old)/(Other) crop-year column read "
            "as (All)). Refusing to import positioning data that does not "
            "describe the traders its column names claim."
        )
    if violations:
        log.warning(
            "COT: %d/%d rows miss the zero-sum identity by more than %g contracts "
            "(worst %g) — within the source's own rounding, continuing",
            violations, checked, ZERO_SUM_TOLERANCE, worst,
        )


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
    overrides = _normalize_overrides(config.get("cot_release_overrides") or {})
    return events_from_frame(pd.concat(frames, ignore_index=True), contracts, overrides)


def _normalize_overrides(raw: dict) -> dict[date, object]:
    """Override keys as `date` objects, whatever yaml turned them into."""
    out: dict[date, object] = {}
    for key, value in raw.items():
        if isinstance(key, datetime):
            key = key.date()
        elif isinstance(key, str):
            key = date.fromisoformat(key)
        elif not isinstance(key, date):
            raise ValueError(
                f"cot_release_overrides key {key!r} is not a date (use YYYY-MM-DD)"
            )
        out[key] = value
    return out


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
