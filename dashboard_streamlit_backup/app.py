"""Backtest Lab dashboard — read-only viewer over results/ and data/store/.

    streamlit run dashboard/app.py

Core pages are fixed; each strategy may additionally ship its own pages in
strategies/<name>/pages/*.py — they appear under that strategy's section in
the sidebar (see plugins.py).
"""

import sys
from pathlib import Path

import streamlit as st

# make the project root importable so pages can use `from dashboard.common import ...`
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard import theme  # registers the plotly template on import
from dashboard.plugins import discover_strategy_pages

st.set_page_config(page_title="Backtest Lab", layout="wide")
theme.inject()

core = [
    st.Page("pages/run_browser.py", title="Run browser", icon=":material/table_rows:", default=True),
    st.Page("pages/run_detail.py", title="Run detail", icon=":material/monitoring:"),
    st.Page("pages/comparison.py", title="Comparison", icon=":material/compare_arrows:"),
    st.Page("pages/trade_inspector.py", title="Trade inspector", icon=":material/candlestick_chart:"),
]

sections = {"Lab": core}
sections.update(discover_strategy_pages())

st.navigation(sections).run()
