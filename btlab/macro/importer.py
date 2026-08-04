"""Provider output -> the canonical macro store.

    python -m btlab.macro.importer                     # all configured sources
    python -m btlab.macro.importer --sources mt5_calendar
    python -m btlab.macro.importer --replace           # rebuild from scratch

Writes data/macro/events.parquet plus a sibling events.meta.json recording the
row count, date range, per-source counts and a sha256 of the store itself. The
runner stamps that hash onto every macro-aware run, so "which macro data
produced this result?" stays answerable — the same reproducibility contract the
candle store already honours.

The merge is IDEMPOTENT: re-running a fresh export adds new rows and updates
revised ones (dedup on source+scope+key+country+event_ts+release_ts, last wins),
and never duplicates. So run it once for a fixed window, then only to extend the
window or pick up revisions.

This is the only writer of data/macro/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

from btlab.macro.events import CANONICAL_COLUMNS, DEDUP_KEYS, MacroEvent, empty_frame, to_frame
from btlab.macro.providers import PROVIDERS
from btlab.paths import MACRO_FILE, MACRO_RAW_DIR, MACRO_STORE

log = logging.getLogger(__name__)


def load_config(path: Path | None = None) -> dict:
    """Read config/macro.yaml."""
    path = path or MACRO_FILE
    if not path.exists():
        raise FileNotFoundError(
            f"missing macro config at {path}. It declares broker_timezone, which "
            "the loader needs to align macro events with broker-time candles."
        )
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def collect(sources: list[str], config: dict, raw_dir: Path) -> tuple[list[MacroEvent], dict[str, int]]:
    """Run the named providers. Returns (events, per-source counts THIS RUN).

    The counts are returned rather than logged and forgotten because every
    provider's zero-return path is a misconfiguration — a missing TSV export, an
    uninstalled `cot_reports`, a contract list that matches no market name — and
    all of them are recoverable-looking enough that the provider only warns. The
    caller needs to know which sources actually contributed to tell a real
    import from a no-op; see import_macro().
    """
    events: list[MacroEvent] = []
    collected: dict[str, int] = {}
    for name in sources:
        provider = PROVIDERS.get(name)
        if provider is None:
            raise ValueError(f"unknown macro source {name!r}; known: {sorted(PROVIDERS)}")
        got = provider.fetch(config, raw_dir)
        log.info("%s: %d events", name, len(got))
        collected[name] = len(got)
        events.extend(got)
    return events, collected


def merge(new: pd.DataFrame, existing: pd.DataFrame | None) -> pd.DataFrame:
    """Idempotent union: later rows win on the dedup key.

    "Later" means later in the CONCAT — existing rows first, freshly fetched
    rows second — which is what makes a re-import pick up a revision instead of
    duplicating it. That ordering has to survive the sort, and a duplicate pair
    by definition shares its whole dedup key, release_ts_utc included, so every
    revision is a SORT TIE.

    `kind="stable"` is load-bearing for exactly that reason. pandas defaults to
    quicksort, which reorders ties arbitrarily, so `keep="last"` was choosing
    between the old row and its revision at random — measured on a real
    re-import: 2,237 of 4,592 COT rows took the new payload and 2,355 kept the
    stale one. It hid for the whole life of this layer because numpy switches to
    insertion sort below 16 elements, which IS stable: every small test passed,
    and the coin flip only appears at real store sizes.
    """
    combined = combine(new, existing)
    if combined.empty:
        return combined
    return (
        combined.sort_values("release_ts_utc", kind="stable")
        .drop_duplicates(subset=DEDUP_KEYS, keep="last")
        .sort_values("release_ts_utc", kind="stable")
        .reset_index(drop=True)
    )


def combine(new: pd.DataFrame, existing: pd.DataFrame | None) -> pd.DataFrame:
    """Concatenate and normalize dtypes, without deduplicating.

    Split out from merge() so the collision check below can inspect exactly the
    rows the dedup is about to collapse, rather than re-deriving them.
    """
    frames = [f for f in (existing, new) if f is not None and not f.empty]
    if not frames:
        return empty_frame()
    combined = pd.concat(frames, ignore_index=True)[CANONICAL_COLUMNS]
    for col in ("event_ts_utc", "release_ts_utc"):
        combined[col] = pd.to_datetime(combined[col], utc=True)
    return combined


def differing_collisions(combined: pd.DataFrame) -> list[tuple]:
    """Groups sharing a dedup key whose ROWS ARE NOT IDENTICAL.

    Byte-identical duplicates are fine — collapsing them loses nothing, and
    re-importing the same export produces them by design. A group whose rows
    differ is the opposite: the dedup is about to pick one and destroy the
    other, and the choice carries information.

    This check has already earned itself twice. It first caught 90 groups that
    were two distinct REFERENCE PERIODS published at the same instant (in 61 of
    them one row's `previous` was literally the other's `actual`) — the BEA's
    post-shutdown double PCE release, Japan's holiday double-weeks. Then, when
    `event_ts_utc` was switched to the reference period to fix exactly that, it
    caught the far larger inverse: 10,162 groups where the FLASH and the FINAL
    estimate of one period had collapsed onto each other. Both are cases of the
    dedup key holding one half of an identity that needs two halves; see
    DEDUP_KEYS in events.py.

    Neither was a bad value. Both would have been invisible without this.
    """
    if combined.empty:
        return []
    dupes = combined[combined.duplicated(subset=DEDUP_KEYS, keep=False)]
    if dupes.empty:
        return []
    return [(key, group) for key, group in dupes.groupby(DEDUP_KEYS, sort=False)
            if len(group.drop_duplicates()) > 1]


def check_collisions(combined: pd.DataFrame, *, allow: bool) -> None:
    """Refuse an import that would silently destroy differing rows."""
    groups = differing_collisions(combined)
    if not groups:
        return
    n_rows = sum(len(g) - 1 for _, g in groups)
    if allow:
        log.warning("%d dedup collisions with differing values — %d rows dropped "
                    "(--allow-collisions)", len(groups), n_rows)
        return

    sample = []
    for key, group in groups[:3]:
        fields = dict(zip(DEDUP_KEYS, key))
        sample.append(f"    {fields['event_ts_utc']} described, released "
                      f"{fields['release_ts_utc']} | {fields['scope']} "
                      f"{fields['country']} | {fields['key']}")
        for _, r in group.iterrows():
            sample.append(f"        actual={r['actual']!s:<22} previous={r['previous']!s:<22}")
    raise SystemExit(
        f"macro import aborted: {len(groups)} dedup key(s) carry rows with "
        f"DIFFERENT values; keeping one would destroy {n_rows} row(s).\n"
        + "\n".join(sample)
        + "\n  Two reference periods published at the same instant look like this "
        "(check whether one row's `previous` is the other's `actual`).\n"
        "  The fix is the `period` column: re-run tools/export_calendar.mq5 and "
        "re-import with --replace.\n"
        "  Pass --allow-collisions to accept the loss and keep the later row."
    )


def check_sources_contributed(collected: dict[str, int], *, allow_skipped: bool) -> None:
    """Refuse an import in which a REQUESTED source contributed nothing.

    This is the one failure this command can have that looks exactly like
    success. Every provider warns-and-returns-[] rather than raising, because a
    single bad source must not kill the whole import — but the merge is a union
    with the store already on disk, so when the collected set is empty the
    merged frame is simply the old store, which is not empty, and the command
    happily rewrites it and prints its usual summary.

    Worse, that summary's `rows_by_source` is computed from the MERGED store, so
    a source that contributed zero rows this run still shows its historical
    count. `cftc_cot  4592` under a run where cot_reports was not installed
    reads as a successful COT import. The store is then silently frozen at
    whatever it held before — and since a backtest reads the frozen parquet, a
    macro-aware run keeps producing results from stale data with no signal that
    the refresh never happened.

    So a skipped source is an error, and the warning the provider already
    emitted is the explanation of which one. `--allow-skipped-sources` is the
    escape hatch for deliberately partial imports (e.g. refreshing only the
    calendar on a machine with no network).
    """
    skipped = sorted(name for name, n in collected.items() if n == 0)
    if not skipped or allow_skipped:
        if skipped:
            log.warning("continuing with skipped sources %s (--allow-skipped-sources)", skipped)
        return
    raise SystemExit(
        f"macro import aborted: source(s) {skipped} collected 0 events.\n"
        "  The warning logged above says which precondition was missing "
        "(no *.tsv export, cot_reports not installed, no matching contract "
        "names, ...).\n"
        "  Nothing was written: an existing store would otherwise have been "
        "rewritten unchanged and reported as a successful import.\n"
        "  Fix the source, or pass --allow-skipped-sources if a partial import "
        "is what you meant."
    )


def check_rekeyed_calendar(new: pd.DataFrame, existing: pd.DataFrame) -> None:
    """Refuse a MERGE that would duplicate the whole calendar.

    `event_ts_utc` is part of the dedup key. When the MQL5 export gained its
    `period` column, every calendar row's event_ts moved from the release
    instant to the start of the period described — so every key changed, and a
    plain merge does not update those rows, it ADDS them. 132k duplicates, and
    the only symptom is a store that doubled.

    Detected rather than left to `--replace` being remembered: the old store's
    calendar rows all satisfy event_ts == release_ts and the new ones do not, so
    the transition is visible in the data itself.
    """
    def equal_stamp_share(df: pd.DataFrame) -> float | None:
        cal = df[df["kind"] == "calendar"]
        if cal.empty:
            return None
        return float((pd.to_datetime(cal["event_ts_utc"], utc=True)
                      == pd.to_datetime(cal["release_ts_utc"], utc=True)).mean())

    old_share, new_share = equal_stamp_share(existing), equal_stamp_share(new)
    if old_share is None or new_share is None:
        return
    # a decisive flip, not a handful of events that happen to have no period
    if old_share > 0.99 and new_share < 0.5:
        raise SystemExit(
            "macro import aborted: the calendar's event_ts_utc has been re-keyed.\n"
            f"  stored calendar rows with event_ts == release_ts: {100 * old_share:.1f}%\n"
            f"  incoming calendar rows                          : {100 * new_share:.1f}%\n"
            "  The export now carries `period`, so every calendar row's dedup key "
            "changed. Merging would ADD ~all of them rather than update them, "
            "silently doubling the store.\n"
            "  Re-run with --replace to rebuild from the new export."
        )


def check_rekeyed_cot(new: pd.DataFrame, existing: pd.DataFrame) -> None:
    """Refuse a MERGE that would duplicate corrected COT releases.

    The same failure as check_rekeyed_calendar, from the other timestamp.
    `release_ts_utc` is also part of the dedup key, and a COT release instant is
    DERIVED (the CFTC's files record only the report's as-of date), so any
    correction to that derivation — the Monday-dated reports, the shutdown
    backlogs in cot_release_overrides — changes the key of every row it touches.
    A merge then ADDS the corrected row and KEEPS the wrong one, leaving two
    releases for one report: the strategy sees the report twice, and the earlier
    of the two is the look-ahead the correction existed to remove.

    Detectable without knowing what changed, because COT has a property the
    calendar does not: one report date is published exactly once. A calendar
    period legitimately carries several releases (flash, then final — 10,158 of
    them, which is why both timestamps are in the key at all), so this check
    would be nonsense there. For COT, two release instants against one report
    date means one of them is stale.
    """
    def keyed(df: pd.DataFrame) -> pd.DataFrame:
        cot = df[df["kind"] == "cot"]
        if cot.empty:
            return cot
        out = cot[["source", "scope", "key", "country", "event_ts_utc"]].copy()
        out["release_ts_utc"] = pd.to_datetime(cot["release_ts_utc"], utc=True)
        out["event_ts_utc"] = pd.to_datetime(cot["event_ts_utc"], utc=True)
        return out

    old, incoming = keyed(existing), keyed(new)
    if old.empty or incoming.empty:
        return

    on = ["source", "scope", "key", "country", "event_ts_utc"]
    both = incoming.merge(old, on=on, suffixes=("_new", "_old"))
    moved = both[both["release_ts_utc_new"] != both["release_ts_utc_old"]]
    if moved.empty:
        return

    sample = moved.drop_duplicates("event_ts_utc").head(3)
    lines = [
        f"    report {r.event_ts_utc.date()}: stored {r.release_ts_utc_old} "
        f"-> incoming {r.release_ts_utc_new}"
        for r in sample.itertuples()
    ]
    raise SystemExit(
        f"macro import aborted: {len(moved)} COT row(s) carry a DIFFERENT "
        "release instant than the store does.\n"
        + "\n".join(lines)
        + "\n  release_ts_utc is part of the dedup key, so merging would add the "
        "corrected rows beside the stale ones rather than replacing them — one "
        "report, two releases, and the earlier one is a look-ahead.\n"
        "  Re-run with --replace to rebuild the store from the corrected "
        "derivation. Note --replace rebuilds from EVERY source in this run, so "
        "run it without --sources unless you mean to drop the others."
    )


def import_macro(
    sources: list[str] | None = None,
    *,
    config: dict | None = None,
    raw_dir: Path | None = None,
    store: Path | None = None,
    replace: bool = False,
    allow_skipped_sources: bool = False,
    allow_collisions: bool = False,
) -> dict:
    """Fetch, merge and persist. Returns the written metadata dict."""
    config = config if config is not None else load_config()
    raw_dir = raw_dir or MACRO_RAW_DIR
    store = store or MACRO_STORE
    sources = sources or config.get("sources") or list(PROVIDERS)

    events, collected = collect(sources, config, raw_dir)
    check_sources_contributed(collected, allow_skipped=allow_skipped_sources)

    new = to_frame(events)
    existing = None
    if store.exists() and not replace:
        existing = pd.read_parquet(store)
        check_rekeyed_calendar(new, existing)
        check_rekeyed_cot(new, existing)
    check_collisions(combine(new, existing), allow=allow_collisions)
    merged = merge(new, existing)
    if merged.empty:
        raise SystemExit(
            "no macro events collected — nothing written. Put an MT5 calendar "
            f"export (*.tsv) in {raw_dir} and re-run."
        )

    store.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(store, index=False)

    meta = {
        "rows": len(merged),
        "sources": sorted(merged["source"].unique().tolist()),
        "rows_by_source": merged["source"].value_counts().to_dict(),
        # What THIS run actually fetched, as distinct from what the merged store
        # holds. Without it the two are indistinguishable in the summary and a
        # no-op import reads as a successful one — see check_sources_contributed.
        "collected_by_source": collected,
        "event_start": str(merged["event_ts_utc"].min()),
        "event_end": str(merged["event_ts_utc"].max()),
        "release_start": str(merged["release_ts_utc"].min()),
        "release_end": str(merged["release_ts_utc"].max()),
        "broker_timezone": config.get("broker_timezone", "Etc/UTC"),
        "imported_at": datetime.now().isoformat(timespec="seconds"),
        "sha256": sha256_of(store),
    }
    store.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def store_hash(store: Path | None = None) -> str:
    """Hash recorded for a run. Read from the meta file so it stays stable even
    if parquet rewrites the same data with different internal padding."""
    store = store or MACRO_STORE
    meta = store.with_suffix(".meta.json")
    if meta.exists():
        return json.loads(meta.read_text(encoding="utf-8")).get("sha256", "")
    return sha256_of(store) if store.exists() else ""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Import macro events into the canonical store")
    p.add_argument("--sources", help=f"comma list of: {', '.join(PROVIDERS)}")
    p.add_argument("--replace", action="store_true",
                   help="rebuild the store from scratch instead of merging")
    p.add_argument("--allow-skipped-sources", action="store_true",
                   help="proceed even when a requested source collected 0 events "
                        "(default: abort, because a merge with the existing store "
                        "makes that indistinguishable from a successful import)")
    p.add_argument("--allow-collisions", action="store_true",
                   help="proceed when rows sharing a dedup key carry DIFFERENT "
                        "values, keeping the later one (default: abort — the "
                        "usual cause is two reference periods published at the "
                        "same instant, which `period` disambiguates)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")

    sources = [s.strip() for s in args.sources.split(",")] if args.sources else None
    meta = import_macro(sources, replace=args.replace,
                        allow_skipped_sources=args.allow_skipped_sources,
                        allow_collisions=args.allow_collisions)

    print(f"{meta['rows']} events -> {MACRO_STORE}")
    # "in store" vs "fetched now" are printed side by side deliberately: the
    # first alone cannot distinguish a real import from a rewrite of old data.
    print(f"  {'source':<16}{'in store':>10}{'fetched now':>14}")
    for source, n in sorted(meta["rows_by_source"].items()):
        got = meta["collected_by_source"].get(source)
        print(f"  {source:<16}{n:>10}{'-' if got is None else got:>14}")
    print(f"  range {meta['event_start'][:10]} .. {meta['event_end'][:10]}")
    print(f"  sha256 {meta['sha256'][:16]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
