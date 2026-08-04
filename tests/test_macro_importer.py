"""Macro ingest: the MT5 TSV parser, the COT parser, and the idempotent merge."""

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from btlab.macro.events import MAX_FORECAST_LEAD, MacroEvent, to_frame
from btlab.macro.importer import (
    check_collisions,
    check_rekeyed_calendar,
    check_rekeyed_cot,
    combine,
    import_macro,
    merge,
)
from btlab.macro.providers import cot, mt5_calendar
from tests.conftest import write_macro_tsv

UTC = timezone.utc


# --- MT5 calendar TSV --------------------------------------------------------

def test_tsv_parsed_into_canonical_events(tmp_path) -> None:
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("2020.01.15 13:30:00", "USD", "US", "high", "3.200000", "3.100000", "3.000000", "CPI m/m"),
        ("2020.01.16 10:00:00", "EUR", "DE", "low", "", "", "1.000000", "Buba Speech"),
    ])
    events = mt5_calendar.read_tsv(tsv, "Etc/UTC")

    assert [e.key for e in events] == ["CPI m/m", "Buba Speech"]
    cpi = events[0]
    assert cpi.event_ts_utc == datetime(2020, 1, 15, 13, 30, tzinfo=UTC)
    assert cpi.release_ts_utc == cpi.event_ts_utc  # scheduled release
    assert (cpi.actual, cpi.forecast, cpi.previous) == (3.2, 3.1, 3.0)
    assert cpi.country == "US"
    assert events[1].actual is None


def test_server_timezone_is_applied_with_dst(tmp_path) -> None:
    """A fixed offset would be right in one season and wrong in the other."""
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("2020.01.15 15:30:00", "USD", "US", "high", "1", "", "", "winter"),
        ("2020.07.15 16:30:00", "USD", "US", "high", "1", "", "", "summer"),
    ])
    events = mt5_calendar.read_tsv(tsv, "Europe/Athens")
    # both are 13:30 UTC despite differing local clock times
    assert events[0].event_ts_utc == datetime(2020, 1, 15, 13, 30, tzinfo=UTC)
    assert events[1].event_ts_utc == datetime(2020, 7, 15, 13, 30, tzinfo=UTC)


def test_mt5_importance_normalized(tmp_path) -> None:
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("2020.01.15 13:30:00", "USD", "US", "none", "1", "", "", "unrated"),
        ("2020.01.15 14:30:00", "USD", "US", "moderate", "1", "", "", "moderate"),
        ("2020.01.15 15:30:00", "USD", "US", "HIGH", "1", "", "", "shouty"),
    ])
    assert [e.impact for e in mt5_calendar.read_tsv(tsv, "Etc/UTC")] == [None, "medium", "high"]


def test_unparseable_timestamps_are_skipped_not_fatal(tmp_path) -> None:
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("not a date", "USD", "US", "high", "1", "", "", "junk"),
        ("2020.01.15 13:30:00", "USD", "US", "high", "1", "", "", "good"),
    ])
    assert [e.key for e in mt5_calendar.read_tsv(tsv, "Etc/UTC")] == ["good"]


def test_wrong_file_shape_is_rejected(tmp_path) -> None:
    bad = tmp_path / "bad.tsv"
    bad.write_text("a\tb\n1\t2\n")
    with pytest.raises(ValueError, match="missing columns"):
        mt5_calendar.read_tsv(bad, "Etc/UTC")


# --- merge -------------------------------------------------------------------

def _cal(key, when, scope="USD", country="US", actual=1.0):
    ts = datetime(*when, tzinfo=UTC)
    return MacroEvent(source="mt5_calendar", kind="calendar", scope=scope, key=key,
                      country=country, event_ts_utc=ts, release_ts_utc=ts,
                      impact="high", actual=actual)


def test_merge_is_idempotent() -> None:
    events = to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30))])
    assert len(merge(events, events)) == 1


def test_merge_takes_the_revision() -> None:
    """Re-importing a fresh export must UPDATE a revised figure, not duplicate it."""
    original = to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30), actual=3.2)])
    revised = to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30), actual=3.4)])
    merged = merge(revised, original)
    assert len(merged) == 1
    assert merged["actual"].iloc[0] == 3.4


