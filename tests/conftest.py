"""Shared fixtures: redirect all btlab paths into a temp directory so tests
never touch the real data store, quarantine, or results."""

import pandas as pd
import pytest

import btlab.data.importer as importer_mod
import btlab.data.fixtures as fixtures_mod
import btlab.data.loader as loader_mod
import btlab.macro.loader as macro_loader_mod
import btlab.results.store as store_mod
from btlab.macro.events import to_frame

# registers the `user` fixture (nicegui.testing.User) for dashboard tests;
# must live in the rootdir conftest, not a page-local one.
pytest_plugins = ["nicegui.testing.user_plugin"]


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Redirect store/quarantine/fixtures/splits into tmp_path. Returns tmp_path."""
    raw = tmp_path / "raw"
    store = tmp_path / "store"
    quarantine = tmp_path / "quarantine"
    fixtures = tmp_path / "fixtures"
    for d in (raw, store, quarantine, fixtures):
        d.mkdir()

    monkeypatch.setattr(importer_mod, "RAW_DIR", raw)
    monkeypatch.setattr(importer_mod, "STORE_DIR", store)
    monkeypatch.setattr(importer_mod, "QUARANTINE_DIR", quarantine)
    monkeypatch.setattr(fixtures_mod, "FIXTURES_DIR", fixtures)
    for name in ("blind", "worked_examples"):
        (fixtures / name).mkdir()

    splits_file = tmp_path / "splits.yaml"
    splits_file.write_text(
        "splits:\n"
        "  train:\n    start: null\n    end: 2023-01-01\n"
        "  validation:\n    start: 2023-01-01\n    end: 2025-01-01\n"
        "  holdout:\n    start: 2025-01-01\n    end: null\n"
    )
    monkeypatch.setattr(loader_mod, "SPLITS_FILE", splits_file)
    loader_mod.get_splits.cache_clear()

    results = tmp_path / "results"
    results.mkdir()
    monkeypatch.setattr(store_mod, "RESULTS_DIR", results)
    monkeypatch.setattr(store_mod, "RUNS_DB", results / "runs.sqlite")

    # macro layer: its own store + config, so tests never read data/macro/
    macro = tmp_path / "macro"
    (macro / "raw").mkdir(parents=True)
    macro_config = tmp_path / "macro.yaml"
    macro_config.write_text("broker_timezone: Etc/UTC\n")
    monkeypatch.setattr(macro_loader_mod, "MACRO_STORE", macro / "events.parquet")
    monkeypatch.setattr(macro_loader_mod, "MACRO_FILE", macro_config)
    macro_loader_mod.get_macro_config.cache_clear()

    yield tmp_path
    loader_mod.get_splits.cache_clear()
    macro_loader_mod.get_macro_config.cache_clear()


def write_daily_csv(path, rows):
    """rows: list of (date_str, o, h, l, c) tuples in MT5 daily format."""
    lines = ["<DATE>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"]
    for date, o, h, l, c in rows:
        lines.append(f"{date}\t{o}\t{h}\t{l}\t{c}\t1000\t0\t0")
    path.write_text("\n".join(lines) + "\n")


def write_intraday_csv(path, rows):
    """rows: list of (date_str, time_str, o, h, l, c) tuples."""
    lines = ["<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"]
    for date, time, o, h, l, c in rows:
        lines.append(f"{date}\t{time}\t{o}\t{h}\t{l}\t{c}\t500\t0\t130")
    path.write_text("\n".join(lines) + "\n")


def write_macro_tsv(path, rows):
    """rows: (server_time, currency, country, importance, actual, forecast,
    previous, event_name) tuples in MT5 calendar export format."""
    header = ("server_time\tcurrency\tcountry\timportance\tactual\tforecast\t"
              "previous\tevent_name")
    lines = [header] + ["\t".join(str(c) for c in row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_macro_store(sandbox_path, events):
    """Write a list of MacroEvents into the sandboxed macro store."""
    store = sandbox_path / "macro" / "events.parquet"
    to_frame(events).to_parquet(store, index=False)
    return store


def make_store_parquet(store_dir, pair, tf, times, price=100.0):
    """Write a minimal canonical parquet directly into the (sandboxed) store."""
    df = pd.DataFrame(
        {
            "time": pd.to_datetime(times),
            "open": price,
            "high": price + 1,
            "low": price - 1,
            "close": price,
            "tick_volume": 100,
            "real_volume": 0,
            "spread": 0,
        }
    )
    dest = store_dir / pair
    dest.mkdir(parents=True, exist_ok=True)
    df.to_parquet(dest / f"{tf}.parquet", index=False)
    return df
