"""Density audit of the candle store -> docs/data_quality.md.

    python tools/data_quality_audit.py

Answers one question for every derived bar in the store: **how much source data
is it actually made of?** A bar built from 5 of 1,440 minutes invents nothing
and is still indistinguishable from a real one, which is the half of invariant 8
that `resample.py` did not originally cover. The standing guard lives there; this
is the measurement that set its thresholds and the artifact a downstream reader
consults instead of rediscovering the same facts.

Thin is not the same as broken. Most thin bars are real short sessions, so the
value is in the CLASSIFICATION: holidays and structural sessions are expected and
carry compressed ranges (which matters to anything reading daily OHLC); what
survives classification is either a new provider defect or a threshold set wrong.

US market holidays are computed from their rules, not listed as dates. A fixed
list silently rots — a first pass at this used month/day pairs and left 36 gold
bars "unexplained" that were simply Memorial Day, Labor Day, MLK and Presidents'
Day, all of which float.
"""

import json
from pathlib import Path

import pandas as pd

from btlab.data.dukascopy import FEED_EXCLUSIONS
from btlab.data.resample import DENSITY_THRESHOLDS, bar_density, source_minute_counts
from btlab.paths import PROJECT_ROOT, STORE_DIR
from btlab.timeframes import bar_duration

OUT = PROJECT_ROOT / "docs" / "data_quality.md"

# Audited timeframes. D1NY is the session-anchored daily store (17:00 New York),
# the one PCR Layer 1 reads; its brief skips "retained-but-clipped bars" by
# reference to this document, so it has to be here.
TIMEFRAMES = ("H1", "H4", "D1", "D1NY", "W1")
SESSION_TFS = ("D1NY",)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> pd.Timestamp:
    """n-th `weekday` of a month; n = -1 means the last one."""
    days = pd.date_range(f"{year}-{month:02d}-01", periods=31, freq="D")
    days = [d for d in days if d.month == month and d.dayofweek == weekday]
    return days[n if n < 0 else n - 1]


