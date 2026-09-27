"""Session-anchored daily stores, built from the already-imported M1 store.

    python -m btlab.data.session_store --pair EURUSD

`D1NY` bins 17:00 -> 17:00 America/New_York, DST-aware. It is a SECOND, PARALLEL
daily store: `D1` keeps its midnight-to-midnight meaning and its bytes are never
touched here. PCR's bias is defined on the trading day as the source's charts
draw it, and that is not the midnight day `D1` holds.

**Why this reads the STORE's M1 and not the raw exports.** `import_dukascopy` is
the raw-CSV pipeline and owns every store it writes. Deriving D1NY there would
mean re-running it to add a timeframe, which rewrites `D1` and makes "the
existing D1 is byte-identical" a claim about pipeline determinism rather than a
fact. Reading `data/store/{PAIR}/M1.parquet` instead makes both guarantees
trivial — no other store is ever opened for writing — and derives from data that
is itself already validated, quarantine-checked and exclusion-cleaned.

The cost is that a later raw re-import will NOT refresh this store. That is
recorded rather than papered over: `source_m1_sha256` goes in the meta, and
`load_candles` warns when it no longer matches (see loader.py).

**On the clock.** `verify_clock()` in dukascopy.py is not consulted and needs no
variant or exemption here. It runs on the M1 frame at raw-import time, over
Sunday/Friday MINUTE boundaries, and never looks at a daily bar at all — the
"D1 has a Sunday bar most weeks" argument belongs to CLAUDE.md's justification
for `broker_timezone`, not to that function. This store is derived from M1 that
has already passed it, so it inherits the verification and makes no clock claim
of its own. An exemption entry would imply the check applied and was waived,
which is worse than not mentioning it.

What this store DOES claim is an anchor, and that is checked directly by
`check_session_anchor` — see its docstring for why the obvious assertions
(labels sit at 21:00/22:00 UTC, bins are 24h) are tautologies of the binning and
prove nothing.
"""

import argparse
import json
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

from btlab.data.dukascopy import drop_bins_thinned_by_exclusions
from btlab.data.importer import store_path, _sha256
from btlab.data.resample import (
    DENSITY_THRESHOLDS,
    _SESSION_ANCHORS,
    bar_density,
    resample_candles,
    session_bin_labels,
    session_date,
    source_minute_counts,
)
from btlab.data.validation import _spans_saturday, validate_candles
from btlab.timeframes import bar_duration, normalize_timeframe

# Thresholds for the anchor check, read off the real EURUSD store (650 trading
# weeks): open-offset median 0.0 min (p95 4, p99 5, max 120), close-offset
# median 0.0 (p95 0, p99 0, max 840). Every outlier is explained and none is a
# clock fault — 120 = the truncated first week of the export, 60 x2 = Christmas
# Eve, 840 x2 = the two weeks whose Friday WAS Christmas Day.
ANCHOR_ABORT_MEDIAN_MIN = 2.0        # week-CLOSE offset: absolute, non-tunable
ANCHOR_ABORT_OPEN_SPREAD_MIN = 2.0   # week-OPEN offset: how far its median may MOVE
ANCHOR_WARN_WEEK_MIN = 10.0          # one odd week, measured from its own regime median

# A week needs at least this much span before its edges mean anything; the first
# and last weeks of an export are truncated by the export, not by the market.
_MIN_DAYS_FOR_A_WEEK = 3

# Below this a (regime x year) cell's median is noise, so it is excluded from the
# open-offset constancy check rather than allowed to widen the spread.
_MIN_WEEKS_PER_CELL = 8


def _fmt_offset(td) -> str:
    """A timedelta as 'UTC-05:00'. str() on a negative timedelta renders
    '-1 day, 19:00:00', which sorts and groups as one bucket — collapsing EST
    and EDT together and silently disabling the per-regime check below."""
    total = int(td.total_seconds())
    sign = "-" if total < 0 else "+"
    total = abs(total)
    return f"UTC{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"


