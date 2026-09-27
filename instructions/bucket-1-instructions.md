# Bucket 1 — work before PCR Layer 1

Handoff spec. Sections marked **[CC]** are for Claude Code; sections marked
**[ME]** are mine and several of them block the code work.

**Revision note.** Task 3's anchor changed from `05:00Z` to **17:00
America/New_York**, and the Sunday-merge rule is deleted. The timeframe code
`D1x05` is void. Task 3.5 is new. Section §ME-E records the measurements that
forced this. Everything else stands.

## Scope discipline — read first

This is a **bounded** list. It came out of the 2026-08-16 pre-strategy audit,
which found ~40 items; five of them are in this bucket and the rest are
deliberately deferred to later buckets. Do not fix things you notice along the
way. Note them and move on.

The reason is on the record: the macro engine, the COT importer and the
data-layer fixes each ate a session budgeted for definitions work, and each one
was a genuine defect. Finding a real bug is not authorisation to fix it now.

Two boundaries in particular:

- `strategies/ma_cross/` is frozen (invariant 4). Do not touch it, and do not
  update `tests/test_selftest_ma_cross.py`'s hand-calculated constants for any
  reason. If a change here breaks it, the change is wrong.
- No strategy code this bucket. PCR Layer 1 is not written until tasks 3, 3.5
  and 4 are done and I have marked the fixtures.

Follow the existing session conventions in `CLAUDE.md`: repo-state summary at the
start, logbook entry + `INDEX.md` row at the end, `PROJECT_CONTEXT.md` updated
where a section it owns has changed.

## Order of work

Run in numerical order.

- Tasks 1 and 2 are independent and small.
- Task 3 builds the store.
- **Task 3.5 drafts the term definitions and then stops for my review.** It must
  be finished and committed before I can mark anything, because a blind mark is
  made against written text and `meta.json` records that text's git sha.
- Task 4 needs task 3 finished (fixture bars are copied out of the new store).

I mark the blind fixtures after 3.5 is committed, in parallel with task 4. Do not
wait for my marks and do not generate placeholder marks to fill the directories.

---

## Task 1 [CC] — reject non-backtest modes in the runner

**Priority: do first. Roughly ten lines plus a test.**

### The problem

`mode: display` in a run config is currently accepted and backtests the entire
store. Verify each of these against the repo before changing anything:

- `btlab/runner.py` guards only `mode == "holdout"`.
- `display` is a legal mode in `btlab/data/loader.py` and sets `lo, hi = None,
  None`, i.e. the full store — train, validation *and* holdout.
- `split_start("display")` returns `None`, so `Feed.tradable_from` is `None` and
  every bar is tradable. The warmup boundary is lost as well as the split
  boundary.
- The run then writes `mode="display"` into a column whose schema comment in
  `btlab/results/store.py` reads `train | validation | holdout`, so the
  contamination is recorded as an oddity rather than an alarm.
- `btlab/data/loader.py` already documents that `display` is "never accepted by
  the engine/runner for backtests". Nothing enforces it and no test covers it.

### The fix

Guard at the **runner**, not the loader. `display` returning the full store is
correct and the dashboard depends on it — truncating it would break the only
legitimate consumer in order to stop an illegitimate one.

In `run_batch`, reject any mode not in `BACKTEST_MODES` with a clear error naming
the offending mode and the permitted set. Keep the existing `holdout` +
`--allow-holdout` behaviour exactly as it is.

### Acceptance

- A run config with `mode: display` raises rather than running, and the error
  names the mode.
- A new test asserts that. Add it next to the existing loader/runner tests;
  `tests/test_loader.py` currently only asserts `display` works for the
  dashboard, so that assertion must keep passing.
- `python -m pytest tests -q` stays green at its current count plus the new
  test(s).

---

## Task 2 [CC] — identify the unaccounted ask<bid minute in EURUSD

**Priority: second. Read-only investigation; produce a finding, not a fix.**

### The problem

`data/store/EURUSD/D1.meta.json` records 156 minutes where ask < bid, clamped to
zero spread. 155 fall inside the declared `2024-10-09` `FEED_EXCLUSION`. One does
not, and has never been explained. XAUUSD's count is 0.

