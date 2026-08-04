"""Macro browser: what the macro store actually contains, in broker time.

Read-only, like every page here — it renders data/macro/events.parquet and
computes nothing. Three things it is for:

  1. Seeing the week a trade sat in, at a glance.
  2. RELEASE TIME IS THE AXIS. Every filter, every sort and the coverage grid
     cut on `release_time`, never on `event_time`, because release time is what
     the engine gates on (invariants 1 and 2b) — so "2021" on this page means
     the same thing it means to a backtest: what was knowable in 2021.

     The gap between the two (period → release) used to be worth a column of
     its own: while calendar rows carried the RELEASE INSTANT as their event
     time, the gap was zero for all but the COT rows, and a chip on a row meant
     something. Since `event_ts` was re-keyed to the MT5 `period` — the interval
     the figure describes — the gap is positive on 84% of the store with a
     median of 37 days, which is just "June's payrolls print in July": a
     property of the SERIES, not a flag on the row. So it is summarised once in
     the hero and the per-row column is gone. Both timestamps are still shown,
     so the gap is still readable where it matters.
  3. Coverage: which years, scopes AND KINDS are actually populated, so a
     strategy is never quietly backtested across a span where macro context is
     missing. Coverage is broken out per kind because a scope is no longer one
     thing: since the COT expansion, GBP and EUR carry both calendar releases
     and positioning reports, and a single blended count per scope would hide
     that one of the two starts later or stops earlier.

     KIND, not SOURCE, is the axis here. The two partition the store
     identically today (mt5_calendar↔calendar, cftc_cot↔cot), so offering both
     as filters was two controls for one cut. They are not the same idea —
     kind is WHAT a row is, and is what a strategy declares via `macro_kinds`;
     source is only WHICH IMPORTER WROTE IT. Kind therefore keeps the filter
     and the column, and source is demoted to a provenance line under coverage,
     which stays informative if a kind ever gains a second provider.
  4. COT positioning as CHANGE, not level — a Commitments of Traders report is
     read as "what did traders do this week", and the store only holds levels,
     so the week-over-week change is computed (in dashboard/common.py). Those
     rows carry no actual/forecast/previous, so they are blank in the calendar
     table below and would otherwise be invisible.

     Presented as one comparison card across every scope, plus the full weekly
     history only for scopes the filter has actually narrowed to. With seven
     COT scopes, rendering every history unconditionally buries the page in
     ~180 rows of dense tables and makes the cross-scope read — long gold while
     short the dollar — impossible to see at all.

Uses mode="display" (full range) — correct here and ONLY here, because nothing
on this page feeds a backtest.
"""

import pandas as pd
from nicegui import ui

from btlab.macro.loader import broker_timezone, MacroStoreMissing
from dashboard import layout, theme
from dashboard.common import cot_df, macro_df

PAGE_ROWS = 250
# One year of weekly reports. The natural page for this card is a year because
# Year is the filter above it: at the old 26 (~six months), selecting 2025 gave
# 52 matching reports and showed the newest half, with nothing on screen saying
# the rest existed. Paged with the same "Load N older" control as the events
# table, so a multi-year selection walks back rather than being truncated.
COT_ROWS = 52
# Above this many COT scopes in view, show only the comparison card and let the
# scope filter ask for a history. Seven full histories is ~180 rows of table.
COT_DETAIL_MAX = 2
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _fmt_value(v) -> str:
    if v is None or pd.isna(v):
        return "—"
    return f"{v:,.2f}" if abs(v) < 1e6 else f"{v:,.0f}"


def _lag_text(lag: pd.Timedelta) -> str:
    """A period→release gap as text, SIGNED — the gap genuinely runs both ways.

    A forecast describes a period that has not happened yet (Germany's GfK,
    Japan's 2-month-ahead IP forecast: 647 rows), so its release PRECEDES its
    period and the gap is negative. The version of this that prefixed a bare
    "+" printed those as "+-720.0h", and printed them in hours because the
    day/hour branch tested the signed value against 24 rather than its
    magnitude. This costs nothing in look-ahead terms — nothing gates on event
    time — so a negative gap is a fact to display, not an error to hide.
    """
    if pd.isna(lag):
        return "—"
    hours = lag.total_seconds() / 3600
    sign = theme.MINUS if hours < 0 else ""
    hours = abs(hours)
    return f"{sign}{hours / 24:.0f}d" if hours >= 24 else f"{sign}{hours:.1f}h"