def test_merge_takes_the_revision_at_store_scale() -> None:
    """REGRESSION, and the reason the two-row version above was not enough.

    A revision shares its dedup key with the row it replaces, so it also shares
    release_ts_utc — every revision is a sort TIE. pandas' default quicksort
    reorders ties arbitrarily, so `keep="last"` was picking between the stale
    row and its replacement at random, and on a real re-import roughly half the
    updates were silently dropped.

    It survived every existing test because numpy falls back to insertion sort
    below 16 elements, which is stable. So this has to be big enough to reach
    the real sort: 200 rows, all revised, all updates expected to land.
    """
    n = 200
    original = to_frame([_cal(f"event {i}", (2020, 1, 15, 13, 30), actual=1.0)
                         for i in range(n)])
    revised = to_frame([_cal(f"event {i}", (2020, 1, 15, 13, 30), actual=2.0)
                        for i in range(n)])

    merged = merge(revised, original)
    assert len(merged) == n
    stale = int((merged["actual"] == 1.0).sum())
    assert stale == 0, f"{stale}/{n} rows kept the pre-revision value"


def test_country_keeps_same_named_eurozone_events_apart() -> None:
    """`scope` is the CURRENCY, so every Eurozone member shares "EUR". Without
    country in the dedup key a German and a French release with the same name
    at the same instant collapse into one row, and the loss is invisible."""
    de = _cal("Manufacturing PMI", (2020, 1, 2, 8, 0), scope="EUR", country="DE")
    fr = _cal("Manufacturing PMI", (2020, 1, 2, 8, 0), scope="EUR", country="FR")
    assert len(merge(to_frame([de, fr]), None)) == 2


def test_sources_do_not_overwrite_each_other() -> None:
    """Two providers describing the same instant stay side by side."""
    a = _cal("CPI m/m", (2020, 1, 15, 13, 30))
    b = MacroEvent(source="cftc_cot", kind="cot", scope="USD", key="CPI m/m", country="US",
                   event_ts_utc=datetime(2020, 1, 15, 13, 30, tzinfo=UTC),
                   release_ts_utc=datetime(2020, 1, 15, 13, 30, tzinfo=UTC))
    assert len(merge(to_frame([a, b]), None)) == 2


# --- dedup collisions --------------------------------------------------------
#
# The dedup key holds a release INSTANT, not a figure. When one agency publishes
# two reference periods at the same moment — the BEA's Feb+Mar 2019 PCE after
# the shutdown, Japan's MOF holiday double-weeks — the rows are one key and one
# is destroyed. 94 rows in the 2026-08 export, on every import, silently.

def _period_pair():
    """Two consecutive reference periods published at the same instant: one
    row's `previous` IS the other's `actual`, which is the fingerprint."""
    a = _cal("Personal Income m/m", (2019, 4, 29, 12, 30), actual=1.0)
    b = _cal("Personal Income m/m", (2019, 4, 29, 12, 30), actual=-0.1)
    b.previous = 1.0
    return to_frame([a, b])


def test_differing_collision_aborts_the_import() -> None:
    with pytest.raises(SystemExit, match="DIFFERENT values"):
        check_collisions(combine(_period_pair(), None), allow=False)


def test_identical_duplicates_are_not_a_collision() -> None:
    """Re-importing the same export produces these by design; collapsing them
    loses nothing, so they must stay silent or the abort cries wolf every run."""
    one = to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30))])
    check_collisions(combine(one, one), allow=False)  # must not raise


def test_collisions_can_be_accepted_explicitly() -> None:
    check_collisions(combine(_period_pair(), None), allow=True)  # must not raise


