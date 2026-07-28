"""btlab — local backtesting lab.

Three strictly separated layers:
- btlab.data     : MT5 CSV import -> canonical parquet store + split-aware loader
- btlab.engine   : multi-timeframe backtest engine (headless)
- btlab.results  : run index (SQLite) + per-run artifacts (parquet)

The dashboard (dashboard/) only *reads* what the engine has written.
"""

__version__ = "0.1.0"