@dataclass
class SessionStoreReport:
    pair: str
    timeframe: str
    status: str = "failed"          # "built" | "failed"
    bars: int = 0
    start: str | None = None
    end: str | None = None
    source_m1_rows: int = 0
    source_m1_sha256: str = ""
    incomplete_tail_bars_dropped: int = 0
    exclusion_bars_dropped: int = 0
    density: dict = field(default_factory=dict)
    anchor: dict = field(default_factory=dict)
    split_populations: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [f"[{self.status.upper()}] {self.pair} {self.timeframe}  "
                 f"{self.bars:,} bars  {self.start} -> {self.end}"]
        if self.split_populations:
            lines.append("  splits: " + ", ".join(
                f"{k} {v:,}" for k, v in self.split_populations.items()))
        if self.incomplete_tail_bars_dropped:
            lines.append(f"  dropped {self.incomplete_tail_bars_dropped} incomplete tail bar(s)")
        if self.exclusion_bars_dropped:
            lines.append(f"  dropped {self.exclusion_bars_dropped} bar(s) thinned by a "
                         "declared exclusion")
        if self.density and self.density.get("min_ratio") is not None:
            lines.append(f"  density vs slot median: min {self.density['min_ratio']:.1%}, "
                         f"{self.density['bars_below_warn']} below "
                         f"{self.density['warn_below']:.0%}, abort at "
                         f"{self.density['abort_below']:.1%}")
        for regime, st in self.anchor.get("by_regime", {}).items():
            lines.append(f"  anchor {regime}: {st['weeks']} weeks, open median "
                         f"{st['open_median']:.1f} min (max {st['open_max']:.0f}), "
                         f"close median {st['close_median']:.1f} min (max {st['close_max']:.0f})")
        lines += [f"  ERROR: {e}" for e in self.errors]
        lines += [f"  warn : {w}" for w in self.warnings]
        return "\n".join(lines)


def _week_start_positions(t) -> list[int]:
    """Indices in `t` where a new trading week begins.

    Weeks are delimited by the DATA's own weekend gaps, never by bin labels.
    A label-based delimiter (`cumsum` over Sunday-labelled bins) is wrong twice
    over, and both errors ZERO the very signal this function exists to measure:

    - a spilled leading sliver is SATURDAY-labelled, so it does not start a
      week and gets attached to the END of the previous one. Its bin end
      coincides with the next week's real open, so that week's close offset
      computes as 0.0. Measured: at an 18:00 anchor EURUSD read 0/0 in both
      regimes on a store that is an hour wrong.
    - a missing Sunday-labelled bin MERGES two weeks, so the boundary between
      them is never measured at all. Measured on the real stores: EURUSD had
      two 9-bin groups and XAUUSD four 13-bin groups, every one of them a
      Christmas/New Year boundary — i.e. exactly the boundaries most likely to
      expose a fault.

    A gap counts as a weekend when it SPANS A SATURDAY, reusing the test
    `validate_candles` already applies to derived bars. Duration alone will not
    do: gold's daily maintenance break is 60 minutes and a mid-week holiday
    closure can exceed 24 hours, and neither starts a trading week.
    """
    idx = pd.DatetimeIndex(t)
    deltas = pd.Series(idx).diff()
    # Cheap prefilter: nothing shorter than this can contain a whole Saturday.
    candidates = deltas.index[deltas > pd.Timedelta(hours=6)]
    starts = [0]
    for i in candidates:
        if _spans_saturday(idx[i - 1], idx[i]):
            starts.append(int(i))
    return starts


