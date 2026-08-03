# 2026-08-03 — Macro audit: the forward view was reading the wrong timestamp

**Headline:** four separate silent-data-loss bugs in the macro layer, all the
same shape — a representation too coarse to hold a distinction the data
actually makes. `macro_ahead()` indexed `event_time`, blacking out Monday
evenings for a COT report that publishes Friday 20:30; `merge()` sorted with
quicksort, resolving every revision by coin flip; the calendar had no reference
period, so two figures published at the same instant collided and 94 rows died
on every import; and the `impact` filter deleted 100% of positioning at the
engine layer. Plus: the all-skips import path reported success while writing
nothing new, COT gained its third trader category with the zero-sum identity as
a parse check, and a per-bar scaling guard now stands where two quadratics have
already landed (326 tests green, was 303).

## What changed

### 1. `macro_ahead()` now asks about publication, not about the report date

This is the real one. `MacroFeed` kept two orderings — `_by_release` for
`released()` and `_by_event` for `upcoming()`/`next_release()`. For calendar
rows the two timestamps are identical, so the split was invisible, which is
exactly how it survived. COT is the source that distinguishes them: a report is
**dated Tuesday 00:00 and published the following Friday 15:30 ET** (20:30 UTC
in winter). Asking "what prints in the next four hours?" against `event_time`
therefore answered about the Tuesday.

Measured against the real store before the fix: a GBP universe (9,383 rows,
469 of them COT) over the first 3,000 H1 train bars produced 90 blackout bars,
every one of them clustered Monday 20:00 → Tuesday 00:00. Four days after the
only instant that matters, and three days before the number hits the tape. The
strategy would have been silent on the Friday release forever, and nothing
anywhere would have raised.

