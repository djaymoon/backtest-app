# Design Direction: Backtest Dashboard Restyle
### "Paper Terminal" — retro dot-matrix trading desk aesthetic

This guide directs a visual restyle of an existing forex backtest dashboard (run browser, per-run stats, equity/drawdown charts, comparison view, trade inspector). It defines the target aesthetic, tokens, and component treatments. It does not change functionality: the dashboard remains a read-only viewer of engine results.

---

## 1. Design intent

The reference look is a vintage financial terminal printed on paper: a warm cream ground, dense dark-green data, dot-matrix numerals for headline figures, tiny uppercase monospace labels everywhere, hairline borders, and a strict card grid. It should feel like a Bloomberg terminal crossed with a thermal receipt — engineered, dense, unemotional. Data is the decoration; there is no other ornament.

Personality keywords: **dense, mechanical, printed, calm, exacting.**
Anti-keywords: glossy, gradient-heavy, dark-mode neon, rounded-friendly, "SaaS landing page."

---

## 2. Color tokens

Use these exact tokens. Do not introduce colors outside this set.

| Token | Hex | Use |
|---|---|---|
| `--paper` | `#F2EFE6` | App background (warm cream) |
| `--paper-raised` | `#FAF8F1` | Card background |
| `--ink` | `#123524` | Primary text and data (deep forest green) |
| `--ink-soft` | `#4A6355` | Secondary text, axis labels, muted values |
| `--line` | `#D8D3C4` | Hairline borders, dividers, chart gridlines |
| `--profit` | `#1E7A46` | Positive values, wins, up-bars |
| `--loss` | `#C03B2D` | Negative values, losses, down-bars, drawdown |
| `--accent-warn` | `#E8842A` | Highlight chips: current selection, price marker, flags |
| `--accent-live` | `#2F5FD0` | Rare accent: active-run indicator, focus ring (use sparingly, one element per screen max) |
| `--panel-dark` | `#0E1512` | Inverted overlay panels only (e.g., a floating "selected trade" readout); dark green-black with `#3FA0FF`-style light-blue LCD digits |

Rules: the page is 95% paper + ink. Profit/loss colors appear only on data, never on chrome. The orange chip and blue accent are seasoning — if either appears more than a couple of times per screen, remove instances.

---

## 3. Typography

Three roles, all available on Google Fonts:

- **Headline numerals (the signature):** dot-matrix style display for big figures — total PnL, profit factor, trade count. Use **"Doto"** (variable dot-matrix font) or fallback **"VT323"**. Ink color, very large (48–72px), tabular spacing. Only for the 1–3 hero numbers per view.
- **Data/monospace (workhorse):** **"IBM Plex Mono"** — all tables, stats, labels, tickers, timestamps. Labels are 10–11px, UPPERCASE, letter-spacing 0.08em, `--ink-soft`. Values 13–14px, `--ink`.
- **Prose (rare):** **"IBM Plex Sans"** for any sentence-length text (empty states, descriptions). If a screen has no prose, this font never loads.

Numbers always use tabular-nums. Percentages and deltas get a leading sign (`+4.2%`, `−1.8%`) colored profit/loss.

---

## 4. Layout system

- Strict grid of bordered cards on the paper ground. 1px `--line` borders, **border-radius 2px max** (near-square corners are part of the look), no drop shadows — separation comes from borders and the slightly lighter card background.
- Dense spacing: 12–16px card padding, 8–12px gutters. This dashboard should feel information-rich, not airy.
- Every card gets a header row: tiny uppercase label on the left (e.g., `EQUITY · APR–JUN`, `TRADES · GBPJPY M15`), optional value or chip on the right. Header separated from body by a 1px rule.
- Use **dotted horizontal separators** (`border-bottom: 1px dotted var(--line)`) between rows inside lists/tables — a receipt-paper detail from the reference.
- Top bar: monospace breadcrumb of the run context in one line, terminal-style with `·` separators, e.g. `RUN 0042 · FVG-CONT · XAUUSD · M15 · 2018–2023 · COSTS: EXNESS-STD`. Right-aligned: UTC clock.

