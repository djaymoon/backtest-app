"""Paper Terminal theme — single source of the design tokens, global CSS and
the shared plotly template (docs/design-doc.md).

Every component references TOKENS; no raw hex anywhere else in the dashboard.
Importing this module registers the plotly template as the default; call
`inject()` once at app startup (done in app.py) to serve fonts + load CSS.
"""

import html
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import plotly.graph_objects as go
import plotly.io as pio
from nicegui import app, ui

TOKENS = {
    "paper": "#F2EFE6",         # app background
    "paper_raised": "#FAF8F1",  # card background
    "ink": "#123524",           # primary text/data
    "ink_soft": "#4A6355",      # secondary text, axis labels
    "line": "#D8D3C4",          # hairline borders, gridlines
    "profit": "#1E7A46",        # positive values
    "loss": "#C03B2D",          # negative values, drawdown
    "accent_warn": "#E8842A",   # selection chip, price marker
    "accent_live": "#2F5FD0",   # active indicator, focus ring
    "panel_dark": "#0E1512",    # inverted panel (trade inspector only)
    "lcd": "#3FA0FF",           # LCD digits on the dark panel
}

MONO = '"IBM Plex Mono", monospace'
DOT = '"Doto", "VT323", monospace'
PROSE = '"IBM Plex Sans", sans-serif'

MINUS = "−"  # typographic minus for negative values

FONTS_DIR = Path(__file__).parent / "static" / "fonts"


def hex_rgba(token: str, alpha: float) -> str:
    h = TOKENS[token].lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


# --- plotly template ---------------------------------------------------------

_axis = dict(
    gridcolor=TOKENS["line"],
    zeroline=False,
    showline=False,
    ticks="",
    tickfont=dict(size=10, color=TOKENS["ink_soft"]),
)

pio.templates["paper_terminal"] = go.layout.Template(
    layout=dict(
        paper_bgcolor=TOKENS["paper_raised"],
        plot_bgcolor=TOKENS["paper_raised"],
        font=dict(family=MONO, size=11, color=TOKENS["ink_soft"]),
        colorway=[
            TOKENS["ink"], TOKENS["accent_live"], TOKENS["accent_warn"],
            TOKENS["profit"], TOKENS["loss"], TOKENS["ink_soft"],
        ],
        xaxis=_axis,
        yaxis=_axis,
        margin=dict(l=48, r=12, t=16, b=32),
        hoverlabel=dict(
            bgcolor=TOKENS["panel_dark"],
            bordercolor=TOKENS["panel_dark"],
            font=dict(family=MONO, size=11, color=TOKENS["lcd"]),
        ),
        legend=dict(font=dict(size=10, color=TOKENS["ink_soft"])),
    )
)
pio.templates.default = "paper_terminal"


# --- global CSS --------------------------------------------------------------

