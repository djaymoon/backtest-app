"""Run browser: every recorded run, filterable — a dense monospace table,
one run per row, receipt-style dotted separators. Clicking a run id opens it
in the Run detail page (via the ?open= query param)."""

import math

import pandas as pd
import streamlit as st

from dashboard import theme
from dashboard.common import runs_df, fmt

df = runs_df()

# --- ?open=<run_id> from a row link -> jump to run detail --------------------
open_id = st.query_params.get("open")
if open_id:
    st.query_params.clear()
    if not df.empty and open_id in set(df["run_id"]):
        st.session_state["run_id"] = open_id
        st.switch_page("pages/run_detail.py")

theme.topbar("BACKTEST LAB", "RUN BROWSER", f"{len(df)} RUNS RECORDED")

if df.empty:
    theme.empty_state(
        "No runs yet. Start one from the engine CLI: python -m btlab.runner config/runs/smoke.yaml"
    )
    st.stop()

if "created_at" in df.columns:
    df = df.sort_values("created_at", ascending=False)

fcols = st.columns(4)
strategy = fcols[0].multiselect("Strategy", sorted(df["strategy"].unique()))
pair = fcols[1].multiselect("Pair", sorted(df["pair"].unique()))
entry_tf = fcols[2].multiselect("Entry TF", sorted(df["entry_tf"].unique()))
mode = fcols[3].multiselect("Split", sorted(df["mode"].unique()))

view = df
if strategy:
    view = view[view["strategy"].isin(strategy)]
if pair:
    view = view[view["pair"].isin(pair)]
if entry_tf:
    view = view[view["entry_tf"].isin(entry_tf)]
if mode:
    view = view[view["mode"].isin(mode)]

if view.empty:
    theme.empty_state("No runs match this filter. Clear filters or start a run from the engine CLI.")
    st.stop()


def _num(value) -> bool:
    return value is not None and not (isinstance(value, float) and (math.isnan(value) or math.isinf(value)))


def _dates(row) -> str:
    start, end = row.get("data_start"), row.get("data_end")
    if not start or not end:
        return "—"
    return f"{str(start)[:10]} → {str(end)[:10]}"


max_abs = max((abs(v) for v in view["net_profit"] if _num(v)), default=0.0)
selected = st.session_state.get("run_id")

rows_html = []
for _, r in view.iterrows():
    run_id = str(r["run_id"])
    id_text = theme.esc(run_id)
    if run_id == selected:
        id_text = f'<span class="pt-chip">{id_text}</span>'
    id_cell = f'<a href="?open={theme.esc(run_id)}" target="_self">{id_text}</a>'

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
    st.markdown(
        f'<table class="pt-table"><thead>{header}</thead><tbody>{"".join(rows_html)}</tbody></table>',
        unsafe_allow_html=True,
    )
