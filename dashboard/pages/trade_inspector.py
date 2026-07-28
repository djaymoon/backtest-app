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
from nicegui import ui

from btlab.data.loader import load_candles
from btlab.timeframes import bar_duration
from dashboard import layout, theme
from dashboard.common import get_record, run_options
from dashboard.theme import TOKENS


def _price(v) -> str:
    text = f"{float(v):,.5f}".rstrip("0").rstrip(".")
    return text if text else "0"


def _dt(value) -> "pd.Timestamp | None":
    """A plain datetime.datetime, not pandas' Timestamp subclass — orjson
    (NiceGUI's JSON encoder) serializes the former natively but rejects the
    latter when it appears as a bare scalar (only numpy/pandas arrays get
    orjson's special-cased array handling; lone Timestamp scalars don't)."""
    if value is None:
        return None
    return pd.Timestamp(value).to_pydatetime()


def _build_chart(meta: dict, trade, pad_bars: int) -> go.Figure:
    tf = meta["entry_tf"]
    dur = bar_duration(tf)
    entry_time, exit_time = pd.Timestamp(trade["entry_time"]), pd.Timestamp(trade["exit_time"])
    px_entry, px_exit = _dt(entry_time), _dt(exit_time)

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
            increasing=dict(line=dict(color=TOKENS["profit"], width=1), fillcolor=TOKENS["profit"]),
            decreasing=dict(line=dict(color=TOKENS["loss"], width=1), fillcolor=TOKENS["loss"]),
        )
    )

    is_long = trade["direction"] == 1
    fig.add_trace(
        go.Scatter(
            x=[px_entry], y=[trade["entry_price"]], mode="markers",
            marker=dict(symbol="triangle-up" if is_long else "triangle-down", size=11, color=TOKENS["accent_warn"]),
            name="entry",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=[px_exit], y=[trade["exit_price"]], mode="markers",
            marker=dict(symbol="triangle-down" if is_long else "triangle-up", size=11, color=TOKENS["ink"]),
            name=f"exit ({trade['exit_reason']})",
        )
    )

    fig.add_shape(
        type="line", x0=px_entry, x1=px_exit, y0=trade["sl"], y1=trade["sl"],
        line=dict(color=TOKENS["loss"], dash="dot", width=1),
    )
    if pd.notna(trade["tp"]) and trade["tp"] is not None:
        fig.add_shape(
            type="line", x0=px_entry, x1=px_exit, y0=trade["tp"], y1=trade["tp"],
            line=dict(color=TOKENS["profit"], dash="dot", width=1),
        )

    overlays = trade.get("overlays") or {}
    px_x_end = _dt(window["time"].iloc[-1]) if len(window) else px_exit
    for name, obj in overlays.items():
        if not isinstance(obj, dict):
            continue
        label = str(obj.get("label", name)).upper()
        if "top" in obj and "bottom" in obj:
            fig.add_shape(
                type="rect",
                x0=_dt(obj.get("from", entry_time)),
                x1=_dt(obj["to"]) if obj.get("to") else px_x_end,
                y0=obj["bottom"], y1=obj["top"],
                fillcolor=theme.hex_rgba("ink", 0.10),
                line=dict(color=theme.hex_rgba("ink", 0.55), width=1),
            )
            fig.add_annotation(
                x=_dt(obj.get("from", entry_time)), y=obj["top"], text=label,
                showarrow=False, yshift=8, font=dict(size=9, color=TOKENS["ink_soft"]),
            )
        elif "price" in obj:
            px_x_start = _dt(window["time"].iloc[0]) if len(window) else px_entry
            fig.add_shape(
                type="line", x0=px_x_start, x1=px_x_end, y0=obj["price"], y1=obj["price"],
                line=dict(color=TOKENS["ink_soft"], dash="dash", width=1),
            )
            fig.add_annotation(
                x=px_x_start, y=obj["price"], text=label,
                showarrow=False, yshift=8, xanchor="left", font=dict(size=9, color=TOKENS["ink_soft"]),
            )

    fig.update_layout(height=560, xaxis_rangeslider_visible=False, showlegend=False)
    return fig