_CSS = f"""
<style>
@font-face {{ font-family: "Doto"; src: url("/fonts/doto.woff2") format("woff2"); font-weight: 100 900; }}
@font-face {{ font-family: "VT323"; src: url("/fonts/vt323.woff2") format("woff2"); }}
@font-face {{ font-family: "IBM Plex Mono"; src: url("/fonts/ibm-plex-mono-400.woff2") format("woff2"); font-weight: 400; }}
@font-face {{ font-family: "IBM Plex Mono"; src: url("/fonts/ibm-plex-mono-500.woff2") format("woff2"); font-weight: 500; }}
@font-face {{ font-family: "IBM Plex Mono"; src: url("/fonts/ibm-plex-mono-600.woff2") format("woff2"); font-weight: 600; }}
@font-face {{ font-family: "IBM Plex Sans"; src: url("/fonts/ibm-plex-sans-400.woff2") format("woff2"); font-weight: 400; }}

:root {{
  --paper: {TOKENS["paper"]};
  --paper-raised: {TOKENS["paper_raised"]};
  --ink: {TOKENS["ink"]};
  --ink-soft: {TOKENS["ink_soft"]};
  --line: {TOKENS["line"]};
  --profit: {TOKENS["profit"]};
  --loss: {TOKENS["loss"]};
  --accent-warn: {TOKENS["accent_warn"]};
  --accent-live: {TOKENS["accent_live"]};
  --panel-dark: {TOKENS["panel_dark"]};
  --lcd: {TOKENS["lcd"]};
}}

body {{ background: var(--paper); }}
.nicegui-content {{ padding: 1.2rem 1.4rem 2rem; gap: 14px; }}

/* headings */
h1, h2, h3 {{
  font-family: {MONO};
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--ink);
}}
h1 {{ font-size: 1.05rem !important; font-weight: 600; }}
h2 {{ font-size: 0.9rem !important; font-weight: 600; }}
h3 {{ font-size: 0.8rem !important; font-weight: 600; }}

/* widget labels: tiny uppercase mono */
.q-field__label, .pt-label {{
  font-size: 10.5px !important;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--ink-soft) !important;
}}

/* left drawer nav in the same voice */
.pt-nav a, .pt-nav .pt-nav-section {{
  font-family: {MONO};
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.08em;
}}
.pt-nav a {{ color: var(--ink); text-decoration: none; display: block; padding: 4px 0; }}
.pt-nav a:hover {{ color: var(--accent-live); }}
.pt-nav a.active {{ color: var(--accent-live); font-weight: 600; }}
.pt-nav-section {{ color: var(--ink-soft); margin-top: 14px; padding-bottom: 4px; border-bottom: 1px solid var(--line); }}

/* keyboard focus */
a:focus-visible, button:focus-visible {{
  outline: 2px solid var(--accent-live) !important;
  outline-offset: 1px;
}}

/* cards */
.pt-card {{
  background: var(--paper-raised);
  border: 1px solid var(--line);
  border-radius: 2px;
  padding: 12px 14px;
  gap: 0.5rem;
  width: 100%;
}}

.pt-cardhead {{
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  font-family: {MONO};
  font-size: 10px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--ink-soft);
  border-bottom: 1px solid var(--line);
  padding-bottom: 6px;
  width: 100%;
}}

/* top bar: terminal breadcrumb */
.pt-topbar {{
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  font-family: {MONO};
  font-size: 11px;
  font-weight: 500;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--ink);
  border-top: 1px solid var(--ink);
  border-bottom: 1px solid var(--line);
  padding: 7px 2px;
  margin-bottom: 14px;
  font-variant-numeric: tabular-nums;
  width: 100%;
}}
.pt-topbar .pt-clock {{ color: var(--ink-soft); }}
.pt-dot {{
  display: inline-block;
  width: 6px; height: 6px;
  border-radius: 50%;
  background: var(--accent-live);
  margin-right: 6px;
  vertical-align: 1px;
}}

/* hero strip: dot-matrix numerals */
.pt-hero {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 10px; width: 100%; }}
.pt-hero-card {{
  background: var(--paper-raised);
  border: 1px solid var(--line);
  border-radius: 2px;
  padding: 12px 14px;
}}
.pt-hero-label {{
  font-family: {MONO};
  font-size: 10px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--ink-soft);
}}
.pt-hero-num {{
  font-family: {DOT};
  font-weight: 700;
  font-size: 54px;
  line-height: 1.15;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}
.pt-hero-num.pos {{ color: var(--profit); }}
.pt-hero-num.neg {{ color: var(--loss); }}
.pt-hero-sub {{
  font-family: {MONO};
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--ink-soft);
  font-variant-numeric: tabular-nums;
}}

/* single-row labeled stats */
.pt-stats {{ display: flex; flex-wrap: wrap; gap: 0 26px; font-variant-numeric: tabular-nums; }}
.pt-stat {{ padding: 2px 0; }}
.pt-stat .l {{
  font-family: {MONO};
  font-size: 10px;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--ink-soft);
  display: block;
}}
.pt-stat .v {{ font-family: {MONO}; font-size: 13.5px; font-weight: 500; color: var(--ink); }}

/* generic value colors — always paired with a +/− sign in the text */
.pos {{ color: var(--profit); }}
.neg {{ color: var(--loss); }}

/* selection chip */
.pt-chip {{
  background: var(--accent-warn);
  color: var(--panel-dark);
  border-radius: 2px;
  padding: 1px 6px;
  font-weight: 600;
}}

/* printed tab strip: one-of-N period filter */
.pt-tabs {{
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  border-bottom: 1px solid var(--line);
  width: 100%;
  margin-bottom: 2px;
}}
.pt-tab {{
  font-family: {MONO};
  font-size: 10px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--ink-soft);
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 0;
  padding: 6px 11px;
  margin-bottom: -1px;
  cursor: pointer;
  font-variant-numeric: tabular-nums;
}}
.pt-tab:hover {{ color: var(--ink); background: {hex_rgba("line", 0.25)}; }}
.pt-tab.on {{ color: var(--ink); border-bottom-color: var(--ink); }}
.pt-tab.off {{ color: {hex_rgba("ink_soft", 0.4)}; pointer-events: none; }}
.pt-tabs-plain {{ border-bottom: 0; margin: 4px 0 0; }}
.pt-tabs-plain .pt-tab {{ padding-left: 0; }}

/* dense mono run table (receipt rows) */
.pt-table {{
  width: 100%;
  border-collapse: collapse;
  font-family: {MONO};
  font-size: 12.5px;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
}}
.pt-table th {{
  font-size: 10px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--ink-soft);
  text-align: left;
  border-bottom: 1px solid var(--line);
  padding: 4px 8px;
  white-space: nowrap;
}}
.pt-table td {{
  border-bottom: 1px dotted var(--line);
  padding: 5px 8px;
  white-space: nowrap;
}}
.pt-table th.num, .pt-table td.num {{ text-align: right; }}
.pt-table tr:hover td {{ background: {hex_rgba("line", 0.25)}; }}
.pt-table a {{ color: var(--ink); text-decoration: none; font-weight: 600; }}
.pt-table a:hover {{ color: var(--accent-live); }}

/* zero-line PnL bar cell */
.pt-bar {{ display: inline-block; width: 96px; height: 10px; position: relative; vertical-align: -1px; }}
.pt-bar::before {{
  content: "";
  position: absolute;
  left: 50%; top: -2px; bottom: -2px;
  border-left: 1px solid var(--line);
}}
.pt-bar i {{ position: absolute; top: 1px; bottom: 1px; }}
.pt-bar i.pos {{ left: 50%; background: var(--profit); }}
.pt-bar i.neg {{ right: 50%; background: var(--loss); }}

/* full-width warning banner — reserved for "this result is not valid", not for
   "this result is bad". Currently only a run that traded past zero equity. */
.pt-banner {{
  border: 1px solid var(--loss);
  border-left-width: 3px;
  padding: 8px 12px;
  margin-bottom: 12px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink);
}}
.pt-banner b {{ color: var(--loss); letter-spacing: 0.08em; }}

/* inline warning flag — e.g. a run whose equity went through zero. Deliberately
   loud: the metrics on such a row are arithmetically correct and describe a
   state that could not exist, so the row must not read as an ordinary result. */
.pt-flag {{
  display: inline-block;
  padding: 0 4px;
  border: 1px solid currentColor;
  border-radius: 2px;
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.08em;
  vertical-align: 1px;
}}

/* inverted LCD panel (trade inspector only) */
.pt-lcd {{
  background: var(--panel-dark);
  border-radius: 2px;
  padding: 14px 18px;
  display: flex;
  flex-wrap: wrap;
  gap: 10px 34px;
  margin-bottom: 10px;
  width: 100%;
}}
.pt-lcd .l {{
  font-family: {MONO};
  font-size: 10px;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: {hex_rgba("lcd", 0.55)};
  display: block;
}}
.pt-lcd .v {{
  font-family: {DOT};
  font-weight: 600;
  font-size: 30px;
  line-height: 1.2;
  color: var(--lcd);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}

/* prose (empty states only) */
.pt-prose {{ font-family: {PROSE}; font-size: 13.5px; color: var(--ink-soft); padding: 8px 0; }}

@media (prefers-reduced-motion: no-preference) {{
  .pt-flash {{ animation: pt-flash 0.2s ease-out 1; }}
  @keyframes pt-flash {{
    from {{ background: {hex_rgba("accent_warn", 0.15)}; }}
    to {{ background: transparent; }}
  }}
}}
</style>
"""