def _period_cell(ts: pd.Timestamp) -> str:
    """The interval a figure describes. 86% of calendar rows are a bare period
    marker stamped at midnight, and printing "00:00" after every one of them is
    the noise this column exists to avoid; the rest carry a genuine intraday
    stamp and keep it."""
    return f"{ts:%Y-%m-%d}" if (ts.hour, ts.minute) == (0, 0) else f"{ts:%Y-%m-%d %H:%M}"


@ui.page("/macro")
def macro_page() -> None:
    with layout.frame():
        theme.topbar("BACKTEST LAB", "MACRO", f"BROKER TZ: {broker_timezone().upper()}")

        try:
            df = macro_df()
        except MacroStoreMissing:
            theme.empty_state(
                "No macro store yet. Put an MT5 calendar export (*.tsv) in "
                "data/macro/raw/ and run: python -m btlab.macro.importer"
            )
            return

        if df.empty:
            theme.empty_state("The macro store is empty. Re-run python -m btlab.macro.importer")
            return

        lag = df["release_time"] - df["event_time"]
        leads = int((lag < pd.Timedelta(0)).sum())
        positioning = df[df["kind"] == "cot"]

        theme.hero([
            ("EVENTS", f"{len(df):,}", "", f"{df['scope'].nunique()} SCOPES · "
                                          f"{df['kind'].nunique()} KINDS"),
            # SPAN is a RELEASE span — what this store made knowable, and when.
            # On event time it would claim to reach 2027, which is not data the
            # store holds but a forecast published in 2026 about a 2027 period.
            ("SPAN", f"{df['release_time'].min():%Y}–{df['release_time'].max():%Y}", "",
             f"{df['release_time'].min():%d %b %Y} → {df['release_time'].max():%d %b %Y}"),
            # positioning gets its own tile because it is the kind you cannot
            # read off the calendar table below — those rows have no actual,
            # forecast or previous, so they look empty there
            ("POSITIONING", f"{len(positioning):,}", "",
             f"{positioning['scope'].nunique()} COT SCOPES · WEEKLY"),
            # the whole of what the per-row LAG column used to say, said once.
            # A count of "delayed" rows stood here while delay was rare; it is
            # now 84% of the store, and a tile reporting that most rows are
            # normal reports nothing at all.
            ("REPORTING LAG", _lag_text(lag.median()), "",
             f"MEDIAN PERIOD→RELEASE · MAX {_lag_text(lag.max())} · {leads:,} LEAD"),
        ])

        state = {"scope": [], "kind": [], "impact": [], "year": [],
                 "month": None, "limit": PAGE_ROWS, "cot_limit": COT_ROWS}

        @ui.refreshable
        def render() -> None:
            view = df
            if state["scope"]:
                view = view[view["scope"].isin(state["scope"])]
            if state["kind"]:
                view = view[view["kind"].isin(state["kind"])]
            if state["impact"]:
                view = view[view["impact"].isin(state["impact"])]
            # year/month cut on RELEASE time — see the page docstring. A COT
            # report dated 30 Dec and published 2 Jan belongs to January here,
            # because January is when a strategy could have acted on it.
            if state["year"]:
                view = view[view["release_time"].dt.year.isin(state["year"])]

            # month tabs come BEFORE the month filter is applied, so an empty
            # month is visibly empty rather than missing
            _render_months(view, state["month"], on_month)
            if state["month"] is not None:
                view = view[view["release_time"].dt.month == state["month"]]

            if view.empty:
                theme.empty_state("No macro events match this filter. Clear filters to see everything.")
                return

            _render_coverage(view)
            _render_cot(view, state["cot_limit"], on_cot_more)
            _render_table(view, state["limit"], _period_label(state), on_more)

        def reset_paging() -> None:
            """Both tables go back to page one when the filter changes — a limit
            carried across a filter change would silently deepen the next view."""
            state["limit"] = PAGE_ROWS
            state["cot_limit"] = COT_ROWS

        def on_change(key: str):
            def handler(e) -> None:
                state[key] = e.value or []
                reset_paging()
                render.refresh()
            return handler

        def on_month(month: int | None) -> None:
            state["month"] = month
            reset_paging()
            render.refresh()

        def on_more() -> None:
            state["limit"] += PAGE_ROWS
            render.refresh()

        def on_cot_more() -> None:
            state["cot_limit"] += COT_ROWS
            render.refresh()

        with ui.row().classes("gap-3 w-full items-end"):
            ui.select(sorted(df["scope"].dropna().unique()), label="Scope", multiple=True,
                      clearable=True, on_change=on_change("scope")).classes("min-w-[150px]")
            # Kind is the dimension a strategy declares via `macro_kinds`, and
            # since the COT expansion a scope alone no longer identifies what
            # you are looking at — GBP and EUR hold calendar AND positioning.
            # There is deliberately no Source filter beside it: source and kind
            # cut the store the same way, so it was a second control for one
            # decision. Provenance lives under COVERAGE instead.
            ui.select(sorted(df["kind"].dropna().unique()), label="Kind", multiple=True,
                      clearable=True, on_change=on_change("kind")).classes("min-w-[150px]")
            ui.select(sorted(df["impact"].dropna().unique()), label="Impact", multiple=True,
                      clearable=True, on_change=on_change("impact")).classes("min-w-[150px]")
            ui.select(sorted(df["release_time"].dt.year.unique().tolist()), label="Year",
                      multiple=True, clearable=True,
                      on_change=on_change("year")).classes("min-w-[150px]")

        render()