def check_session_anchor(m1_times, labels, timeframe: str) -> tuple[list[str], list[str], dict]:
    """Verify the market's own week boundaries coincide with the bin edges.

    The tempting assertions — "labels occur only at 21:00 and 22:00 UTC",
    "every bin is 24 hours" — are tautologies of the binning GIVEN A SAFE ANCHOR
    HOUR, and prove nothing about whether that hour is right. (The 24h one is
    not free in general: a 01:00 or 03:00 anchor really would produce 23h/25h
    bins, so it is asserted below as a guard on the ANCHOR CHOICE, which is the
    only thing it can guard.)

    What the anchor actually claims is that a trading week OPENS on a bin edge
    and CLOSES on one. Everything else follows: a 24-hour grid pinned at both
    ends of a week has its phase fixed mod 24h, so every intraweek edge is
    fixed too. That is why checking weekly edges suffices even though EURUSD
    never stops trading at 17:00 mid-week and the boundary is unobservable
    there.

    Four checks. Each covers ground the others do not, and the coverage is
    measured rather than asserted (see tests/test_session_store.py, which runs
    every one against a deliberately wrong anchor):

    1. **CLOSE offset, absolute, per DST regime — ABORTS.** The primary proof,
       and the only one needing no instrument-specific input: every venue's
       week must end on a bin edge. Per regime because a seasonal fault is
       invisible pooled — EDT weeks outnumber EST 427:223 on EURUSD, so a
       pooled median over a winter-only fault sits at position 325 of 427 zeros
       and reads 0.0.
    2. **The SLIVER test — ABORTS.** Every bar's `session_date` must be a
       trading day. Complementary, not redundant: it catches anchors whose
       close offset is masked, and it is the one check needing no threshold.
       It has a blind spot of its own — an anchor that lands inside a venue's
       daily break spills nothing, so gold at 18:00 produces ZERO slivers while
       EURUSD at the same anchor produces 647.
    3. **OPEN offset — CONSTANCY, never level.** The LEVEL is instrument
       structure and must not abort: spot gold legitimately reopens 18:00 New
       York against EURUSD's 17:00, so it reads 60 on a correct store, on 645
       of 645 weeks. What cannot be legitimate is the level CHANGING across DST
       regimes or across years. Checked as the spread of the per-cell median
       over the (regime x year) cross-product, which subsumes both
       stratifications and needs no declared constant. Per-year pooled would be
       useless for the same arithmetic reason as pooling regimes — each year is
       ~2/3 EDT — so the cross-product is the stratification, not either axis.
    4. **BINS PER WEEK — ABORTS above the modal count.** A week of a 24h grid
       between weekends holds exactly five bins; a sixth is a sliver by
       construction. Nearly free once weeks are delimited correctly.

    Returns (errors, warnings, stats).
    """
    tf = normalize_timeframe(timeframe)
    zone, _ = _SESSION_ANCHORS[tf]
    dur = bar_duration(tf)
    errors: list[str] = []
    warnings: list[str] = []

    t = pd.DatetimeIndex(m1_times).sort_values()
    labels = pd.DatetimeIndex(labels).sort_values()
    if not len(t) or not len(labels):
        errors.append(f"{tf}: no data to check the anchor against")
        return errors, warnings, {}

    # --- 0. every EMITTED bin must be exactly one bar_duration long ---------
    # NOT a tautology once the anchor hour is a variable: bar_duration() is
    # ABSOLUTE time while this grid is wall-clock, so a bin that spans a DST
    # transition is 23 or 25 hours and breaks both the tail-drop in
    # resample_candles and the close-offset arithmetic below.
    #
    # Two different faults land here, so the message names both rather than
    # blaming the anchor hour: (a) an anchor INSIDE the transition window
    # (01:00-03:00 local) makes ordinary bins non-uniform; (b) a correct anchor
    # whose SLIVER bin happens to fall on a transition weekend. Case (b) is why
    # this does not return early — the sliver and close checks below carry the
    # real diagnosis, and suppressing them would report the symptom and hide
    # the cause.
    lloc = labels.tz_localize("UTC").tz_convert(zone)
    widths = (pd.DatetimeIndex(lloc.tz_localize(None) + dur).tz_localize(zone).tz_convert("UTC")
              - lloc.tz_convert("UTC"))
    bad_width = labels[widths != dur]
    if len(bad_width):
        errors.append(
            f"{tf}: {len(bad_width)} bin(s) are not {dur} long "
            f"(e.g. {', '.join(str(x) for x in bad_width[:3])}). Either the anchor hour "
            f"({zone}@{_SESSION_ANCHORS[tf][1]:02d}:00) sits inside the DST transition "
            "window, or a sliver bin spans a transition — see the sliver check below for "
            "which."
        )

    # --- 1. weeks from the data's own weekend gaps --------------------------
    starts = _week_start_positions(t)
    bounds = list(zip(starts, starts[1:] + [len(t)]))

    rows = []
    skipped = 0
    for a, b in bounds:
        first, last = t[a], t[b - 1]
        if (last - first) < pd.Timedelta(days=_MIN_DAYS_FOR_A_WEEK):
            skipped += 1          # truncated by the export, or a holiday stub
            continue
        # measured against the bin each EDGE MINUTE actually falls in, so a
        # spilled sliver cannot hide the offset by owning the edge
        open_label = session_bin_labels(pd.DatetimeIndex([first]), tf)[0]
        close_label = session_bin_labels(pd.DatetimeIndex([last]), tf)[0]
        loc0 = pd.Timestamp(open_label).tz_localize("UTC").tz_convert(zone)
        rows.append({
            "week": open_label,
            "regime": _fmt_offset(loc0.utcoffset()),
            "year": int(loc0.year),
            "open_offset": (first - open_label).total_seconds() / 60.0,
            "close_offset": ((close_label + dur) - (last + pd.Timedelta(minutes=1))
                             ).total_seconds() / 60.0,
            "bins": int(((labels >= open_label) & (labels <= close_label)).sum()),
        })
    if not rows:
        errors.append(f"{tf}: no complete trading week to check the anchor against")
        return errors, warnings, {}
    df = pd.DataFrame(rows)

    def _block(g):
        return {
            "weeks": int(len(g)),
            "open_median": float(g.open_offset.median()),
            "open_max": float(g.open_offset.max()),
            "close_median": float(g.close_offset.median()),
            "close_p99": float(g.close_offset.quantile(0.99)),
            "close_max": float(g.close_offset.max()),
        }

    # --- 2. sliver test ------------------------------------------------------
    sdate = pd.DatetimeIndex(session_date(labels, tf))
    non_trading = labels[sdate.dayofweek >= 5]

    # --- 3. (regime x year) constancy of the open offset ---------------------
    cells, thin_cells = {}, 0
    for (r, y), g in df.groupby(["regime", "year"]):
        if len(g) < _MIN_WEEKS_PER_CELL:
            thin_cells += 1
            continue
        cells[f"{r}|{y}"] = {"weeks": int(len(g)), "open_median": float(g.open_offset.median())}
    spread = (max(c["open_median"] for c in cells.values())
              - min(c["open_median"] for c in cells.values())) if cells else None

    bins_per_week = {int(k): int(v) for k, v in df.bins.value_counts().sort_index().items()}
    modal_bins = int(df.bins.mode().iloc[0])

    stats = {
        "definition": "weeks delimited by weekend gaps in the M1 data; open = first minute "
                      "- the bin it falls in; close = that bin's end - (last minute + 1min); "
                      "minutes",
        "abort_close_median_minutes": ANCHOR_ABORT_MEDIAN_MIN,
        "abort_open_spread_minutes": ANCHOR_ABORT_OPEN_SPREAD_MIN,
        "weeks_measured": int(len(df)),
        "weeks_skipped_incomplete": int(skipped),
        "overall": _block(df),
        "by_regime": {r: _block(g) for r, g in df.groupby("regime")},
        "by_year": {str(y): _block(g) for y, g in df.groupby("year")},
        "open_offset_cells": cells,
        "open_offset_cells_below_min_weeks": thin_cells,
        "open_offset_spread_minutes": spread,
        "bins_per_week": bins_per_week,
        "non_trading_session_dates": int(len(non_trading)),
        # A property of the INSTRUMENT's venue, measured rather than assumed:
        # EURUSD reopens 17:00 New York (0 min); spot gold 18:00 (60 min),
        # which is its daily maintenance break showing at the week's start.
        "weekly_open_offset_minutes": float(df.open_offset.median()),
    }

    # --- aborts --------------------------------------------------------------
    for r, st in stats["by_regime"].items():
        med = st["close_median"]
        if abs(med) > ANCHOR_ABORT_MEDIAN_MIN:
            errors.append(
                f"{tf}: {r} weeks have a median week-CLOSE offset of {med:.1f} minutes "
                f"(limit {ANCHOR_ABORT_MEDIAN_MIN}). The market's week does not end on this "
                f"store's bin edge under {r}, so the grid is not sitting on the market's own "
                "daily close and every bar is displaced."
            )

    if len(non_trading):
        shown = ", ".join(
            f"{x} -> session_date {d:%Y-%m-%d} ({d:%a})"
            for x, d in zip(non_trading[:4], sdate[sdate.dayofweek >= 5][:4])
        )
        errors.append(
            f"{tf}: {len(non_trading)} bin(s) whose session_date is not a trading day: "
            f"{shown}. A bin landing on a Saturday or Sunday session is a SLIVER — the "
            "anchor does not line up with the market's week, so the time outside it spills "
            "into a bin of its own. Note the density guard cannot see this: a sliver forms "
            "its OWN (dayofweek, hour) slot, so its slot median IS its own length and it "
            "scores 100%."
        )

    over = {k: v for k, v in bins_per_week.items() if k > modal_bins}
    if over:
        errors.append(
            f"{tf}: {sum(over.values())} week(s) hold more than the modal {modal_bins} bins "
            f"({over}). A week of a 24h grid between weekends cannot hold more than five "
            "bins; a sixth is a sliver by construction."
        )

    if spread is not None and spread > ANCHOR_ABORT_OPEN_SPREAD_MIN:
        lo = min(cells.items(), key=lambda kv: kv[1]["open_median"])
        hi = max(cells.items(), key=lambda kv: kv[1]["open_median"])
        errors.append(
            f"{tf}: the median week-OPEN offset varies by {spread:.1f} minutes across "
            f"(DST regime x year) cells — {lo[0]} reads {lo[1]['open_median']:.0f} and "
            f"{hi[0]} reads {hi[1]['open_median']:.0f} (limit "
            f"{ANCHOR_ABORT_OPEN_SPREAD_MIN}). The LEVEL is instrument structure and is not "
            "checked; a level that MOVES is not. A grid on a fixed UTC hour reads one value "
            "in summer and another in winter, which is exactly this."
        )

    # --- warnings ------------------------------------------------------------
    if len(cells) < 2:
        warnings.append(
            f"{tf}: the open-offset constancy check had {len(cells)} eligible "
            f"(regime x year) cell(s) and therefore NO POWER — it passed vacuously. "
            f"({thin_cells} cell(s) held fewer than {_MIN_WEEKS_PER_CELL} weeks.) Expected "
            "for a short store, a fixture, or an anchor zone with no DST."
        )

    # Deviation is measured against the week's OWN REGIME median, not against
    # zero. Against zero this warning fired on 645 of 645 gold weeks under the
    # CORRECT anchor and 645 of 645 under a wrong one — saturated, and therefore
    # carrying no information at all, while burying EURUSD's real holiday list.
    med_by_regime = df.groupby("regime").open_offset.median()
    close_by_regime = df.groupby("regime").close_offset.median()
    dev_open = (df.open_offset - df.regime.map(med_by_regime)).abs()
    dev_close = (df.close_offset - df.regime.map(close_by_regime)).abs()
    odd = df[(dev_open > ANCHOR_WARN_WEEK_MIN) | (dev_close > ANCHOR_WARN_WEEK_MIN)]
    if len(odd):
        shown = ", ".join(
            f"{r.week:%Y-%m-%d}(open {r.open_offset:.0f}/close {r.close_offset:.0f})"
            for r in odd.head(6).itertuples()
        )
        warnings.append(
            f"{tf}: {len(odd)} of {len(df)} week(s) sit more than "
            f"{ANCHOR_WARN_WEEK_MIN:.0f} min from their own regime's median edge "
            f"(expected on holidays and a truncated first week) — {shown}"
            + (f", +{len(odd) - 6} more" if len(odd) > 6 else "")
        )
    return errors, warnings, stats


