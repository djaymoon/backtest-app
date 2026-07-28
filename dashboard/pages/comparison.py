"""Comparison: N runs side by side — same strategy across pairs/timeframes,
or different strategies on one pair. Where 'works only on XAUUSD' gets exposed.

Small multiples: identical mini equity cards on one shared scale — the curves
are the only thing that varies."""

import pandas as pd
import plotly.graph_objects as go
from nicegui import ui

from dashboard import layout, theme
from dashboard.common import fmt, get_record, run_options
from dashboard.theme import TOKENS

MAX_RUNS = 6
COLS = 3

METRICS = [
    ("trade_count", "Trades", "num"),
    ("net_profit", "Net profit", "money"),
    ("profit_factor", "Profit factor", "ratio"),
    ("pf_strip_best3", "PF − best 3", "ratio"),
    ("win_rate", "Win rate", "pct"),
    ("avg_rr", "Avg RR", "ratio"),
    ("max_drawdown_pct", "Max DD", "pct"),
    ("return_pct", "Return", "pct"),
]


@ui.page("/compare")
def comparison_page() -> None:
    options, labels = run_options()

    with layout.frame():
        theme.topbar("BACKTEST LAB", "COMPARISON")

        if not options:
            theme.empty_state(
                "No runs yet. Start one from the engine CLI: python -m btlab.runner config/runs/smoke.yaml"
            )
            return

        @ui.refreshable
        def render_comparison(selected: list[str]) -> None:
            if len(selected) < 2:
                theme.empty_state("Pick at least two runs to compare.")
                return

            records = {run_id: get_record(run_id) for run_id in selected}
            records = {k: v for k, v in records.items() if v is not None}
            selected = list(records)
            if len(selected) < 2:
                theme.empty_state("Pick at least two runs to compare.")
                return

            # --- small multiples: same normalized scale everywhere -----------
            norms: dict[str, pd.DataFrame] = {}
            lo, hi = 100.0, 100.0
            for run_id, rec in records.items():
                eq = rec["equity"]
                norm = eq["equity"] / rec["meta"]["starting_equity"] * 100.0
                norms[run_id] = pd.DataFrame({"time": eq["time"], "norm": norm})
                if len(norm):
                    lo, hi = min(lo, float(norm.min())), max(hi, float(norm.max()))
            pad = (hi - lo) * 0.05 or 1.0
            y_range = [lo - pad, hi + pad]

            rows = [selected[i:i + COLS] for i in range(0, len(selected), COLS)]
            for row_ids in rows:
                with ui.row().classes("w-full gap-3 items-stretch"):
                    for run_id in row_ids:
                        rec = records[run_id]
                        meta = rec["meta"]
                        stats = meta["stats"]
                        with ui.column().classes("flex-1 min-w-0"):
                            with theme.card(
                                f"{meta['strategy']} · {meta['pair']} {meta['entry_tf']}",
                                right=theme.esc(str(meta["mode"]).upper()),
                            ):
                                fig = go.Figure(
                                    go.Scatter(
                                        x=norms[run_id]["time"],
                                        y=norms[run_id]["norm"],
                                        mode="lines",
                                        line=dict(color=TOKENS["ink"], width=1),
                                    )
                                )
                                fig.add_hline(y=100.0, line=dict(color=TOKENS["line"], width=1))
                                fig.update_layout(
                                    showlegend=False,
                                    yaxis=dict(range=y_range),
                                    margin=dict(l=40, r=8, t=8, b=24),
                                )
                                theme.plot(fig, height=170)
                                ui.html(
                                    theme.stats_row(
                                        [
                                            ("PF", theme.esc(fmt(stats.get("profit_factor"), "ratio"))),
                                            ("Max DD", theme.esc(fmt(stats.get("max_drawdown_pct"), "pct"))),
                                            ("Trades", theme.esc(fmt(stats.get("trade_count")))),
                                        ]
                                    )
                                )

            # --- side-by-side stats table --------------------------------------
            table = {"Metric": [label for _, label, _ in METRICS]}
            for run_id, rec in records.items():
                meta = rec["meta"]
                col_name = f"{meta['strategy']} · {meta['pair']} {meta['entry_tf']} · {meta['mode']}"
                stats = meta["stats"]
                table[col_name] = [fmt(stats.get(key), kind) for key, _, kind in METRICS]

            with theme.card("METRICS · SIDE BY SIDE"):
                ui.table.from_pandas(pd.DataFrame(table)).classes("w-full")

            ui.label(
                "Params per run: "
                + " | ".join(f"{labels[r][:40]}: {records[r]['meta']['params']}" for r in selected)
            ).classes("pt-prose")

        def on_change(e) -> None:
            chosen = e.value or []
            if len(chosen) > MAX_RUNS:
                chosen = chosen[:MAX_RUNS]
                picker.value = chosen
                ui.notify(f"Comparison is capped at {MAX_RUNS} runs.", type="warning")
            render_comparison.refresh(chosen)

        picker = ui.select(
            labels, multiple=True, clearable=True, label=f"Runs to compare (2–{MAX_RUNS})",
            on_change=on_change,
        ).classes("w-full")

        render_comparison([])