Both views now cut the **same `release_time` ordering at the same cursor**:
`released(i)` is everything before it, `upcoming(i)` everything from it forward.
That makes the partition structural rather than a coincidence of two comparison
operators agreeing — and the old arrangement did have a gap, not just a wrong
window. Between a COT report's Tuesday and its Friday it was neither released
(the Friday hadn't come) nor upcoming (the Tuesday had passed): invisible in
both views for three days a week, every week. `test_macro_feed_partition.py`
only ever tested rows where the two timestamps were equal, so it passed
throughout.

`next_release()` was misnamed for the same reason — it returned an `event_time`.
It now returns what it says.

Falling out of the merge: one ordering means one position cache, so `upcoming()`
is a rank slice of the same cached frame instead of a boolean filter over the
forward tail on every call, and `_by_event` / `_event_positions_cache` /
`_apply_filters` are gone.

**On the question of whether `macro_ahead()` respects `macro_kinds`:** it does,
and always did, but transitively rather than directly — `macro_kinds` narrows
the universe at load time in `runner.py`, so a strategy declaring
`kinds=["calendar"]` can never see a COT row through any method. The trap was
the *default*: `macro_kinds = []` means every kind, and a GBP strategy that
declares no kinds gets COT in its blackout window whether it wanted it or not.
That is now correct behaviour (it blacks out the real Friday release) and is
documented on `Context.macro_ahead`, with `kind="calendar"` as the way to opt
out.

### 2. The importer's all-skips path failed silently

Every macro provider warns-and-returns-`[]` rather than raising, so one bad
source can't kill an import. But the merge is a **union with the store already
on disk**, so when nothing is collected the merged frame is the old store —
which is not empty. The importer rewrote it unchanged, wrote a fresh
`.meta.json`, printed its usual summary and exited 0.

The summary made it worse: `rows_by_source` is computed from the *merged* store,
so a source that contributed nothing this run still showed its historical count.
`cftc_cot  4592` printed under a run where `cot_reports` wasn't installed reads
as a successful COT import. The store then stays frozen at whatever it held, and
because a backtest reads the frozen parquet, macro-aware runs keep producing
results from stale data with no signal that the refresh never happened.

A requested source collecting zero events is now an abort, with
`--allow-skipped-sources` for deliberately partial imports (calendar-only on a
machine with no network). The meta and the printed summary now carry
`collected_by_source` — what this run actually fetched — beside the store
totals, because the two are otherwise indistinguishable.

### 3. COT: the third trader category, and the identity as a parse check

`nonrept_long` / `nonrept_short` / `nonrept_net` are now recorded. The small
traders are the counterparty that closes the book — without them "commercials
are net short" has no denominator, since reportable positioning alone can't say
who is on the other side. When the source file omits the columns the net is
derived from the identity and flagged `nonrept_derived: true`, because a derived
value can't corroborate the two legs it came from and a reader should know that.

The reason this is worth more than a third column: **it validates the parse.**
The categories are exhaustive and spreading nets to zero, so

    noncommercial_net + commercial_net + nonreportable_net == 0

Every way of grabbing the wrong series produces numbers that are individually
plausible, monotonic and correctly dated — nothing about the row looks wrong —
but breaks that identity on nearly every row at a magnitude rounding can't
explain. `check_zero_sum()` raises above a 1% violation rate at a 10-contract
tolerance. Measured on the real CFTC files for 2014 / 2020 / 2026: max deviation
**2 contracts**, ~0.5% of rows non-zero, i.e. the source's own independent
rounding of each leg. A mis-picked column puts it in the thousands.

That check immediately earned itself. Auditing the columns turned up a second
latent version of the substring bug already documented for commercial /
noncommercial: **every measure exists three times** in the CFTC file — `(All)`,
`(Old)` and `(Other)`, the whole market and its old-crop/other-crop split. The
fragment match returned `(All)` purely because that is the column order today. A
reordered export would have silently reinterpreted twelve years of positioning
as one crop year. The suffix is now pinned, and the identity is the backstop if
anything like it recurs.

`dashboard/common.py: COT_FIELDS` gained the three fields, so they reach
`cot_df()` with week-over-week deltas like the others.

### 3b. The merge was applying revisions at random — found by re-importing

Running the importer to backfill the new COT fields is what exposed this. The
row count came back identical (4,592 COT reports, same reports either way), so
the summary looked clean — but only **2,237 of 4,592** rows had actually taken
the new payload. 2,355 kept the old one. A coin flip.

`merge()` concatenates existing rows first and freshly fetched rows second, then
sorts by `release_ts_utc` and `drop_duplicates(keep="last")`. That is how a
re-import is supposed to pick up a revision rather than duplicate it. But a
duplicate pair shares its dedup key and therefore shares `release_ts_utc` — so
**every revision is a sort tie**, and `sort_values` defaults to quicksort, which
reorders ties arbitrarily. `keep="last"` was choosing between the stale row and
its replacement at random.

Reproduced directly on 200 all-revised rows: **quicksort keeps the stale value
on 197 of 200; `kind="stable"` on 0 of 200.**

This is not limited to the COT backfill. It has been the behaviour for the whole
life of the macro layer, so *every* revision — a corrected CPI print, a restated
COT figure — has been landing roughly half the time. Anything that read as
"revisions are handled" was reading a 50/50.

It hid because **numpy falls back to insertion sort below 16 elements, which is
stable**. `test_merge_takes_the_revision` uses two rows and passed honestly. The
new `test_merge_takes_the_revision_at_store_scale` uses 200, which is enough to
reach the real sort, and asserts zero stale survivors.

Fix is `kind="stable"` on both sorts in `merge()`, with the reasoning written
where the next reader will hit it.

### 3c. The calendar had no reference period, and 94 rows died of it every import

`verify.py` check 3 has been reporting 90 dedup collisions with differing values
for as long as it has existed. Reading the rows settled what they are:

```
2018.01.11 23:50 JPY Foreign Bond Investment
    actual = -223,700,000,000    previous =  434,200,000,000
    actual =  173,000,000,000    previous = -223,700,000,000   <- previous IS the other's actual
```

In **61 of the 90** pairs, one row's `previous` is the other row's `actual`.
These are two **consecutive reference periods published at the same instant**.
26 more have identical `actual` (harmless); 3 are unexplained. The clusters name
themselves: `2019-04-29 12:30` carries February *and* March PCE, Personal
Income, Personal Spending and Real PCE — the BEA catch-up after the Dec-2018
shutdown — and the Japanese rows are MOF publishing two holiday weeks at once.

So nothing was wrong with the values. `DEDUP_KEYS` identifies a **release
instant**, not a **figure**, because `mt5_calendar.py` set
`event_ts_utc = release_ts_utc = server_time` under the comment *"scheduled:
refers-to instant == public instant"*. These 90 groups are the proof that is an
approximation. The layer already had the right vocabulary and the calendar
simply was not using it — COT has populated both timestamps honestly since day
one.

**Same shape as everything else in this session**, which is the part worth
carrying forward:

| | the distinction | the thing too coarse to hold it |
|---|---|---|
| partition test | event_time ≠ release_time | a fixture where they were equal |
| COT columns | `(All)` vs `(Old)`/`(Other)` | a substring match |
| `merge()` | a row vs its revision | a sort key they tie on |
| these 90 rows | two reference periods | a key holding only the release instant |

Four instances, one failure mode: a representation that cannot express a
distinction the data actually makes. Nothing raises, because every individual
row is perfect.

The fix needed a column the export did not write — and `export_calendar.mq5`
**was not in the repo at all**, so the pipeline's first stage could not be
changed. It is now `tools/export_calendar.mq5`, and it emits `period` (the
interval described → `event_ts_utc`) plus `revision`, `revised_previous`,
`time_mode`, `event_id` and `value_id`. `DEDUP_KEYS` is untouched: once the two
periods carry different `event_ts_utc` they stop colliding on the existing key.
The key was always right; the column feeding it was wrong.

`mt5_calendar.py` still imports an export without `period` — it warns once and
falls back — so the code change and the MT5 run need not be the same sitting.

Three new importer guards, all previously silent:
- **differing collisions** abort (`--allow-collisions`). Byte-identical
  duplicates stay quiet; they lose nothing and a re-import produces them by
  design. On the current TSV this aborts on exactly 90 groups / 94 rows and
  prints the fingerprint.
- **a re-keyed calendar** aborts with a pointer to `--replace`. Adding `period`
  changes every calendar dedup key, so a merge would ADD ~132k rows rather than
  update them and the only symptom is a store that doubled. Detected from the
  data (old rows all satisfy `event_ts == release_ts`, new ones do not) rather
  than left to `--replace` being remembered.
- `verify.py` gained **check 5, series chain integrity**: within a series,
  `previous[N]` should equal `actual[N-1]`. A collapsed key breaks that chain and
  leaves no other trace. Its real advantage over check 3 is that it needs only
  the STORE — check 3 compares against the raw TSV, which stops existing the
  moment that file moves. Current store: **75 / 116,417 (0.06%)**, concentrated
  in exactly the colliding series.

### 3d. Two smaller holes, both of the "the guard disables itself" kind

`MacroFeed._view()` filtered `impact` with a bare `.isin()`. Impact is a calendar
concept and every COT row carries a null one, so:

```
load_macro(impacts=['high'])   ->  685 calendar + 469 cot   (kind-aware, correct)
mf.released(i, impact='high')  ->  262 calendar +   0 cot   (before the fix)
```

A strategy declaring `macro_impacts=["high"]` loaded its COT rows correctly and
then lost every one of them at `ctx.macro(impact="high")`. `loader.py` has a
nine-line comment about precisely this failure; the fix had only been applied at
that layer. Both layers filter, so both needed the rule.

`check_zero_sum()` returned silently when nothing was checkable. Since it skips
derived rows (checking a derived leg against the identity it came from is
circular), a CFTC column rename would push every row onto the derived path and
**disable the check in the same instant it introduced the mis-parse the check
exists to catch**. It now warns loudly in that case, and `verify.py` check 6
asserts the stronger condition against the real store — a derived leg there is a
rename alarm. Current store: 0 / 4,592 derived, zero-sum max deviation **0**.

### 4. The quadratic sweep

Benchmarked rather than eyeballed — per-bar cost at 25k / 50k / 100k / 200k bars
on the real M1 gold store with a real 9,383-row GBP macro universe:

| hot path | 25k | 200k | verdict |
|---|---|---|---|
| engine loop (ma_cross) | 388 µs/bar | 399 µs/bar | flat |
| `MacroFeed.released` | 36 µs | 21 µs | flat |
| `MacroFeed.upcoming(4h)` | 58 µs | 79 µs (78 µs at 400k) | flat |
| `MacroFeed.next_release` | 5.3 µs | 5.5 µs | flat |
| `Broker.closed_equity` | 0.13 µs | 0.14 µs | flat |

**No quadratic remains.** The earlier drift on `upcoming` was warm-up noise — it
gets *cheaper* per bar at 400k.

What the sweep did find is a large per-bar **constant**: ~380 µs/bar, which is
~20 minutes for a full 3.17M-bar M1 pass. A profile puts 69% of it in the
strategy's own pandas `.mean()` calls and 20% in `Feed.entry_bar()` — pandas
scalar-access overhead, O(1) in run length. That is an optimisation, not a
correctness problem, and it is not touched here.

`tests/test_engine_scaling.py` is the standing guard: it runs the real loop with
macro reads at two sizes an octave apart and compares cost **per bar**, failing
above 3x (a genuine quadratic shows ~8x; observed is ~1.2x). A timing test is
the honest instrument here — this class of bug produces *correct answers*, so no
correctness test can see it, and both previous instances were invisible at D1's
4k bars and fatal at M1's millions. A second test pins the specific mechanism:
`released()` must return a slice sharing memory with its cached frame, never a
`.take()` copy.

It now times on `process_time()` rather than `perf_counter()`, which excludes
intervals spent descheduled. It cannot exclude a genuinely slower CPU, and this
machine demonstrated that mid-session: the identical ma_cross workload measured
388 us/bar early on and **1,712 us/bar** later, a 4.4x swing under load. The
assertion survived it untouched, because it is on a RATIO and both sizes are
measured back to back — 1,711 vs 1,728 us/bar at 2x the work. Worth knowing
before trusting any absolute timing taken on this box. The test was deliberately
NOT marked slow: a guard that does not run is not a guard, and the tempting
response to a slow run — loosening the bound — ends with it testing nothing.

**Tests: 326 passed** (was 303).

## Open after this session

- ~~The macro store needs re-importing~~ ✅ **done and verified.** Re-run after
  the stable-sort fix: **4,592/4,592** COT rows now carry `nonrept_*`, none
  derived (all read from the file), and the zero-sum identity holds at **max
  deviation 0 across every row** — the ±2 rounding seen on the raw CFTC files is
  in agricultural contracts, not the seven financial futures kept here. Run
  twice: **identical sha256** both times, which is the merge determinism the fix
  was for. `macro.verify` clean — 1395/1397 US releases on their exact NY time.
  And the payoff for the release-time fix, measured on the fresh store: the GBP
  COT blackout over the first 3,000 H1 train bars is now **99 bars, all Friday**
  (was 90 bars, all Monday), on a report dated the Tuesday before, with `actual`
  masked.
- **Re-run `tools/export_calendar.mq5` inside MT5**, drop the TSV in
  `data/macro/raw/`, then `python -m btlab.macro.importer --replace`. This is the
  one remaining step and it is yours — the script cannot run from Python.
  Check the header and a few rows before importing; the file is untested by
  construction (it only executes inside the terminal). Until then the importer
  will **abort** on the 90 collisions, which is intentional; pass
  `--allow-collisions` if you need a refresh before you get to the export.
  Afterwards: check 5's break rate should fall toward zero, the `2019-04-29
  12:30` PCE cluster should hold both reference months, and the calendar should
  gain ~94 rows.
- **The suspected revision look-ahead is CLEARED** — recorded so nobody
  re-opens it. The store holds *as-first-published* figures: Apr-2021 NFP
  `266000` (later revised to +278k), Jan-2019 `304000`, Apr-2020 `-20500000` all
  match their initial prints exactly, and `previous == prior actual` in 99.87%
  of 116,506 consecutive pairs with the residual concentrated in the colliding
  series. MT5's `CalendarValueHistory` preserves initial prints, and
  `merge(keep="last")` never had a revision to overwrite with because the export
  does not ship revisions as separate rows. The new export carries `revision`
  and `revised_previous` anyway, so a future session can verify rather than
  re-derive this.
- The ~380 µs/bar engine constant. Worth attacking before any M1 strategy work:
  `Feed.entry_bar()` returning a pandas row per bar is the cheapest 20% to
  recover.
- Unchanged from last session: `docs/definitions.md` and `docs/kill_criteria.md`
  are still empty and still the critical path; the working tree is still
  uncommitted.
