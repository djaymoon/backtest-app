"""Hand-marked fixture format and `load_fixture()`.

The point of a fixture is to be CAPABLE OF FAILING. A fixture whose marks are
trivially satisfiable is not a guard — that exact failure shape is in the
register five times — so the round-trip test below deliberately disagrees with a
stub verdict and asserts the disagreement surfaces.
"""

import json

import pandas as pd
import pytest

import subprocess
import warnings

import btlab.data.fixtures as fixtures_mod
from btlab.data.fixtures import (
    BiasDayMark,
    FixtureError,
    definitions_history,
    definitions_sha,
    list_fixtures,
    load_fixture,
)

# The newest committed version of docs/definitions.md, read from git rather than
# pinned, so ordinary fixture tests do not start warning "marked against an
# older version" every time the definitions are legitimately amended.
_HISTORY = definitions_history()
SHA = _HISTORY[0]
# The 77-line format-spec stub from the initial commit: a REAL historical
# version, and exactly what the old definitions_sha() stamped for five weeks.
STUB_SHA = _HISTORY[-1]


def _bars(n=12, start="2019-03-04"):
    days = pd.bdate_range(start, periods=n)
    base = 1.13 + pd.Series(range(n)) / 1000
    return pd.DataFrame({
        # labels are Sun-Thu on a session-anchored store; session_date is the
        # trading day, and the two deliberately disagree by one calendar day.
        "time": days - pd.Timedelta(days=1) + pd.Timedelta(hours=22),
        "open": base.values,
        "high": (base + 0.004).values,
        "low": (base - 0.003).values,
        "close": (base + 0.001).values,
        "tick_volume": [0] * n,
        "real_volume": [1.0] * n,
        "spread": [3] * n,
        "session_date": days,
    })


def _mark(bar_index=5, bias="long", **over):
    bars = _bars()
    m = {
        "kind": "bias_day",
        "session_date": str(bars["session_date"].iloc[bar_index].date()),
        "bar_index": bar_index,
        "bias": bias,
        "candles": {"C1": bar_index - 2, "C2": bar_index - 1, "C3": bar_index},
        "draw_target": {"price": 1.1402, "from_candle": "C2", "extreme": "high"},
        "invalidation": {"primary": 1.1288},
        "day3": {"state": "survived", "bar_index": None, "price": None},
        "day4": {"state": "invalidated", "bar_index": bar_index + 4, "price": 1.1288},
        "reason": "C2 outside bar, C3 inside it: sandwich, so the umbrella reading loses.",
    }
    m.update(over)
    return m


def _meta(set_name="blind", **over):
    meta = {
        "instrument": "EURUSD",
        "timeframe": "D1NY",
        "split": "train",
        "source_store_sha256": "a" * 64,
        "source_import_date": "2026-08-08",
        "marked_at": "2026-08-18",
        "marked_by": "ayman",
        "definitions_sha": SHA,
    }
    if set_name == "worked_examples":
        meta |= {"split": "validation", "burned_region": True,
                 "source": "video: PCR walkthrough, 19 Nov 2024 - 3 Jan 2025"}
    meta.update(over)
    return meta


def write_fixture(sandbox, identifier="blind/wk-2019-03", *, marks=None, meta=None,
                  bars=None, marks_raw=None):
    set_name, name = identifier.split("/")
    path = sandbox / "fixtures" / set_name / name
    path.mkdir(parents=True, exist_ok=True)
    (bars if bars is not None else _bars()).to_parquet(path / "bars.parquet", index=False)
    body = marks_raw if marks_raw is not None else json.dumps(
        marks if marks is not None else [_mark()])
    (path / "marks.json").write_text(body, encoding="utf-8")
    (path / "meta.json").write_text(json.dumps(meta if meta is not None else _meta(set_name)))
    return path


