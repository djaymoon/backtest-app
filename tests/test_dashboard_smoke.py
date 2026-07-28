"""Dashboard render smoke tests.

HTTP 200 proves nothing (NiceGUI serves the shell even if a page function
raises after the initial response) — the nicegui.testing.User fixture
actually opens each route through a simulated client and asserts on visible
content, and the `user` fixture's autouse ERROR-log check (see
nicegui/testing/user_plugin.py) fails the test if any exception was logged
while handling the request. Runs against a sandboxed results store with one
real batch in it, driven through dashboard/app.py as the main file (see
`main_file` in pyproject.toml's pytest config).

NOTE: mid-rebuild (Streamlit -> NiceGUI). Routes are added here as pages are
ported; see the plan file / task list for progress.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User

from btlab.macro.events import MacroEvent
from btlab.results.store import list_runs
from btlab.runner import run_batch
from tests.conftest import make_macro_store
from tests.test_results_runner import trending_store, SMOKE  # noqa: F401  (fixture reuse)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def fresh_caches():
    """The TTL caches in dashboard/common.py persist across tests in one
    process — each test gets its own sandboxed store, so they must not leak
    between tests."""
    # NOTE: only import dashboard.common here — importing a *page* module in an
    # autouse fixture registers its @ui.page against the app the User fixture is
    # about to reset, and the later runpy import is then a no-op from
    # sys.modules, so the route silently 404s. Cached readers therefore live in
    # common.py, not in page modules.
    from dashboard import common

    for cache in (common.runs_df, common.run_record, common.macro_df):
        cache.clear()
    yield
    for cache in (common.runs_df, common.run_record, common.macro_df):
        cache.clear()


@pytest.fixture
def populated(trending_store):  # noqa: F811
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    run_batch(SMOKE)
    # the Macro page reads the macro store, not the results store
    make_macro_store(trending_store, [
        MacroEvent(
            source="mt5_calendar", kind="calendar", scope="USD", key="Nonfarm Payrolls",
            country="US", impact="high", actual=250.0, forecast=240.0, previous=230.0,
            event_ts_utc=datetime(2021, 6, 4, 13, 30, tzinfo=timezone.utc),
            release_ts_utc=datetime(2021, 6, 4, 13, 30, tzinfo=timezone.utc),
        ),
        MacroEvent(
            source="cftc_cot", kind="cot", scope="XAU", key="GOLD - COMMODITY EXCHANGE INC.",
            country="US",
            event_ts_utc=datetime(2021, 6, 1, tzinfo=timezone.utc),
            release_ts_utc=datetime(2021, 6, 4, 19, 30, tzinfo=timezone.utc),
        ),
    ])
    return trending_store


# routes ported so far -> a string that only appears once real run data has
# rendered on that page (expands as more pages land — see task list)
ROUTE_CONTENT = {
    "/": "RUN BROWSER",
    "/run": "STATS",
    "/compare": "COMPARISON",
    "/inspect": "TRADE INSPECTOR",
    "/macro": "COVERAGE",  # only renders once the macro store has events
    "/ma_cross-signal_analysis": "SIGNAL ANALYSIS",
}

# core pages share theme.empty_state's stock message; strategy plugin pages
# may show their own (e.g. the ma_cross demo page's strategy-specific text)
EMPTY_MESSAGE = "No runs yet"
ROUTE_EMPTY_CONTENT = {route: EMPTY_MESSAGE for route in ROUTE_CONTENT}
ROUTE_EMPTY_CONTENT["/ma_cross-signal_analysis"] = "No ma_cross runs recorded yet"
# the Macro page depends on the macro store, not the results store
ROUTE_EMPTY_CONTENT["/macro"] = "No macro store yet"


@pytest.mark.parametrize("route", ROUTE_CONTENT)
async def test_route_renders_without_exception(populated, user: User, route: str) -> None:
    await user.open(route)
    await user.should_see(content=ROUTE_CONTENT[route])


@pytest.mark.parametrize("route", ROUTE_EMPTY_CONTENT)
async def test_route_renders_gracefully_with_empty_store(sandbox, user: User, route: str) -> None:
    # before any run exists, pages must show an empty state, not crash
    await user.open(route)
    await user.should_see(content=ROUTE_EMPTY_CONTENT[route])


async def test_comparison_renders_with_two_runs_selected(populated, user: User) -> None:
    """The multiselect-driven refreshable path (equity normalization, mini
    charts, side-by-side metrics table) — the render-without-exception test
    above only exercises the 0-selected branch."""
    run_ids = list_runs()["run_id"].tolist()
    assert len(run_ids) >= 2

    await user.open("/compare")
    picker = list(user.find(ui.select).elements)[0]
    picker.set_value(run_ids[:2])
    await user.should_see(content="METRICS")


async def test_trade_inspector_renders_second_trade(populated, user: User) -> None:
    """Exercises the candlestick-building + overlay-rendering code path for a
    trade other than the default (index 0)."""
    run_id = list_runs()["run_id"].iloc[0]

    await user.open(f"/inspect?run_id={run_id}")
    await user.should_see(content="TRADE INSPECTOR")

    selects = list(user.find(ui.select).elements)
    trade_select = next(e for e in selects if e.options and 1 in e.options)
    trade_select.set_value(1)
    await user.should_see(content="CHART")