def test_period_column_separates_simultaneous_releases(tmp_path) -> None:
    """The actual fix. Same release instant, different reference period, so the
    dedup key differs and BOTH rows survive — with no change to DEDUP_KEYS."""
    tsv = tmp_path / "cal.tsv"
    tsv.write_text(
        "server_time\tperiod\tcurrency\tcountry\timportance\tactual\tforecast\tprevious\tevent_name\n"
        "2019.04.29 12:30:00\t2019.02.01 00:00:00\tUSD\tUS\tlow\t1.0\t\t0.2\tPersonal Income m/m\n"
        "2019.04.29 12:30:00\t2019.03.01 00:00:00\tUSD\tUS\tlow\t-0.1\t\t1.0\tPersonal Income m/m\n",
        encoding="utf-8",
    )
    events = mt5_calendar.read_tsv(tsv, "Etc/UTC")
    assert len(events) == 2
    # both refer to a period that ENDED before publication, and share an instant
    assert {e.event_ts_utc.month for e in events} == {2, 3}
    assert len({e.release_ts_utc for e in events}) == 1
    merged = merge(to_frame(events), None)
    assert len(merged) == 2, "the two reference periods still collapsed"
    check_collisions(combine(to_frame(events), None), allow=False)  # no collision left


def _period_tsv(tmp_path, release: str, period: str, name: str = "GfK Consumer Climate"):
    tsv = tmp_path / "cal.tsv"
    tsv.write_text(
        "server_time\tperiod\tcurrency\tcountry\timportance\tactual\tforecast\tprevious\tevent_name\n"
        f"{release}\t{period}\tEUR\tDE\tmedium\t1.0\t\t0.5\t{name}\n",
        encoding="utf-8",
    )
    return tsv


def test_a_forecast_may_describe_a_period_that_has_not_happened(tmp_path) -> None:
    """Published 30 Jan, describing February. `release >= event` holds for every
    BACKWARD-looking release — CPI, GDP, NFP all describe a period that ended —
    and is simply false for a forecast. The rule could not fire while the
    calendar set event_ts == release_ts on every row, so the first real `period`
    data violated it immediately."""
    tsv = _period_tsv(tmp_path, "2014.01.30 23:50:00", "2014.02.01 00:00:00")
    (event,) = mt5_calendar.read_tsv(tsv, "Etc/UTC")

    assert event.event_ts_utc > event.release_ts_utc
    assert (event.event_ts_utc - event.release_ts_utc).days == 1


def test_a_period_far_beyond_publication_is_still_refused(tmp_path) -> None:
    """The bound is what keeps the check meaningful. A misread date column lands
    years out, not weeks, and that must stay an abort rather than be waved
    through as a very long-range forecast."""
    tsv = _period_tsv(tmp_path, "2014.01.30 23:50:00", "2019.02.01 00:00:00")
    with pytest.raises(ValueError, match="beyond the 92-day limit"):
        mt5_calendar.read_tsv(tsv, "Etc/UTC")


def test_the_bound_is_exactly_max_forecast_lead(tmp_path) -> None:
    """Pinned at the edge rather than at a comfortable distance from it, so the
    limit cannot drift silently. A quarterly forward-looking indicator (Brazil's
    BNDES TJLP is set for the upcoming quarter) has to fit inside it."""
    release = datetime(2014, 1, 2, tzinfo=UTC)
    fmt = "%Y.%m.%d %H:%M:%S"

    at_limit = release + MAX_FORECAST_LEAD
    tsv = _period_tsv(tmp_path, release.strftime(fmt), at_limit.strftime(fmt))
    (event,) = mt5_calendar.read_tsv(tsv, "Etc/UTC")
    assert event.event_ts_utc - event.release_ts_utc == MAX_FORECAST_LEAD

    over = at_limit + timedelta(days=1)
    tsv = _period_tsv(tmp_path, release.strftime(fmt), over.strftime(fmt))
    with pytest.raises(ValueError, match="beyond the"):
        mt5_calendar.read_tsv(tsv, "Etc/UTC")


def test_backward_looking_rows_are_unaffected(tmp_path) -> None:
    tsv = _period_tsv(tmp_path, "2014.03.15 13:30:00", "2014.02.01 00:00:00")
    (event,) = mt5_calendar.read_tsv(tsv, "Etc/UTC")
    assert event.release_ts_utc > event.event_ts_utc


