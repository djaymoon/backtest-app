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
revised ones (dedup on source+scope+key+country+event_ts, keeping the last),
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


def collect(sources: list[str], config: dict, raw_dir: Path) -> list[MacroEvent]:
    """Run the named providers and concatenate their canonical events."""
    events: list[MacroEvent] = []
    for name in sources:
        provider = PROVIDERS.get(name)
        if provider is None:
            raise ValueError(f"unknown macro source {name!r}; known: {sorted(PROVIDERS)}")
        got = provider.fetch(config, raw_dir)
        log.info("%s: %d events", name, len(got))
        events.extend(got)
    return events


def merge(new: pd.DataFrame, existing: pd.DataFrame | None) -> pd.DataFrame:
    """Idempotent union: later rows win on the dedup key."""
    frames = [f for f in (existing, new) if f is not None and not f.empty]
    if not frames:
        return empty_frame()
    combined = pd.concat(frames, ignore_index=True)[CANONICAL_COLUMNS]
    for col in ("event_ts_utc", "release_ts_utc"):
        combined[col] = pd.to_datetime(combined[col], utc=True)
    return (
        combined.sort_values("release_ts_utc")
        .drop_duplicates(subset=DEDUP_KEYS, keep="last")
        .sort_values("release_ts_utc")
        .reset_index(drop=True)
    )


def import_macro(
    sources: list[str] | None = None,
    *,
    config: dict | None = None,
    raw_dir: Path | None = None,
    store: Path | None = None,
    replace: bool = False,
) -> dict:
    """Fetch, merge and persist. Returns the written metadata dict."""
    config = config if config is not None else load_config()
    raw_dir = raw_dir or MACRO_RAW_DIR
    store = store or MACRO_STORE
    sources = sources or config.get("sources") or list(PROVIDERS)

    new = to_frame(collect(sources, config, raw_dir))
    existing = None
    if store.exists() and not replace:
        existing = pd.read_parquet(store)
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
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")

    sources = [s.strip() for s in args.sources.split(",")] if args.sources else None
    meta = import_macro(sources, replace=args.replace)

    print(f"{meta['rows']} events -> {MACRO_STORE}")
    for source, n in sorted(meta["rows_by_source"].items()):
        print(f"  {source:<16}{n:>8}")
    print(f"  range {meta['event_start'][:10]} .. {meta['event_end'][:10]}")
    print(f"  sha256 {meta['sha256'][:16]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
