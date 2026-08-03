"""Shared dashboard helpers. The dashboard is STRICTLY read-only:
it renders what the results store and data store contain — it never computes
backtest results and never triggers runs.

All styling comes from dashboard/theme.py (tokens + shared plotly template);
nothing here hardcodes a color.
"""

import functools
import json
import math
import time

import pandas as pd
import plotly.graph_objects as go
from nicegui import ui

from btlab.results.store import list_runs, load_run
from btlab.engine.metrics import monthly_returns
from btlab.macro.loader import load_macro
from dashboard import theme
from dashboard.theme import TOKENS


def _ttl_cache(ttl_seconds: float):
    """Tiny TTL memoizer — NiceGUI has no built-in per-rerun cache (there are
    no reruns); this just avoids re-hitting SQLite on every page load within
    a short window. `.clear()` mirrors st.cache_data's API for stale-cache
    recovery in get_record()."""
    def decorator(fn):
        cache: dict = {}

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = (args, tuple(sorted(kwargs.items())))
            now = time.monotonic()
            hit = cache.get(key)
            if hit is not None and now - hit[0] < ttl_seconds:
                return hit[1]
            value = fn(*args, **kwargs)
            cache[key] = (now, value)
            return value

        wrapper.clear = cache.clear
        return wrapper

    return decorator


@_ttl_cache(15)
def runs_df() -> pd.DataFrame:
    return list_runs()


@_ttl_cache(60)
def run_record(run_id: str) -> dict:
    return load_run(run_id)


@_ttl_cache(60)
def macro_df() -> pd.DataFrame:
    """The whole macro store, in broker time. mode="display" is correct here and
    ONLY here — the dashboard never feeds a backtest."""
    return load_macro("display")


COT_FIELDS = ("noncomm_long", "noncomm_short", "noncomm_net",
              "comm_long", "comm_short", "comm_net",
              # the third leg — small traders, the residual that closes the
              # book (noncomm + comm + nonrept == 0). NaN for rows imported
              # before the field existed; re-run the macro importer to backfill.
              "nonrept_long", "nonrept_short", "nonrept_net",
              "open_interest")


def _payload(value) -> dict:
    try:
        loaded = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


@_ttl_cache(60)
def cot_df() -> pd.DataFrame:
    """COT rows with the payload expanded and WEEK-OVER-WEEK CHANGE added.

    The store holds position LEVELS, but a COT report is read as a change —
    "what did traders do this week" — so the deltas are computed here. They are
    computed over the FULL series BEFORE any page filter is applied: diffing a
    filtered view would invent a wrong number for the first row of every window
    (its true predecessor having just been filtered out).

    Series identity is the SCOPE, not the market name. A renamed contract is one
    continuous series — NYMEX "CRUDE OIL, LIGHT SWEET" ends 2022-02-01 and
    "WTI-PHYSICAL" begins 2022-02-08 — which is exactly how config/macro.yaml's
    cot_contracts declares it (one scope, several historical names). Diffing per
    market name instead would drop the change across the rename week.

    `step_days` is kept so the display can flag a delta that spans more than one
    week: holiday weeks legitimately shift a report by a day (6- and 8-day steps
    are normal), but a genuinely missing report would otherwise show up as an
    ordinary weekly change that is really two weeks of activity.
    """
    df = macro_df()
    cot = df[df["source"] == "cftc_cot"].copy()
    if cot.empty:
        return pd.DataFrame(columns=[*df.columns, *COT_FIELDS,
                                     *(f"d_{f}" for f in COT_FIELDS), "step_days"])

    payloads = [_payload(v) for v in cot["payload"]]
    for name in COT_FIELDS:
        cot[name] = pd.to_numeric([p.get(name) for p in payloads], errors="coerce")

    cot = cot.sort_values(["scope", "event_time"])
    by_scope = cot.groupby("scope", sort=False)
    for name in COT_FIELDS:
        cot[f"d_{name}"] = by_scope[name].diff()
    cot["step_days"] = by_scope["event_time"].diff().dt.days
    return cot


def get_record(run_id: str) -> dict | None:
    """run_record with stale-cache recovery: if the run vanished (deleted, or
    the cached run list is outdated), refresh caches and report the miss
    instead of raising. Callers should treat None as "show an empty state"."""
    try:
        return run_record(run_id)
    except KeyError:
        runs_df.clear()
        run_record.clear()
        ui.notify("Run list was stale and has been refreshed — pick a run again.", type="warning")
        return None


def run_label(row) -> str:
    return f"{row['strategy']} v{row['strategy_version']} · {row['pair']} {row['entry_tf']} · {row['mode']} · {row['run_id']}"


def run_options() -> tuple[list[str], dict[str, str]]:
    """(run_ids, {run_id: label}) for building a run-picker select, or ([], {})
    if the store is empty."""
    df = runs_df()
    if df.empty:
        return [], {}
    options = df["run_id"].tolist()
    labels = {row["run_id"]: run_label(row) for _, row in df.iterrows()}
    return options, labels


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
    ui.html(theme.stats_row([(name, theme.esc(value)) for name, value in items]))
    if skipped_signals:
        ui.label(f"{skipped_signals} entry signal(s) skipped while a position was open").classes("pt-prose")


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