def _period_label(state: dict) -> str:
    """The span the events table is actually showing, for its header."""
    years = sorted(state["year"])
    if not years:
        span = "ALL YEARS"
    elif len(years) == 1:
        span = str(years[0])
    elif years[-1] - years[0] == len(years) - 1:
        span = f"{years[0]}–{years[-1]}"          # contiguous: a real range
    else:
        span = f"{len(years)} YEARS"              # gaps: don't imply a range
    month = state["month"]
    return span if month is None else f"{MONTHS[month - 1].upper()} · {span}"


def _render_months(view: pd.DataFrame, current: int | None, on_select) -> None:
    """Month tabs, by RELEASE month. Without them the table's newest-first cut
    only ever reaches back a few weeks, so a filtered year shows December and
    nothing else."""
    counts = view["release_time"].dt.month.value_counts()
    items: list[tuple[str, object, bool]] = [("All", None, True)]
    items += [(name, m, counts.get(m, 0) > 0) for m, name in enumerate(MONTHS, start=1)]
    theme.tab_strip(items, current, on_select)


def _render_coverage(view: pd.DataFrame) -> None:
    """Events per year per scope AND KIND — where macro context actually exists.

    Indexed on (scope, kind) rather than scope alone: a scope can now carry both
    calendar and positioning rows, and those two have completely different
    shapes — ~1,000 calendar events a year against exactly 52 weekly COT
    reports. Blended into one row per scope, a kind that stops in 2022 is
    invisible behind the one that continues, which is precisely the "quietly
    backtested across a span where macro context is missing" failure this card
    exists to prevent.

    Bucketed by RELEASE year, matching the Year filter above it — on event year
    the two would disagree, and a year-filtered view would report counts spread
    across its neighbours.
    """
    pivot = (
        view.assign(year=view["release_time"].dt.year)
        .pivot_table(index=["scope", "kind"], columns="year", values="key", aggfunc="count")
        .fillna(0)
        .astype(int)
    )
    years = list(pivot.columns)
    header = ("<tr><th>SCOPE</th><th>KIND</th>" + "".join(
        f'<th class="num">{y}</th>' for y in years) + '<th class="num">TOTAL</th></tr>')

    rows = []
    previous_scope = None
    for (scope, kind), row in pivot.iterrows():
        # a scope carrying two kinds is written once and then left blank, so the
        # eye reads the pair as one instrument rather than two unrelated rows
        label = "" if scope == previous_scope else theme.esc(scope)
        previous_scope = scope
        cells = "".join(f'<td class="num">{v or "—"}</td>' for v in row)
        rows.append(f"<tr><td>{label}</td><td>{theme.esc(kind)}</td>{cells}"
                    f'<td class="num">{int(row.sum()):,}</td></tr>')

    kinds = view["kind"].nunique()
    right = f"{len(view):,} EVENTS · {view['scope'].nunique()} SCOPES · {kinds} KIND"
    with theme.card("COVERAGE", right=right + ("S" if kinds != 1 else "")):
        ui.html(f'<table class="pt-table"><thead>{header}</thead>'
                f'<tbody>{"".join(rows)}</tbody></table>')
        ui.label(
            f"Built from {_provenance(view)}. Kind is what a row IS, and is the "
            "axis a strategy declares via macro_kinds; source is only which "
            "importer wrote it, which is why it is stated here rather than "
            "offered as a second filter that cuts the store the same way."
        ).classes("pt-prose")


