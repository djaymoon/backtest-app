"""Run browser: every recorded run, filterable — a dense monospace table,
one run per row, receipt-style dotted separators. Clicking a run id opens it
in the Run detail page (via /run?run_id=)."""

import math

from nicegui import ui

from dashboard import layout, theme
from dashboard.common import fmt, runs_df


def _num(value) -> bool:
    return value is not None and not (isinstance(value, float) and (math.isnan(value) or math.isinf(value)))


def _dates(row) -> str:
    start, end = row.get("data_start"), row.get("data_end")
    if not start or not end:
        return "—"
    return f"{str(start)[:10]} → {str(end)[:10]}"


@ui.page("/")
def run_browser_page() -> None:
    df = runs_df()

    with layout.frame():
        theme.topbar("BACKTEST LAB", "RUN BROWSER", f"{len(df)} RUNS RECORDED")

        if df.empty:
            theme.empty_state(
                "No runs yet. Start one from the engine CLI: python -m btlab.runner config/runs/smoke.yaml"
            )
            return

        base = df.sort_values("created_at", ascending=False) if "created_at" in df.columns else df
        state: dict[str, list[str]] = {"strategy": [], "pair": [], "entry_tf": [], "mode": []}

        @ui.refreshable
        def render_table() -> None:
            view = base
            for key, chosen in state.items():
                if chosen:
                    view = view[view[key].isin(chosen)]

            if view.empty:
                theme.empty_state("No runs match this filter. Clear filters or start a run from the engine CLI.")
                return

            max_abs = max((abs(v) for v in view["net_profit"] if _num(v)), default=0.0)

            rows_html = []
            for _, r in view.iterrows():
                run_id = str(r["run_id"])
                id_cell = f'<a href="/run?run_id={theme.esc(run_id)}">{theme.esc(run_id)}</a>'

                pnl = r["net_profit"]
                if _num(pnl):
                    width = 0.0 if max_abs == 0 else abs(pnl) / max_abs * 50.0
                    side = "pos" if pnl >= 0 else "neg"
                    bar = f'<span class="pt-bar"><i class="{side}" style="width:{width:.1f}%"></i></span>'
                    pnl_cell = f"{bar} {theme.signed_span(pnl)}"
                else:
                    pnl_cell = "—"

                dd = r["max_drawdown_pct"]
                dd_cell = theme.signed_span(-dd, "pct") if _num(dd) else "—"

                # A run whose equity went through zero kept trading an account
                # that no longer existed, so its PF and drawdown describe a state
                # that could not occur. Mark it here rather than letting it sort
                # alongside valid runs on the strength of a plausible number.
                if r.get("bankrupt"):
                    id_cell += ' <span class="pt-flag neg" title="Equity reached zero — ' \
                               'the run continued on a blown account, so its metrics ' \
                               'are not comparable">BUST</span>'
                    dd_cell = f'<span class="neg">{dd_cell}</span>' if _num(dd) else dd_cell

                cells = [
                    f"<td>{id_cell}</td>",
                    f"<td>{theme.esc(r['strategy'])} v{theme.esc(r['strategy_version'])}</td>",
                    f"<td>{theme.esc(r['pair'])}</td>",
                    f"<td>{theme.esc(r['entry_tf'])}</td>",
                    f"<td>{theme.esc(str(r['mode']).upper())}</td>",
                    f"<td>{theme.esc(_dates(r))}</td>",
                    f'<td class="num">{theme.esc(fmt(r["trade_count"]))}</td>',
                    f'<td class="num">{theme.esc(fmt(r["profit_factor"], "ratio"))}</td>',
                    f'<td class="num">{theme.esc(fmt(r["win_rate"], "pct"))}</td>',
                    f'<td class="num">{dd_cell}</td>',
                    f'<td class="num">{pnl_cell}</td>',
                ]
                rows_html.append("<tr>" + "".join(cells) + "</tr>")

            header = (
                "<tr><th>RUN</th><th>STRATEGY</th><th>PAIR</th><th>TF</th><th>SPLIT</th>"
                '<th>RANGE</th><th class="num">TRADES</th><th class="num">PF</th>'
                '<th class="num">WIN</th><th class="num">MAX DD</th><th class="num">NET PNL</th></tr>'
            )
            with theme.card("RUNS", right=f"{len(view)} SHOWN"):
                ui.html(
                    f'<table class="pt-table"><thead>{header}</thead>'
                    f'<tbody>{"".join(rows_html)}</tbody></table>'
                )

        def _on_change(key: str):
            def handler(e) -> None:
                state[key] = e.value or []
                render_table.refresh()
            return handler

        with ui.row().classes("gap-3 w-full items-end"):
            ui.select(sorted(df["strategy"].unique()), label="Strategy", multiple=True, clearable=True,
                      on_change=_on_change("strategy")).classes("min-w-[160px]")
            ui.select(sorted(df["pair"].unique()), label="Pair", multiple=True, clearable=True,
                      on_change=_on_change("pair")).classes("min-w-[160px]")
            ui.select(sorted(df["entry_tf"].unique()), label="Entry TF", multiple=True, clearable=True,
                      on_change=_on_change("entry_tf")).classes("min-w-[160px]")
            ui.select(sorted(df["mode"].unique()), label="Split", multiple=True, clearable=True,
                      on_change=_on_change("mode")).classes("min-w-[160px]")

        render_table()
