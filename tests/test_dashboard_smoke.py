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
from datetime import datetime, timedelta, timezone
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

    for cache in (common.runs_df, common.run_record, common.macro_df, common.cot_df):
        cache.clear()
    yield
    for cache in (common.runs_df, common.run_record, common.macro_df, common.cot_df):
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
        # three consecutive weekly reports: the Macro page renders COT as the
        # CHANGE between reports, so one row alone would not exercise the deltas
        *[
            MacroEvent(
                source="cftc_cot", kind="cot", scope="XAU",
                key="GOLD - COMMODITY EXCHANGE INC.", country="US",
                event_ts_utc=datetime(2021, 6, day, tzinfo=timezone.utc),
                release_ts_utc=datetime(2021, 6, day + 3, 19, 30, tzinfo=timezone.utc),
                payload={
                    "report_date": f"2021-06-{day:02d}",
                    "noncomm_long": 200_000.0 + step * 1_000,
                    "noncomm_short": 50_000.0 - step * 400,
                    "noncomm_net": 150_000.0 + step * 1_400,
                    "comm_long": 80_000.0,
                    "comm_short": 240_000.0 + step * 1_500,
                    "comm_net": -160_000.0 - step * 1_500,
                    "open_interest": 400_000.0 + step * 2_000,
                },
            )
            for step, day in enumerate((1, 8, 15))
        ],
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


async def test_macro_month_tab_filters_events(populated, user: User) -> None:
    """The events table is a newest-first cut, so without month tabs a year's
    worth of events only ever shows its last few weeks. Clicking a month must
    scope the table to that month; a month with no events is not clickable."""
    await user.open("/macro")
    await user.should_see(content="EVENTS · BROKER TIME · ALL YEARS")

    user.find(marker="tab:Jun").click()
    await user.should_see(content="EVENTS · BROKER TIME · JUN · ALL YEARS")

    # both fixture events are June 2021; January is empty and therefore dim
    jan = user.find(marker="tab:Jan").elements.pop()
    assert "off" in jan.classes and "click" not in jan._event_listeners


@pytest.fixture
def straddling_macro(populated):
    """A calendar figure whose PERIOD and RELEASE fall in different months, and
    a forecast that leads its period. The real store is full of both — 84% of
    rows have a positive gap, 647 have a negative one — but every other fixture
    here sets the two timestamps equal, which is exactly the arrangement that
    made the event-time/release-time distinction invisible in tests."""
    make_macro_store(populated, [
        MacroEvent(
            source="mt5_calendar", kind="calendar", scope="USD", key="Nonfarm Payrolls",
            country="US", impact="high", actual=250.0, forecast=240.0, previous=230.0,
            event_ts_utc=datetime(2021, 5, 1, tzinfo=timezone.utc),      # May period
            release_ts_utc=datetime(2021, 6, 4, 13, 30, tzinfo=timezone.utc),  # June print
        ),
        MacroEvent(
            source="mt5_calendar", kind="calendar", scope="EUR", key="GfK Consumer Climate",
            country="DE", impact="medium", actual=None, forecast=-8.0, previous=-9.0,
            event_ts_utc=datetime(2021, 7, 1, tzinfo=timezone.utc),      # July period...
            release_ts_utc=datetime(2021, 6, 25, 6, 0, tzinfo=timezone.utc),  # ...published June
        ),
    ])
    return populated


async def test_macro_filters_cut_on_release_not_period(straddling_macro, user: User) -> None:
    """A split boundary is a KNOWLEDGE boundary (invariant 1), so the page must
    agree with the engine about which month a figure belongs to: the month it
    was PUBLISHED. A May-period payroll printed in June is a June row here, and
    a July-period forecast published in June is one too — filtering on period
    would file the first under May and the second under July, neither of which
    is a month a strategy could have traded it in."""
    await user.open("/macro")

    user.find(marker="tab:Jun").click()
    await user.should_see(content="Nonfarm Payrolls")
    await user.should_see(content="GfK Consumer Climate")

    # neither period month may be selectable — no row was knowable in either
    for month in ("May", "Jul"):
        tab = user.find(marker=f"tab:{month}").elements.pop()
        assert "off" in tab.classes, f"{month} has rows only under period filtering"


async def test_macro_table_drops_the_lag_column(straddling_macro, user: User) -> None:
    """The per-row gap was a meaningful chip only while calendar rows carried
    the release instant as their event time. Re-keyed to the period, it fires on
    84% of rows and reports nothing; it lives in the hero now. RELEASED leads,
    PERIOD follows."""
    await user.open("/macro")
    table = next(str(e.content) for e in user.find(ui.html).elements
                 if "PREVIOUS</th>" in str(e.content))
    assert "<th>RELEASED</th><th>PERIOD</th>" in table
    assert "LAG" not in table


