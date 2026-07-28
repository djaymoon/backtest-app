"""Macro browser: what the macro store actually contains, in broker time.

Read-only, like every page here — it renders data/macro/events.parquet and
computes nothing. Three things it is for:

  1. Seeing the week a trade sat in, at a glance.
  2. Seeing the RELEASE LAG — the gap between when a figure refers to and when
     it became public. That gap is the look-ahead the engine protects against,
     and it is invisible in a normal calendar view, so it gets its own column
     and its own summary card.
  3. Coverage: which years and scopes are actually populated, so a strategy is
     never quietly backtested across a span where macro context is missing.

Uses mode="display" (full range) — correct here and ONLY here, because nothing
on this page feeds a backtest.
"""

import pandas as pd
from nicegui import ui

from btlab.macro.loader import broker_timezone, MacroStoreMissing
from dashboard import layout, theme
from dashboard.common import macro_df

PAGE_ROWS = 250


def _fmt_value(v) -> str:
    if v is None or pd.isna(v):
        return "—"
    return f"{v:,.2f}" if abs(v) < 1e6 else f"{v:,.0f}"


def _lag_cell(lag: pd.Timedelta) -> str:
    """Release lag. Zero is the normal case (a scheduled print is public the
    instant it refers to); anything positive is where look-ahead would live."""
    if pd.isna(lag) or lag == pd.Timedelta(0):
        return "—"
    hours = lag.total_seconds() / 3600
    text = f"{hours / 24:.1f}d" if hours >= 24 else f"{hours:.1f}h"
    return f'<span class="pt-chip">+{text}</span>'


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
        delayed = df[lag > pd.Timedelta(0)]

        theme.hero([
            ("EVENTS", f"{len(df):,}", "", f"{df['scope'].nunique()} SCOPES · "
                                          f"{df['source'].nunique()} SOURCES"),
            ("SPAN", f"{df['event_time'].min():%Y}–{df['event_time'].max():%Y}", "",
             f"{df['event_time'].min():%d %b %Y} → {df['event_time'].max():%d %b %Y}"),
            ("DELAYED", f"{len(delayed):,}", "",
             f"MAX LAG {lag.max().days}D · RELEASED AFTER THE FACT"),
        ])

        state = {"scope": [], "impact": [], "source": [], "year": []}

        @ui.refreshable
        def render() -> None:
            view = df
            if state["scope"]:
                view = view[view["scope"].isin(state["scope"])]
            if state["impact"]:
                view = view[view["impact"].isin(state["impact"])]
            if state["source"]:
                view = view[view["source"].isin(state["source"])]
            if state["year"]:
                view = view[view["event_time"].dt.year.isin(state["year"])]

            if view.empty:
                theme.empty_state("No macro events match this filter. Clear filters to see everything.")
                return

            _render_coverage(view)
            _render_table(view)

        def on_change(key: str):
            def handler(e) -> None:
                state[key] = e.value or []
                render.refresh()
            return handler

        with ui.row().classes("gap-3 w-full items-end"):
            ui.select(sorted(df["scope"].dropna().unique()), label="Scope", multiple=True,
                      clearable=True, on_change=on_change("scope")).classes("min-w-[150px]")
            ui.select(sorted(df["impact"].dropna().unique()), label="Impact", multiple=True,
                      clearable=True, on_change=on_change("impact")).classes("min-w-[150px]")
            ui.select(sorted(df["source"].unique()), label="Source", multiple=True,
                      clearable=True, on_change=on_change("source")).classes("min-w-[150px]")
            ui.select(sorted(df["event_time"].dt.year.unique().tolist()), label="Year",
                      multiple=True, clearable=True,
                      on_change=on_change("year")).classes("min-w-[150px]")

        render()


def _render_coverage(view: pd.DataFrame) -> None:
    """Events per year per scope — where macro context actually exists."""
    pivot = (
        view.assign(year=view["event_time"].dt.year)
        .pivot_table(index="scope", columns="year", values="key", aggfunc="count")
        .fillna(0)
        .astype(int)
    )
    years = list(pivot.columns)
    header = "<tr><th>SCOPE</th>" + "".join(
        f'<th class="num">{y}</th>' for y in years) + '<th class="num">TOTAL</th></tr>'

    rows = []
    for scope, row in pivot.iterrows():
        cells = "".join(f'<td class="num">{v or "—"}</td>' for v in row)
        rows.append(f"<tr><td>{theme.esc(scope)}</td>{cells}"
                    f'<td class="num">{int(row.sum()):,}</td></tr>')

    with theme.card("COVERAGE", right=f"{len(view):,} EVENTS"):
        ui.html(f'<table class="pt-table"><thead>{header}</thead>'
                f'<tbody>{"".join(rows)}</tbody></table>')


def _render_table(view: pd.DataFrame) -> None:
    """Most recent events first — the release-lag column is the point."""
    recent = view.sort_values("release_time", ascending=False).head(PAGE_ROWS)

    rows = []
    for _, r in recent.iterrows():
        lag = r["release_time"] - r["event_time"]
        impact = r["impact"] or ""
        impact_cell = (f'<span class="pt-chip">{theme.esc(impact.upper())}</span>'
                       if impact == "high" else theme.esc(impact.upper()) or "—")
        rows.append(
            "<tr>"
            f'<td>{r["event_time"]:%Y-%m-%d %H:%M}</td>'
            f'<td>{r["release_time"]:%Y-%m-%d %H:%M}</td>'
            f'<td class="num">{_lag_cell(lag)}</td>'
            f'<td>{theme.esc(r["scope"])}</td>'
            f'<td>{theme.esc(r["country"])}</td>'
            f'<td>{impact_cell}</td>'
            f'<td>{theme.esc(r["key"])}</td>'
            f'<td class="num">{theme.esc(_fmt_value(r["actual"]))}</td>'
            f'<td class="num">{theme.esc(_fmt_value(r["forecast"]))}</td>'
            f'<td class="num">{theme.esc(_fmt_value(r["previous"]))}</td>'
            "</tr>"
        )

    header = ('<tr><th>EVENT TIME</th><th>RELEASED</th><th class="num">LAG</th>'
              "<th>SCOPE</th><th>CC</th><th>IMPACT</th><th>EVENT</th>"
              '<th class="num">ACTUAL</th><th class="num">FORECAST</th>'
              '<th class="num">PREVIOUS</th></tr>')

    right = f"NEWEST {len(recent):,} OF {len(view):,}"
    with theme.card("EVENTS · BROKER TIME", right=right):
        ui.html(f'<table class="pt-table"><thead>{header}</thead>'
                f'<tbody>{"".join(rows)}</tbody></table>')
        ui.label(
            "Event time is what the figure refers to; released is when it became "
            "public. A positive lag is exactly the window where look-ahead bias "
            "lives — the engine only reveals an event once its release time has "
            "passed."
        ).classes("pt-prose")
