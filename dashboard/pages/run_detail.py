"""Per-run view: hero numerals (net PnL, profit factor, max drawdown),
stats row, equity/drawdown, monthly returns, trade log."""

import math

from nicegui import ui

from dashboard import layout, theme
from dashboard.common import drawdown_fig, equity_fig, fmt, get_record, monthly_heatmap, run_options


def _ok(value) -> bool:
    return isinstance(value, (int, float)) and not (
        isinstance(value, float) and (math.isnan(value) or math.isinf(value))
    )


@ui.page("/run")
def run_detail_page(run_id: str = "") -> None:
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
            on_change=lambda e: ui.navigate.to(f"/run?run_id={e.value}"),
        ).classes("w-full")

        record = get_record(selected)
        if record is None:
            return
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

        # --- hero strip: the 3 dot-matrix numerals -----------------------------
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

        # A drawdown over 100% is not a big number, it is a degenerate one: the
        # peak it divides by was never real because equity had already gone
        # through zero. Say so where the number is, not in a footnote.
        if stats.get("bankrupt"):
            min_eq = stats.get("min_equity")
            dd_sub = f"ACCOUNT BUST · LOW {theme.signed(min_eq) if _ok(min_eq) else '—'}"
            pf_sub = "NOT MEANINGFUL — TRADED PAST ZERO"

        if stats.get("bankrupt"):
            min_eq = stats.get("min_equity")
            ui.html(
                '<div class="pt-banner"><b>ACCOUNT WENT BUST</b> — equity reached '
                f"{theme.esc(theme.signed(min_eq) if _ok(min_eq) else '—')} against a "
                f"{theme.esc(fmt(meta.get('starting_equity'), 'money'))} start, and the run "
                "carried on trading. There is no margin model or equity floor yet "
                "(position sizing is the portfolio-construction stage, not built), so "
                "every figure below is arithmetically correct but describes a state that "
                "could not exist. Drawdown above 100% divides by a peak the account never "
                "really held. Do not compare this run with a solvent one."
                "</div>"
            )

        theme.hero(
            [
                ("NET PNL", theme.esc(hero_net[0]), hero_net[1], trades_sub),
                ("PROFIT FACTOR", theme.esc(hero_pf[0]), hero_pf[1], pf_sub),
                ("MAX DRAWDOWN", theme.esc(hero_dd[0]), hero_dd[1], dd_sub),
            ]
        )

        # --- single-row stats card ----------------------------------------------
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
            ui.html(theme.stats_row(pairs))

        # --- charts ---------------------------------------------------------------
        final_eq = float(equity["equity"].iloc[-1]) if len(equity) else None
        with theme.card(f"EQUITY · {years}" if years else "EQUITY", right=theme.esc(fmt(final_eq, "money"))):
            theme.plot(equity_fig(equity))

        with theme.card("DRAWDOWN · CASH"):
            theme.plot(drawdown_fig(equity))

        with theme.card("MONTHLY RETURNS · % OF STARTING EQUITY"):
            theme.plot(monthly_heatmap(equity, meta["starting_equity"]))

        # --- reproducibility record -------------------------------------------------
        with ui.expansion("Run metadata (full reproducibility record)").classes("w-full"):
            ui.json_editor(
                {
                    "content": {
                        "json": {
                            "run_id": meta["run_id"],
                            "created_at": meta["created_at"],
                            "strategy": f"{meta['strategy']} v{meta['strategy_version']}",
                            "pair": meta["pair"],
                            "timeframes": meta["timeframes"],
                            "split_mode": meta["mode"],
                            "data_range": [meta["data_start"], meta["data_end"]],
                            # data_range is the TRADABLE window and excludes
                            # warmup bars; this says how much history was loaded
                            # before it. Two runs identical but for warmup are
                            # different runs — a cold one is blind over its
                            # opening bars.
                            "warmup": meta.get("warmup"),
                            "params": meta["params"],
                            "costs": meta["costs"],
                            "data_hashes": meta["data_hashes"],
                            "starting_equity": meta["starting_equity"],
                        }
                    },
                    "readOnly": True,
                }
            )

        # --- trade log ---------------------------------------------------------------
        with theme.card(f"TRADES · {meta['pair']} {meta['entry_tf']}", right=theme.esc(str(len(trades)))):
            if trades.empty:
                theme.empty_state("No trades in this run.")
            else:
                show = trades.drop(columns=["overlays"], errors="ignore")
                ui.table.from_pandas(show).classes("w-full")
                ui.label("Click-through per trade lives in the Trade inspector page.").classes("pt-prose")