---

## 5. Component treatments (mapped to existing views)

**Run browser.** A dense monospace table, one run per row: run id, strategy, pair, TF, date range, trade count, PF, max DD, net PnL. PnL cell rendered as a small horizontal bar (green right / red left from a zero line) plus the number — mirrors the stacked bar block in the reference. Selected row gets the orange chip treatment on its run id. Dotted separators between rows.

**Per-run view.** Hero strip across the top: 3 dot-matrix numerals — NET PNL, PROFIT FACTOR, MAX DRAWDOWN — each in its own card with a tiny label above and a small delta/context line below (e.g., `1,099 TRADES · 85% WIN`). Below, the stats bar as a single-row card of small labeled values (trade count, win rate, avg RR, outlier-stripped PF, costs paid). Equity curve card: thin `--ink` line, subtle green area fill at low opacity, `--line` gridlines, drawdown chart beneath in `--loss` fill. Monthly returns as a compact grid of cells tinted profit/loss at low opacity with the value in ink.

**Trade inspector.** Candles: profit-green up, loss-red down bodies, thin wicks, on paper background. Entry/exit markers as small triangles; the triggering FVG/zone drawn as a hatched or low-opacity ink rectangle with a tiny uppercase tag (`FVG H1`). The selected trade's readout uses the one `--panel-dark` inverted panel: dark green-black card, light-blue LCD-style digits showing entry/exit/PnL — this is the screen's single dramatic element, taken directly from the reference's floating dark counter.

**Comparison view.** Small multiples: identical mini equity-curve cards per pair/TF in a grid, same scale, each with its label row and 2–3 key stats. Uniformity is the point — differences between curves should be the only thing that varies.

**Pipeline/status strip (optional flourish).** If run progress is shown anywhere, render stages as a row of small numbered cards (`01 LOAD · 02 SIGNALS · 03 FILLS · 04 STATS`) with the active stage tinted. Mirrors the reference's execution pipeline row. Skip if there's no real pipeline state to show — do not fake it.

---

## 6. Micro-details that sell the look

- Values that update flash their background briefly to `--accent-warn` at 15% opacity, then settle (200ms). No other animation. Respect `prefers-reduced-motion`.
- Tiny status dot next to "live"/current items in `--accent-live`, steady, not pulsing.
- Chart axes: no axis lines, only labels in 10px mono `--ink-soft` and faint gridlines.
- Empty states in plain prose: `No runs match this filter. Clear filters or start a run from the engine CLI.`
- Numbers in tables right-aligned, always tabular.
- Do NOT add: gradients (except the equity area fill), glassmorphism, shadows, rounded pills, emoji, dark mode. The dark panel in the trade inspector is the only dark element in the app.

---

## 7. Accessibility and honesty floor

- Maintain WCAG AA contrast: `--ink` on `--paper` passes; never set `--ink-soft` below 11px.
- Color is never the only encoding for profit/loss — always pair with sign (+/−).
- Keyboard focus visible using `--accent-live` outline.
- The design must not editorialize results: no celebratory styling for profits beyond the color token, no badges like "🔥 strategy". This is an instrument panel, and losing strategies must look exactly as legible as winning ones.

---

## 8. Implementation notes for Claude Code

- Centralize the tokens (CSS custom properties or the framework's theme config) — components must reference tokens, never raw hex.
- If the dashboard is Streamlit: inject fonts + tokens via a single global CSS block, restyle plotly charts through a shared plotly template object (paper background, ink colorway, gridline color) so every chart inherits the theme from one place.
- Load Doto/VT323 only for the hero-numeral class; subset if possible.
- Ship the restyle view by view in this order: tokens + fonts → run browser → per-run view → trade inspector → comparison. Verify each against this doc before moving on.
