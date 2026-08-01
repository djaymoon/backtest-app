"""MT5 CSV -> canonical parquet store.

Handles both Exness MT5 export layouts (tab-separated):
    Daily/Weekly : <DATE> <OPEN> <HIGH> <LOW> <CLOSE> <TICKVOL> <VOL> <SPREAD>
    Intraday     : <DATE> <TIME> <OPEN> <HIGH> <LOW> <CLOSE> <TICKVOL> <VOL> <SPREAD>

Pair and timeframe come from the filename, e.g. XAUUSDm_Daily_2014..._2026....csv.
Timestamps are kept tz-naive in broker (Exness server) time — consistent across
all files from the same broker; documented, never converted.

A file with hard validation errors is quarantined: nothing is written to the
store and a .report.json lands in data/quarantine/.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from btlab.paths import RAW_DIR, STORE_DIR, QUARANTINE_DIR
from btlab.timeframes import normalize_timeframe
from btlab.data.validation import validate_candles, merge_sunday_into_monday

_FILENAME_RE = re.compile(
    r"^(?P<pair>[A-Za-z0-9]+?)_(?P<tf>M1|M5|M15|M30|H1|H4|Daily|Weekly|D1|W1)_\d+_\d+\.csv$",
    re.IGNORECASE,
)

CANONICAL_COLUMNS = ["time", "open", "high", "low", "close", "tick_volume", "real_volume", "spread"]


@dataclass
class ImportReport:
    source: str
    pair: str
    timeframe: str
    status: str  # "imported" | "quarantined"
    rows: int = 0
    start: str | None = None
    end: str | None = None
    sha256: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        head = f"[{self.status.upper()}] {self.pair} {self.timeframe} ({self.rows} rows, {self.start} -> {self.end})"
        lines = [head]
        lines += [f"  ERROR: {e}" for e in self.errors]
        lines += [f"  warn : {w}" for w in self.warnings]
        return "\n".join(lines)


def parse_filename(name: str) -> tuple[str, str]:
    m = _FILENAME_RE.match(name)
    if not m:
        raise ValueError(
            f"Cannot parse pair/timeframe from filename {name!r}; "
            "expected e.g. XAUUSDm_Daily_201401140000_202607170000.csv"
        )
    return m.group("pair"), normalize_timeframe(m.group("tf"))


def read_mt5_csv(path) -> pd.DataFrame:
    """Read an MT5 export into the canonical column layout (unvalidated)."""
    df = pd.read_csv(path, sep="\t")
    df.columns = [c.strip("<>").upper() for c in df.columns]

    required = {"DATE", "OPEN", "HIGH", "LOW", "CLOSE"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}; found {list(df.columns)}")

    if "TIME" in df.columns:
        time = pd.to_datetime(
            df["DATE"].astype(str) + " " + df["TIME"].astype(str), format="%Y.%m.%d %H:%M:%S"
        )
    else:
        time = pd.to_datetime(df["DATE"], format="%Y.%m.%d")

    out = pd.DataFrame(
        {
            "time": time,
            "open": df["OPEN"].astype("float64"),
            "high": df["HIGH"].astype("float64"),
            "low": df["LOW"].astype("float64"),
            "close": df["CLOSE"].astype("float64"),
            "tick_volume": df.get("TICKVOL", 0),
            "real_volume": df.get("VOL", 0),
            "spread": df.get("SPREAD", 0),
        }
    )
    for col in ("tick_volume", "spread"):
        out[col] = out[col].astype("int64")
    # real_volume is float across the whole store: MT5 reports an integer here,
    # but tick-derived providers (see dukascopy.py) report fractional volume, and
    # an int64 cast would silently truncate every one of those rows to zero.
    out["real_volume"] = out["real_volume"].astype("float64")
    return out.sort_values("time").reset_index(drop=True)


def store_path(pair: str, timeframe: str):
    return STORE_DIR / pair / f"{normalize_timeframe(timeframe)}.parquet"


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def import_csv(path, sunday_policy: str = "keep") -> ImportReport:
    """Validate and import one MT5 CSV into the parquet store.

    sunday_policy: "keep" | "merge_into_monday" (D1 only).
    """
    path = Path(path)
    if not path.is_absolute() and not path.exists():
        path = RAW_DIR / path  # allow bare filenames relative to data/raw
    try:
        pair, tf = parse_filename(path.name)
    except ValueError as exc:
        # An unrecognisable name is a hard error for a DIRECT import, but must not
        # be able to abort import_all() half-way through a batch.
        report = ImportReport(source=path.name, pair="?", timeframe="?", status="quarantined")
        report.errors.append(str(exc))
        _write_quarantine_report(report)
        return report
    report = ImportReport(source=path.name, pair=pair, timeframe=tf, status="quarantined")

    try:
        df = read_mt5_csv(path)
    except Exception as exc:  # unparseable file is a hard error
        report.errors.append(f"parse failure: {exc}")
        _write_quarantine_report(report)
        return report

    errors, warnings = validate_candles(df, tf)
    report.warnings = warnings
    if errors:
        report.errors = errors
        _write_quarantine_report(report)
        return report

    if sunday_policy == "merge_into_monday" and tf == "D1":
        df = merge_sunday_into_monday(df)
    elif sunday_policy not in ("keep", "merge_into_monday"):
        raise ValueError(f"unknown sunday_policy {sunday_policy!r}")

    dest = store_path(pair, tf)
    dest.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(dest, index=False)

    report.status = "imported"
    report.rows = len(df)
    report.start = str(df["time"].iloc[0])
    report.end = str(df["time"].iloc[-1])
    report.sha256 = _sha256(path)

    meta = asdict(report) | {"imported_at": datetime.now().isoformat(), "sunday_policy": sunday_policy}
    dest.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2))
    return report


def _write_quarantine_report(report: ImportReport) -> None:
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    out = QUARANTINE_DIR / f"{report.source}.report.json"
    out.write_text(json.dumps(asdict(report), indent=2))


def import_all(raw_dir=None, sunday_policy: str = "keep") -> list[ImportReport]:
    """Import every MT5 CSV in data/raw. Returns one report per file.

    Dukascopy exports live in the same directory but are skipped here: they are
    M1 sources that must be paired bid+ask and fanned out into every derived
    timeframe, which is a different contract. Import them with
    `python -m btlab.data.dukascopy`.
    """
    from btlab.data.dukascopy import is_dukascopy_filename

    raw_dir = raw_dir or RAW_DIR
    reports = []
    for csv in sorted(raw_dir.glob("*.csv")):
        if is_dukascopy_filename(csv.name):
            print(f"[SKIP] {csv.name} — Dukascopy export; run `python -m btlab.data.dukascopy`")
            continue
        reports.append(import_csv(csv, sunday_policy=sunday_policy))
    return reports


if __name__ == "__main__":
    for r in import_all():
        print(r.summary())
