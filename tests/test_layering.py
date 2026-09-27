"""The layering rules, as code rather than as prose in CLAUDE.md.

"Three strictly separated layers. The dashboard only READS what the engine has
written; the engine never needs the dashboard", and "only btlab/runner.py writes
results/". Until this file existed, both held only because nobody had broken
them. Nothing failed if they were.

Statically checked with `ast`, so nothing is imported to test it: a violation
fails here even if the offending module would itself crash on import.
"""

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# layer (path prefix, relative to ROOT)  ->  import prefixes it may never use
FORBIDDEN = {
    "btlab/data": ("btlab.engine", "btlab.macro", "btlab.results", "btlab.runner",
                   "dashboard", "strategies"),
    "btlab/macro": ("btlab.engine", "btlab.results", "btlab.runner", "dashboard", "strategies"),
    "btlab/engine": ("btlab.results", "btlab.runner", "dashboard", "strategies"),
    "btlab/results": ("btlab.engine", "btlab.runner", "dashboard", "strategies"),
    # The viewer reads results and data; it never runs a backtest or writes a run.
    "dashboard": ("btlab.runner", "btlab.engine.engine", "btlab.engine.broker"),
    # strategy.py itself: signals only. Its pages/ are dashboard plugins by
    # design (dashboard/plugins.py) and are checked as viewer code below.
    "strategies": ("btlab.runner", "btlab.results", "dashboard"),
    "strategies/*/pages": ("btlab.runner", "btlab.engine.engine", "btlab.engine.broker"),
    "tools": ("btlab.runner", "btlab.results", "dashboard"),
}

# The one writer of results/. Its definition lives in btlab/results/store.py.
WRITER_NAME = "save_run"
# The package __init__ re-exports it; re-exporting is not writing.
WRITERS = {"btlab/runner.py", "btlab/results/store.py", "btlab/results/__init__.py"}


def _files(prefix):
    """Python files under a layer. `strategies` means strategy code, not its
    pages/ (a separate, viewer-side layer: `strategies/*/pages`)."""
    if "*" in prefix:
        paths = ROOT.glob(prefix + "/*.py")
    else:
        paths = (ROOT / prefix).rglob("*.py")
    out = [p for p in paths if "__pycache__" not in p.parts]
    if prefix == "strategies":
        out = [p for p in out if "pages" not in p.relative_to(ROOT).parts]
    return sorted(out)


def _imports(path):
    """Every (module, imported names) pair in a file, relative imports resolved."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = ".".join(path.relative_to(ROOT).with_suffix("").parts[:-1])
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, ()
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                base = package.split(".")[: len(package.split(".")) - node.level + 1]
                module = ".".join([*base, module] if module else base)
            yield module, tuple(a.name for a in node.names)


def _violations(prefix, forbidden):
    found = []
    for path in _files(prefix):
        for module, _ in _imports(path):
            if any(module == f or module.startswith(f + ".") for f in forbidden):
                found.append(f"{path.relative_to(ROOT).as_posix()} imports {module}")
    return found


@pytest.mark.parametrize("prefix", sorted(FORBIDDEN))
def test_layer_imports_only_what_it_may(prefix):
    assert _violations(prefix, FORBIDDEN[prefix]) == []


def test_only_the_runner_writes_results():
    offenders = []
    for prefix in ("btlab", "dashboard", "strategies", "tools"):
        for path in _files(prefix):
            rel = path.relative_to(ROOT).as_posix()
            if rel in WRITERS:
                continue
            for _, names in _imports(path):
                if WRITER_NAME in names:
                    offenders.append(rel)
    assert offenders == []


def test_the_scanner_can_actually_fail(tmp_path, monkeypatch):
    """A guard that cannot fail is not a guard (the register has five of those).
    Plant a violation in a throwaway tree and make sure it is reported."""
    bad = tmp_path / "btlab" / "data"
    bad.mkdir(parents=True)
    (bad / "leaky.py").write_text("from btlab.engine.broker import Broker\n"
                                  "from ..results.store import save_run\n")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    found = _violations("btlab/data", FORBIDDEN["btlab/data"])
    assert "btlab/data/leaky.py imports btlab.engine.broker" in found
    assert "btlab/data/leaky.py imports btlab.results.store" in found


@pytest.mark.parametrize("prefix", sorted(FORBIDDEN))
def test_every_layer_pattern_matches_real_files(prefix):
    """A mistyped prefix scans nothing and passes. That is a vacuous pass, not a clean layer."""
    assert _files(prefix), f"layer pattern {prefix!r} matched no files"
