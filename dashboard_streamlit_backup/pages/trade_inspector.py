"""Trade inspector: one trade on the chart, with the context that triggered it.

The debugging lifeline for nuanced strategies — without this you cannot tell
whether a loss was the strategy or a detection bug.

Overlay contract: a strategy records `overlays` on its EntrySignal — a dict of
named objects. Anything shaped like
    {"top": <price>, "bottom": <price>, "from": <time>, "to": <time|null>, "label": <str>}
is drawn as a shaded box; {"price": <price>, "label": <str>} as a horizontal
line. When the concept library lands, its objects will serialize to exactly
this shape via their overlay renderers.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from btlab.data.loader import load_candles
from btlab.timeframes import bar_duration
from dashboard import theme
from dashboard.theme import TOKENS
from dashboard.common import run_selector, get_record

run_id = run_selector()
if run_id is None:
    st.stop()

record = get_record(run_id)
meta, trades = record["meta"], record["trades"]

theme.topbar(
    f"RUN {meta['run_id']}",
    f"{meta['strategy']} V{meta['strategy_version']}",
    meta["pair"],
    meta["entry_tf"],
    "TRADE INSPECTOR",
)

if trades.empty:
    theme.empty_state("This run has no trades.")
    st.stop()


def _price(v) -> str:
    text = f"{float(v):,.5f}".rstrip("0").rstrip(".")
    return text if text else "0"


# --- pick a trade -----------------------------------------------------------
labels = [
    f"#{i:03d}  {'LONG' if t.direction == 1 else 'SHORT'}  {pd.Timestamp(t.entry_time):%Y-%m-%d %H:%M}"
    f" → {pd.Timestamp(t.exit_time):%Y-%m-%d %H:%M}  PNL {theme.signed(t.pnl)}  ({t.exit_reason})"
    for i, t in trades.iterrows()
]
c1, c2 = st.columns([3, 1])
idx = c1.selectbox("Trade", range(len(trades)), format_func=lambda i: labels[i])
trade = trades.iloc[idx]
pad_bars = c2.slider("Context candles", 10, 200, 40)

# --- the one inverted panel: selected-trade readout in LCD digits ------------
theme.lcd_panel(
    [
        (f"TRADE #{idx:03d}", "LONG" if trade["direction"] == 1 else "SHORT"),
        ("ENTRY", _price(trade["entry_price"])),
        ("EXIT", _price(trade["exit_price"])),
        ("NET PNL", theme.signed(trade["pnl"])),
        ("EXIT VIA", str(trade["exit_reason"]).upper()),
    ]
)

# --- candles around the trade (display mode: read-only dashboard access) ----
tf = meta["entry_tf"]
dur = bar_duration(tf)
entry_time, exit_time = pd.Timestamp(trade["entry_time"]), pd.Timestamp(trade["exit_time"])

candles = load_candles(meta["pair"], tf, mode="display")
window = candles[
    (candles["time"] >= entry_time - pad_bars * dur)
    & (candles["time"] <= exit_time + pad_bars * dur)
]

fig = go.Figure(
    go.Candlestick(
        x=window["time"],
        open=window["open"],
        high=window["high"],
        low=window["low"],
        close=window["close"],
        name=f"{meta['pair']} {tf}",
        increasing=dict(
            line=dict(color=TOKENS["profit"], width=1), fillcolor=TOKENS["profit"]
        ),
        decreasing=dict(
            line=dict(color=TOKENS["loss"], width=1), fillcolor=TOKENS["loss"]
        ),
    )
)

# entry / exit markers: small triangles; entry carries the orange price-marker
is_long = trade["direction"] == 1
fig.add_trace(
    go.Scatter(
        x=[entry_time],
        y=[trade["entry_price"]],
        mode="markers",
        marker=dict(
            symbol="triangle-up" if is_long else "triangle-down",
            size=11,
            color=TOKENS["accent_warn"],
        ),
        name="entry",
    )
)
fig.add_trace(
    go.Scatter(
        x=[exit_time],
        y=[trade["exit_price"]],
        mode="markers",
        marker=dict(
            symbol="triangle-down" if is_long else "triangle-up",
            size=11,
            color=TOKENS["ink"],
        ),
        name=f"exit ({trade['exit_reason']})",
    )
)

# SL / TP levels over the holding period
fig.add_shape(
    type="line", x0=entry_time, x1=exit_time, y0=trade["sl"], y1=trade["sl"],
    line=dict(color=TOKENS["loss"], dash="dot", width=1),
)
if pd.notna(trade["tp"]) and trade["tp"] is not None:
    fig.add_shape(
        type="line", x0=entry_time, x1=exit_time, y0=trade["tp"], y1=trade["tp"],
        line=dict(color=TOKENS["profit"], dash="dot", width=1),
    )

# strategy-recorded overlays (concept objects): low-opacity ink boxes + tags
overlays = trade.get("overlays") or {}
x_end = window["time"].iloc[-1] if len(window) else exit_time
for name, obj in overlays.items():
    if not isinstance(obj, dict):
        continue
    label = str(obj.get("label", name)).upper()
    if "top" in obj and "bottom" in obj:
        fig.add_shape(
            type="rect",
            x0=pd.Timestamp(obj.get("from", entry_time)),
            x1=pd.Timestamp(obj["to"]) if obj.get("to") else x_end,
            y0=obj["bottom"],
            y1=obj["top"],
            fillcolor=theme.hex_rgba("ink", 0.10),
            line=dict(color=theme.hex_rgba("ink", 0.55), width=1),
        )
        fig.add_annotation(
            x=pd.Timestamp(obj.get("from", entry_time)), y=obj["top"], text=label,
            showarrow=False, yshift=8,
            font=dict(size=9, color=TOKENS["ink_soft"]),
        )
    elif "price" in obj:
        fig.add_shape(
            type="line", x0=window["time"].iloc[0], x1=x_end,
            y0=obj["price"], y1=obj["price"],
            line=dict(color=TOKENS["ink_soft"], dash="dash", width=1),
        )
        fig.add_annotation(
            x=window["time"].iloc[0], y=obj["price"], text=label,
            showarrow=False, yshift=8, xanchor="left",
            font=dict(size=9, color=TOKENS["ink_soft"]),
        )

fig.update_layout(
    height=560,
    xaxis_rangeslider_visible=False,
    showlegend=False,
)

with theme.card(f"CHART · {meta['pair']} {tf}", key="chart"):
    st.plotly_chart(fig, config={"displayModeBar": False})


# --- trade details: receipt-style itemized rows ------------------------------
def _receipt(rows: list[tuple[str, str]]) -> str:
    body = "".join(
        f'<tr><td>{theme.esc(label)}</td><td class="num">{value}</td></tr>'
        for label, value in rows
    )
    return f'<table class="pt-table"><tbody>{body}</tbody></table>'


c1, c2 = st.columns(2)
with c1:
    with theme.card("COSTS", key="costs"):
        st.markdown(
            _receipt(
                [
                    ("GROSS PNL", theme.signed_span(trade["gross_pnl"], decimals=2)),
                    ("SPREAD", theme.signed_span(-trade["spread_cost"], decimals=2)),
                    ("COMMISSION", theme.signed_span(-trade["commission"], decimals=2)),
                    ("SLIPPAGE", theme.signed_span(-trade["slippage_cost"], decimals=2)),
                    ("SWAP", theme.signed_span(trade["swap"], decimals=2)),
                    ("NET PNL", theme.signed_span(trade["pnl"], decimals=2)),
                ]
            ),
            unsafe_allow_html=True,
        )
with c2:
    with theme.card("EXCURSIONS", key="excursions"):
        st.markdown(
            _receipt(
                [
                    ("MAE (WORST POINT)", theme.esc(f"{trade['mae']:.2f}")),
                    ("MFE (BEST POINT)", theme.esc(f"{trade['mfe']:.2f}")),
                    ("NOTE", theme.esc(trade["note"] or "—")),
                ]
            ),
            unsafe_allow_html=True,
        )