def build_session_store(
    pair: str,
    timeframe: str = "D1NY",
    *,
    allow_thin_bars: bool = False,
    write: bool = True,
) -> SessionStoreReport:
    """Derive a session-anchored store for `pair` from its stored M1 candles."""
    tf = normalize_timeframe(timeframe)
    if tf not in _SESSION_ANCHORS:
        raise ValueError(f"{tf!r} is not a session-anchored timeframe; "
                         f"known: {sorted(_SESSION_ANCHORS)}")
    report = SessionStoreReport(pair=pair, timeframe=tf)

    m1_path = store_path(pair, "M1")
    if not m1_path.exists():
        report.errors.append(f"no M1 store for {pair} at {m1_path}; run the importer first")
        return report

    m1 = pd.read_parquet(m1_path)
    report.source_m1_rows = len(m1)
    report.source_m1_sha256 = _sha256(m1_path)

    frame, dropped = resample_candles(m1, tf)
    report.incomplete_tail_bars_dropped = dropped

    counts = source_minute_counts(m1, tf)
    ratio, medians = bar_density(counts, tf)
    frame, ex_notes = drop_bins_thinned_by_exclusions(frame, ratio, tf, pair)
    report.exclusion_bars_dropped = len(ex_notes)
    report.warnings += ex_notes

    warn_below, abort_below = DENSITY_THRESHOLDS[tf]
    r = ratio.reindex(frame["time"]).dropna()
    thin = r[r < warn_below]
    report.density = {
        "warn_below": warn_below,
        "abort_below": abort_below,
        "slot_medians": medians,
        "bars_below_warn": int(len(thin)),
        "min_ratio": float(r.min()) if len(r) else None,
    }
    if len(thin):
        shown = ", ".join(f"{t:%Y-%m-%d}={v:.1%}" for t, v in thin.head(8).items())
        report.warnings.append(
            f"{tf}: {len(thin)} bars below {warn_below:.0%} of their slot median "
            f"(expected on holidays) — {shown}"
            + (f", +{len(thin) - 8} more" if len(thin) > 8 else "")
        )
    if abort_below is not None:
        degenerate = r[r < abort_below]
        if len(degenerate) and not allow_thin_bars:
            listed = ", ".join(f"{t:%Y-%m-%d}={v:.1%}" for t, v in degenerate.head(6).items())
            report.errors.append(
                f"{tf}: {len(degenerate)} bars built from almost no source data "
                f"(below {abort_below:.1%} of their slot median): {listed}. Declare a "
                "FEED_EXCLUSIONS window if it is a known provider defect, or pass "
                "--allow-thin-bars to accept it deliberately."
            )
        elif len(degenerate):
            report.warnings.append(
                f"{tf}: {len(degenerate)} degenerate bars ACCEPTED via --allow-thin-bars")

    a_err, a_warn, a_stats = check_session_anchor(m1["time"], frame["time"], tf)
    report.errors += a_err
    report.warnings += a_warn
    report.anchor = a_stats

    v_err, v_warn = validate_candles(frame, tf)
    report.errors += [f"{tf}: {e}" for e in v_err]
    report.warnings += [f"{tf}: {w}" for w in v_warn]

    if report.errors:
        return report

    report.bars = len(frame)
    report.start = str(frame["time"].iloc[0])
    report.end = str(frame["time"].iloc[-1])
    report.split_populations = _split_populations(frame["time"])

    if write:
        dest = store_path(pair, tf)
        dest.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(dest, index=False)
        dest.with_suffix(".meta.json").write_text(
            json.dumps(_meta(report, m1_path), indent=2))
    report.status = "built"
    return report