def test_forecast_rows_are_reported_not_silently_permitted(tmp_path, caplog) -> None:
    """Permitting them silently would discard the cheapest signal that the
    period mapping is sound: a few named series is right, the same count across
    hundreds of series means `period` is the wrong column."""
    tsv = _period_tsv(tmp_path, "2014.01.30 23:50:00", "2014.02.01 00:00:00")
    mt5_calendar.read_tsv(tsv, "Etc/UTC")
    assert "period AFTER their release" in caplog.text
    assert "GfK Consumer Climate" in caplog.text


def test_export_without_period_still_imports(tmp_path, caplog) -> None:
    """Upgrading the code and re-running the MQL5 script need not be the same
    sitting — the old 8-column export must keep working, loudly."""
    tsv = tmp_path / "cal.tsv"
    write_macro_tsv(tsv, [
        ("2020.01.15 13:30:00", "USD", "US", "high", "3.2", "3.1", "3.0", "CPI m/m"),
    ])
    (event,) = mt5_calendar.read_tsv(tsv, "Etc/UTC")
    assert event.event_ts_utc == event.release_ts_utc      # the old behaviour
    assert "period" in caplog.text and "--replace" in caplog.text


def test_rekeyed_calendar_refuses_to_merge() -> None:
    """event_ts_utc is part of the dedup key, so adding `period` changes EVERY
    calendar key. A merge would add ~132k rows rather than update them, and the
    only symptom is a store that doubled."""
    old = to_frame([_cal(f"e{i}", (2020, 1, 15, 13, 30)) for i in range(20)])
    new = old.copy()
    new["event_ts_utc"] = pd.Timestamp("2019-12-01", tz=UTC)  # now the period start

    with pytest.raises(SystemExit, match="--replace"):
        check_rekeyed_calendar(new, old)


def test_rekey_check_ignores_a_store_with_no_calendar_rows() -> None:
    cot = to_frame([MacroEvent(source="cftc_cot", kind="cot", scope="XAU", key="GOLD",
                               country="US",
                               event_ts_utc=datetime(2020, 1, 7, tzinfo=UTC),
                               release_ts_utc=datetime(2020, 1, 10, 20, 30, tzinfo=UTC))])
    check_rekeyed_calendar(cot, cot)  # must not raise


def _cot_row(report, release):
    return MacroEvent(source="cftc_cot", kind="cot", scope="XAU", key="GOLD",
                      country="US", event_ts_utc=report, release_ts_utc=release)


def test_rekeyed_cot_refuses_to_merge() -> None:
    """The same failure as the calendar one, from the OTHER timestamp.

    A COT release instant is derived — the CFTC's files record only the report's
    as-of date — so correcting the derivation (the Monday-dated reports, the
    shutdown backlogs) changes release_ts_utc, which is also part of the dedup
    key. A merge would then ADD the corrected row and KEEP the wrong one: one
    report, two releases, and the earlier of the two is exactly the look-ahead
    the correction removed.
    """
    old = to_frame([_cot_row(datetime(2018, 12, 24, tzinfo=UTC),
                             datetime(2018, 12, 27, 20, 30, tzinfo=UTC))])
    new = to_frame([_cot_row(datetime(2018, 12, 24, tzinfo=UTC),
                             datetime(2019, 2, 1, 20, 30, tzinfo=UTC))])

    with pytest.raises(SystemExit, match="--replace"):
        check_rekeyed_cot(new, old)


def test_unchanged_cot_releases_merge_normally() -> None:
    """A re-import that changes nothing must stay a no-op — the check has to
    catch a MOVED release, not the existence of COT rows."""
    rows = to_frame([_cot_row(datetime(2020, 1, 7, tzinfo=UTC),
                              datetime(2020, 1, 10, 20, 30, tzinfo=UTC))])
    check_rekeyed_cot(rows, rows)  # must not raise


def test_cot_rekey_check_allows_a_calendar_reissue() -> None:
    """Scoped to COT on purpose. A calendar PERIOD legitimately carries several
    releases — Spain's December HICP prints on 3 January and again on 15 — and
    10,158 such periods exist, which is why both timestamps are in the dedup key
    at all. The same signature on the calendar is data, not a re-key."""
    flash = _cal("HICP", (2020, 1, 3, 10, 0))
    final = _cal("HICP", (2020, 1, 15, 10, 0))
    final.event_ts_utc = flash.event_ts_utc
    check_rekeyed_cot(to_frame([final]), to_frame([flash]))  # must not raise


