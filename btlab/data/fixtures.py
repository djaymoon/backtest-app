"""Hand-marked fixtures: the record of a commitment made BEFORE seeing output.

Blind hand-marked fixtures are the only hard guardrail against re-reading an
ambiguous rule until the numbers improve. Re-marking to fit results is worse
than overfitting parameters because it is invisible — nothing in a repository
distinguishes "I applied the definition" from "I applied the definition, saw the
score, and adjusted". A fixture makes the distinction physical.

Three properties carry that, and each is enforced here rather than remembered:

**The bars are COPIED, not referenced.** A fixture that addressed the store by
date range would change meaning silently on the next import — the same
representation-too-coarse shape as the defects already in the register. The
slice is copied into `bars.parquet`, and the source store's sha256 is recorded
beside it so a later divergence is still *detectable* without being *destructive*.

**The definitions' git sha is recorded at marking time.** "I marked this before
I saw results" is a claim; a committed sha is evidence. It is the single field
this whole mechanism exists for.

**The two sets are never merged.** They answer different questions:

- `blind/`          — days chosen and marked from the written definition alone,
                      never having seen them marked by anyone. Proves the rule
                      is mechanical. TRAIN split only.
- `worked_examples/` — days the source marked, with the source's verdicts.
                      Ground truth: if the written rule cannot reproduce the
                      source's own examples, the rule is wrong however clean the
                      methodology is. These dates are whatever the source used,
                      and they fall in VALIDATION. That is forced, not chosen.

Collapsing them destroys the second question, so the loader keeps them
addressable separately and refuses a bare name. Every `worked_examples` fixture
is a recorded withdrawal from validation's one-shot budget, so its `meta.json`
must carry `burned_region: true` — an unrecorded withdrawal is how a one-shot
budget silently reaches zero.

This module deliberately does NOT compare a fixture against a detector. That
harness belongs with the layer being tested; this is format, loader and guards.
"""

import json
import re
import subprocess
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from btlab.paths import FIXTURES_DIR, PROJECT_ROOT

BLIND = "blind"
WORKED_EXAMPLES = "worked_examples"
FIXTURE_SETS = (BLIND, WORKED_EXAMPLES)

BARS_FILE = "bars.parquet"
MARKS_FILE = "marks.json"
META_FILE = "meta.json"

# Present in every fixture, whichever set it belongs to. No silent defaults:
# a fixture that loads with half its metadata absent is not a guard.
REQUIRED_META = (
    "instrument",
    "timeframe",
    "split",
    "source_store_sha256",
    "source_import_date",
    "marked_at",
    "marked_by",
    "definitions_sha",
)

# worked_examples spend validation's one-shot budget, so they must say so.
REQUIRED_META_WORKED_EXAMPLES = ("burned_region", "source")

_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_BIAS = ("long", "short", "none")
_STATES = ("survived", "invalidated")


class FixtureError(Exception):
    """A fixture is malformed, incomplete, or addressed wrongly."""


# --- mark records ------------------------------------------------------------