Ask below bid is not a market state — no venue quotes a sell price above its buy
price. It is a data defect. Since `dukascopy.py` builds mid by **pairing a
separate bid file and a separate ask file**, the likely mechanism is the two
files disagreeing about which minute a tick belongs to, i.e. misalignment rather
than volatility. Thin liquidity makes misalignment more likely, so a volatile
session can be the *condition* without being the cause.

### What to do, in this order

1. Get the **exact timestamp** of the unaccounted minute. From the meta file if
   it is recorded there, otherwise by querying the M1 frame for `ask < bid`
   outside the declared windows.
2. Report which split it falls in, per `config/splits.yaml` as it actually
   stands on disk.
3. Characterise it: the bid and ask OHLC for that minute and its immediate
   neighbours, the tick/volume counts on each side, and whether the spread on
   neighbouring minutes was merely wide or also crossed.
4. Report the finding. **Do not declare a `FEED_EXCLUSION` and do not change any
   data** — I classify it and decide whether it becomes a declared window or an
   accepted defect with a written reason.

### Context I supplied, to be treated as a hypothesis and not an answer

I found a plausible macro explanation for 2015-05-06 around 13:00 GMT — the Bund
selloff, a cross-asset liquidity crunch, EURUSD moving over 1.3% intraday with
wide spreads across retail and institutional feeds. **This may well be the wrong
date.** I supplied an explanation before the timestamp was established. Confirm
step 1 before giving that story any weight, and say plainly if the minute is not
on that date.

### Acceptance

- The exact minute, its split, and the neighbourhood characterisation, in the
  session output. No data or config changes.

---

## Task 3 [CC] — build the D1 store anchored at 17:00 America/New_York

**Priority: third. Blocks tasks 3.5 and 4. All design decisions are settled
below.**

### Why it exists

PCR's bias is defined on the trading day as the source's charts draw it, which is
not the midnight-to-midnight day the existing `D1` store holds. This is a
**second, parallel** daily store, not a replacement — the existing `D1` stays
exactly as it is, and every current run row, meta file and dashboard page that
depends on it must keep working unchanged.

### Definition

- Bins run **17:00 America/New_York to 17:00 America/New_York**, DST-aware. In
  UTC that is 22:00→22:00 during EST and 21:00→21:00 during EDT.
- **No Sunday merge and no Sunday bar.** At this boundary the weekly market open
  coincides with the bin edge, so Sunday evening falls inside Monday's bar with
  no special rule. Five bars per week, each exactly 24 hours.
- Aggregation follows `resample.py`'s existing rules with no exceptions: only
  aggregate, never forward-fill, an empty period yields no bar, the incomplete
  final bar is dropped, and `spread` aggregates with `first` because the engine
  fills at the bar's open.
- The grid is anchored deterministically so a longer re-import cannot renumber
  existing bars (invariant 8).

### Five things that will break if handled naively

**1. Timeframe code — `D1NY`.** Register it in `btlab/timeframes.py` alongside
the existing codes. It lands in filenames, run rows and `.meta.json`
permanently, and it is filename-safe (no `@`, no colon). It names the anchor
semantically rather than by an hour, because the UTC hour is not fixed. The
existing `D1` code keeps its current meaning — midnight anchored — and is
untouched. (The earlier code `D1x05` is void; that name encoded a fixed 05:00Z
offset which the measurements in §ME-E disproved.)

**2. DST handling — one offset per week, not tz-awareness in the bin loop.**
Resolve "is this trading week in US DST" once per week and apply 21:00 or 22:00
UTC accordingly.

**No week is ever split by a transition.** US clocks change at 02:00 local on a
Sunday and the trading week opens at 17:00 local the same day, so the transition
always precedes the open. Every trading week is wholly EST or wholly EDT, and
every bin is exactly 24 hours. Assert this rather than assuming it: no bin in the
finished store may have a width other than 24 hours.

**3. This extends invariant 7 (one timezone bridge, in `macro/loader.py`).**
Sanction it explicitly in `CLAUDE.md` and `PROJECT_CONTEXT.md` with the reason,
rather than letting a second DST rule appear in the data layer unannounced. It is
narrow — one lookup per week, no tz-aware timestamps stored — and the store
remains tz-naive broker time like every other.

