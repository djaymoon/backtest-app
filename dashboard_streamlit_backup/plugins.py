"""Strategy dashboard plugins.

Any strategies/<name>/pages/*.py file becomes a page in the sidebar under a
section named after the strategy. Pages are plain Streamlit scripts; they can
import read-only APIs:

    from btlab.results.store import list_runs, load_run
    from btlab.data.loader import load_candles          # mode="display"
    from dashboard.common import stats_bar, equity_fig  # shared renderers

Strategies stay isolated (their pages live in their own folder) yet remain
comparable through the shared Comparison page.
"""

import streamlit as st

from btlab.paths import STRATEGIES_DIR


def discover_strategy_pages() -> dict[str, list]:
    sections: dict[str, list] = {}
    if not STRATEGIES_DIR.exists():
        return sections
    for strat_dir in sorted(STRATEGIES_DIR.iterdir()):
        pages_dir = strat_dir / "pages"
        if not pages_dir.is_dir():
            continue
        pages = [
            st.Page(
                str(py),
                title=py.stem.replace("_", " "),
                url_path=f"{strat_dir.name}_{py.stem}",
            )
            for py in sorted(pages_dir.glob("*.py"))
            if not py.name.startswith("_")
        ]
        if pages:
            sections[f"Strategy: {strat_dir.name}"] = pages
    return sections