@dataclass(frozen=True)
class BiasDayMark:
    """One marked bias day.

    `reason` is not decoration. When code disagrees with a mark it is the only
    way to tell "past-me misapplied the rule" from "the rule is ambiguous", and
    that distinction is the interpretation log's input — so it is required and
    may not be blank.
    """

    kind: str
    session_date: pd.Timestamp
    bar_index: int
    bias: str                          # long | short | none
    candles: dict                      # {"C1": idx, "C2": idx, "C3": idx}
    draw_target: dict                  # {"price", "from_candle", "extreme"}
    invalidation: dict                 # {name: price}
    day3: dict                         # {"state", "bar_index", "price"}
    day4: dict
    reason: str
    extra: dict = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: dict, where: str) -> "BiasDayMark":
        def need(key):
            if key not in raw:
                raise FixtureError(f"{where}: bias_day mark is missing {key!r}")
            return raw[key]

        bias = need("bias")
        if bias not in _BIAS:
            raise FixtureError(f"{where}: bias must be one of {_BIAS}, got {bias!r}")

        candles = need("candles")
        missing = {"C1", "C2", "C3"} - set(candles)
        if missing:
            raise FixtureError(
                f"{where}: candles must name C1, C2 and C3 (the roles that produced the "
                f"verdict); missing {sorted(missing)}"
            )

        draw = need("draw_target")
        for key in ("price", "from_candle", "extreme"):
            if key not in draw:
                raise FixtureError(f"{where}: draw_target is missing {key!r}")
        if draw["from_candle"] not in candles:
            raise FixtureError(
                f"{where}: draw_target.from_candle is {draw['from_candle']!r}, which is "
                f"not one of the marked candle roles {sorted(candles)}"
            )

        invalidation = need("invalidation")
        if not isinstance(invalidation, dict) or not invalidation:
            raise FixtureError(
                f"{where}: invalidation must be a non-empty mapping of name -> explicit "
                "price. A level recorded as a description rather than a number cannot be "
                "compared against anything."
            )

        days = {}
        for day in ("day3", "day4"):
            d = need(day)
            state = d.get("state")
            if state not in _STATES:
                raise FixtureError(f"{where}: {day}.state must be one of {_STATES}, got {state!r}")
            if state == "invalidated":
                for key in ("bar_index", "price"):
                    if d.get(key) is None:
                        raise FixtureError(
                            f"{where}: {day} is invalidated, so {key!r} is required — "
                            "'it broke' without where is not checkable"
                        )
            days[day] = d

        reason = str(need("reason")).strip()
        if not reason:
            raise FixtureError(
                f"{where}: reason is empty. It is what separates 'I misapplied the rule' "
                "from 'the rule is ambiguous' when the code disagrees, so it is required "
                "on every mark including the obvious ones."
            )

        known = {"kind", "session_date", "bar_index", "bias", "candles", "draw_target",
                 "invalidation", "day3", "day4", "reason"}
        return cls(
            kind="bias_day",
            session_date=pd.Timestamp(need("session_date")),
            bar_index=int(need("bar_index")),
            bias=bias,
            candles=dict(candles),
            draw_target=dict(draw),
            invalidation=dict(invalidation),
            day3=days["day3"],
            day4=days["day4"],
            reason=reason,
            extra={k: v for k, v in raw.items() if k not in known},
        )


# Layer 2 adds order blocks, FVGs, MSS and breakers. The discriminator and the
# unknown-kind error exist now so that adding one is a registry entry rather
# than a format change; their FIELDS are deliberately not designed yet.
MARK_KINDS = {"bias_day": BiasDayMark}


@dataclass(frozen=True)
class Fixture:
    name: str
    set_name: str
    path: Path
    bars: pd.DataFrame
    marks: list
    meta: dict

    @property
    def identifier(self) -> str:
        return f"{self.set_name}/{self.name}"

    def marks_of(self, kind: str) -> list:
        return [m for m in self.marks if m.kind == kind]


# --- loading -----------------------------------------------------------------

def _split_identifier(identifier: str) -> tuple[str, str]:
    parts = str(identifier).strip().strip("/").split("/")
    if len(parts) != 2 or not all(parts):
        raise FixtureError(
            f"fixture identifier must be '<set>/<name>', got {identifier!r}. The set is "
            f"required, never inferred: {BLIND!r} and {WORKED_EXAMPLES!r} answer different "
            "questions and a bare name would let them be read as one pool."
        )
    set_name, name = parts
    if set_name not in FIXTURE_SETS:
        raise FixtureError(f"unknown fixture set {set_name!r}; known: {list(FIXTURE_SETS)}")
    return set_name, name


def fixture_path(identifier: str) -> Path:
    set_name, name = _split_identifier(identifier)
    return FIXTURES_DIR / set_name / name


def list_fixtures(set_name: str | None = None) -> list[str]:
    """Identifiers of every fixture on disk, sorted. Sets stay separate."""
    sets = FIXTURE_SETS if set_name is None else (set_name,)
    for s in sets:
        if s not in FIXTURE_SETS:
            raise FixtureError(f"unknown fixture set {s!r}; known: {list(FIXTURE_SETS)}")
    out = []
    for s in sets:
        root = FIXTURES_DIR / s
        if not root.is_dir():
            continue
        out += [f"{s}/{d.name}" for d in sorted(root.iterdir())
                if d.is_dir() and (d / META_FILE).exists()]
    return out