**4. `DENSITY_THRESHOLDS` slot medians must be recomputed, not inherited.**
Thresholds measure each bar against the median of its own slot in the week,
`(dayofweek, hour-of-bin)`. This store's slots differ from midnight-anchored
`D1`'s. Compute fresh medians from this store's own slots and stamp them into its
`.meta.json` as the existing importer does.

**5. `verify_clock` may mislead.** The UTC verification leans on the shape of the
trading week — the D1 store having a Sunday bar most weeks, which only happens at
UTC+0. This store has no Sunday bar **by construction**, so that check either
passes or fails for reasons unrelated to the clock. Give it an explicit variant
for this store or an explicit exemption with a comment saying why. Do not let it
silently pass and do not let it silently fail; both are worse than a documented
exemption.

**6. Split boundary semantics — the bar's LABEL decides. Decided.**

Splits are dates, and on this grid exactly one bar per boundary straddles it. A
bar labelled `2021-12-31 22:00` runs to `2022-01-01 22:00`, so part of it falls
in validation. It belongs to **train**, because its label is before the boundary.

This matches the open-labelled convention `resample.py` already uses and keeps
every downstream consumer keying on the same field. Implement it in one place,
test it explicitly with a bar on each boundary, and state the affected bar count
per split in the session output.

Splits on disk, confirmed in `config/splits.yaml` (verify before relying on it —
do not quote a boundary from any doc):

```yaml
train:      start: null          end: 2022-01-01
validation: start: 2022-01-01    end: 2025-01-01
holdout:    start: 2025-01-01    end: null
```

**Related rule, for Layer 1 rather than this store — record it now so it is not
improvised later.** Layer 1 scores day-3 and day-4 invalidation survival, so
every bias day needs four subsequent bars to be evaluated. A setup in the last
four bars of a split has its evaluation window landing in the next split, which
is peeking. **Drop any setup whose evaluation window crosses a split edge.**
Report the actual count dropped per split rather than assuming it is small.
Decided: data integrity over sample size.

### Build it for EURUSD first

I am marking EURUSD fixtures because Hermes teaches PCR on EURUSD, so a
disagreement between my marks and his examples is an interpretation difference
rather than an instrument difference. Build EURUSD, then XAUUSD once EURUSD is
verified — do not do both in one pass.

### Acceptance

- Store lands at the conventional path under `data/store/EURUSD/` with the new
  timeframe code, plus a `.meta.json` carrying source hashes, resample rule,
  price side, `spread_point`, the anchor policy, the computed slot medians and
  the thresholds used.
- **Five bars per typical week; no Sunday bars; every bin exactly 24 hours.**
- A spot check on three arbitrary weeks — **at least one EST and one EDT** —
  confirms Monday's bar opens at the weekly reopen and that the bin edge is
  22:00 UTC in winter and 21:00 UTC in summer.
- **No bin under ~20 hours of source minutes outside declared holidays.** A
  1-hour bar means the anchor is wrong; this is the specific failure that ruled
  out the fixed-offset alternative (§ME-E).
- Bar count and split populations reported, with the label-decides boundary rule
  visibly applied.
- Rebuilding from the stored M1 reproduces the store bit-for-bit.
- The existing midnight `D1` store is byte-identical afterwards. State this
  explicitly — a hash before and after is the cheapest proof.
- Full suite green.

---

## Task 3.5 [CC] — draft the six D1 term definitions, then STOP

**Priority: fourth. Blocks my fixture marking. Ends in a review gate, not a
merge.**

### Why it is here rather than in Layer 1

A blind mark is made against written text, and `meta.json` records that text's
git sha at marking time. The definitions must therefore exist and be committed
before I mark anything. They were previously scheduled inside Layer 1, which put
them after the marking they are supposed to precede.

Drafting them here preserves blindness: no detector exists, no output exists, and
I review and correct every word before committing.

### What to draft

