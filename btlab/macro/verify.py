"""Sanity-check the canonical macro store.

    python -m btlab.macro.verify
    python -m btlab.macro.verify --tsv data/macro/raw/mt5_calendar_export.tsv

Run this after every import, and ALWAYS after changing broker_timezone. It
answers eight questions:

  1. Are the timestamps right?      known-release anchor test
  2. How deep is the history?       per-year coverage
  3. Did dedup destroy anything?    collision analysis against the raw TSV
  4. Does the data look sane?       scopes, impact spread, fill rates
  5. Is each series continuous?     previous[N] vs actual[N-1] chain integrity
  6. Is the COT parse still valid?  reported vs derived nonreportable leg
  7. Is the COT schedule right?     report/release weekdays, derived releases
  8. Is the COT release TRUE?       store vs the MT5 calendar's CFTC print times

Check 1 is the one that matters. Everything downstream — every macro-aware
backtest — is built on the assumption that a release instant is recorded
correctly, and a wrong timezone breaks that assumption silently: no exception,
no missing data, just every event sitting on the wrong candle.

Checks 5 and 6 exist because the failures they catch are equally silent, and
check 5 has the useful property that it works off the STORE ALONE — check 3
needs the raw TSV still to be sitting there, which after a few months it is not.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from btlab.macro.positioning import parse_payload as _payload
from btlab.paths import MACRO_RAW_DIR, MACRO_STORE

# US releases whose New York wall-clock time is fixed by statute/convention.
# Converting to America/New_York handles DST exactly, so no approximation is
# needed: an 08:30 ET release must read 08:30 in NY time in EVERY month.
ANCHORS = {
    "CPI m/m": "08:30",
    "Core CPI m/m": "08:30",
    "Nonfarm Payrolls": "08:30",
    "Initial Jobless Claims": "08:30",
    "Retail Sales m/m": "08:30",
    "ISM Manufacturing PMI": "10:00",
}


def _h(title: str) -> None:
    print(f"\n{'=' * 66}\n{title}\n{'=' * 66}")


def check_anchor(df: pd.DataFrame) -> float:
    """Return the % of anchor events landing on their expected NY time.

    Anchors on release_ts_utc, NOT event_ts_utc. "CPI prints at 08:30 New York"
    is a statement about PUBLICATION; event_ts_utc is the start of the month the
    figure describes, which lands on midnight of the first and would make this
    check meaningless. The two columns were equal for calendar rows until the
    export gained its `period` column, so this looked right either way — which
    is exactly the kind of coincidence that turns into a silent failure later.
    """
    _h("1. TIMESTAMP ANCHOR  (release time, converted to New York local time)")

    # Only PAST events are tested — future entries can carry provisional times.
    past = df[(df.scope == "USD") & df.actual.notna()].copy()
    if past.empty:
        print("  no past USD events with actual values — cannot anchor")
        return 0.0
    past["ny"] = past.release_ts_utc.dt.tz_convert("America/New_York")

    total_ok = total_n = 0
    for name, want in ANCHORS.items():
        sub = past[past.key == name]  # EXACT match — no substring bleed
        if sub.empty:
            print(f"  {name:<26} not found under this exact name")
            continue
        times = sub.ny.dt.strftime("%H:%M")
        modal = times.mode().iloc[0]
        ok = int((times == want).sum())
        total_ok += ok
        total_n += len(sub)
        mark = "OK " if modal == want else "!! "
        print(f"  {mark}{name:<26} n={len(sub):<5} most common={modal}  "
              f"expected={want}  match={100 * ok / len(sub):5.1f}%")
        if modal != want:
            print(f"       other times seen: {dict(times.value_counts().head(4))}")

    if not total_n:
        return 0.0
    pct = 100 * total_ok / total_n
    print(f"\n  Overall: {total_ok}/{total_n} ({pct:.1f}%) land on their expected NY time.")
    if pct > 90:
        print("  -> TIMEZONE IS CORRECT. Conversion verified across DST boundaries.")
        print("  A few stragglers are normal: schedules shift for holidays and")
        print("  the occasional agency reschedule.")
    else:
        print("  -> SYSTEMATIC OFFSET. Re-check broker_timezone in config/macro.yaml.")
    return pct


def check_coverage(df: pd.DataFrame) -> None:
    _h("2. COVERAGE BY YEAR")
    per_year = df.groupby(df.event_ts_utc.dt.year).size()
    peak = per_year.max()
    print(f"  {'year':<6}{'rows':>8}   share of peak")
    for year, n in per_year.items():
        pct = 100 * n / peak
        bar = "#" * int(round(30 * n / peak))
        warn = "  <-- THIN" if pct < 50 else ""
        print(f"  {year:<6}{n:>8}   {bar:<30} {pct:5.1f}%{warn}")
    thin = per_year[per_year < 0.5 * peak]
    if len(thin):
        print(f"\n  Years below 50% of peak: {list(thin.index)}")
        print("  Those spans need a second source before you trust macro context there.")
    else:
        print("\n  Coverage is even across the range.")


def check_dedup(df: pd.DataFrame, tsv: Path | None) -> None:
    _h("3. DEDUP COLLISION ANALYSIS")
    if tsv is None or not tsv.exists():
        print(f"  (skipped — no raw TSV found; pass --tsv to enable)")
        return

    raw = pd.read_csv(tsv, sep="\t", dtype=str, encoding="utf-8",
                      encoding_errors="replace").fillna("")
    print(f"  raw TSV rows : {len(raw)}")
    print(f"  stored rows  : {len(df)}")

    without_country = ["server_time", "currency", "event_name"]
    with_country = without_country + ["country"]
    n_without = len(raw) - len(raw.drop_duplicates(subset=without_country))
    n_with = len(raw) - len(raw.drop_duplicates(subset=with_country))
    print(f"\n  would collapse on (time,currency,name)         : {n_without}")
    print(f"  would collapse on (time,currency,name,country) : {n_with}   <-- key in use")
    print(f"  rows RESCUED by including country              : {n_without - n_with}")

    dupes = raw[raw.duplicated(subset=with_country, keep=False)]
    if dupes.empty:
        print("\n  No collisions remain on the active key. Nothing was lost.")
        return

    groups = dupes.groupby(with_country)
    identical, differing = 0, []
    for key, g in groups:
        if g.drop_duplicates().shape[0] == 1:
            identical += 1  # byte-identical: safe to drop
        else:
            differing.append((key, g))

    print(f"\n  colliding groups        : {groups.ngroups}")
    print(f"    fully identical rows  : {identical}  (safe to drop)")
    print(f"    rows that DIFFER      : {len(differing)}  <-- one version was kept")
    if differing:
        for key, g in differing[:3]:
            print(f"\n    {key[0]} | {key[1]} | {key[2]} | {key[3]}")
            for _, r in g.iterrows():
                print(f"       actual={r['actual']:<12} forecast={r['forecast']:<12} "
                      f"impact={r['importance']}")
        by_ccy = pd.Series([k[1] for k, _ in differing]).value_counts()
        print(f"\n  Affected currencies: {dict(by_ccy)}")
        print("  Same name, country, currency AND instant but different values")
        print("  usually means the source carries a revision beside the original.")


def check_sanity(df: pd.DataFrame) -> None:
    _h("4. SANITY")
    print(f"  rows            : {len(df)}")
    print(f"  event range     : {df.event_ts_utc.min().date()} .. {df.event_ts_utc.max().date()}")
    print(f"  sources         : {sorted(df.source.unique())}")
    print(f"  scopes          : {sorted(df.scope.unique())}")
    print(f"  countries       : {df.country.nunique()} distinct")

    lag = (df.release_ts_utc - df.event_ts_utc)
    delayed = df[lag > pd.Timedelta(0)]
    print(f"\n  rows released LATER than they refer to: {len(delayed)} "
          f"({100 * len(delayed) / len(df):.0f}%)")
    if len(delayed):
        print("    EXPECTED, and the higher the better — this is the gap the split")
        print("    filter and MacroFeed both key on. A monthly figure describes a")
        print("    period that ended weeks before it was published; COT is dated")
        print("    Tuesday and printed the Friday after. Only same-instant events")
        print("    (speeches, holidays) should have no lag at all.")
        print(f"    max lag: {lag.max()}")
        for source, n in delayed.source.value_counts().items():
            print(f"    {source:<16}{n:>8}")

    print("\n  impact distribution:")
    for k, v in df.impact.fillna("(none)").value_counts().items():
        print(f"    {str(k):<10}{v:>8}  ({100 * v / len(df):4.1f}%)")

    filled = int(df.actual.notna().sum())
    print(f"\n  rows with an 'actual' value: {filled} ({100 * filled / len(df):.1f}%)")
    print("    (future/scheduled events have no actual — that is expected)")

    usd_high = df[(df.scope == "USD") & (df.impact == "high")]
    print(f"\n  USD high-impact events: {len(usd_high)}")
    for k, v in usd_high.key.value_counts().head(8).items():
        print(f"    {v:>5}  {k}")


def check_chain(df: pd.DataFrame) -> float:
    """Within each series, `previous` on release N should be `actual` on N-1.

    A collapsed dedup key breaks that chain: drop one of two simultaneously
    published reference periods and the survivor's `previous` refers to a row
    that is no longer in the store. So does a missing release. Neither leaves
    any other trace — the rows that remain are individually perfect.

    The value of this over check 3 is that it needs only the STORE. Check 3
    compares against the raw TSV, which stops being available the moment that
    file is moved or the export is regenerated, and it cannot see a release the
    source never sent at all.

    Measured on the 2026-08 store before the `period` fix: 155 / 116,506
    (0.13%), concentrated in exactly the series that were colliding.
    """
    _h("5. SERIES CHAIN INTEGRITY  (previous[N] == actual[N-1])")

    # Ordered by release, then by the period described. That second key is not
    # decoration: when an agency publishes two reference periods at the same
    # instant, release time alone TIES, and the tie resolves to whatever order
    # the store happens to hold. Japan's MOF double-weeks sat later-period-first,
    # so this check compared them backwards and reported a break on two rows
    # that chain perfectly — 158 of 159 false breaks before the second key was
    # added. Same shape as the quicksort bug in importer.merge(): a sort key
    # that ties, resolved arbitrarily.
    cal = df[df.kind == "calendar"].sort_values(
        ["release_ts_utc", "event_ts_utc"], kind="stable"
    ).copy()
    if cal.empty:
        print("  no calendar rows — nothing to chain")
        return 0.0

    cal["prior_actual"] = cal.groupby(["scope", "country", "key"], sort=False)["actual"].shift(1)
    checkable = cal.dropna(subset=["actual", "previous", "prior_actual"])
    if checkable.empty:
        print("  no series long enough to chain")
        return 0.0

    broken = checkable[checkable.previous != checkable.prior_actual]
    rate = 100 * len(broken) / len(checkable)
    print(f"  consecutive pairs checkable : {len(checkable):,}")
    print(f"  previous != prior actual    : {len(broken):,}  ({rate:.2f}%)")
    if len(broken):
        print("\n  top series by break count:")
        for (scope, key), n in broken.groupby(["scope", "key"]).size().sort_values(
                ascending=False).head(8).items():
            print(f"    {n:>5}  {scope}  {key}")
        print("\n  A break means the store is missing a release the source's own")
        print("  `previous` still points at — usually two reference periods that")
        print("  collapsed onto one dedup key. Compare against check 3.")
    else:
        print("\n  Every series is continuous. No release is missing.")
    return rate


def check_cot_parse(df: pd.DataFrame) -> int:
    """COT rows must carry a REPORTED nonreportable leg, not a derived one.

    The zero-sum identity (noncomm + comm + nonreportable == 0) is what
    validates the column picking in providers/cot.py, and it can only be checked
    against a reported third leg — checking a derived one against the identity
    it was computed from is circular, so cot.py skips those rows.

    That is the hole this closes: a CFTC column rename pushes every row onto the
    derived path, which disables the check in the same instant it introduces the
    mis-parse the check exists to catch. Real annual files always carry the
    columns, so a derived row IN THE STORE is a rename alarm. Returns the count.
    """
    _h("6. COT PARSE VALIDITY  (reported vs derived nonreportable leg)")

    cot = df[df.kind == "cot"]
    if cot.empty:
        print("  no COT rows in the store")
        return 0

    payloads = [_payload(v) for v in cot.payload]
    missing = sum("nonrept_net" not in p for p in payloads)
    derived = sum(p.get("nonrept_derived") is True for p in payloads)
    print(f"  COT rows                : {len(cot):,}")
    print(f"  with a nonreportable leg: {len(cot) - missing:,}")
    print(f"  DERIVED from the identity: {derived:,}")

    if missing:
        print(f"\n  !! {missing} rows predate the nonreportable field — re-import to backfill.")
    if derived:
        print("\n  !! RENAME ALARM. A derived leg means the CFTC's nonreportable")
        print("     columns were not found, which also disables the zero-sum check")
        print("     in providers/cot.py. Verify the column picks before trusting")
        print("     any positioning read off this store.")
    elif not missing:
        deviations = [abs(p["noncomm_net"] + p["comm_net"] + p["nonrept_net"])
                      for p in payloads
                      if all(p.get(k) is not None
                             for k in ("noncomm_net", "comm_net", "nonrept_net"))]
        if deviations:
            print(f"\n  zero-sum identity: max deviation {max(deviations):,.0f} contracts "
                  f"over {len(deviations):,} rows")
            print("  Every contract has a long and a short side and the three trader")
            print("  categories are exhaustive, so this is the check that would catch")
            print("  the picker latching onto the wrong series.")
    return derived + missing


def check_cot_schedule(df: pd.DataFrame) -> int:
    """COT report dates and release dates must fall on the weekdays they claim.

    The release instant is not in the CFTC's data — it is derived from the
    report's as-of date — so this is the only place the derivation can be
    audited against the store it produced. Three things are checked:

      report weekday    Tuesday, or Monday when a holiday falls in the reporting
                        week. Anything else means the date column is misread,
                        which would shift EVERY release in the series.
      DERIVED release   must be a Friday. That is the rule's own guarantee, so a
                        derived release on any other weekday means the
                        derivation is broken. `report + 3 days` used to be the
                        rule, which silently put every Monday-dated report's
                        release on a THURSDAY — a day of look-ahead, on 42 rows,
                        only in holiday weeks.
      DECLARED release  may be any weekday, and mostly is not a Friday. A
                        declared release is by definition one the CFTC did not
                        publish on schedule — the 2018-19 and 2025 shutdown
                        backlogs came out on Mondays, Tuesdays and Wednesdays as
                        the agency worked through the queue. Holding these to
                        the Friday rule would flag the correction as the error.

    The split is the point: the rule is checkable because it is a rule, and
    config is trusted because it is sourced. Returns the number of real
    failures.
    """
    _h("7. COT RELEASE SCHEDULE  (report/release weekdays, derived vs declared)")

    cot = df[df.kind == "cot"]
    if cot.empty:
        print("  no COT rows in the store")
        return 0

    payloads = [_payload(v) for v in cot.payload]
    is_declared = pd.Series([p.get("release_derived") is False for p in payloads],
                            index=cot.index)
    unknown = sum("release_derived" not in p for p in payloads)

    ny_weekday = cot.release_ts_utc.dt.tz_convert("America/New_York").dt.weekday
    print(f"  report weekdays          : {dict(cot.event_ts_utc.dt.day_name().value_counts())}")
    print("  release weekdays, derived: "
          f"{dict(cot[~is_declared].release_ts_utc.dt.day_name().value_counts())}")
    print("  release weekdays, config : "
          f"{dict(cot[is_declared].release_ts_utc.dt.day_name().value_counts())}")

    bad_report = int((~cot.event_ts_utc.dt.weekday.isin([0, 1])).sum())
    bad_release = int((~is_declared & ny_weekday.ne(4)).sum())
    if bad_report:
        print(f"\n  !! {bad_report} report(s) dated neither Monday nor Tuesday — "
              "the as-of date column is being misread.")
    if bad_release:
        print(f"\n  !! {bad_release} DERIVED release(s) not on a Friday. The rule "
              "is 'the Friday of the following week'; a Thursday means it is "
              "computing `report + 3 days` and assuming every report is dated "
              "Tuesday.")

    declared = int(is_declared.sum())
    print(f"\n  releases DECLARED from config (cot_release_overrides): {declared:,}")
    print(f"  releases DERIVED from the next-Friday rule           : "
          f"{len(cot) - declared - unknown:,}")
    if unknown:
        print(f"  rows predating the flag entirely                     : {unknown:,}"
              "   <-- re-import to backfill")
    if not declared:
        print("\n  No declared releases. If this store spans a US government")
        print("  shutdown (2018-19, 2025), the backlogged reports are stamped")
        print("  weeks before they were actually published — see")
        print("  cot_release_overrides in config/macro.yaml.")

    return bad_report + bad_release + unknown


# All COT contracts print in one report at one instant, so the MT5 calendar's
# CFTC rows (one per currency/commodity, every week) give an INDEPENDENT record
# of when each report actually became public.
CFTC_CALENDAR_PREFIX = "CFTC "
RELEASE_TOLERANCE = pd.Timedelta(hours=1)


def check_cot_release_vs_calendar(df: pd.DataFrame) -> int:
    """Each COT release must not precede the MT5 calendar's own record of it.

    Check 7 can only test that the derivation RULE was applied; it cannot test
    whether the rule is true. It was not: federal-holiday weeks publish on the
    MONDAY after (CFTC release schedule: "Federal holidays may delay release by
    one or two days"), and the Feb 2023 ION ransomware incident postponed reports
    by up to three weeks (CFTC press release 8662-23). Check 7 passed every one
    of those rows while each was public days early in the store.

    This check needs no knowledge of holidays or outages. It compares against a
    second source that recorded the real print time, and it would have caught
    the 2018-19 and 2025 shutdowns too (where the store's declared overrides now
    agree with the calendar exactly, which is what makes the calendar credible).

    Asymmetric on purpose. A store release EARLIER than the reference is
    look-ahead and fails. A LATER one withholds data a strategy could have had,
    which is a cost but not a leak: reported, not failed. So is a report period
    the calendar has no row for. Returns the number of report dates released early.
    """
    _h("8. COT RELEASE vs MT5 CALENDAR  (independent record of the print time)")

    cot = df[df.kind == "cot"]
    ref = df[(df.kind == "calendar") & df.key.str.startswith(CFTC_CALENDAR_PREFIX, na=False)]
    if cot.empty:
        print("  no COT rows in the store")
        return 0
    if ref.empty:
        print("  !! no CFTC rows in the calendar: nothing to compare against, so this")
        print("     check did NOT run. Treat the COT release instants as unverified.")
        return 0

    # One release per report period in the store; one reference per period.
    stored = cot.groupby("event_ts_utc").release_ts_utc.agg(lambda s: s.mode().iloc[0])
    reference = ref.groupby("event_ts_utc").release_ts_utc.agg(lambda s: s.mode().iloc[-1])
    joined = pd.DataFrame({"stored": stored}).join(reference.rename("reference"), how="left")
    gap = joined.stored - joined.reference

    early = joined[gap < -RELEASE_TOLERANCE]
    late = joined[gap > RELEASE_TOLERANCE]
    unmatched = joined[joined.reference.isna()]
    agree = len(joined) - len(early) - len(late) - len(unmatched)

    print(f"  COT report periods        : {len(joined):,}")
    print(f"  agree with calendar (1h)  : {agree:,}")
    print(f"  released EARLY in store   : {len(early):,}   <-- look-ahead")
    print(f"  released LATE in store    : {len(late):,}")
    print(f"  no calendar row to check  : {len(unmatched):,}")

    def _show(frame, label):
        for period, row in frame.iterrows():
            ny = lambda t: t.tz_convert("America/New_York").strftime("%a %Y-%m-%d %H:%M")
            days = (row.stored - row.reference) / pd.Timedelta(days=1)
            print(f"    report {period:%Y-%m-%d}  store {ny(row.stored)} ET  "
                  f"calendar {ny(row.reference)} ET  ({days:+.1f} d)  {label}")

    if len(early):
        print(f"\n  !! {len(early)} report(s) public in the store before they printed. Every")
        print("     scope in the report inherits it. Declare the real instants in")
        print("     config/macro.yaml: cot_release_overrides, then re-import with --replace.")
        _show(early, "EARLY")
    if len(late):
        print()
        _show(late, "late")
    if len(unmatched):
        print("\n  periods with no calendar reference: "
              + ", ".join(f"{p:%Y-%m-%d}" for p in unmatched.index))
    return len(early)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Verify the canonical macro store")
    ap.add_argument("--store", default=str(MACRO_STORE))
    ap.add_argument("--tsv", default=None, help="raw MT5 export, enables check 3")
    args = ap.parse_args(argv)

    store = Path(args.store)
    if not store.exists():
        print(f"store not found: {store} — run `python -m btlab.macro.importer` first")
        return 2

    df = pd.read_parquet(store)
    for col in ("event_ts_utc", "release_ts_utc"):
        df[col] = pd.to_datetime(df[col], utc=True)

    tsv = Path(args.tsv) if args.tsv else next(iter(sorted(MACRO_RAW_DIR.glob("*.tsv"))), None)

    pct = check_anchor(df)
    check_coverage(df)
    check_dedup(df, tsv)
    check_sanity(df)
    check_chain(df)
    cot_problems = check_cot_parse(df)
    cot_problems += check_cot_schedule(df)
    cot_problems += check_cot_release_vs_calendar(df)
    print()
    # The anchor and the COT checks are the ones that make the store
    # untrustworthy rather than merely incomplete, so they set the exit code.
    # Chain breaks are reported but do not fail: some are legitimately the
    # source's own gaps.
    return 0 if (pct > 90 and cot_problems == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
