"""Run results on disk: SQLite index + per-run parquet artifacts.

results/runs.sqlite          — one row per run, with FULL metadata: exact
                               params, cost snapshot, data hashes, split mode.
                               "Which settings produced this?" must always be
                               answerable from the row alone.
results/<run_id>/trades.parquet
results/<run_id>/equity.parquet

The dashboard reads this store; it never writes it. Only the runner writes.
"""

import json
import shutil
import sqlite3
import uuid
from datetime import datetime

import pandas as pd

from btlab.paths import RESULTS_DIR, RUNS_DB

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id            TEXT PRIMARY KEY,
    created_at        TEXT NOT NULL,
    strategy          TEXT NOT NULL,
    strategy_version  TEXT NOT NULL,
    pair              TEXT NOT NULL,
    entry_tf          TEXT NOT NULL,
    timeframes        TEXT NOT NULL,   -- json list
    mode              TEXT NOT NULL,   -- train | validation | holdout
    data_start        TEXT,
    data_end          TEXT,
    params            TEXT NOT NULL,   -- json: exact values used
    costs             TEXT NOT NULL,   -- json: cost model snapshot
    data_hashes       TEXT NOT NULL,   -- json: {"PAIR/TF": sha256 of source csv}
    starting_equity   REAL NOT NULL,
    -- headline stats (duplicated from stats json for cheap filtering/sorting)
    trade_count       INTEGER,
    net_profit        REAL,
    profit_factor     REAL,
    pf_strip_best3    REAL,
    win_rate          REAL,
    avg_rr            REAL,
    max_drawdown_pct  REAL,
    return_pct        REAL,
    skipped_signals   INTEGER,
    stats             TEXT NOT NULL    -- json: full stats dict
);
"""

# Columns added after the first schema shipped. _connect() ALTERs them in on
# open, so an existing runs.sqlite keeps working and older rows simply read
# NULL. Append here rather than editing _SCHEMA — editing _SCHEMA alone would
# silently do nothing to a database that already exists.
_ADDED_COLUMNS = {
    # json: which macro universe the strategy declared + the macro store hash.
    # NULL means the run used no macro data at all.
    "macro_spec": "TEXT",
    # The lowest equity the run ever reached, and whether it went to zero.
    #
    # There is no margin model and no equity floor — `Broker.closed_equity` is
    # `starting_equity + realized_pnl`, unbounded below — so a run can trade on
    # from an account that no longer exists. Every run in the store at the time
    # this was added had done exactly that: ma_cross uses a fixed 1.0 lot, which
    # is ~10x leverage on EURUSD and ~20x on gold, and equity reached -$35,588
    # on a $10,000 account while reporting a profit factor as if nothing had
    # happened.
    #
    # Modelling the margin call is portfolio construction and is deliberately
    # not built. Refusing to let a blown-up run PRESENT as a valid one costs two
    # columns, and matters because `max_drawdown_pct` above 1.0 is not a large
    # number, it is a degenerate one — the peak it divides by was never real.
    "min_equity": "REAL",
    "bankrupt": "INTEGER",
    # How far BEFORE the split's left edge this run loaded history to prime its
    # indicators and macro state (e.g. "90D"). NULL means the run started cold.
    #
    # Recorded because warmup is the one place a run legitimately reads bytes
    # from the preceding split (see btlab/data/loader.py). The bars are never
    # traded, but "which settings produced this?" must stay answerable from the
    # row alone, and two runs differing only in warmup are genuinely different
    # runs — a cold one is blind over its first N bars.
    "warmup": "TEXT",
}

_STAT_COLUMNS = (
    "trade_count",
    "net_profit",
    "profit_factor",
    "pf_strip_best3",
    "win_rate",
    "avg_rr",
    "max_drawdown_pct",
    "return_pct",
    "min_equity",
    "bankrupt",
)


def _connect() -> sqlite3.Connection:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(RUNS_DB)
    conn.execute(_SCHEMA)
    existing = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    for column, decl in _ADDED_COLUMNS.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE runs ADD COLUMN {column} {decl}")
    return conn


def new_run_id(strategy: str) -> str:
    return f"{datetime.now():%Y%m%d-%H%M%S}-{strategy}-{uuid.uuid4().hex[:6]}"


def _json_safe(value):
    """Make stats JSON-serializable (inf -> string)."""
    return json.dumps(value, default=str).replace("Infinity", '"inf"')


def save_run(
    *,
    strategy: str,
    strategy_version: str,
    pair: str,
    entry_tf: str,
    timeframes: list[str],
    mode: str,
    params: dict,
    costs: dict,
    data_hashes: dict,
    starting_equity: float,
    result,  # BacktestResult
    macro_spec: dict | None = None,
    warmup: str | None = None,
) -> str:
    run_id = new_run_id(strategy)

    run_dir = RESULTS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    trades = result.trades.copy()
    if not trades.empty:
        trades["overlays"] = trades["overlays"].map(json.dumps)  # dict -> json string
    trades.to_parquet(run_dir / "trades.parquet", index=False)
    result.equity.to_parquet(run_dir / "equity.parquet", index=False)

    eq = result.equity
    row = {
        "run_id": run_id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "strategy": strategy,
        "strategy_version": strategy_version,
        "pair": pair,
        "entry_tf": entry_tf,
        "timeframes": json.dumps(timeframes),
        "mode": mode,
        "warmup": str(warmup) if warmup is not None else None,
        # Read off the EQUITY CURVE, which the engine loop starts at
        # feed.start_index — so these bracket the TRADABLE window and warmup
        # bars stay out of them, without any special-casing here.
        "data_start": str(eq["time"].iloc[0]) if len(eq) else None,
        "data_end": str(eq["time"].iloc[-1]) if len(eq) else None,
        "params": json.dumps(params),
        "costs": _json_safe(costs),
        "data_hashes": json.dumps(data_hashes),
        "starting_equity": starting_equity,
        "skipped_signals": result.skipped_signals,
        "stats": _json_safe(result.stats),
        "macro_spec": json.dumps(macro_spec) if macro_spec else None,
    }
    for col in _STAT_COLUMNS:
        value = result.stats.get(col)
        row[col] = None if value in (float("inf"), float("-inf")) else value

    with _connect() as conn:
        conn.execute(
            f"INSERT INTO runs ({', '.join(row)}) VALUES ({', '.join(':' + k for k in row)})",
            row,
        )
    return run_id


def list_runs(
    strategy: str | None = None,
    pair: str | None = None,
    entry_tf: str | None = None,
    mode: str | None = None,
) -> pd.DataFrame:
    query, args = "SELECT * FROM runs WHERE 1=1", []
    for col, val in (("strategy", strategy), ("pair", pair), ("entry_tf", entry_tf), ("mode", mode)):
        if val is not None:
            query += f" AND {col} = ?"
            args.append(val)
    query += " ORDER BY created_at DESC"
    with _connect() as conn:
        return pd.read_sql_query(query, conn, params=args)


def load_run(run_id: str) -> dict:
    """Full record: metadata row + trades + equity DataFrames."""
    with _connect() as conn:
        rows = pd.read_sql_query("SELECT * FROM runs WHERE run_id = ?", conn, params=[run_id])
    if rows.empty:
        raise KeyError(f"run {run_id!r} not found")
    meta = rows.iloc[0].to_dict()
    for key in ("timeframes", "params", "costs", "data_hashes", "stats"):
        meta[key] = json.loads(meta[key])
    # NULL for runs that used no macro data, and for every run predating it
    meta["macro_spec"] = json.loads(meta["macro_spec"]) if meta.get("macro_spec") else None
    # undo the json-safe encoding of infinities (see _json_safe)
    meta["stats"] = {
        k: (float("inf") if v == "inf" else v) for k, v in meta["stats"].items()
    }

    run_dir = RESULTS_DIR / run_id
    trades = pd.read_parquet(run_dir / "trades.parquet")
    if not trades.empty and "overlays" in trades:
        trades["overlays"] = trades["overlays"].map(json.loads)
    equity = pd.read_parquet(run_dir / "equity.parquet")
    return {"meta": meta, "trades": trades, "equity": equity}


def delete_run(run_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM runs WHERE run_id = ?", [run_id])
    run_dir = RESULTS_DIR / run_id
    if run_dir.exists():
        shutil.rmtree(run_dir)