class TestRoundTrip:
    def test_loads_bars_marks_and_meta(self, sandbox):
        write_fixture(sandbox)
        fx = load_fixture("blind/wk-2019-03")
        assert fx.identifier == "blind/wk-2019-03"
        assert fx.set_name == "blind"
        assert len(fx.bars) == 12
        assert len(fx.marks) == 1

        m = fx.marks[0]
        assert isinstance(m, BiasDayMark)
        assert m.bias == "long"
        assert m.candles == {"C1": 3, "C2": 4, "C3": 5}
        assert m.draw_target["price"] == 1.1402
        assert m.invalidation == {"primary": 1.1288}
        assert m.day3["state"] == "survived"
        assert m.day4["state"] == "invalidated" and m.day4["bar_index"] == 9
        assert m.reason
        assert fx.meta["definitions_sha"] == SHA
        assert fx.marks_of("bias_day") == fx.marks
        assert fx.marks_of("order_block") == []

    def test_the_two_sets_stay_addressable_separately(self, sandbox):
        write_fixture(sandbox, "blind/a")
        write_fixture(sandbox, "worked_examples/b")
        assert list_fixtures("blind") == ["blind/a"]
        assert list_fixtures("worked_examples") == ["worked_examples/b"]
        assert list_fixtures() == ["blind/a", "worked_examples/b"]

    def test_a_bare_name_is_refused(self, sandbox):
        write_fixture(sandbox, "blind/a")
        with pytest.raises(FixtureError, match="<set>/<name>"):
            load_fixture("a")



class TestItCanActuallyFail:
    """A fixture that cannot disagree with an implementation is not a guard."""

    @staticmethod
    def _compare(marks, verdicts):
        """Deliberately local to this test, not shipped: task 4 is the format
        and the loader; the real conformance harness ships with Layer 1."""
        return [
            {"session_date": m.session_date.date(), "marked": m.bias, "computed": v}
            for m, v in zip(marks, verdicts) if m.bias != v
        ]

    def test_agreement_reports_nothing(self, sandbox):
        write_fixture(sandbox, marks=[_mark(bias="long"), _mark(bar_index=7, bias="short")])
        fx = load_fixture("blind/wk-2019-03")
        assert self._compare(fx.marks, ["long", "short"]) == []

    def test_a_disagreeing_stub_verdict_is_surfaced(self, sandbox):
        write_fixture(sandbox, marks=[_mark(bias="long"), _mark(bar_index=7, bias="short")])
        fx = load_fixture("blind/wk-2019-03")
        diff = self._compare(fx.marks, ["long", "none"])
        assert len(diff) == 1
        assert diff[0]["marked"] == "short" and diff[0]["computed"] == "none"