_injected = False


def inject() -> None:
    """Serve self-hosted fonts and register the global CSS. Call once, at
    app startup — NOT per-page (NiceGUI's head content is process-global)."""
    global _injected
    if _injected:
        return
    _injected = True
    app.add_static_files("/fonts", FONTS_DIR)
    ui.add_head_html(_CSS, shared=True)


# --- formatting --------------------------------------------------------------

def esc(value) -> str:
    return html.escape(str(value))


def signed(value: float, kind: str = "money", decimals: int | None = None) -> str:
    """`+4.2%` / `−1.8%` style; typographic minus, always a leading sign."""
    if kind == "pct":
        text = f"{abs(value):.{1 if decimals is None else decimals}%}"
    else:
        text = f"{abs(value):,.{0 if decimals is None else decimals}f}"
    return (MINUS if value < 0 else "+") + text


def signed_span(value: float, kind: str = "money", decimals: int | None = None) -> str:
    cls = "neg" if value < 0 else "pos"
    return f'<span class="{cls}">{signed(value, kind, decimals)}</span>'


# --- components --------------------------------------------------------------

def topbar(*parts, live: bool = False) -> None:
    """Terminal breadcrumb with `·` separators; UTC clock right-aligned."""
    crumb = " · ".join(esc(p) for p in parts if p)
    dot = '<span class="pt-dot"></span>' if live else ""
    clock = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    ui.html(
        f'<div class="pt-topbar"><span>{dot}{crumb}</span>'
        f'<span class="pt-clock">{clock}</span></div>'
    )


