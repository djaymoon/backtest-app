"""Reading positioning out of the macro store.

Named for what it returns rather than for its source, and deliberately NOT
`cot.py`: `btlab/macro/providers/cot.py` already owns that name, and the two do
opposite jobs — the provider turns a CFTC file into canonical rows at import
time, this turns canonical rows back into positioning at read time.

The store keeps COT as canonical macro rows like everything else, with the
source-specific numbers packed into `payload` as a json string. That is right
for storage — one schema, every source — and useless for analysis, so this is
the one place that unpacks it.

It lives in `btlab/macro/` rather than in the dashboard because BOTH sides need
it. It began as `dashboard/common.py: cot_df()`, which meant the read-only
viewer could read positioning and the engine could not: a strategy would have
had to re-implement the unpacking, the scope-keyed diffing and the rename
handling, and the second implementation is the one that quietly disagrees.

LOAD TIME, NOT BAR TIME
These functions parse json per row. Call them ONCE on the frame `load_macro()`
returns and index the result; never call them inside `on_bar`. The engine loop
reads a strategy's context every bar, and this layer has already paid twice for
forgetting that (`Broker.closed_equity`, `MacroFeed.released` — see the scaling
notes in CLAUDE.md). A weekly series has ~650 rows; there is no reason to touch
it more than once per run.

A NOTE ON DIFFING A SPLIT
`with_deltas` computes a change against the previous row IN THE FRAME IT IS
GIVEN. The dashboard hands it the whole store, so every delta is real. A
backtest hands it a frame already truncated at a split boundary by
`load_macro()`, so the first row's delta is NaN — even though that prior week
was genuinely public before the split began. That is a warm-up question (how
much history does a regime need before its first verdict?), not a defect, and
it is deliberately left to the caller: silently reaching outside the split to
fill it in is exactly what invariant 1 forbids.
"""

from __future__ import annotations

import json

import pandas as pd

# The numeric fields providers/cot.py packs into `payload`. Long/short/net for
# each of the three trader categories, plus open interest.
#
# The third category — nonreportable, the small traders — is here because it is
# the residual that closes the book: noncomm + comm + nonrept == 0, so without
# it "commercials are net short" has no denominator. NaN on rows imported
# before the field existed; re-run the macro importer to backfill.
COT_FIELDS = ("noncomm_long", "noncomm_short", "noncomm_net",
              "comm_long", "comm_short", "comm_net",
              "nonrept_long", "nonrept_short", "nonrept_net",
              "open_interest")


def parse_payload(value) -> dict:
    """One payload json string as a dict, never raising."""
    try:
        loaded = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def expand_payload(cot: pd.DataFrame) -> pd.DataFrame:
    """Add one numeric column per COT_FIELD, read out of `payload`.

    Returns a copy; the input frame is left alone. Rows whose payload lacks a
    field get NaN rather than zero — a missing position is not a flat one.
    """
    out = cot.copy()
    payloads = [parse_payload(v) for v in out["payload"]]
    for name in COT_FIELDS:
        out[name] = pd.to_numeric([p.get(name) for p in payloads], errors="coerce")
    return out


def with_deltas(cot: pd.DataFrame) -> pd.DataFrame:
    """Expand the payload and add WEEK-OVER-WEEK CHANGE for every field.

    The store holds position LEVELS, but a COT report is read as a change —
    what traders did this week — so the deltas belong next to the levels.

    SERIES IDENTITY IS THE SCOPE, NOT THE MARKET NAME. A renamed contract is one
    continuous series: NYMEX "CRUDE OIL, LIGHT SWEET" ends 2022-02-01 and
    "WTI-PHYSICAL" begins 2022-02-08, which is exactly how config/macro.yaml
    declares it (one scope, several historical names). Grouping by `key` instead
    would drop the change across the rename week and start the new name's series
    from nothing — a fabricated jump to zero in the middle of twelve years of
    positioning.

    `step_days` is kept alongside so a caller can tell a legitimately shifted
    week from a missing one: a holiday moves a report by a day (6- and 8-day
    steps are normal), but a genuinely absent report shows up as an ordinary
    weekly change that is really two weeks of activity.

    Ordered by `event_time` — the week each report DESCRIBES — because that is
    what makes consecutive rows adjacent weeks. Release order gives the same
    sequence in normal operation, but a shutdown backlog publishes several
    reports days apart, and diffing in that order would compare weeks that are
    adjacent on the tape rather than in the data.
    """
    out = expand_payload(cot)
    if out.empty:
        for name in COT_FIELDS:
            out[f"d_{name}"] = pd.Series(dtype="float64")
        out["step_days"] = pd.Series(dtype="float64")
        return out

    out = out.sort_values(["scope", "event_time"])
    by_scope = out.groupby("scope", sort=False)
    for name in COT_FIELDS:
        out[f"d_{name}"] = by_scope[name].diff()
    out["step_days"] = by_scope["event_time"].diff().dt.days
    return out


def empty_frame(columns) -> pd.DataFrame:
    """A correctly-shaped zero-row result, so "no positioning" behaves like
    positioning for any caller building a table out of it."""
    return pd.DataFrame(columns=[*columns, *COT_FIELDS,
                                 *(f"d_{f}" for f in COT_FIELDS), "step_days"])


__all__ = ["COT_FIELDS", "parse_payload", "expand_payload", "with_deltas", "empty_frame"]
