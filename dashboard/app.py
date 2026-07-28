"""Backtest Lab dashboard — read-only viewer over results/ and data/store/.

    python dashboard/app.py

Opens in a native OS window (no browser tab, no manual server start). Core
pages are fixed; each strategy may additionally ship its own pages in
strategies/<name>/pages/*.py — they appear under that strategy's own section
in the left-drawer nav (see plugins.py).
"""

import sys
from pathlib import Path

# make the project root importable so pages can use `from dashboard.common import ...`
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nicegui import ui

from dashboard import theme  # registers the plotly template on import
from dashboard import layout
from dashboard import plugins

# importing each core page module registers its @ui.page route as a side effect
from dashboard.pages import run_browser, run_detail, comparison, trade_inspector, macro  # noqa: F401

layout.set_plugin_sections(plugins.discover_and_register())
theme.inject()

if __name__ in {"__main__", "__mp_main__"}:
    ui.run(native=True, title="Backtest Lab", window_size=(1600, 900), reload=False)