def _provenance(view: pd.DataFrame) -> str:
    """Which importer stands behind each kind, read off the data.

    Written as a sentence rather than a filter because source and kind
    currently partition the store identically — mt5_calendar↔calendar,
    cftc_cot↔cot — so a Source control offered a second way to make the same
    cut. Computed rather than hard-coded so that the day a kind gains a second
    provider (another calendar feed, say), this line says so and source stops
    being redundant on its own.
    """
    per_kind = view.groupby("kind")["source"].unique()
    return " · ".join(f"{kind} ← {', '.join(sorted(sources))}"
                      for kind, sources in per_kind.items())


def _pos(v) -> str:
    """A position level: whole contracts, never fractional. Unsigned when
    positive, typographic minus when negative — the commercial side is normally
    net short, and the sign must read the same as it does in the Δ columns."""
    if v is None or pd.isna(v):
        return "—"
    return (theme.MINUS if v < 0 else "") + f"{abs(v):,.0f}"


def _delta(v) -> str:
    """Week-over-week change. Always carries a sign, so the colour is a second
    encoding rather than the only one."""
    if v is None or pd.isna(v):
        return "—"
    if v == 0:
        return "0"
    return theme.signed_span(v, "money")


def _render_cot(view: pd.DataFrame, limit: int, on_more) -> None:
    """COT positioning, expressed as CHANGE.

    The deltas come from `cot_df()`, which computes them over the whole series
    before any filter — so the first row of a filtered window still shows the
    true change from the week before, which is not in view.

    One comparison card across every scope in view, then the full weekly history
    only once the filter has narrowed to COT_DETAIL_MAX scopes or fewer."""
    cot = cot_df()
    if cot.empty:
        return
    rows = cot[cot.index.isin(view.index)]
    if rows.empty:
        return

    groups = {scope: g.sort_values("event_time", ascending=False)
              for scope, g in rows.groupby("scope")}
    _render_cot_summary(groups)
    if len(groups) <= COT_DETAIL_MAX:
        for scope, g in groups.items():
            _render_cot_card(scope, g, limit, on_more)


def _render_cot_summary(groups: dict[str, pd.DataFrame]) -> None:
    """Latest positioning across every COT scope, one row each.

    The point of this card is the CROSS-SCOPE read that per-scope tables cannot
    give: speculators long gold while short the dollar is one glance here and
    seven scrolls otherwise. `AS OF` is per row because the scopes need not
    share a latest report — a scope whose history ends early would otherwise be
    silently compared against a current one.
    """
    header = ('<tr><th>SCOPE</th><th>CONTRACT</th><th>AS OF</th>'
              '<th class="num">NC NET</th><th class="num">Δ WK</th>'
              '<th class="num">COMM NET</th><th class="num">Δ WK</th>'
              '<th class="num">OPEN INT</th><th class="num">Δ WK</th>'
              '<th class="num">NC NET / OI</th></tr>')

    body = []
    for scope, g in groups.items():
        r = g.iloc[0]
        oi = r["open_interest"]
        share = (r["noncomm_net"] / oi
                 if pd.notna(oi) and oi and pd.notna(r["noncomm_net"]) else None)
        body.append(
            "<tr>"
            f'<td>{theme.esc(scope)}</td>'
            f'<td>{theme.esc(r["key"])}</td>'
            f'<td>{r["event_time"]:%Y-%m-%d}</td>'
            f'<td class="num">{_pos(r["noncomm_net"])}</td>'
            f'<td class="num">{_delta(r["d_noncomm_net"])}</td>'
            f'<td class="num">{_pos(r["comm_net"])}</td>'
            f'<td class="num">{_delta(r["d_comm_net"])}</td>'
            f'<td class="num">{_pos(oi)}</td>'
            f'<td class="num">{_delta(r["d_open_interest"])}</td>'
            f'<td class="num">'
            f'{"—" if share is None else theme.esc(theme.signed(share, "pct"))}</td>'
            "</tr>"
        )

    weeks = max(len(g) for g in groups.values())
    with theme.card("COT · LATEST POSITIONING BY SCOPE",
                    right=f"{len(groups)} SCOPES · {weeks:,} REPORTS DEEP"):
        ui.html(f'<table class="pt-table"><thead>{header}</thead>'
                f'<tbody>{"".join(body)}</tbody></table>')
        note = ("NC is noncommercial (speculators); commercial is the hedged/industry "
                "side, and the two are close to mirror images by construction. The "
                "CONTRACT column is the CFTC's own market name at that report — it "
                "changes where a contract was renamed mid-history, which is why a "
                "scope may list more than one name across its span while remaining "
                "one continuous series.")
        if len(groups) > COT_DETAIL_MAX:
            note += (f" Filter to {COT_DETAIL_MAX} scope(s) or fewer to see the "
                     "full weekly history for each.")
        ui.label(note).classes("pt-prose")


