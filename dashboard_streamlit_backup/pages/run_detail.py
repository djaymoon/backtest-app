"""Per-run view: hero numerals (net PnL, profit factor, max drawdown),
stats row, equity/drawdown, monthly returns, trade log."""

import math

import streamlit as st

from dashboard import theme
from dashboard.common import (
    run_selector,
    get_record,
    fmt,
    equity_fig,
    drawdown_fig,
    monthly_heatmap,
)

run_id = run_selector()
if run_id is None:
    st.stop()

record = get_record(run_id)
meta, trades, equity = record["meta"], record["trades"], record["equity"]
stats = meta["stats"]

years = ""
if meta.get("data_start") and meta.get("data_end"):
    y0, y1 = str(meta["data_start"])[:4], str(meta["data_end"])[:4]
    years = y0 if y0 == y1 else f"{y0}–{y1}"

theme.topbar(
    f"RUN {meta['run_id']}",
    f"{meta['strategy']} V{meta['strategy_version']}",
    meta["pair"],
    meta["entry_tf"],
    years,
    f"SPLIT: {meta['mode']}",
    live=True,
)


def _ok(value) -> bool:
    return isinstance(value, (int, float)) and not (
        isinstance(value, float) and (math.isnan(value) or math.isinf(value))
    )


# --- hero strip: the 3 dot-matrix numerals -----------------------------------
net = stats.get("net_profit")
pf = stats.get("profit_factor")
dd = stats.get("max_drawdown_pct")

hero_net = (theme.signed(net), "pos" if net >= 0 else "neg") if _ok(net) else (fmt(net, "money"), "")
hero_pf = (fmt(pf, "ratio"), "")
hero_dd = (theme.signed(-dd, "pct"), "neg" if dd > 0 else "") if _ok(dd) else (fmt(dd, "pct"), "")

trades_sub = f"{fmt(stats.get('trade_count'))} TRADES · {fmt(stats.get('win_rate'), 'pct')} WIN"
pf_sub = f"PF − BEST 3: {fmt(stats.get('pf_strip_best3'), 'ratio')}"
ret = stats.get("return_pct")
dd_sub = f"RETURN {theme.signed(ret, 'pct') if _ok(ret) else fmt(ret, 'pct')}"

theme.hero(
    [
        ("NET PNL", theme.esc(hero_net[0]), hero_net[1], trades_sub),
        ("PROFIT FACTOR", theme.esc(hero_pf[0]), hero_pf[1], pf_sub),
        ("MAX DRAWDOWN", theme.esc(hero_dd[0]), hero_dd[1], dd_sub),
    ]
)

# --- single-row stats card ---------------------------------------------------
costs_paid = None
if not trades.empty:
    costs_paid = float(
        trades["spread_cost"].sum() + trades["commission"].sum() + trades["slippage_cost"].sum()
    )

pairs = [
    ("Trades", theme.esc(fmt(stats.get("trade_count")))),
    ("Win rate", theme.esc(fmt(stats.get("win_rate"), "pct"))),
    ("Avg RR", theme.esc(fmt(stats.get("avg_rr"), "ratio"))),
    ("PF − best 3", theme.esc(fmt(stats.get("pf_strip_best3"), "ratio"))),
    ("Return", theme.signed_span(ret, "pct") if _ok(ret) else theme.esc(fmt(ret, "pct"))),
    ("Costs paid", theme.esc(fmt(costs_paid, "money"))),
]
if meta.get("skipped_signals"):
    pairs.append(("Signals skipped in-position", theme.esc(fmt(meta["skipped_signals"]))))

with theme.card("STATS", right=theme.esc(f"{meta['pair']} {meta['entry_tf']}")):
    st.markdown(theme.stats_row(pairs), unsafe_allow_html=True)

# --- charts ------------------------------------------------------------------
final_eq = float(equity["equity"].iloc[-1]) if len(equity) else None
with theme.card(f"EQUITY · {years}" if years else "EQUITY",
                right=theme.esc(fmt(final_eq, "money")), key="equity"):
    st.plotly_chart(equity_fig(equity), config={"displayModeBar": False})

with theme.card("DRAWDOWN · CASH", key="drawdown"):
    st.plotly_chart(drawdown_fig(equity), config={"displayModeBar": False})

with theme.card("MONTHLY RETURNS · % OF STARTING EQUITY", key="monthly"):
    st.plotly_chart(monthly_heatmap(equity, meta["starting_equity"]), config={"displayModeBar": False})

# --- reproducibility record --------------------------------------------------
with st.expander("Run metadata (full reproducibility record)"):
    st.json(
        {
            "run_id": meta["run_id"],
            "created_at": meta["created_at"],
            "strategy": f"{meta['strategy']} v{meta['strategy_version']}",
            "pair": meta["pair"],
            "timeframes": meta["timeframes"],
            "split_mode": meta["mode"],
            "data_range": [meta["data_start"], meta["data_end"]],
            "params": meta["params"],
            "costs": meta["costs"],
            "data_hashes": meta["data_hashes"],
            "starting_equity": meta["starting_equity"],
        }
    )

# --- trade log ---------------------------------------------------------------
with theme.card(f"TRADES · {meta['pair']} {meta['entry_tf']}",
                right=theme.esc(str(len(trades))), key="trades"):
    if trades.empty:
        theme.empty_state("No trades in this run.")
    else:
        show = trades.drop(columns=["overlays"], errors="ignore")
        st.dataframe(show, hide_index=True)
        st.caption("Click-through per trade lives in the Trade inspector page.")
