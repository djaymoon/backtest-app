"""Comparison: N runs side by side — same strategy across pairs/timeframes,
or different strategies on one pair. Where 'works only on XAUUSD' gets exposed.

Small multiples: identical mini equity cards on one shared scale — the curves
are the only thing that varies."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import theme
from dashboard.theme import TOKENS
from dashboard.common import runs_df, get_record, run_label, fmt

df = runs_df()

theme.topbar("BACKTEST LAB", "COMPARISON")

if df.empty:
    theme.empty_state(
        "No runs yet. Start one from the engine CLI: python -m btlab.runner config/runs/smoke.yaml"
    )
    st.stop()

labels = {row["run_id"]: run_label(row) for _, row in df.iterrows()}
selected = st.multiselect(
    "Runs to compare (2+)",
    df["run_id"].tolist(),
    format_func=lambda r: labels[r],
    max_selections=6,
)
if len(selected) < 2:
    theme.empty_state("Pick at least two runs to compare.")
    st.stop()

records = {run_id: get_record(run_id) for run_id in selected}

# --- small multiples: same normalized scale everywhere -----------------------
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

COLS = 3
rows = [selected[i : i + COLS] for i in range(0, len(selected), COLS)]
for row_ids in rows:
    cols = st.columns(COLS)
    for col, run_id in zip(cols, row_ids):
        rec = records[run_id]
        meta = rec["meta"]
        stats = meta["stats"]
        with col:
            with theme.card(
                f"{meta['strategy']} · {meta['pair']} {meta['entry_tf']}",
                right=theme.esc(str(meta["mode"]).upper()),
                key=f"mini_{run_id}",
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
                    height=170,
                    showlegend=False,
                    yaxis=dict(range=y_range),
                    margin=dict(l=40, r=8, t=8, b=24),
                )
                st.plotly_chart(fig, config={"displayModeBar": False}, key=f"fig_{run_id}")
                st.markdown(
                    theme.stats_row(
                        [
                            ("PF", theme.esc(fmt(stats.get("profit_factor"), "ratio"))),
                            ("Max DD", theme.esc(fmt(stats.get("max_drawdown_pct"), "pct"))),
                            ("Trades", theme.esc(fmt(stats.get("trade_count")))),
                        ]
                    ),
                    unsafe_allow_html=True,
                )

# --- side-by-side stats table ----------------------------------------------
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

table = {}
for run_id, rec in records.items():
    meta = rec["meta"]
    col_name = f"{meta['strategy']} · {meta['pair']} {meta['entry_tf']} · {meta['mode']}"
    stats = meta["stats"]
    table[col_name] = [fmt(stats.get(key), kind) for key, _, kind in METRICS]

with theme.card("METRICS · SIDE BY SIDE", key="metrics"):
    st.dataframe(pd.DataFrame(table, index=[label for _, label, _ in METRICS]))

st.caption(
    "Params per run: "
    + " | ".join(f"{labels[r][:40]}: {records[r]['meta']['params']}" for r in selected)
)