Six terms into `docs/definitions.md`, in that file's existing five-part format
(Detection / Boundaries / States & transitions / Parameters / Dies when). Every
definition names its timeframe as `D1NY`.

Source material is the PCR Layer 1 brief §6, which carries the agreed detection
rules. Do not invent rules not in that document; where it is silent, say so
rather than filling the gap.

1. **Swing point** — `high(C2) > high(C1)` and `high(C2) > high(C3)` for a swing
   high; mirrored on lows for a swing low. Strict inequality. Highs only for a
   swing high, lows only for a swing low. `swing_lookback` = 1.
2. **Inside bar** — `high(C3) < high(C2)` and `low(C3) > low(C2)`.
3. **Outside bar** — `high(C2) > high(C1)` and `low(C2) < low(C1)`.
4. **Sandwich** — outside-bar C2 followed by inside-bar C3. Implement as *both a
   swing high and a swing low centred on the same C2*; the two formulations are
   provably equivalent, and the source states the equivalence directly (11:41 —
   an outside bar gives you both a swing high and a swing low, targeted at the
   same rate).
5. **Umbrella** — C3's body (open and close) entirely inside one of C2's wicks.
6. **Liquidity pool** — prior swing extremes beyond the draw, not yet traded
   through. Derivable from term 1 alone.

### Stop here

Do not implement detectors. Do not write a comparison harness. Do not proceed to
task 4 until I have reviewed and committed the definitions — task 4's fixture
`meta.json` records their git sha, so it needs a committed version to point at.

### Acceptance

- Six terms drafted into `docs/definitions.md` in the house format.
- Every parameter named as a symbol with a default, not baked in as a value.
- Any place the brief is silent is flagged in the session output rather than
  filled in.
- Session ends at the review gate.

---

## Task 4 [CC] — fixture format and `load_fixture()`

**Priority: fifth, and it is the load-bearing item in this bucket. Needs tasks 3
and 3.5 finished.**

### Why it matters more than anything else here

Blind hand-marked fixtures are the only hard guardrail against re-reading PCR's
ambiguous rules until the numbers improve. Re-marking to fit results is worse
than overfitting parameters because it is invisible. Right now there is
physically nowhere to record a commitment made before seeing output:
`load_fixture()` is exported from `btlab/data/__init__.py`, called by nothing
including tests, and `data/fixtures/` is empty. `docs/definitions.md` points at
it as the mechanism its hand-marked set will use.

So this is not a bug fix. It is deciding a format and writing the loader behind
a name that already exists.

### Format requirement: copy the bars, do not reference them

A fixture must be frozen. If it addresses the store by date range, a re-import
can change what the fixture means with nothing raising — which is the same
representation-too-coarse failure shape as the five already in the register.

Copy the bars into the fixture directory **and** record the source store's
sha256 alongside, so the copy is immutable and later divergence from the store is
still detectable.

One directory per fixture:

- `bars.parquet` — the copied slice
- `marks.json` — the annotations
- `meta.json` — instrument, timeframe code (`D1NY`), split, source store sha256,
  source import date, `marked_at`, `marked_by`, and the **git sha of
  `docs/definitions.md` at marking time**

That last field is the point of the whole exercise. "I marked this before I saw
results" is a claim; a committed git sha is evidence. Fixtures get committed
before Layer 1 code exists, so the blindness is auditable rather than
remembered.

### `marks.json` schema

A list of typed records with a `kind` discriminator. Layer 1 needs `kind:
"bias_day"` only, but do not build a schema that can hold nothing else — Layer 2
will add order blocks, FVGs, MSS and breakers. Support the discriminator and an
unknown-kind error; do not design Layer 2's fields now.

A `bias_day` record carries:

- bar date and index
- bias verdict: long / short / none
- the candle roles that produced it — which bars are C1, C2, C3
- draw target price, and which candle's extreme it came from
- invalidation levels, as explicit prices
- invalidation state at day 3 and at day 4: survived or invalidated, plus the bar
  and price where it happened
- `reason` — free text, what I was thinking when I marked it

`reason` is not decoration. When the code disagrees with a mark, it is the only
way to tell "past-me misapplied the rule" from "the rule is ambiguous", and that
distinction is the interpretation log's input.

