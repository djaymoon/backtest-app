"""Sanity-check the canonical macro store.

    python -m btlab.macro.verify
    python -m btlab.macro.verify --tsv data/macro/raw/mt5_calendar_export.tsv

Run this after every import, and ALWAYS after changing broker_timezone. It
answers four questions:

  1. Are the timestamps right?      known-release anchor test
  2. How deep is the history?       per-year coverage
  3. Did dedup destroy anything?    collision analysis against the raw TSV
  4. Does the data look sane?       scopes, impact spread, fill rates

Check 1 is the one that matters. Everything downstream — every macro-aware
backtest — is built on the assumption that a release instant is recorded
correctly, and a wrong timezone breaks that assumption silently: no exception,
no missing data, just every event sitting on the wrong candle.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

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
    """Return the % of anchor events landing on their expected NY time."""
    _h("1. TIMESTAMP ANCHOR  (converted to New York local time)")

    # Only PAST events are tested — future entries can carry provisional times.
    past = df[(df.scope == "USD") & df.actual.notna()].copy()
    if past.empty:
        print("  no past USD events with actual values — cannot anchor")
        return 0.0
    past["ny"] = past.event_ts_utc.dt.tz_convert("America/New_York")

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
    print(f"\n  rows released LATER than they refer to: {len(delayed)}")
    if len(delayed):
        print(f"    max lag: {lag.max()}  (this is the look-ahead the loader protects)")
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
    print()
    return 0 if pct > 90 else 1


if __name__ == "__main__":
    raise SystemExit(main())