def _receipt(rows: list[tuple[str, str]]) -> str:
    body = "".join(
        f'<tr><td>{theme.esc(label)}</td><td class="num">{value}</td></tr>' for label, value in rows
    )
    return f'<table class="pt-table"><tbody>{body}</tbody></table>'


@ui.page("/inspect")
def trade_inspector_page(run_id: str = "") -> None:
    options, labels = run_options()

    with layout.frame():
        if not options:
            theme.empty_state(
                "No runs yet. Start one from the engine CLI: python -m btlab.runner config/runs/smoke.yaml"
            )
            return

        selected = run_id if run_id in options else options[0]
        ui.select(
            labels, value=selected, label="Run",
            on_change=lambda e: ui.navigate.to(f"/inspect?run_id={e.value}"),
        ).classes("w-full")

        record = get_record(selected)
        if record is None:
            return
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
            return

        trade_labels = {
            i: (
                f"#{i:03d}  {'LONG' if t.direction == 1 else 'SHORT'}  "
                f"{pd.Timestamp(t.entry_time):%Y-%m-%d %H:%M} → {pd.Timestamp(t.exit_time):%Y-%m-%d %H:%M}  "
                f"PNL {theme.signed(t.pnl)}  ({t.exit_reason})"
            )
            for i, t in trades.iterrows()
        }

        @ui.refreshable
        def render_trade(idx: int, pad_bars: int) -> None:
            trade = trades.iloc[idx]

            theme.lcd_panel(
                [
                    (f"TRADE #{idx:03d}", "LONG" if trade["direction"] == 1 else "SHORT"),
                    ("ENTRY", _price(trade["entry_price"])),
                    ("EXIT", _price(trade["exit_price"])),
                    ("NET PNL", theme.signed(trade["pnl"])),
                    ("EXIT VIA", str(trade["exit_reason"]).upper()),
                ]
            )

            with theme.card(f"CHART · {meta['pair']} {meta['entry_tf']}"):
                theme.plot(_build_chart(meta, trade, pad_bars))

            with ui.row().classes("w-full gap-3 items-stretch"):
                with ui.column().classes("flex-1 min-w-0"):
                    with theme.card("COSTS"):
                        ui.html(
                            _receipt(
                                [
                                    ("GROSS PNL", theme.signed_span(trade["gross_pnl"], decimals=2)),
                                    ("SPREAD", theme.signed_span(-trade["spread_cost"], decimals=2)),
                                    ("COMMISSION", theme.signed_span(-trade["commission"], decimals=2)),
                                    ("SLIPPAGE", theme.signed_span(-trade["slippage_cost"], decimals=2)),
                                    ("SWAP", theme.signed_span(trade["swap"], decimals=2)),
                                    ("NET PNL", theme.signed_span(trade["pnl"], decimals=2)),
                                ]
                            )
                        )
                with ui.column().classes("flex-1 min-w-0"):
                    with theme.card("EXCURSIONS"):
                        ui.html(
                            _receipt(
                                [
                                    ("MAE (WORST POINT)", theme.esc(f"{trade['mae']:.2f}")),
                                    ("MFE (BEST POINT)", theme.esc(f"{trade['mfe']:.2f}")),
                                    ("NOTE", theme.esc(trade["note"] or "—")),
                                ]
                            )
                        )

        state = {"idx": 0, "pad_bars": 40}

        def _on_trade_change(e) -> None:
            state["idx"] = e.value
            render_trade.refresh(state["idx"], state["pad_bars"])

        def _on_pad_change(e) -> None:
            state["pad_bars"] = e.value
            render_trade.refresh(state["idx"], state["pad_bars"])

        with ui.row().classes("w-full gap-3 items-end"):
            ui.select(trade_labels, value=0, label="Trade", on_change=_on_trade_change).classes("flex-[3] min-w-0")
            ui.number(
                "Context candles", value=40, min=10, max=200, step=5, on_change=_on_pad_change,
            ).classes("flex-1 min-w-0")

        render_trade(state["idx"], state["pad_bars"])