### Two fixture sets, never merged

- `data/fixtures/blind/` — days I chose and marked from the written definition
  alone, having never seen them marked by anyone. This is what proves the rule is
  mechanical. **Train split only** (`< 2022-01-01`). I pick the dates, so there
  is no constraint forcing them anywhere else.
- `data/fixtures/worked_examples/` — days Hermes marked in the video, with his
  verdicts. Ground truth from the source: if my written rule cannot reproduce his
  own examples, the rule is wrong regardless of how clean the methodology is.
  **These dates are whatever the video used and fall in the validation split.**
  That is forced, not a choice.

They answer different questions and collapsing them silently destroys the second
one. The loader must keep them addressable separately, and any comparison harness
must report them separately.

**`meta.json` in `worked_examples/` carries two extra fields**, because these
days spend validation's one-shot budget:

- `burned_region: true`
- `source`: where the marks came from (the video, and which one)

Every day in that directory is a recorded withdrawal from the validation budget.
The audit already notes a prior withdrawal for a data-quality look; unrecorded
withdrawals are how a one-shot budget silently reaches zero. The loader must
refuse to load a `worked_examples` fixture whose `meta.json` lacks
`burned_region`.

**Do not redraw the splits to move these dates into train.** It is technically
still available — no run has touched validation yet — but moving a split boundary
for a strategy's convenience is fitting the split to the strategy, and it is
invisible in every run thereafter.

### `load_fixture()` contract

- Takes a fixture identifier, returns the bars frame plus the parsed marks.
- Raises on a missing directory, a malformed `marks.json`, an unknown `kind`, or
  a `meta.json` missing any required field. No silent defaults anywhere — a
  fixture that loads with half its metadata absent is not a guard.
- Warns, does not raise, if the recorded source sha256 no longer matches the
  current store. The fixture is still valid; the divergence is information.

### What this task does not include

Not the comparison harness that runs Layer 1 against a fixture and asserts the
marks match. That comes with Layer 1. Task 4 is format, loader, tests, and an
empty-but-real directory structure ready for me to mark into.

### Acceptance

- `load_fixture()` has real behaviour and real tests, including the raise cases
  above and the sha-mismatch warning.
- A synthetic throwaway fixture exercises the round trip in tests. It must be
  **capable of failing**: a fixture whose marks are trivially satisfiable is not
  a guard. Include at least one test where the loaded marks deliberately
  disagree with a stub verdict and the comparison surfaces it.
- Both directories exist with a short `README.md` each stating what set it is and
  why they are never merged.
- Full suite green.

---

# My tasks

## §ME-A — resolved, recorded here for Layer 1's benefit

**A1. Both open interpretation entries are decided.** ✅

- **Continuation trigger: `touch`.** `close` is computed additionally and
  reported alongside, not instead. Layer 1 implements
  `continuation_trigger: close | touch` as a declared parameter.
- **Umbrella vs. sandwich: sandwich wins, no trade results.** Chosen partly on
  its asymmetry — the rule can only *remove* setups, so an error here suppresses
  results rather than inflating them. Worth reaching for again on the next
  contradiction.
- **The C4 guard** (C4 must not have breached C3's extreme in the bias
  direction) is retained, and logged as an **addition** rather than a reading:
  the video does not state it.

**A2. The C4 guard is the highest-risk entry in the log, and it needs a
selection rule fixed before any number is seen.**

A *reading* resolves ambiguity in the source. An *addition* is a rule I invented.
If Layer 1 conforms, "Hermes's rules produce 90%" and "Hermes's rules plus my
guard produce 90%" are indistinguishable unless both are computed.

So compute both. **The guard stays or goes based on whether it reproduces the
video's worked examples — never on which gives the better survival rate.**
Committed now, before either number exists. Without this, the with/without
comparison stops being a diagnostic and becomes a fitting step that spends a
trial to fit a rule I made up.

If Layer 1 fails conformance, this is the first thing to pull.

**A3. Trial ledger open.**

Reporting two variants means I *can* count them; it does not mean I have. The
count has to be a number on disk that increments — a line in the interpretation
log reading `configurations evaluated: N`, updated every time an alternative is
computed.

