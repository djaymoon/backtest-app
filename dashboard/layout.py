"""Shared page chrome: a left-drawer nav + a full-width content column.

Core pages are fixed (registered below by app.py importing each page
module). Strategy plugin pages (strategies/<name>/pages/*.py) are appended
under their own section by plugins.discover_and_register() at startup.
"""

from contextlib import contextmanager

from nicegui import ui

CORE_ITEMS: list[tuple[str, str]] = [
    ("/", "Run browser"),
    ("/run", "Run detail"),
    ("/compare", "Comparison"),
    ("/inspect", "Trade inspector"),
    ("/macro", "Macro"),
]

_plugin_sections: dict[str, list[tuple[str, str]]] = {}


def set_plugin_sections(sections: dict[str, list[tuple[str, str]]]) -> None:
    """Called once at startup by app.py after plugins.discover_and_register()."""
    global _plugin_sections
    _plugin_sections = sections


@contextmanager
def frame():
    """Every page body should be wrapped in `with layout.frame():`."""
    with ui.left_drawer(value=True, bordered=True).classes("pt-nav").style(
        "background: var(--paper-raised); border-right: 1px solid var(--line);"
    ).props("width=220"):
        ui.html('<div class="pt-nav-section">Lab</div>')
        for path, title in CORE_ITEMS:
            ui.link(title.upper(), path)
        for section, items in _plugin_sections.items():
            ui.html(f'<div class="pt-nav-section">{section}</div>')
            for path, title in items:
                ui.link(title.upper(), path)
    with ui.column().classes("w-full gap-3"):
        yield