# --- the all-skips path ------------------------------------------------------
#
# Every provider warns-and-returns-[] rather than raising, so that one bad
# source cannot kill the whole import. But the merge is a union with the store
# already on disk, so when nothing is collected the merged frame is the OLD
# STORE, which is not empty — the import rewrites it unchanged and prints its
# usual success summary. The store then silently stays frozen at whatever it
# held before, and every macro-aware backtest afterwards reads stale data.

def _skip_config():
    """Config whose sources all have their preconditions missing: no *.tsv in
    the raw dir, and no cot_contracts declared."""
    return {"broker_timezone": "Etc/UTC", "sources": ["mt5_calendar", "cftc_cot"],
            "cot_contracts": {}}


def test_all_sources_skipping_fails_instead_of_rewriting_the_store(tmp_path) -> None:
    raw, store = tmp_path / "raw", tmp_path / "events.parquet"
    raw.mkdir()

    # a store already exists, which is what makes the failure look like success
    to_frame([_cal("CPI m/m", (2020, 1, 15, 13, 30))]).to_parquet(store, index=False)
    before = store.read_bytes()

    with pytest.raises(SystemExit, match="collected 0 events"):
        import_macro(config=_skip_config(), raw_dir=raw, store=store)

    assert store.read_bytes() == before, "the store was rewritten despite the abort"


def test_a_single_skipped_source_is_also_an_error(tmp_path) -> None:
    """The dangerous shape in practice: the calendar imports fine and COT is
    skipped because cot_reports is not installed. The summary's per-source
    counts come from the MERGED store, so COT still shows its historical rows
    and the run reads as a complete refresh."""
    raw, store = tmp_path / "raw", tmp_path / "events.parquet"
    raw.mkdir()
    write_macro_tsv(raw / "cal.tsv",
                    [("2020.01.15 13:30:00", "USD", "US", "high", "1", "", "", "CPI m/m")])

    with pytest.raises(SystemExit, match=r"\['cftc_cot'\]"):
        import_macro(config=_skip_config(), raw_dir=raw, store=store)


def test_skipped_sources_can_be_accepted_explicitly(tmp_path) -> None:
    """A deliberately partial import (no network, calendar only) stays possible
    — it just has to be asked for."""
    raw, store = tmp_path / "raw", tmp_path / "events.parquet"
    raw.mkdir()
    write_macro_tsv(raw / "cal.tsv",
                    [("2020.01.15 13:30:00", "USD", "US", "high", "1", "", "", "CPI m/m")])

    meta = import_macro(config=_skip_config(), raw_dir=raw, store=store,
                        allow_skipped_sources=True)
    assert meta["rows"] == 1
    # what this run fetched is recorded separately from what the store holds,
    # so the zero is visible rather than masked by the merge
    assert meta["collected_by_source"] == {"mt5_calendar": 1, "cftc_cot": 0}


# --- COT ---------------------------------------------------------------------

def _cot_frame(rows):
    """Minimal stand-in for a CFTC legacy_fut annual file (no nonreportable
    columns — exercises the derived path)."""
    return pd.DataFrame(rows, columns=[
        "Market and Exchange Names",
        "As of Date in Form YYMMDD",
        "As of Date in Form YYYY-MM-DD",
        "Open Interest (All)",
        "Noncommercial Positions-Long (All)",
        "Noncommercial Positions-Short (All)",
        "Commercial Positions-Long (All)",
        "Commercial Positions-Short (All)",
    ])


