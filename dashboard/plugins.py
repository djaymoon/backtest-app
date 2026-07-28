"""Strategy dashboard plugins.

Any strategies/<name>/pages/*.py file becomes a page in the left-drawer nav
under a section named after the strategy. Each plugin page module must:

  1. declare two module-level constants:
        PAGE_PATH = "/strategy-name-page"     # unique route
        PAGE_TITLE = "Signal analysis"        # nav label
  2. register its own view with `@ui.page(PAGE_PATH)`.

Pages can import read-only APIs:

    from btlab.results.store import list_runs, load_run
    from btlab.data.loader import load_candles          # mode="display"
    from dashboard.common import stats_bar, get_record   # shared renderers
    from dashboard import layout, theme                  # shared chrome

Strategies stay isolated (their pages live in their own folder) yet remain
comparable through the shared Comparison page.
"""

import importlib.util

from btlab.paths import STRATEGIES_DIR


def discover_and_register() -> dict[str, list[tuple[str, str]]]:
    """Import every strategies/<name>/pages/*.py (registering its @ui.page
    route as a side effect) and return {section_title: [(path, title), ...]}
    for the nav drawer."""
    sections: dict[str, list[tuple[str, str]]] = {}
    if not STRATEGIES_DIR.exists():
        return sections

    for strat_dir in sorted(STRATEGIES_DIR.iterdir()):
        pages_dir = strat_dir / "pages"
        if not pages_dir.is_dir():
            continue

        items: list[tuple[str, str]] = []
        for py in sorted(pages_dir.glob("*.py")):
            if py.name.startswith("_"):
                continue
            module_name = f"btlab_plugin_{strat_dir.name}_{py.stem}"
            spec = importlib.util.spec_from_file_location(module_name, py)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            path = getattr(module, "PAGE_PATH", None)
            title = getattr(module, "PAGE_TITLE", py.stem.replace("_", " "))
            if not path:
                raise ValueError(f"{py} must define PAGE_PATH (a unique route, e.g. '/{strat_dir.name}-{py.stem}')")
            items.append((path, title))

        if items:
            sections[f"Strategy: {strat_dir.name}"] = items

    return sections