def _render_cot_card(scope: str, g: pd.DataFrame, limit: int, on_more) -> None:
    """The full weekly history for one scope, newest first, paged.

    `g` is already cut to the page's filters, so selecting 2025 means this is
    that year's 52 reports and the paging walks a multi-year selection back
    rather than truncating it. The stats row above the table always describes
    the LATEST report in the filtered range, not the newest row on the current
    page, so paging deeper never changes what the headline numbers refer to.
    """
    shown = g.head(limit)
    latest = g.iloc[0]
    oi = latest["open_interest"]
    share = (latest["noncomm_net"] / oi
             if pd.notna(oi) and oi and pd.notna(latest["noncomm_net"]) else None)

    right = f'{theme.esc(latest["key"])} · NEWEST {len(shown):,} OF {len(g):,}'
    with theme.card(f"COT · {scope} · CHANGE IN TRADER POSITIONS", right=right):
        ui.html(theme.stats_row([
            ("Report", theme.esc(f'{latest["event_time"]:%d %b %Y}')),
            ("Released", theme.esc(f'{latest["release_time"]:%d %b %Y %H:%M}')),
            ("Noncomm net", theme.esc(_pos(latest["noncomm_net"]))),
            ("Noncomm Δ wk", _delta(latest["d_noncomm_net"])),
            ("Comm net", theme.esc(_pos(latest["comm_net"]))),
            ("Comm Δ wk", _delta(latest["d_comm_net"])),
            ("Open interest", theme.esc(_pos(oi))),
            ("OI Δ wk", _delta(latest["d_open_interest"])),
            ("Noncomm net / OI", "—" if share is None else theme.esc(theme.signed(share, "pct"))),
        ]))

        header = ('<tr><th>REPORT</th><th>RELEASED</th>'
                  '<th class="num">NC LONG</th><th class="num">Δ</th>'
                  '<th class="num">NC SHORT</th><th class="num">Δ</th>'
                  '<th class="num">NC NET</th><th class="num">Δ</th>'
                  '<th class="num">COMM NET</th><th class="num">Δ</th>'
                  '<th class="num">OPEN INT</th><th class="num">Δ</th></tr>')

        gapped = False
        body = []
        for _, r in shown.iterrows():
            # a 6- or 8-day step is just a holiday shift; more than that means a
            # report is missing and this "weekly" change really spans two weeks
            gap = pd.notna(r["step_days"]) and r["step_days"] > 8
            gapped = gapped or gap
            body.append(
                "<tr>"
                f'<td>{r["event_time"]:%Y-%m-%d}{"*" if gap else ""}</td>'
                f'<td>{r["release_time"]:%Y-%m-%d %H:%M}</td>'
                f'<td class="num">{_pos(r["noncomm_long"])}</td>'
                f'<td class="num">{_delta(r["d_noncomm_long"])}</td>'
                f'<td class="num">{_pos(r["noncomm_short"])}</td>'
                f'<td class="num">{_delta(r["d_noncomm_short"])}</td>'
                f'<td class="num">{_pos(r["noncomm_net"])}</td>'
                f'<td class="num">{_delta(r["d_noncomm_net"])}</td>'
                f'<td class="num">{_pos(r["comm_net"])}</td>'
                f'<td class="num">{_delta(r["d_comm_net"])}</td>'
                f'<td class="num">{_pos(r["open_interest"])}</td>'
                f'<td class="num">{_delta(r["d_open_interest"])}</td>'
                "</tr>"
            )

        ui.html(f'<table class="pt-table"><thead>{header}</thead>'
                f'<tbody>{"".join(body)}</tbody></table>')
        if len(shown) < len(g):
            older = min(COT_ROWS, len(g) - len(shown))
            theme.mono_button(f"Load {older:,} older", on_more, marker="cot-more")

        note = ("Δ is the change from the previous report, computed from the stored "
                "levels — green is more contracts, red is fewer, not profit. NC is "
                "noncommercial (speculators); commercial is the hedged/industry side, "
                "and the two are close to mirror images by construction. Positioning "
                "is only knowable at the RELEASED time, three days after the report "
                "date — the engine reveals it then, never on the report date.")
        if gapped:
            note += (" A starred report date means the previous week's report is "
                     "missing from the store, so that row's Δ spans more than a week.")
        ui.label(note).classes("pt-prose")