class TestRaises:
    def test_missing_directory(self, sandbox):
        with pytest.raises(FixtureError, match="not found"):
            load_fixture("blind/absent")

    def test_unknown_set(self, sandbox):
        with pytest.raises(FixtureError, match="unknown fixture set"):
            load_fixture("hunches/a")

    def test_malformed_marks_json(self, sandbox):
        write_fixture(sandbox, marks_raw="{not json")
        with pytest.raises(FixtureError, match="not valid json"):
            load_fixture("blind/wk-2019-03")

    def test_marks_json_must_be_a_list(self, sandbox):
        write_fixture(sandbox, marks_raw=json.dumps({"kind": "bias_day"}))
        with pytest.raises(FixtureError, match="must be a LIST"):
            load_fixture("blind/wk-2019-03")

    def test_unknown_mark_kind(self, sandbox):
        write_fixture(sandbox, marks=[{"kind": "order_block", "top": 1.0}])
        with pytest.raises(FixtureError, match="unknown mark kind 'order_block'"):
            load_fixture("blind/wk-2019-03")

    def test_mark_without_a_kind_discriminator(self, sandbox):
        write_fixture(sandbox, marks=[{"bias": "long"}])
        with pytest.raises(FixtureError, match="no 'kind' discriminator"):
            load_fixture("blind/wk-2019-03")

    @pytest.mark.parametrize("missing", [
        "instrument", "timeframe", "split", "source_store_sha256",
        "source_import_date", "marked_at", "marked_by", "definitions_sha",
    ])
    def test_every_required_meta_field_is_required(self, sandbox, missing):
        meta = _meta()
        del meta[missing]
        write_fixture(sandbox, meta=meta)
        with pytest.raises(FixtureError, match=missing):
            load_fixture("blind/wk-2019-03")

    def test_definitions_sha_must_look_like_a_git_sha(self, sandbox):
        write_fixture(sandbox, meta=_meta(definitions_sha="not-committed-yet"))
        with pytest.raises(FixtureError, match="not a git object sha"):
            load_fixture("blind/wk-2019-03")

    def test_missing_bars_parquet(self, sandbox):
        path = write_fixture(sandbox)
        (path / "bars.parquet").unlink()
        with pytest.raises(FixtureError, match="Fixtures COPY their bars"):
            load_fixture("blind/wk-2019-03")

    @pytest.mark.parametrize("bad,match", [
        ({"bias": "sideways"}, "bias must be one of"),
        ({"candles": {"C1": 1, "C2": 2}}, "missing \\['C3'\\]"),
        ({"draw_target": {"price": 1.1, "extreme": "high"}}, "draw_target is missing"),
        ({"draw_target": {"price": 1.1, "from_candle": "C9", "extreme": "high"}},
         "not one of the marked candle roles"),
        ({"invalidation": {}}, "non-empty mapping"),
        ({"day3": {"state": "maybe"}}, "day3.state must be one of"),
        ({"day4": {"state": "invalidated", "bar_index": None, "price": None}},
         "day4 is invalidated"),
        ({"reason": "   "}, "reason is empty"),
    ])
    def test_bias_day_field_validation(self, sandbox, bad, match):
        write_fixture(sandbox, marks=[_mark(**bad)])
        with pytest.raises(FixtureError, match=match):
            load_fixture("blind/wk-2019-03")

    def test_a_bar_index_outside_the_copied_slice(self, sandbox):
        write_fixture(sandbox, marks=[_mark(bar_index=5, day4={
            "state": "invalidated", "bar_index": 99, "price": 1.1})])
        with pytest.raises(FixtureError, match="outside the 12 copied bars"):
            load_fixture("blind/wk-2019-03")

    def test_session_date_and_bar_index_must_agree(self, sandbox):
        """On a session-anchored store the label is the bin OPEN (Sunday for
        Monday's session), so a date read off a chart and an index read off the
        frame disagree exactly when one was transcribed wrong."""
        write_fixture(sandbox, marks=[_mark(session_date="2019-03-12", bar_index=5)])
        with pytest.raises(FixtureError, match="transcribed wrong"):
            load_fixture("blind/wk-2019-03")


class TestWorkedExamplesBudget:
    def test_burned_region_is_required(self, sandbox):
        meta = _meta("worked_examples")
        del meta["burned_region"]
        write_fixture(sandbox, "worked_examples/hermes-nov24", meta=meta)
        with pytest.raises(FixtureError, match="burned_region"):
            load_fixture("worked_examples/hermes-nov24")

    def test_burned_region_must_be_true_not_merely_present(self, sandbox):
        write_fixture(sandbox, "worked_examples/hermes-nov24",
                      meta=_meta("worked_examples", burned_region=False))
        with pytest.raises(FixtureError, match="one-shot budget"):
            load_fixture("worked_examples/hermes-nov24")

    def test_source_is_required(self, sandbox):
        meta = _meta("worked_examples")
        del meta["source"]
        write_fixture(sandbox, "worked_examples/hermes-nov24", meta=meta)
        with pytest.raises(FixtureError, match="source"):
            load_fixture("worked_examples/hermes-nov24")

    def test_blind_does_not_require_burned_region(self, sandbox):
        write_fixture(sandbox, "blind/wk-2019-03")
        assert load_fixture("blind/wk-2019-03").meta.get("burned_region") is None

    def test_a_valid_worked_example_loads(self, sandbox):
        write_fixture(sandbox, "worked_examples/hermes-nov24", meta=_meta("worked_examples"))
        fx = load_fixture("worked_examples/hermes-nov24")
        assert fx.meta["burned_region"] is True
        assert "video" in fx.meta["source"]
        assert fx.meta["split"] == "validation"


