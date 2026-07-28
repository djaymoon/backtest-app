"""Demo strategy-plugin page (ma_cross only).

Proves the plugin mechanism: any strategies/<name>/pages/*.py shows up in
the dashboard's left-drawer nav under that strategy's own section, with
read-only access to the results store. Use pages like this for analysis
that only makes sense for one strategy — shared views stay in the Lab
section.
"""

import plotly.express as px
from nicegui import ui

from dashboard import layout, theme
from dashboard.common import get_record, runs_df

PAGE_PATH = "/ma_cross-signal_analysis"
PAGE_TITLE = "Signal analysis"


@ui.page(PAGE_PATH)
def signal_analysis_page() -> None:
    with layout.frame():
        theme.topbar("MA_CROSS", "SIGNAL ANALYSIS")

        df = runs_df()
        mine = df[df["strategy"] == "ma_cross"] if not df.empty else df
        if mine.empty:
            theme.empty_state("No ma_cross runs recorded yet.")
            return

        labels = {row["run_id"]: f"{row['run_id']} · {row['pair']} {row['entry_tf']}" for _, row in mine.iterrows()}

        @ui.refreshable
        def render(run_id: str) -> None:
            record = get_record(run_id)
            if record is None:
                return
            trades = record["trades"]
            if trades.empty:
                theme.empty_state("No trades in this run.")
                return

            with ui.row().classes("w-full gap-3 items-stretch"):
                with ui.column().classes("flex-1 min-w-0"):
                    with theme.card("PNL BY EXIT REASON"):
                        theme.plot(px.box(trades, x="exit_reason", y="pnl", points="all"), height=400)
                with ui.column().classes("flex-1 min-w-0"):
                    with theme.card("MFE VS FINAL PNL"):
                        ui.label(
                            "Trades far below the diagonal gave back open profit — exit logic material."
                        ).classes("pt-prose")
                        theme.plot(
                            px.scatter(
                                trades, x="mfe", y="pnl", color="exit_reason",
                                hover_data=["entry_time", "exit_time"],
                            ),
                            height=400,
                        )

        first = mine["run_id"].iloc[0]
        ui.select(labels, value=first, label="Run", on_change=lambda e: render.refresh(e.value)).classes("w-full")
        render(first)