def _render_table(view: pd.DataFrame, limit: int, period: str, on_more) -> None:
    """Most recently RELEASED first — the same ordering the engine reveals rows
    in, and the same key the filters above cut on."""
    recent = view.sort_values("release_time", ascending=False).head(limit)

    rows = []
    for _, r in recent.iterrows():
        impact = r["impact"] or ""
        impact_cell = (f'<span class="pt-chip">{theme.esc(impact.upper())}</span>'
                       if impact == "high" else theme.esc(impact.upper()) or "—")
        rows.append(
            "<tr>"
            f'<td>{r["release_time"]:%Y-%m-%d %H:%M}</td>'
            f'<td>{_period_cell(r["event_time"])}</td>'
            f'<td>{theme.esc(r["scope"])}</td>'
            f'<td>{theme.esc(r["kind"])}</td>'
            f'<td>{theme.esc(r["country"])}</td>'
            f'<td>{impact_cell}</td>'
            f'<td>{theme.esc(r["key"])}</td>'
            f'<td class="num">{theme.esc(_fmt_value(r["actual"]))}</td>'
            f'<td class="num">{theme.esc(_fmt_value(r["forecast"]))}</td>'
            f'<td class="num">{theme.esc(_fmt_value(r["previous"]))}</td>'
            "</tr>"
        )

    # KIND earns a column because a scope is no longer one thing: GBP and EUR
    # carry both calendar releases and COT reports, and a positioning row is
    # otherwise identifiable only by its blank actual/forecast/previous.
    # RELEASED leads and PERIOD follows it, in that order: release time is the
    # sort key, the filter key and the only one the engine gates on, so it is
    # the column the eye should land on first. Period is the secondary fact —
    # which interval the figure describes.
    header = ('<tr><th>RELEASED</th><th>PERIOD</th>'
              "<th>SCOPE</th><th>KIND</th><th>CC</th><th>IMPACT</th><th>EVENT</th>"
              '<th class="num">ACTUAL</th><th class="num">FORECAST</th>'
              '<th class="num">PREVIOUS</th></tr>')

    right = f"NEWEST {len(recent):,} OF {len(view):,}"
    with theme.card(f"EVENTS · BROKER TIME · {period}", right=right):
        ui.html(f'<table class="pt-table"><thead>{header}</thead>'
                f'<tbody>{"".join(rows)}</tbody></table>')
        if len(recent) < len(view):
            older = min(PAGE_ROWS, len(view) - len(recent))
            theme.mono_button(f"Load {older:,} older", on_more, marker="events-more")
        ui.label(
            "Released is when a figure became public; period is the interval it "
            "describes. Everything here — sort, year, month — cuts on released, "
            "because that is the only one the engine gates on: an event is "
            "revealed once its release time has passed, whatever period it "
            "refers to. The gap between the two is normal reporting delay (a "
            "month's payrolls print the month after) and is summarised in "
            "REPORTING LAG above rather than repeated on every row."
        ).classes("pt-prose")
