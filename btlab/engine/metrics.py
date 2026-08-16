"""Run statistics computed from the trade log and equity curve.

Everything here is AFTER costs (trade pnl is net). The strip-best-3 profit
factor is the outlier check from the kill-criteria doc: a strategy whose edge
disappears without its three luckiest trades has no edge.
"""

import numpy as np
import pandas as pd


def profit_factor(pnl: pd.Series) -> float:
    gross_profit = pnl[pnl > 0].sum()
    gross_loss = -pnl[pnl < 0].sum()
    if gross_loss == 0:
        return float("inf") if gross_profit > 0 else 0.0
    return float(gross_profit / gross_loss)


def max_drawdown(equity: pd.Series) -> tuple[float, float]:
    """Return (max drawdown in cash, max drawdown as fraction of peak equity)."""
    peak = equity.cummax()
    dd = peak - equity
    if dd.empty or peak.max() <= 0:
        return 0.0, 0.0
    i = dd.idxmax()
    frac = float(dd.loc[i] / peak.loc[i]) if peak.loc[i] > 0 else 0.0
    return float(dd.max()), frac


def monthly_returns(equity_df: pd.DataFrame) -> pd.DataFrame:
    """Month-end equity changes in cash, indexed by (year, month)."""
    s = equity_df.set_index("time")["equity"]
    month_end = s.resample("ME").last()
    monthly = month_end.diff()
    if len(month_end) > 0:
        monthly.iloc[0] = month_end.iloc[0] - s.iloc[0]
    out = monthly.to_frame("pnl")
    out["year"] = out.index.year
    out["month"] = out.index.month
    return out.reset_index(drop=True)


def compute_stats(trades: pd.DataFrame, equity: pd.DataFrame, starting_equity: float) -> dict:
    if trades.empty:
        return {
            "trade_count": 0,
            "net_profit": 0.0,
            "profit_factor": 0.0,
            "pf_strip_best3": 0.0,
            "win_rate": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "avg_rr": 0.0,
            "max_drawdown": 0.0,
            "max_drawdown_pct": 0.0,
            "return_pct": 0.0,
            "min_equity": float(starting_equity),
            "bankrupt": False,
        }

    pnl = trades["pnl"]
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]

    stripped = pnl.drop(pnl.nlargest(3).index)  # outlier check
    dd_cash, dd_frac = max_drawdown(equity["equity"])

    avg_win = float(wins.mean()) if len(wins) else 0.0
    avg_loss = float(-losses.mean()) if len(losses) else 0.0

    return {
        "trade_count": int(len(pnl)),
        "net_profit": float(pnl.sum()),
        "profit_factor": profit_factor(pnl),
        "pf_strip_best3": profit_factor(stripped),
        "win_rate": float(len(wins) / len(pnl)),
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "avg_rr": float(avg_win / avg_loss) if avg_loss > 0 else 0.0,
        "max_drawdown": dd_cash,
        "max_drawdown_pct": dd_frac,
        "return_pct": float(pnl.sum() / starting_equity),
        # There is no margin model, so the engine will happily keep trading an
        # account that reached zero. These two say whether it did.
        #
        # `bankrupt` is what makes the rest of this dict readable: once equity
        # has gone through zero, `max_drawdown_pct` is dividing by a peak the
        # account never really had, and a profit factor is being computed over
        # trades that could not have been placed. The numbers are arithmetically
        # correct and describe a state that could not exist.
        #
        # Modelling the margin call is portfolio construction (not built). This
        # is only the refusal to let such a run pass for a valid one.
        "min_equity": float(equity["equity"].min()),
        "bankrupt": bool(equity["equity"].min() <= 0),
    }
