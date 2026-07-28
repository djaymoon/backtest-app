"""MA cross — the engine's known-answer self-test strategy.

Not a trading idea: its expected trades on a fixed dataset are hand-calculated
in tests/test_selftest_ma_cross.py. If an engine change alters its results,
the engine broke. Do not "improve" this strategy.

Rules (deliberately dumb and unambiguous):
- fast MA of closes crosses above slow MA on the just-closed candle -> long
  at next open, SL a fixed distance below entry-signal close, no TP
- fast crosses below slow -> exit at next open (no short side)
"""

from btlab.engine import Strategy, EntrySignal, ExitSignal


class MACross(Strategy):
    name = "ma_cross"
    version = "1.0"
    timeframes = ["D1"]

    def on_bar(self, ctx):
        slow_n = self.params["slow"]
        fast_n = self.params["fast"]
        closes = ctx.bars(n=slow_n + 1)["close"]
        if len(closes) < slow_n + 1:
            return None

        fast_now = closes.iloc[-fast_n:].mean()
        slow_now = closes.iloc[-slow_n:].mean()
        fast_prev = closes.iloc[-fast_n - 1 : -1].mean()
        slow_prev = closes.iloc[-slow_n - 1 : -1].mean()

        crossed_up = fast_prev <= slow_prev and fast_now > slow_now
        crossed_down = fast_prev >= slow_prev and fast_now < slow_now

        if ctx.position is None and crossed_up:
            signal_close = float(closes.iloc[-1])
            return EntrySignal(
                direction=1,
                sl=signal_close - self.params["sl_distance"],
                size=1.0,
                note="fast crossed above slow",
            )
        if ctx.position is not None and crossed_down:
            return ExitSignal(note="fast crossed below slow")
        return None