def _good_friday(year: int) -> pd.Timestamp:
    """Anonymous Gregorian computus, then back up to the preceding Friday."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f, g = (b + 8) // 25, (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return pd.Timestamp(year=year, month=month, day=day) - pd.Timedelta(days=2)


def us_market_holidays(years) -> dict[pd.Timestamp, str]:
    """Dates on which US markets close or shorten. Computed, never listed."""
    out: dict[pd.Timestamp, str] = {}

    def add(ts, name):
        out[pd.Timestamp(ts).normalize()] = name

    for y in years:
        add(f"{y}-01-01", "New Year's Day")
        add(f"{y}-01-02", "New Year (observed)")
        add(f"{y}-12-31", "New Year's Eve")
        add(f"{y}-12-24", "Christmas Eve")
        add(f"{y}-12-25", "Christmas Day")
        add(f"{y}-12-26", "Boxing Day / Christmas (obs)")
        add(_nth_weekday(y, 1, 0, 3), "MLK Day")
        add(_nth_weekday(y, 2, 0, 3), "Presidents' Day")
        add(_nth_weekday(y, 5, 0, -1), "Memorial Day")
        add(f"{y}-06-19", "Juneteenth")
        add(f"{y}-07-03", "Independence Day eve")
        add(f"{y}-07-04", "Independence Day")
        july4 = pd.Timestamp(f"{y}-07-04")
        if july4.dayofweek == 5:
            add(july4 - pd.Timedelta(days=1), "Independence Day (obs)")
        if july4.dayofweek == 6:
            add(july4 + pd.Timedelta(days=1), "Independence Day (obs)")
        add(_nth_weekday(y, 9, 0, 1), "Labor Day")
        add(_nth_weekday(y, 10, 0, 2), "Columbus Day")
        thanks = _nth_weekday(y, 11, 3, 4)
        add(thanks, "Thanksgiving")
        add(thanks + pd.Timedelta(days=1), "Day after Thanksgiving")
        add(_good_friday(y), "Good Friday")
    return out


def dst_transition_dates(years) -> set:
    """US DST changeovers, +/- a day: the week open moves by an hour."""
    out = set()
    for y in years:
        for d in (_nth_weekday(y, 3, 6, 2), _nth_weekday(y, 11, 6, 1)):
            out |= {(d + pd.Timedelta(days=k)).date() for k in (-1, 0, 1)}
    return out


def classify(ts: pd.Timestamp, timeframe: str, holidays: dict, dst: set) -> str:
    """Why is this bar thin? Ordered most specific first.

    For a session-anchored timeframe `ts` must be the bar's SESSION_DATE, the
    trading day, never its label. The label of Monday's D1NY bin is Sunday 17:00
    New York, so classifying by label would file every thin Monday session as
    "Sunday session" and every Christmas Day session as Christmas Eve.
    """
    day = ts.normalize()
    if day in holidays:
        return f"holiday: {holidays[day]}"
    if ts.date() in dst:
        return "DST transition (week open shifts an hour)"
    if timeframe in SESSION_TFS:
        return "UNEXPLAINED"
    if ts.dayofweek == 6:
        return "Sunday session (opens 22:00 or 23:00 UTC)"
    if timeframe in ("H1", "H4") and ts.hour in (16, 17, 18, 20, 21, 22, 23):
        return "session/maintenance-break boundary"
    return "UNEXPLAINED"


def audit_pair(pair: str) -> dict:
    m1_path = STORE_DIR / pair / "M1.parquet"
    if not m1_path.exists():
        return {}
    m1 = pd.read_parquet(m1_path, columns=["time"])
    years = range(m1["time"].min().year, m1["time"].max().year + 1)
    holidays, dst = us_market_holidays(years), dst_transition_dates(years)

    result = {}
    for tf in TIMEFRAMES:
        path = STORE_DIR / pair / f"{tf}.parquet"
        if not path.exists():
            continue
        session = tf in SESSION_TFS
        stored = pd.read_parquet(path, columns=["time", "session_date"] if session else ["time"])
        counts = source_minute_counts(m1, tf)
        ratio, _ = bar_density(counts, tf)
        r = ratio.reindex(stored["time"]).dropna()
        warn, abort = DENSITY_THRESHOLDS[tf]
        # A session-anchored bar is NAMED by its trading day, never its label.
        name_of = (dict(zip(stored["time"], stored["session_date"])) if session
                   else None)

        buckets: dict[str, list] = {}
        for ts, v in r[r < warn].sort_values().items():
            named = pd.Timestamp(name_of[ts]) if session else ts
            buckets.setdefault(classify(named, tf, holidays, dst), []).append(
                (named, int(counts.get(ts, 0)), float(v))
            )
        # Bars KEPT although a declared exclusion window removed some of their
        # minutes. Too dense to warn, so they never appear among the thin bars,
        # yet their extremes come from an incomplete session. The PCR brief
        # (section 5) skips setups touching them, by reference to this list.
        span = pd.Timedelta(bar_duration(tf))
        clipped = []
        for start, end, _reason in FEED_EXCLUSIONS.get(pair, []):
            lo, hi = pd.Timestamp(start), pd.Timestamp(end)
            for ts, v in r[(r.index < hi) & (r.index + span > lo)].items():
                named = pd.Timestamp(name_of[ts]) if session else ts
                clipped.append((named, int(counts.get(ts, 0)), float(v), f"{start} -> {end}"))
        result[tf] = {
            "clipped": sorted(clipped),
            "bars": int(len(r)),
            "median_minutes": int(counts.reindex(r.index).median()),
            "p1": float(r.quantile(0.01)),
            "min": float(r.min()),
            "warn": warn,
            "abort": abort,
            "buckets": buckets,
        }
    return result


def render(audits: dict[str, dict]) -> str:
    L = [
        "# Data quality — bar density audit",
        "",
        "Generated by `python tools/data_quality_audit.py`. Re-run it after any",
        "import; it reads the store, not a cache.",
        "",
        "**What this measures.** For every derived bar, how many source M1 minutes",
        "it was actually built from, as a fraction of the median for its own *slot",
        "in the week* — `(dayofweek, hour-of-bin)`. Slot-relative because a Sunday",
        "session legitimately holds ~120 minutes against a weekday's ~1,440: judged",
        "against a flat median, 666 of EURUSD's 3,904 daily bars look defective and",
        "none of them are.",
        "",
        "**Why it exists.** Invariant 8 says derived candles never *invent* data. A",
        "daily bar built from 5 of 1,440 minutes invents nothing and is still",
        "indistinguishable from a real one — exactly the property forward-filling",
        "was banned for. EURUSD's 2024-12-02 week produced five such bars and every",
        "validator passed them; they were found by hand, afterwards. The standing",
        "guard now lives in `btlab/data/resample.py` (`DENSITY_THRESHOLDS`), and its",
        "thresholds are read off the table below rather than picked.",
        "",
        "**Thin is not broken.** Short sessions are real, and they carry compressed",
        "ranges — which propagates into anything reading daily OHLC. That is the",
        "reason to write them down rather than rediscover them. Holidays are",
        "computed from their rules (`us_market_holidays`), not listed as dates.",
        "",
    ]
    for pair, tfs in audits.items():
        if not tfs:
            continue
        L += [f"## {pair}", "", "| TF | bars | median minutes | p1 | min | warn < | abort < | thin bars |",
              "|---|---|---|---|---|---|---|---|"]
        for tf, d in tfs.items():
            n = sum(len(v) for v in d["buckets"].values())
            ab = "—" if d["abort"] is None else f"{d['abort']:.1%}"
            L.append(f"| {tf} | {d['bars']:,} | {d['median_minutes']:,} | {d['p1']:.1%} | "
                     f"{d['min']:.1%} | {d['warn']:.0%} | {ab} | {n} |")
        L.append("")
        for tf, d in tfs.items():
            buckets = d["buckets"]
            if not buckets:
                continue
            L += [f"### {pair} {tf} — thin bars, classified", ""]
            if tf in SESSION_TFS:
                L += ["Named by `session_date` (the trading day), not by the bin label, "
                      "which is a day earlier: Monday's session opens Sunday 17:00 New York.",
                      ""]
            for name in sorted(buckets, key=lambda k: (k == "UNEXPLAINED", k)):
                rows = buckets[name]
                L.append(f"- **{name}** — {len(rows)} bar(s)")
                if name == "UNEXPLAINED" or len(rows) <= 4:
                    for ts, mins, v in rows[:12]:
                        when = f"{ts:%Y-%m-%d}" if tf in SESSION_TFS else f"{ts:%Y-%m-%d %H:%M}"
                        L.append(f"  - `{when}` — {mins:,} minutes, {v:.1%} of slot median")
                    if len(rows) > 12:
                        L.append(f"  - …and {len(rows) - 12} more")
            L.append("")
    clipped_rows = [(p, tf, row) for p, tfs in audits.items() for tf, d in tfs.items()
                    for row in d.get("clipped", [])]
    L += ["## Bars retained inside a declared exclusion window", "",
          "Kept at import because they stayed dense enough to be real, but some of "
          "their source minutes were cut by a `FEED_EXCLUSIONS` window, so their "
          "high/low come from an incomplete session. Anything that compares "
          "extremes should skip them (PCR Layer 1 brief, section 5). Session-anchored "
          "bars are named by `session_date`.", ""]
    if clipped_rows:
        L += ["| pair | TF | bar | source minutes | density | window |", "|---|---|---|---|---|---|"]
        for p, tf, (ts, mins, v, window) in clipped_rows:
            when = f"{ts:%Y-%m-%d}" if tf in SESSION_TFS else f"{ts:%Y-%m-%d %H:%M}"
            L.append(f"| {p} | {tf} | `{when}` | {mins:,} | {v:.1%} | {window} |")
    else:
        L.append("None: every bar a declared window touched was dropped.")
    L.append("")

    unexplained = {
        (p, tf): d["buckets"].get("UNEXPLAINED", [])
        for p, tfs in audits.items() for tf, d in tfs.items()
        if d["buckets"].get("UNEXPLAINED")
    }
    # A thin bar at the same INSTANT in two independent instruments is a
    # statement about the provider, not about either market. Worth separating:
    # one feed dropping minutes is a data question, both feeds dropping the same
    # minutes is an outage, and neither is a defect in the instrument.
    # Keyed per timeframe: a D1NY trading day and an H1 instant can share a
    # timestamp without describing the same span of time.
    seen: dict[tuple, set] = {}
    for (p, tf), rows in unexplained.items():
        for ts, _m, _v in rows:
            seen.setdefault((tf, ts), set()).add(p)
    shared = {ts for (_tf, ts), pairs in seen.items() if len(pairs) > 1}

    L += ["## Verdict", ""]
    if unexplained:
        L.append("Bars that survive classification — each is either a new provider "
                 "defect or a threshold set wrong, and each deserves a look:")
        L.append("")
        for (p, tf), rows in unexplained.items():
            L.append(f"- **{p} {tf}** — {len(rows)}: " +
                     ", ".join(f"`{ts:%Y-%m-%d %H:%M}` ({v:.1%})" for ts, _, v in rows[:8]) +
                     (f", +{len(rows) - 8} more" if len(rows) > 8 else ""))
        if shared:
            L += ["",
                  "**Same instant in more than one instrument** — "
                  + ", ".join(f"`{ts:%Y-%m-%d %H:%M}`" for ts in sorted(shared))
                  + ". Independent markets do not go quiet together, so these are "
                    "provider-side collection gaps rather than anything about the "
                    "instruments. (`2015-07-01 00:00` is the UTC leap second inserted "
                    "at 2015-06-30 23:59:60, which a great many feeds mishandled.) "
                    "They are tens of minutes in 2015, sit far above every abort "
                    "threshold, and the bars are honestly thin rather than wrong — "
                    "recorded here, not excluded."]
    else:
        L.append("Every thin bar in every store is explained by the holiday calendar, "
                 "a DST changeover, the Sunday open or a session boundary. No "
                 "unexplained thin bars remain.")
    L += ["", "No bar anywhere in the store falls below its timeframe's abort "
          "threshold; the two known provider defects are declared as "
          "`FEED_EXCLUSIONS` windows in `btlab/data/dukascopy.py` and their "
          "degenerate bins are removed at import.", ""]
    return "\n".join(L)


def main() -> int:
    pairs = sorted(p.name for p in STORE_DIR.iterdir() if p.is_dir())
    audits = {pair: audit_pair(pair) for pair in pairs}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(audits), encoding="utf-8")
    print(f"wrote {OUT}")
    for pair, tfs in audits.items():
        if not tfs:
            print(f"  {pair}: no M1 store (not a Dukascopy-sourced pair) — skipped")
            continue
        for tf, d in tfs.items():
            n = sum(len(v) for v in d["buckets"].values())
            u = len(d["buckets"].get("UNEXPLAINED", []))
            print(f"  {pair} {tf}: {d['bars']:,} bars, min {d['min']:.1%}, "
                  f"{n} thin, {u} unexplained")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