def _slug(label: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in label.lower())


@contextmanager
def card(label: str, right: str = "", key: str | None = None):
    """Bordered card with the tiny uppercase header row. `right` is raw HTML
    (pre-escaped by the caller when it holds user data). Yields the body
    container — add child elements inside the `with` block."""
    with ui.column().classes("pt-card") as c:
        ui.html(f'<div class="pt-cardhead"><span>{esc(label)}</span><span>{right}</span></div>')
        yield c


def tab_strip(items: list[tuple[str, object, bool]], current, on_select) -> None:
    """One-of-N filter row, printed-tab styling. Items are
    `(label, value, enabled)`; the item whose value equals `current` is the
    active tab. Disabled items render dim and unclickable — that is how a
    period with no rows under the current filters shows itself."""
    with ui.element("div").classes("pt-tabs"):
        for label, value, enabled in items:
            classes = "pt-tab"
            if value == current:
                classes += " on"
            if not enabled:
                classes += " off"
            tab = ui.html(esc(label), tag="button").classes(classes).mark(f"tab:{label}")
            if enabled:
                tab.on("click", lambda _, v=value: on_select(v))


def mono_button(label: str, on_click, marker: str | None = None) -> None:
    """Small flat mono button, same printed treatment as a tab. For the rare
    in-card action (paging a long table) — never for anything that writes.

    `marker` is the stable test handle, exactly as tab_strip stamps `tab:<label>`
    on its tabs. Without one a test can only find this button by its visible
    text, which carries a row count and so changes with the data.
    """
    with ui.element("div").classes("pt-tabs pt-tabs-plain"):
        button = ui.html(esc(label), tag="button").classes("pt-tab")
        if marker:
            button.mark(marker)
        button.on("click", lambda _: on_click())


def hero(items: list[tuple[str, str, str, str]]) -> None:
    """Dot-matrix hero strip. Items: (label, number_html, css_class, subline)."""
    cells = "".join(
        f'<div class="pt-hero-card"><span class="pt-hero-label">{esc(label)}</span>'
        f'<div class="pt-hero-num {cls}">{num}</div>'
        f'<div class="pt-hero-sub">{esc(sub)}</div></div>'
        for label, num, cls, sub in items
    )
    ui.html(f'<div class="pt-hero">{cells}</div>')


def stats_row(pairs: list[tuple[str, str]]) -> str:
    """Single-row labeled values (value strings are raw HTML)."""
    return '<div class="pt-stats">' + "".join(
        f'<div class="pt-stat"><span class="l">{esc(label)}</span>'
        f'<span class="v">{value}</span></div>'
        for label, value in pairs
    ) + "</div>"


def lcd_panel(pairs: list[tuple[str, str]]) -> None:
    """The one inverted dark panel: light-blue LCD digits."""
    cells = "".join(
        f'<div><span class="l">{esc(label)}</span><span class="v">{esc(value)}</span></div>'
        for label, value in pairs
    )
    ui.html(f'<div class="pt-lcd">{cells}</div>')


def empty_state(text: str) -> None:
    ui.html(f'<p class="pt-prose">{esc(text)}</p>')


def plot(fig: go.Figure, height: int | None = None):
    """ui.plotly with the mode bar hidden — the dashboard-wide chart config."""
    if height is not None:
        fig.update_layout(height=height)
    payload = {
        "data": fig.to_plotly_json()["data"],
        "layout": fig.to_plotly_json()["layout"],
        "config": {"displayModeBar": False},
    }
    return ui.plotly(payload).classes("w-full")