def _load_meta(path: Path, set_name: str, identifier: str) -> dict:
    meta_path = path / META_FILE
    if not meta_path.exists():
        raise FixtureError(f"fixture {identifier!r}: no {META_FILE} at {meta_path}")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise FixtureError(f"fixture {identifier!r}: {META_FILE} is not valid json — {exc}")
    if not isinstance(meta, dict):
        raise FixtureError(f"fixture {identifier!r}: {META_FILE} must be a json object")

    required = list(REQUIRED_META)
    if set_name == WORKED_EXAMPLES:
        required += list(REQUIRED_META_WORKED_EXAMPLES)
    missing = [k for k in required if meta.get(k) in (None, "")]
    if missing:
        raise FixtureError(
            f"fixture {identifier!r}: {META_FILE} is missing {missing}. No silent defaults — "
            "a fixture that loads with half its metadata absent is not a guard."
        )

    if not _SHA_RE.match(str(meta["definitions_sha"])):
        raise FixtureError(
            f"fixture {identifier!r}: definitions_sha is {meta['definitions_sha']!r}, which "
            "is not a git object sha. This field is the evidence that the mark predates "
            "any result, so it must point at a COMMITTED version of docs/definitions.md."
        )
    _check_definitions_sha(str(meta["definitions_sha"]), identifier)

    if set_name == WORKED_EXAMPLES and meta["burned_region"] is not True:
        raise FixtureError(
            f"fixture {identifier!r}: worked_examples must declare burned_region: true. "
            "Every day here is a recorded withdrawal from validation's one-shot budget; "
            "unrecorded withdrawals are how a one-shot budget silently reaches zero."
        )
    return meta


def _load_marks(path: Path, identifier: str) -> list:
    marks_path = path / MARKS_FILE
    if not marks_path.exists():
        raise FixtureError(f"fixture {identifier!r}: no {MARKS_FILE} at {marks_path}")
    try:
        raw = json.loads(marks_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise FixtureError(f"fixture {identifier!r}: {MARKS_FILE} is not valid json — {exc}")
    if not isinstance(raw, list):
        raise FixtureError(
            f"fixture {identifier!r}: {MARKS_FILE} must be a LIST of typed records, got "
            f"{type(raw).__name__}"
        )

    marks = []
    for i, record in enumerate(raw):
        where = f"fixture {identifier!r} {MARKS_FILE}[{i}]"
        if not isinstance(record, dict):
            raise FixtureError(f"{where}: each mark must be a json object")
        kind = record.get("kind")
        if kind is None:
            raise FixtureError(f"{where}: mark has no 'kind' discriminator")
        if kind not in MARK_KINDS:
            raise FixtureError(
                f"{where}: unknown mark kind {kind!r}; known: {sorted(MARK_KINDS)}. Layer 2 "
                "will add order blocks, FVGs, MSS and breakers — register the kind rather "
                "than loosening this check."
            )
        marks.append(MARK_KINDS[kind].parse(record, where))
    return marks


def _check_marks_against_bars(bars: pd.DataFrame, marks: list, identifier: str) -> None:
    """A mark that does not line up with the copied bars is a transcription slip."""
    for m in marks:
        idxs = [m.bar_index, *m.candles.values()]
        for day in (m.day3, m.day4):
            if day.get("bar_index") is not None:
                idxs.append(day["bar_index"])
        for i in idxs:
            if not (0 <= int(i) < len(bars)):
                raise FixtureError(
                    f"fixture {identifier!r}: mark on {m.session_date.date()} references bar "
                    f"index {i}, outside the {len(bars)} copied bars"
                )
        if "session_date" in bars.columns:
            actual = pd.Timestamp(bars["session_date"].iloc[m.bar_index]).normalize()
            if actual != m.session_date.normalize():
                raise FixtureError(
                    f"fixture {identifier!r}: mark says bar_index {m.bar_index} is session "
                    f"{m.session_date.date()}, but the copied bars have {actual.date()} "
                    "there. On a session-anchored store the LABEL is the bin open (Sunday "
                    "for Monday's session), so a date read off a chart and an index read "
                    "off the frame disagree exactly when one of them was transcribed wrong."
                )


def load_fixture(identifier: str) -> Fixture:
    """Load a hand-marked fixture: `load_fixture("blind/eurusd-2019-03")`.

    Raises `FixtureError` on a missing directory, malformed `marks.json`, an
    unknown mark kind, or any absent required `meta.json` field.

    WARNS, never raises, when the recorded source-store sha256 no longer matches
    the store on disk. The fixture is still valid — its bars are a frozen copy,
    which is the entire point — and the divergence is information, not damage.
    """
    set_name, name = _split_identifier(identifier)
    path = FIXTURES_DIR / set_name / name
    if not path.is_dir():
        raise FixtureError(f"fixture {identifier!r} not found at {path}")

    meta = _load_meta(path, set_name, identifier)
    marks = _load_marks(path, identifier)

    bars_path = path / BARS_FILE
    if not bars_path.exists():
        raise FixtureError(
            f"fixture {identifier!r}: no {BARS_FILE} at {bars_path}. Fixtures COPY their "
            "bars; addressing the store by date range would let a re-import change what "
            "the fixture means with nothing raising."
        )
    bars = pd.read_parquet(bars_path)
    _check_marks_against_bars(bars, marks, identifier)
    _warn_if_source_store_moved(meta, identifier)
    return Fixture(name=name, set_name=set_name, path=path, bars=bars, marks=marks, meta=meta)


def _warn_if_source_store_moved(meta: dict, identifier: str) -> None:
    from btlab.data.importer import store_path

    try:
        path = store_path(meta["instrument"], meta["timeframe"])
    except (ValueError, KeyError):
        return
    store_meta = path.with_suffix(".meta.json")
    if not store_meta.exists():
        return
    try:
        current = json.loads(store_meta.read_text()).get("source_m1_sha256") or ""
    except (ValueError, OSError):
        return
    recorded = meta.get("source_store_sha256", "")
    if current and recorded and current != recorded:
        warnings.warn(
            f"fixture {identifier!r} was marked against {meta['instrument']} "
            f"{meta['timeframe']} at source sha {recorded[:12]}…, but that store now "
            f"reports {current[:12]}…. The fixture's own bars are a frozen copy and are "
            "still valid; the store has moved underneath it.",
            stacklevel=3,
        )


DEFINITIONS_PATH = "docs/definitions.md"


def _git(args: list[str], root) -> str | None:
    """stdout of a git command, or None when git cannot answer at all."""
    try:
        out = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def definitions_sha(root=None) -> str:
    """Git blob sha of docs/definitions.md, for stamping a new fixture.

    Returns "" whenever the text a mark would be made against is not exactly a
    committed version: no repo, the file untracked, or the working copy differing
    from HEAD (modified OR staged). The caller must then refuse to mark.

    The last case is the one that bit. This used to return `HEAD:<path>` alone,
    and `docs/definitions.md` sat modified-but-uncommitted for five weeks, so it
    returned the blob of the 77-line format-spec STUB while the six reviewed terms
    lived only in the working tree. A fixture stamped then would have carried
    evidence that it was marked against an empty document.
    """
    root = root or PROJECT_ROOT
    status = _git(["status", "--porcelain", "--", DEFINITIONS_PATH], root)
    if status is None or status.strip():
        return ""
    out = _git(["rev-parse", f"HEAD:{DEFINITIONS_PATH}"], root)
    return out.strip() if out else ""


def definitions_history(root=None) -> list[str] | None:
    """Every blob docs/definitions.md has held in HEAD's history, newest first.

    None when git cannot answer. Read from `git log --raw`, whose new-side blob
    column is the file's content after each commit that touched it.
    """
    out = _git(
        ["log", "--format=", "--raw", "--no-abbrev", "HEAD", "--", DEFINITIONS_PATH],
        root or PROJECT_ROOT,
    )
    if out is None:
        return None
    blobs = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].startswith(":") and set(parts[3]) != {"0"}:
            blobs.append(parts[3])
    return blobs