def _full_cot_frame(rows):
    """The real file's shape: nonreportable and spreading columns present, and
    every measure repeated for the (Old) and (Other) crop years."""
    df = pd.DataFrame(rows, columns=[
        "Market and Exchange Names",
        "As of Date in Form YYMMDD",
        "As of Date in Form YYYY-MM-DD",
        "Open Interest (All)",
        "Noncommercial Positions-Long (All)",
        "Noncommercial Positions-Short (All)",
        "Noncommercial Positions-Spreading (All)",
        "Commercial Positions-Long (All)",
        "Commercial Positions-Short (All)",
        "Nonreportable Positions-Long (All)",
        "Nonreportable Positions-Short (All)",
    ])
    # the crop-year duplicates carry deliberately different numbers, so a pick
    # that reaches them instead of (All) shows up as wrong values, not just as
    # a different column name
    for suffix in ("Old", "Other"):
        for measure in ("Open Interest", "Noncommercial Positions-Long",
                        "Noncommercial Positions-Short", "Commercial Positions-Long",
                        "Commercial Positions-Short", "Nonreportable Positions-Long",
                        "Nonreportable Positions-Short"):
            df[f"{measure} ({suffix})"] = 7
    df["Change in Open Interest (All)"] = 11
    df["% of Open Interest (OI) (All)"] = 13
    return df


GOLD = "GOLD - COMMODITY EXCHANGE INC."
CONTRACTS = {"XAU": [GOLD]}