async def test_macro_hero_lag_signs_a_lead_rather_than_printing_plus_minus(
    straddling_macro, user: User
) -> None:
    """A forecast's release precedes its period, so its gap is negative. The
    hero must be able to say so: the earlier formatter prefixed a bare "+" and
    rendered those rows as "+-720.0h"."""
    await user.open("/macro")
    await user.should_see(content="REPORTING LAG")
    hero = next(str(e.content) for e in user.find(ui.html).elements
                if "REPORTING LAG" in str(e.content))
    assert "+-" not in hero
    assert "1 LEAD" in hero      # the GfK row, counted not swallowed


async def test_macro_cot_card_shows_week_over_week_change(populated, user: User) -> None:
    """COT rows carry no actual/forecast/previous, so the calendar table shows
    them as blanks. The positioning card is where they become readable, and what
    it must show is the CHANGE between reports, not just the level."""
    await user.open("/macro")
    await user.should_see(content="COT · XAU · CHANGE IN TRADER POSITIONS")

    from nicegui import ui
    # "NC LONG" is unique to the per-scope history; the cross-scope summary card
    # above it also carries an "NC NET" column and would otherwise match here
    tables = [e.content for e in user.find(ui.html).elements if "NC LONG" in str(e.content)]
    assert len(tables) == 1
    body = tables[0]
    # newest report first: noncomm net 152,800 = 150,000 + 2 * 1,400, up 1,400
    assert "152,800" in body
    assert "+1,400" in body and "−1,500" in body   # comm net moved the other way
    # the oldest report in the store has no predecessor: its deltas must be blank,
    # not zero — a fabricated zero would read as "traders did nothing that week"
    assert body.count("<tr><td>") == 3
    assert body.rstrip().endswith('<td class="num">—</td></tr></tbody></table>')


LONG_COT_WEEKS = 62  # deliberately more than one page of the positioning card