Current count: **4** — {touch, close} × {guard, no guard}. Log it before running
anything. This feeds the Bailey-style false-positive arithmetic later, where a
mis-stated trial count invalidates the conclusion rather than just blurring it.

**A4. Entry timing is an addition, not a reading. NEW.**

The source never specifies an entry time for a mechanical version — his entries
are discretionary M5 models, and where he does discuss "the open" (16:38) it is a
*price level* for the PO3 manipulation leg, not an entry moment. For USD pairs he
names midnight New York for that level, not 17:00.

Layer 1 needs some entry time, and the bar open is the conservative choice: it is
the earliest causally-clean moment and the worst realistic price. But it is mine,
and it goes in the log as an addition alongside the C4 guard.

Not load-bearing for the conformance script, which measures level survival rather
than P&L. It becomes load-bearing in bucket 3.

## §ME-B — answered

**B1. Timeframe code: `D1NY`.** ✅ (Supersedes `D1x05`.)

**B2. Split boundary: the bar's label decides.** ✅ Plus: Layer 1 drops any setup
whose evaluation window crosses a split edge. Both are written into task 3.

**B3. Splits confirmed on disk and `PROJECT_CONTEXT.md` has been corrected.** ✅
Train `null → 2022-01-01`, validation `2022-01-01 → 2025-01-01`, holdout
`2025-01-01 → null`. Chronological, not spliced.

Standing rule regardless: quote split boundaries from `config/splits.yaml`, never
from a doc. The doc was wrong about splits in three separate ways at once for
several sessions and nothing raised.

## §ME-C — after task 3.5 is committed

**C1. Mark the blind fixtures.**

From the *written definition alone*, before any Layer 1 code exists, from the
**train split only** (`< 2022-01-01`). I choose these dates, so there is no
constraint pushing them anywhere else, and eight years of EURUSD is available.

Marking has to happen before Layer 1 exists, not after. Once the code is written
I know how it behaves mechanically, and hand-marking becomes an imitation of the
implementation rather than an independent application of the definition — in
perfect good faith, without looking at a single output. There is no version of
"mark it later" that preserves the property.

Three or four non-contiguous weeks, ~15–20 days, **selected to contain the
contested configurations**:

- at least one day-3 invalidation
- at least one day-4 survival
- at least one umbrella-vs-sandwich collision
- at least one day where the C4 guard changes the answer

Selecting for edge cases is not cheating; blindness means committing before
seeing output, not sampling randomly. A set where every day is trivially
unambiguous is not a guard — that exact failure shape is in the register five
times.

**Amended: within each chosen week, mark every day, not only the contested
ones.** Selection-only measures whether the detector agrees on days I flagged; it
cannot measure the detector firing on days I never looked at. Marking the whole
week costs a handful of extra rows and buys false-negative coverage. The
selection still does its job — the weeks are chosen for their edge cases.

`reason` gets filled on every mark, including the obvious ones.

Interim format is mine (spreadsheet/text); transcription into `marks.json` is
mechanical once task 4 lands the schema.

**C2. Transcribe the video's worked examples into `worked_examples/`** —
separately, labelled as his marks rather than mine, with `burned_region: true`
and the source recorded. Their dates go into the register as a withdrawal from
validation's one-shot budget.

**Confound to record with them, NEW.** The video's example runs 19 Nov 2024 →
3 Jan 2025, which is EST — exactly the season where his grid (fixed 21:00 UTC)
and mine (17:00 NY = 22:00 UTC in winter) differ by an hour. A disagreement on
those dates may be the anchor rather than the rule, and the two are not
distinguishable from the marks alone.

So when the comparison runs, run it against **both** grids over that window and
record which reproduces his marks. If only the fixed-21:00Z grid does, that is
information about his feed, not evidence that my rules are wrong. This does not
change the anchor decision (§ME-E) — a store I cannot build cleanly is not an
option — but it changes how a worked-example failure is read.

**C3. Log every rule change that came out of a worked-example disagreement**,
tagged with the date that prompted it. This is the number that decides whether
validation is still usable later: two is a footnote, fifteen means it is dead and
I want to know that before it flatters me.

