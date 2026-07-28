"""Shared dashboard helpers. The dashboard is STRICTLY read-only:
it renders what the results store and data store contain — it never computes
backtest results and never triggers runs.

All styling comes from dashboard/theme.py (tokens + shared plotly template);
nothing here hardcodes a color.
"""

import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from btlab.results.store import list_runs, load_run
from btlab.engine.metrics import monthly_returns
from dashboard import theme
from dashboard.theme import TOKENS


@st.cache_data(ttl=15)
def runs_df() -> pd.DataFrame:
    return list_runs()


@st.cache_data(ttl=60)
def run_record(run_id: str) -> dict:
    return load_run(run_id)


def get_record(run_id: str) -> dict:
    """run_record with stale-cache recovery: if the run vanished (deleted, or
    the cached run list is outdated), refresh caches and halt gracefully."""
    try:
        return run_record(run_id)
    except KeyError:
        runs_df.clear()
        run_record.clear()
        st.warning("Run list was stale and has been refreshed — pick a run again.")
        st.stop()


def run_label(row) -> str:
    return f"{row['strategy']} v{row['strategy_version']} · {row['pair']} {row['entry_tf']} · {row['mode']} · {row['run_id']}"


def run_selector(label: str = "Run", key: str = "run_id"):
    """Selectbox over all runs; remembers selection across pages. Returns run_id or None."""
    df = runs_df()
    if df.empty:
        theme.empty_state(
            "No runs yet. Start one from the engine CLI: python -m btlab.runner config/runs/smoke.yaml"
        )
        return None
    options = df["run_id"].tolist()
    labels = {row["run_id"]: run_label(row) for _, row in df.iterrows()}
    current = st.session_state.get(key)
    index = options.index(current) if current in options else 0
    selected = st.selectbox(label, options, index=index, format_func=lambda r: labels[r])
    st.session_state[key] = selected
    return selected


def fmt(value, kind: str = "num") -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    if isinstance(value, str):  # e.g. "inf" from older stored stats
        return "∞" if value == "inf" else value
    if isinstance(value, float) and math.isinf(value):
        return "∞"
    if kind == "pct":
        return f"{value:.1%}"
    if kind == "money":
        return f"{value:,.0f}"
    if kind == "ratio":
        return f"{value:.2f}"
    return f"{value}"


def stats_bar(stats: dict, skipped_signals: int | None = None) -> None:
    """The headline stats row — the kill-criteria enforcement view."""
    items = [
        ("Trades", fmt(stats.get("trade_count"))),
        ("Net profit", fmt(stats.get("net_profit"), "money")),
        ("Profit factor", fmt(stats.get("profit_factor"), "ratio")),
        ("PF − best 3", fmt(stats.get("pf_strip_best3"), "ratio")),
        ("Win rate", fmt(stats.get("win_rate"), "pct")),
        ("Avg RR", fmt(stats.get("avg_rr"), "ratio")),
        ("Max DD", fmt(stats.get("max_drawdown_pct"), "pct")),
        ("Return", fmt(stats.get("return_pct"), "pct")),
    ]
    st.markdown(
        theme.stats_row([(name, theme.esc(value)) for name, value in items]),
        unsafe_allow_html=True,
    )
    if skipped_signals:
        st.caption(f"{skipped_signals} entry signal(s) skipped while a position was open")


def equity_fig(equity: pd.DataFrame, title: str | None = None, height: int = 320) -> go.Figure:
    """Thin ink line over a faint profit-green area fill."""
    floor = float(equity["equity"].min())
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=equity["time"], y=[floor] * len(equity), mode="lines",
            line=dict(width=0), hoverinfo="skip", showlegend=False,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=equity["time"], y=equity["equity"], mode="lines", name="equity",
            line=dict(color=TOKENS["ink"], width=1.2),
            fill="tonexty", fillcolor=theme.hex_rgba("profit", 0.08),
        )
    )
    fig.update_layout(height=height, showlegend=False)
    if title:
        fig.update_layout(title=dict(text=title, font=dict(size=11)))
    return fig


def drawdown_fig(equity: pd.DataFrame, height: int = 220) -> go.Figure:
    dd = equity["equity"].cummax() - equity["equity"]
    fig = go.Figure(
        go.Scatter(
            x=equity["time"], y=-dd, mode="lines", name="drawdown",
            line=dict(color=TOKENS["loss"], width=1),
            fill="tozeroy", fillcolor=theme.hex_rgba("loss", 0.18),
        )
    )
    fig.update_layout(height=height, showlegend=False)
    return fig


def monthly_heatmap(equity: pd.DataFrame, starting_equity: float) -> go.Figure:
    """Compact grid of cells tinted profit/loss at low opacity, value in ink."""
    m = monthly_returns(equity)
    if m.empty:
        return go.Figure()
    m["ret"] = m["pnl"] / starting_equity
    pivot = m.pivot_table(index="year", columns="month", values="ret", aggfunc="sum")
    pivot = pivot.reindex(columns=range(1, 13))
    bound = float(pd.DataFrame(pivot).abs().max().max())
    fig = go.Figure(
        go.Heatmap(
            z=pivot.values,
            x=["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"],
            y=pivot.index.astype(str),
            zmin=-bound,
            zmax=bound,
            colorscale=[
                [0.0, theme.hex_rgba("loss", 0.45)],
                [0.5, "rgba(255,255,255,0)"],
                [1.0, theme.hex_rgba("profit", 0.45)],
            ],
            showscale=False,
            xgap=2,
            ygap=2,
            text=[[("" if pd.isna(v) else theme.signed(v, "pct")) for v in row] for row in pivot.values],
            texttemplate="%{text}",
            textfont=dict(family=theme.MONO, size=11, color=TOKENS["ink"]),
            hovertemplate="%{y} %{x}: %{z:.2%}<extra></extra>",
        )
    )
    fig.update_layout(
        height=60 + 34 * len(pivot),
        yaxis_autorange="reversed",
        xaxis=dict(showgrid=False),
        yaxis=dict(showgrid=False),
    )
    return fig