class TestSourceDrift:
    def _store(self, sandbox, sha):
        d = sandbox / "store" / "EURUSD"
        d.mkdir(parents=True, exist_ok=True)
        _bars().to_parquet(d / "D1NY.parquet", index=False)
        (d / "D1NY.meta.json").write_text(json.dumps({"source_m1_sha256": sha}))

    def test_warns_but_still_loads_when_the_store_has_moved(self, sandbox):
        write_fixture(sandbox, meta=_meta(source_store_sha256="b" * 64))
        self._store(sandbox, "c" * 64)
        with pytest.warns(UserWarning, match="store has moved underneath it"):
            fx = load_fixture("blind/wk-2019-03")
        assert len(fx.bars) == 12      # the frozen copy is still what it was

    def test_quiet_when_the_store_still_matches(self, sandbox):
        write_fixture(sandbox, meta=_meta(source_store_sha256="c" * 64))
        self._store(sandbox, "c" * 64)
        import warnings as _w

        with _w.catch_warnings():
            _w.simplefilter("error")
            load_fixture("blind/wk-2019-03")


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    """A throwaway repository with one committed docs/definitions.md."""
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "definitions.md").write_text("# stub\n")
    _git(tmp_path, "add", "docs/definitions.md")
    _git(tmp_path, "commit", "-q", "-m", "stub")
    return tmp_path


class TestDefinitionsShaRefusesUncommittedText:
    """The stamp must name the text the mark is actually made against.

    The old version returned HEAD's blob unconditionally, so a committed-but-
    modified file stamped the OLD text. The old test only checked the shape of
    the answer (`"" or 40 chars`) and passed against exactly that bug; these
    check its value.
    """

    def test_a_clean_committed_file_gives_its_blob(self, repo):
        blob = subprocess.run(["git", "hash-object", "docs/definitions.md"], cwd=repo,
                              capture_output=True, text=True, check=True).stdout.strip()
        assert definitions_sha(root=repo) == blob

    def test_a_modified_file_is_refused_not_stamped_with_the_old_blob(self, repo):
        (repo / "docs" / "definitions.md").write_text("# six terms\n")
        assert definitions_sha(root=repo) == ""

    def test_a_staged_but_uncommitted_change_is_refused(self, repo):
        (repo / "docs" / "definitions.md").write_text("# six terms\n")
        _git(repo, "add", "docs/definitions.md")
        assert definitions_sha(root=repo) == ""

    def test_an_untracked_file_is_refused(self, tmp_path):
        _git(tmp_path, "init", "-q")
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "definitions.md").write_text("# never committed\n")
        assert definitions_sha(root=tmp_path) == ""

    def test_no_repository_is_refused(self, tmp_path):
        assert definitions_sha(root=tmp_path) == ""

    def test_history_lists_every_committed_version_newest_first(self, repo):
        first = definitions_history(root=repo)
        (repo / "docs" / "definitions.md").write_text("# six terms\n")
        _git(repo, "commit", "-q", "-am", "terms")
        assert definitions_history(root=repo)[1:] == first
        assert len(definitions_history(root=repo)) == 2


class TestDefinitionsShaIsResolvedAgainstHistory:
    """A well-formed sha is not evidence unless it names a committed version."""

    def test_a_sha_that_was_never_a_version_of_the_file_is_refused(self, sandbox):
        write_fixture(sandbox, meta=_meta(definitions_sha="a" * 40))
        with pytest.raises(FixtureError, match="not any version of docs/definitions.md"):
            load_fixture("blind/wk-2019-03")

    def test_the_current_version_loads_silently(self, sandbox):
        write_fixture(sandbox)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            load_fixture("blind/wk-2019-03")

    def test_an_older_version_loads_but_says_so(self, sandbox):
        write_fixture(sandbox, meta=_meta(definitions_sha=STUB_SHA))
        with pytest.warns(UserWarning, match="older version"):
            load_fixture("blind/wk-2019-03")

    def test_an_abbreviated_sha_resolves(self, sandbox):
        write_fixture(sandbox, meta=_meta(definitions_sha=SHA[:12]))
        load_fixture("blind/wk-2019-03")

    def test_git_unavailable_warns_rather_than_passing_silently(self, sandbox, monkeypatch):
        monkeypatch.setattr(fixtures_mod, "definitions_history", lambda root=None: None)
        write_fixture(sandbox)
        with pytest.warns(UserWarning, match="could not be verified"):
            load_fixture("blind/wk-2019-03")