**C4. Commit both sets before Layer 1 code exists.** The git history is the
evidence of blindness — that is what `definitions_sha` in `meta.json` is for.

## §ME-D — after task 2

**D1. Classify the ask<bid minute** once Claude Code reports the actual
timestamp. Declared `FEED_EXCLUSION` with evidence attached, or accepted defect
with a written reason. Either is fine; both beat "explained". If it lands in
train rather than validation, that is a new line in the register — the two
existing exclusions are both validation-side.

## §ME-E — the anchor, and why it changed

Recorded because task 3's definition changed after a decision had already been
written down, and the reasoning must survive.

**Three measurements, in order:**

1. **TradingView chart timezone is display-only.** With the chart set to UTC−5, a
   daily bar's OHLC did not match a midnight-to-midnight window of H1 bars; it
   matched a 16:00→16:00 window. The chart clock relabels the axis and never
   moves the bar boundary, which comes from the symbol's session. The original
   `05:00Z` anchor was inferred from the clock setting and was wrong.
2. **His feed uses a fixed 21:00 UTC session.** On Capital.com — the provider his
   chart actually uses — Friday's last H1 is labelled 15:00 and Sunday opens at
   16:00 on a UTC−5 chart, in **both** January and July. A DST-aware New York
   session would have read 17:00 in winter. It did not.
3. **Dukascopy tracks 17:00 New York, DST-aware.** Counted directly from
   `data/store/{XAUUSD,EURUSD}/M1.parquet`, no writes. Across 55 January Fridays,
   the 21:00–21:59 UTC hour is essentially complete and **22:00–24:00 holds
   exactly zero minutes**, on both instruments, twelve years. In July the last
   bar of the week is 20:59. The close moves by exactly one hour between seasons,
   tracking 17:00 NY in both. A fixed non-UTC server clock would have put the
   January close at 00:00 and filled the window; it did not.

**Why 17:00 NY rather than copying his fixed 21:00Z:**

On a fixed 21:00Z grid, a winter week yields **six** bins — five real, plus
`Fri 21:00 → Sat 21:00` containing only the single hour 21:00–22:00.

Neither remedy is acceptable. **Dropping** the sliver means every winter Friday's
close is not the true weekly close, and the continuation rule keys on Friday's
close. **Merging** it gives 25-hour winter Fridays while Monday to Thursday sit
an hour off the session.

At a 17:00 NY boundary the market open lands on the bin edge in both seasons.
Five bins, 24 hours each, exactly filled, no merge, no sliver. The Sunday-merge
rule that the earlier version needed was an artifact of the wrong anchor, not a
property of the market.

**Accepted cost:** his candles and mine differ by one hour in winter and match in
summer. Different feeds, different sessions, not reconcilable. Logged as
interpretation entry 15, and handled in C2.

---

## Definition of done for bucket 1

- Non-backtest modes rejected by the runner, with a test.
- The unaccounted ask<bid minute identified and classified by me.
- `D1NY` EURUSD store built, verified, 24-hour bins asserted across a DST
  transition, label-decides boundary rule tested, and provably not disturbing the
  existing `D1` store (hash before and after).
- Six D1 term definitions drafted, reviewed by me, and committed.
- `load_fixture()` real and tested, both fixture directories in place, the
  `burned_region` requirement enforced on `worked_examples/`.
- Blind fixtures marked and committed by me from the train split, covering all
  four contested configurations, with every day in each chosen week marked.
- Worked examples transcribed, their dates recorded as a validation-budget
  withdrawal, with the winter-anchor confound noted.
- Trial ledger open, standing at 4.
- Invariant 7's extension sanctioned in writing.
- Full suite green; logbook entry and `PROJECT_CONTEXT.md` updated.

Then, and only then, PCR Layer 1 — as a standalone pandas conformance script, not
a `Strategy` subclass. It has no fills, no sizing, no P&L; it answers whether the
mechanised bias reproduces the ~90% day-3 and ~82–83% day-4 invalidation survival
benchmarks. That framing is what keeps most of the audit's remaining items out of
this bucket.