def _split_populations(times: pd.Series) -> dict:
    """Bars per split under the label-decides rule.

    No new code implements that rule: `load_candles` filters on `time`, and on
    this grid `time` IS the bar's label, so a bar straddling a boundary lands in
    the split its label names and every downstream consumer keys on one field.
    """
    from btlab.data.loader import get_splits

    out = {}
    for name, (lo, hi) in get_splits().items():
        sel = pd.Series(True, index=times.index)
        if lo is not None:
            sel &= times >= lo
        if hi is not None:
            sel &= times < hi
        out[name] = int(sel.sum())
    return out


def _meta(report: SessionStoreReport, m1_path) -> dict:
    """Meta for the new store, inheriting the provenance M1 already carries.

    The raw source hashes, price side and spread point are inherited rather than
    dropped: they describe the exports this data ultimately came from, and a
    store whose `spread` column cannot be read back correctly without an
    external lookup table is exactly what btlab/instruments.py exists to prevent.
    """
    tf = report.timeframe
    zone, hour = _SESSION_ANCHORS[tf]
    inherited = {}
    m1_meta_path = m1_path.with_suffix(".meta.json")
    if m1_meta_path.exists():
        m1_meta = json.loads(m1_meta_path.read_text())
        for key in ("source", "sha256", "pair", "price_side", "spread_point",
                    "spread_units", "provider", "clock", "volume_units",
                    "exclusions_applied", "point_derived"):
            if key in m1_meta:
                inherited[key] = m1_meta[key]
    return inherited | {
        "timeframe": tf,
        "derived_from": m1_path.name,
        "source_m1_sha256": report.source_m1_sha256,
        "source_m1_rows": report.source_m1_rows,
        "resample_rule": f"session:{zone}@{hour:02d}:00",
        "anchor_policy": {
            "zone": zone,
            "local_hour": hour,
            "labelling": "open-labelled; the label IS the bin open, in tz-naive broker time",
            "session_date_column": "the TRADING DAY the bin belongs to (label local + 1 day)",
            "utc_hours": "22:00 under US standard time, 21:00 under US daylight time",
            "sunday_bars": "the bin covering Monday's session OPENS Sunday 17:00 local, so "
                           "labels run Sun-Thu. There is no Sunday sliver bar and no merge "
                           "rule: at this boundary the weekly reopen lands on the bin edge "
                           "in both seasons.",
            "dst": "binned in naive local wall time, then re-localized. No trading week is "
                   "split by a transition (US clocks change 02:00 local Sunday, the week "
                   "opens 17:00 local the same day), so every bin is exactly 24h.",
        },
        "bars": report.bars,
        "start": report.start,
        "end": report.end,
        "incomplete_tail_bars_dropped": report.incomplete_tail_bars_dropped,
        "exclusion_bars_dropped": report.exclusion_bars_dropped,
        "density": report.density,
        "session_anchor": report.anchor,
        "split_populations": report.split_populations,
        "warnings": report.warnings,
        "built_at": datetime.now().isoformat(),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Build a session-anchored daily store from the stored M1 candles.")
    ap.add_argument("--pair", required=True, help="instrument, e.g. EURUSD")
    ap.add_argument("--timeframe", default="D1NY", choices=sorted(_SESSION_ANCHORS))
    ap.add_argument("--allow-thin-bars", action="store_true",
                    help="accept bars built from almost no source minutes")
    ap.add_argument("--dry-run", action="store_true", help="build and report, write nothing")
    args = ap.parse_args(argv)

    report = build_session_store(args.pair, args.timeframe,
                                 allow_thin_bars=args.allow_thin_bars,
                                 write=not args.dry_run)
    print(report.summary())
    return 0 if report.status == "built" else 1


if __name__ == "__main__":
    raise SystemExit(main())
