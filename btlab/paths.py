"""Project path resolution. Everything on disk hangs off PROJECT_ROOT.

Override with the BTLAB_ROOT environment variable if the package is ever
run from outside the project tree.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("BTLAB_ROOT", Path(__file__).resolve().parents[1]))

DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
STORE_DIR = DATA_DIR / "store"
FIXTURES_DIR = DATA_DIR / "fixtures"
QUARANTINE_DIR = DATA_DIR / "quarantine"

# macro layer — mirrors the candle layer: raw exports in, one canonical store out
MACRO_DIR = DATA_DIR / "macro"
MACRO_RAW_DIR = MACRO_DIR / "raw"
MACRO_STORE = MACRO_DIR / "events.parquet"

CONFIG_DIR = PROJECT_ROOT / "config"
SPLITS_FILE = CONFIG_DIR / "splits.yaml"
COSTS_FILE = CONFIG_DIR / "costs.yaml"
MACRO_FILE = CONFIG_DIR / "macro.yaml"
INSTRUMENTS_FILE = CONFIG_DIR / "instruments.yaml"

RESULTS_DIR = PROJECT_ROOT / "results"
RUNS_DB = RESULTS_DIR / "runs.sqlite"

STRATEGIES_DIR = PROJECT_ROOT / "strategies"