@pytest.fixture
def long_cot(trending_store):  # noqa: F811
    """A COT series longer than the positioning card shows in one page."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    run_batch(SMOKE)
    start = datetime(2021, 1, 5, tzinfo=timezone.utc)
    make_macro_store(trending_store, [
        MacroEvent(
            source="cftc_cot", kind="cot", scope="XAU",
            key="GOLD - COMMODITY EXCHANGE INC.", country="US",
            event_ts_utc=start + timedelta(weeks=w),
            release_ts_utc=start + timedelta(weeks=w, days=3, hours=19, minutes=30),
            payload={
                "report_date": (start + timedelta(weeks=w)).date().isoformat(),
                "noncomm_long": 200_000.0, "noncomm_short": 50_000.0,
                "noncomm_net": 150_000.0 + w, "comm_long": 80_000.0,
                "comm_short": 240_000.0, "comm_net": -160_000.0 - w,
                "open_interest": 400_000.0,
            },
        )
        for w in range(LONG_COT_WEEKS)
    ])
    return trending_store


async def test_cot_card_pages_instead_of_truncating(long_cot, user: User) -> None:
    """REGRESSION. The positioning card showed a fixed newest-N and offered no
    way to reach the rest, so a year-filtered view silently hid half its own
    reports — 52 weekly reports in 2025, 26 on screen, and nothing saying the
    other 26 existed. The events table below it has always had this control; the
    COT card did not.

    Asserted on the mechanism rather than the page size, so tuning COT_ROWS is
    not a test change: the first page must be a PROPER subset, the control must
    be offered, and using it must reach the whole series.
    """
    # the contract name scopes these to the POSITIONING card. A bare
    # "NEWEST n OF n" also matches the events card's header, which counts the
    # same rows and reaches its full total on the first render — awaiting that
    # returns instantly and the assertions below then read a card that never
    # refreshed, so a broken pager passes.
    key = "GOLD - COMMODITY EXCHANGE INC."

    def history() -> str:
        return next(str(e.content) for e in user.find(ui.html).elements
                    if "NC LONG" in str(e.content))

    def has_more() -> bool:
        # user.find() RAISES on no match rather than returning an empty set, so
        # absence has to be caught rather than asserted on .elements
        try:
            return bool(user.find(marker="cot-more").elements)
        except AssertionError:
            return False

    await user.open("/macro")
    first_page = history().count("<tr><td>")
    assert 0 < first_page < LONG_COT_WEEKS, "the card is not paging at all"
    # the header states the cut, so a truncated view says so out loud
    await user.should_see(content=f"{key} · NEWEST {first_page} OF {LONG_COT_WEEKS}")
    assert has_more(), "no way to reach the rest of the series"

    user.find(marker="cot-more").click()
    await user.should_see(content=f"{key} · NEWEST {LONG_COT_WEEKS} OF {LONG_COT_WEEKS}")
    assert history().count("<tr><td>") == LONG_COT_WEEKS

    # nothing left to load, so the control goes away rather than lying
    assert not has_more()


def _cot_series(scope: str, key: str, base: float):
    """Three consecutive weekly reports for one scope."""
    return [
        MacroEvent(
            source="cftc_cot", kind="cot", scope=scope, key=key, country="US",
            event_ts_utc=datetime(2021, 6, day, tzinfo=timezone.utc),
            release_ts_utc=datetime(2021, 6, day + 3, 19, 30, tzinfo=timezone.utc),
            payload={"report_date": f"2021-06-{day:02d}",
                     "noncomm_long": base + step * 1_000,
                     "noncomm_short": base / 4,
                     "noncomm_net": base + step * 1_400,
                     "comm_long": base / 2, "comm_short": base,
                     "comm_net": -base - step * 1_500,
                     "open_interest": base * 2 + step * 2_000},
        )
        for step, day in enumerate((1, 8, 15))
    ]


@pytest.fixture
def many_cot_scopes(populated):
    """More COT scopes than the page will render histories for, plus a calendar
    event — so the store carries both kinds, as the real one now does."""
    make_macro_store(populated, [
        MacroEvent(
            source="mt5_calendar", kind="calendar", scope="USD", key="Nonfarm Payrolls",
            country="US", impact="high", actual=250.0, forecast=240.0, previous=230.0,
            event_ts_utc=datetime(2021, 6, 4, 13, 30, tzinfo=timezone.utc),
            release_ts_utc=datetime(2021, 6, 4, 13, 30, tzinfo=timezone.utc),
        ),
        *_cot_series("XAU", "GOLD - COMMODITY EXCHANGE INC.", 150_000.0),
        *_cot_series("DXY", "USD INDEX - ICE FUTURES U.S.", 20_000.0),
        *_cot_series("GBP", "BRITISH POUND - CHICAGO MERCANTILE EXCHANGE", 40_000.0),
    ])
    return populated


async def test_cot_summary_compares_every_scope_in_one_card(many_cot_scopes, user: User) -> None:
    """The cross-scope read — long gold while short the dollar — is the thing a
    per-scope history cannot show. One row per scope, latest report each."""
    await user.open("/macro")
    await user.should_see(content="COT · LATEST POSITIONING BY SCOPE")
    await user.should_see(content="3 SCOPES")


async def test_cot_histories_are_suppressed_when_scopes_are_many(
    many_cot_scopes, user: User
) -> None:
    """Seven COT scopes would be ~180 rows of dense table and would bury the
    page. Above the threshold only the comparison card renders, and the page
    says how to get the detail rather than silently omitting it."""
    await user.open("/macro")
    await user.should_not_see(content="CHANGE IN TRADER POSITIONS")
    await user.should_see(content="Filter to 2 scope(s) or fewer")


async def test_cot_history_still_renders_for_a_single_scope(populated, user: User) -> None:
    """The other side of that branch: one scope in view keeps its full weekly
    history, so the threshold cannot silently hide everything."""
    await user.open("/macro")
    await user.should_see(content="COT · LATEST POSITIONING BY SCOPE")
    await user.should_see(content="COT · XAU · CHANGE IN TRADER POSITIONS")


async def test_coverage_separates_kinds_within_one_scope(many_cot_scopes, user: User) -> None:
    """A scope carrying both calendar and positioning must not be blended into
    one coverage row: the two have completely different shapes, and a kind that
    stops early would hide behind the one that continues."""
    await user.open("/macro")
    await user.should_see(content="COVERAGE")
    await user.should_see(content="4 SCOPES · 2 KINDS")


async def test_provenance_replaces_a_redundant_source_filter(
    many_cot_scopes, user: User
) -> None:
    """`source` and `kind` cut the store identically (mt5_calendar↔calendar,
    cftc_cot↔cot), so offering both as filters was two controls for one
    decision. Kind keeps the filter — it is the axis a strategy declares via
    `macro_kinds` — and source is stated as provenance instead, computed from
    the data so it stops being redundant the day a kind gains a second feed."""
    await user.open("/macro")
    await user.should_see(content="calendar ← mt5_calendar · cot ← cftc_cot")

    # no filter may be offering the source values as choices
    sources = {"mt5_calendar", "cftc_cot"}
    for select in user.find(ui.select).elements:
        assert not sources & set(select.options or [])


def test_cot_change_is_computed_across_a_contract_rename(monkeypatch) -> None:
    """A renamed contract is ONE series (config/macro.yaml lists both names under
    one scope). Grouping the deltas by market name instead of scope would
    silently drop the change across the rename week."""
    import pandas as pd
    from dashboard import common

    frame = pd.DataFrame([
        {"source": "cftc_cot", "scope": "WTI", "key": "CRUDE OIL, LIGHT SWEET",
         "event_time": pd.Timestamp("2022-02-01"), "release_time": pd.Timestamp("2022-02-04"),
         "payload": '{"noncomm_net": 100.0}'},
        {"source": "cftc_cot", "scope": "WTI", "key": "WTI-PHYSICAL",
         "event_time": pd.Timestamp("2022-02-08"), "release_time": pd.Timestamp("2022-02-11"),
         "payload": '{"noncomm_net": 140.0}'},
    ])
    monkeypatch.setattr(common, "macro_df", lambda: frame)
    common.cot_df.clear()

    deltas = common.cot_df()["d_noncomm_net"].tolist()
    assert pd.isna(deltas[0])   # nothing before the first report to diff against
    assert deltas[1] == 40.0    # the change survives the rename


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