def test_cot_release_is_the_friday_after_the_tuesday_report() -> None:
    """The three-day gap that makes COT the reason this layer exists."""
    frame = _cot_frame([(GOLD, "200107", "2020-01-07", 500000, 300, 100, 150, 400)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)

    assert event.event_ts_utc == datetime(2020, 1, 7, tzinfo=UTC)      # Tuesday
    assert event.release_ts_utc == datetime(2020, 1, 10, 20, 30, tzinfo=UTC)  # Fri 15:30 ET
    assert (event.release_ts_utc - event.event_ts_utc).days == 3


def test_cot_commercial_columns_are_not_read_as_noncommercial() -> None:
    """'commercial' is a substring of 'noncommercial'. Reading the wrong pair
    inverts the signal, because the two series move opposite ways."""
    frame = _cot_frame([(GOLD, "200107", "2020-01-07", 500000, 300, 100, 150, 400)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)

    assert event.payload["noncomm_net"] == 200.0   # 300 - 100
    assert event.payload["comm_net"] == -250.0     # 150 - 400
    assert event.payload["open_interest"] == 500000


def test_cot_exact_match_excludes_micro_contracts() -> None:
    """REGRESSION: a substring match on "GOLD" also catches "MICRO GOLD", a
    genuinely different instrument. Both would be stamped with the configured
    name, collide on the dedup key, and one would silently overwrite the other."""
    frame = _cot_frame([
        (GOLD, "200107", "2020-01-07", 500000, 300, 100, 150, 400),
        ("MICRO GOLD - COMMODITY EXCHANGE INC.", "200107", "2020-01-07", 9, 9, 9, 9, 9),
    ])
    events = cot.events_from_frame(frame, CONTRACTS)
    assert len(events) == 1
    assert events[0].payload["open_interest"] == 500000


def test_cot_tolerates_trailing_whitespace_in_market_names() -> None:
    """REGRESSION: the CFTC's 2014 annual file pads market names with a trailing
    space. Unstripped, exact matching drops that entire year and the gap reads
    as missing history rather than a formatting quirk."""
    frame = _cot_frame([(GOLD + " ", "140107", "2014-01-07", 1, 2, 1, 1, 2)])
    assert len(cot.events_from_frame(frame, CONTRACTS)) == 1


def test_cot_accepts_several_names_for_one_scope() -> None:
    """A renamed contract lists both names — NYMEX light sweet crude really did
    become WTI-PHYSICAL in early 2022, and without the alias the series stops."""
    old = "CRUDE OIL, LIGHT SWEET - NEW YORK MERCANTILE EXCHANGE"
    new = "WTI-PHYSICAL - NEW YORK MERCANTILE EXCHANGE"
    frame = _cot_frame([
        (old, "220104", "2022-01-04", 1, 2, 1, 1, 2),
        (new, "230103", "2023-01-03", 1, 2, 1, 1, 2),
    ])
    events = cot.events_from_frame(frame, {"WTI": [old, new]})
    assert len(events) == 2
    assert {e.key for e in events} == {old, new}  # each keeps its REAL market name


def test_cot_warns_and_skips_when_nothing_matches(caplog) -> None:
    frame = _cot_frame([("SOMETHING ELSE", "200107", "2020-01-07", 1, 2, 1, 1, 2)])
    assert cot.events_from_frame(frame, CONTRACTS) == []
    assert "config/macro.yaml" in caplog.text


def test_cot_ignores_the_yymmdd_date_column() -> None:
    """Parsing 'YYMMDD' as a date yields 1970 for every row, which would put
    every release half a century early without raising anything."""
    frame = _cot_frame([(GOLD, "200107", "2020-01-07", 1, 2, 1, 1, 2)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)
    assert event.event_ts_utc.year == 2020


# --- COT: the third trader category and the identity that ties the three ------

def test_nonreportable_is_read_from_the_file_when_present() -> None:
    #                                      OI    ncL  ncS  spr   cL   cS  nrL  nrS
    frame = _full_cot_frame([(GOLD, "200107", "2020-01-07",
                              1000, 300, 100, 50, 150, 400, 120, 70)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)
    p = event.payload

    assert (p["nonrept_long"], p["nonrept_short"]) == (120.0, 70.0)
    assert p["nonrept_net"] == 50.0
    assert p["nonrept_derived"] is False
    # and the three legs close the book: 200 + (-250) + 50 == 0
    assert p["noncomm_net"] + p["comm_net"] + p["nonrept_net"] == 0.0


def test_nonreportable_is_derived_when_the_file_omits_it() -> None:
    """The identity determines the third leg exactly, so a file without the
    columns still yields a usable small-trader series — flagged as derived,
    because arithmetic cannot corroborate the two legs it came from."""
    frame = _cot_frame([(GOLD, "200107", "2020-01-07", 500000, 300, 100, 150, 400)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)
    p = event.payload

    assert p["nonrept_net"] == 50.0            # -(200 + -250)
    assert p["nonrept_derived"] is True
    assert (p["nonrept_long"], p["nonrept_short"]) == (None, None)
    assert p["noncomm_net"] + p["comm_net"] + p["nonrept_net"] == 0.0


def test_crop_year_columns_are_not_read_as_the_whole_market() -> None:
    """REGRESSION: every measure exists three times — (All), (Old), (Other).
    (Old)/(Other) split the market by crop year and are genuinely different
    series. A fragment match returns whichever the file lists first, which is
    (All) only by column order."""
    frame = _full_cot_frame([(GOLD, "200107", "2020-01-07",
                              1000, 300, 100, 50, 150, 400, 120, 70)])
    (event,) = cot.events_from_frame(frame, CONTRACTS)
    p = event.payload

    assert p["noncomm_long"] == 300.0    # not the 7 stamped on (Old)/(Other)
    assert p["nonrept_long"] == 120.0
    # 'Change in Open Interest' and '% of Open Interest' also contain the phrase
    assert p["open_interest"] == 1000.0


def test_zero_sum_violation_raises() -> None:
    """A mis-picked column breaks the identity on essentially every row. That is
    the only symptom — the numbers themselves stay plausible and correctly
    dated — so the check has to be the thing that refuses the import."""
    # nonreportable inconsistent with the other two legs by 5,000 contracts
    frame = _full_cot_frame([(GOLD, "200107", "2020-01-07",
                              1000, 300, 100, 50, 150, 400, 5000, 0)])
    with pytest.raises(ValueError, match="zero-sum identity failed"):
        cot.events_from_frame(frame, CONTRACTS)


def test_zero_sum_tolerates_the_sources_own_rounding(caplog) -> None:
    """CFTC rounds each leg independently, so real rows miss zero by 1-2
    contracts. Raising on those would reject every genuine import."""
    # 28 weekly reports. They have to be real TUESDAYS: release_utc refuses any
    # other weekday, because a report dated mid-week means the as-of column is
    # being misread and every release instant in the series is then wrong.
    tuesdays = [date(2020, 1, 7) + timedelta(weeks=w) for w in range(28)]
    rows = [(GOLD, d.strftime("%y%m%d"), d.isoformat(), 1000, 300, 100, 50, 150, 400, 52, 0)
            for d in tuesdays]  # net sum off by exactly 2
    events = cot.events_from_frame(_full_cot_frame(rows), CONTRACTS)
    assert len(events) == 28
    assert "zero-sum" not in caplog.text  # within tolerance: not even a warning
