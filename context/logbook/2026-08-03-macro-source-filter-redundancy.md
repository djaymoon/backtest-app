# 2026-08-03 — Macro page: source and kind were two controls for one cut

## Headline

The Macro page offered a **Kind** filter and a **Source** filter side by side.
They partition the store identically, so the two controls made the same cut and
one of them had to go. Kind stays; source is now a computed provenance line
under COVERAGE.

## What changed

**The redundancy is real, and it is total.** Grouping the live store on both
columns gives exactly two cells:

| source | kind | rows |
|---|---|---|
| `mt5_calendar` | `calendar` | 132,283 |
| `cftc_cot` | `cot` | 4,592 |

Every row's source implies its kind and vice versa. Picking `Source =
cftc_cot` and picking `Kind = cot` returned the same 4,592 rows, which is a UI
that asks the user to make a decision that has already been made.

**Kind is the one that stays, and not arbitrarily.** The two are different
ideas even though they currently coincide:

- `kind` is **what a row is**. It is the axis a strategy declares via
  `macro_kinds`, it is recorded in `macro_spec` on the run row, and it is what
  the loader filters on. The dashboard exists to mirror what a strategy sees,
  so this is the dimension that has to be reachable.
- `source` is **which importer wrote the row** — an import-time fact with no
  counterpart anywhere in the engine. No strategy can declare it, and no run
  row records it as a dependency.

So kind keeps the filter and the events-table column, and source is demoted to
a one-line sentence under COVERAGE: *"Built from calendar ← mt5_calendar · cot
← cftc_cot."*

**That line is computed, not written down.** `_provenance(view)` groups the
in-view frame by kind and lists the sources behind each. This matters because
the redundancy is a fact about *today's* store, not a law: the moment a second
calendar feed lands (a ForexFactory export beside the MT5 one), that kind will
show two sources, the line will say so, and source will have become a
distinction worth making again. A hard-coded string would have quietly kept
claiming one provider per kind long after it stopped being true.

**Why not the reverse — keep source, drop kind?** Because that would break the
correspondence between the page and the engine. A user reading the page decides
what to put in `macro_kinds`; there is nothing to put a source into.

## Tests

**303 passing** (unchanged count of failures; one test added, none removed).
The new one asserts both halves: the provenance line renders with its computed
mapping, and no `ui.select` on the page offers `mt5_calendar` / `cftc_cot` as
options — so the filter cannot quietly come back.

## Open after this session

- Working tree still **uncommitted**, now including this change.
- Everything else from 2026-08-01 stands: price data exists only for gold; the
  `SPX`/`NDX` ↔ `US500`/`USTEC` naming convention is unsettled; the COT scoring
  layer's timeframe is undecided.
- `docs/definitions.md` and `docs/kill_criteria.md` — still empty, still yours.