def _check_definitions_sha(sha: str, identifier: str) -> None:
    """The recorded sha must be a version of docs/definitions.md that was COMMITTED.

    A regex only proves the field is shaped like a sha. Resolving it against the
    file's own history proves it names text that existed in the repository, which
    is what makes "marked against this text" checkable. What a blob cannot prove
    is WHEN the mark was made; that rests on commit order (definitions commit, then
    fixture commit, then detector code), pushed to a remote.

    Raises when git answers and the sha is not in that history. Warns when git
    cannot answer (the check did not happen, and that must not look like a
    pass), and when the sha is an OLDER version: the fixture is still valid, but
    its marks predate a change to the rules they were marked against.
    """
    history = definitions_history()
    if history is None:
        warnings.warn(
            f"fixture {identifier!r}: git is unavailable, so definitions_sha {sha[:12]}… "
            "could not be verified against the history of docs/definitions.md.",
            stacklevel=4,
        )
        return
    matches = [i for i, blob in enumerate(history) if blob.startswith(sha)]
    if not matches:
        raise FixtureError(
            f"fixture {identifier!r}: definitions_sha {sha!r} is not any version of "
            f"{DEFINITIONS_PATH} committed in HEAD's history. The mark cannot be tied "
            "to the text it claims to have been made against."
        )
    if matches[0] != 0:
        warnings.warn(
            f"fixture {identifier!r} was marked against an older version of "
            f"{DEFINITIONS_PATH} ({sha[:12]}…; current {history[0][:12]}…). The rules "
            "have changed since, and every such change should be logged in "
            "docs/interpretation_log.md with the date that prompted it.",
            stacklevel=4,
        )
