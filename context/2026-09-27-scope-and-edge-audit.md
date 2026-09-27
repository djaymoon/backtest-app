# Scope and edge audit — the rubric, applied

**Compiled 2026-09-27**, against branch `macro-layer-audit-2026-08-03` at
`3b61621` **plus ~40 days of uncommitted work** (11 modified, 20 untracked files).
Everything below was read off the repo or measured this session; numbers are not
carried forward from any document. Where a question needs something the repo
cannot tell me (Excel, dashboard usage), it says so.

The companion to `context/2026-08-16-pre-strategy-audit.md`. That one asked
"what stands between us and the first strategy?". This one asks "what did we
build, is it paying for itself, and is the work moving toward an edge?".

---

## 0. Three findings that change what happens next

These came out of answering the questions, not out of the questions themselves.
All three are "a representation too coarse to hold a distinction", the repo's
own recurring bug shape. All three were verified, not inferred.

### 0.1 The COT store still has look-ahead: 41 weeks per scope, in all three splits

The 2026-08-05 session concluded "the COT data is now causal". **It is not.** The
derived rule, "release = the Friday after the report", is wrong in two more
situations that nobody had checked:

- **Federal-holiday weeks: the CFTC publishes on MONDAY, not Friday.** CFTC's own
  release schedule: *"Federal holidays may delay release by one or two days"*.
  Its 2026 schedule lists Mon Jan 5, Mon Jun 22 and Mon Jul 6, and the store has
  all three on the preceding Friday. **38 weeks** carry 72 h of look-ahead:
  Thanksgiving, Veterans Day, Juneteenth, July 4, Christmas and New Year.
- **The Feb 2023 ION ransomware outage.** CFTC press release 8662-23
  (2023-02-16) postponed COT and caught up "by mid-March". It is absent from
  `cot_release_overrides`. **At least 3 reports** have 14–21 days of look-ahead
  (report 2023-01-31: stored release 2023-02-03, actual 2023-02-24), and the two
  unmatched periods (2023-02-06, 2023-02-27) sit in the same window. All of it
  is in the **validation** split.

By split, per scope: **train 25, validation 11, holdout 5**. ×7 scopes ≈ 290
rows. For comparison, the whole 2026-08-05 fix covered 161.

**How it was found.** The MT5 calendar is already in the store and carries
11,855 CFTC rows (675 per series, "CFTC Gold Non-Commercial Net Positions"
among them) with their **actual** print time. Matched by period against the
COT store's XAU rows: **610 of 651 agree to the minute**, the 2018-19 shutdown
overrides agree exactly (so the MT5 series is trustworthy exactly where it can
be checked), and the 41 that disagree are the two cases above.

**Why the verifier passed it.** `verify.py` check 7 asserts that every DERIVED
release falls on a Friday. That tests whether the rule was applied, not whether
the rule is right, and for these 41 weeks it enforces the wrong answer. The
2026-08-05 line "all 4,431 derived releases now land on a Friday" was a true
statement about the rule and a false one about the data.

**Answer to the question in §3 ("what happens at the next shutdown?").** Nothing
catches it. The rule goes on deriving Fridays. But the detector already sits in
the same parquet: a check 8 comparing each COT release with the MT5 CFTC row for
the same period would have caught all three outage classes (2018-19, 2023 ION,
2025) plus every holiday week. **Not fixed this session**, because it is a data
change that re-keys rows (`release_ts_utc` is in `DEDUP_KEYS`) and needs
`--replace`. That is the author's call.

### 0.2 `definitions_sha()` stamps the STUB, and its test passes anyway

`btlab/data/fixtures.py:397` returns `git rev-parse HEAD:docs/definitions.md`:
the **committed** blob. `docs/definitions.md` has been modified but never
committed since the initial commit, so today that returns `3d6bffb`, the
77-line format-spec stub. The working copy (`b10a101`, 431 lines, six terms) is
not what gets recorded. The docstring says it returns `""` for an uncommitted
file. It does not: a file that is **committed but modified** returns the old
sha silently. A fixture marked today would carry evidence that it was marked
against an empty document.

The loader's check (`_SHA_RE`, line 77) is a regex, `^[0-9a-f]{7,40}$`. It never
asks git whether the object exists. The 2026-08-19 logbook's "validated as an
actual git object sha, not merely present" overstates it.

`tests/test_fixtures.py:125` asserts `sha == "" or len(sha) == 40`, which passes
against exactly this bug.

A blob sha proves **which text** a mark was made against, not **when** it was
made. The time ordering is only provable from commit order: definitions commit
→ fixture commit → Layer 1 code commit, pushed to `origin` for a third-party
timestamp. None of those three commits exists yet.

### 0.3 The scaling guard cannot see the bug it was written for

`tests/test_engine_scaling.py`'s probe strategy is described as taking "a trade
now and then — the realistic hot path". **It takes zero trades.** Events arrive
every 20 minutes and it blocks on `macro_ahead(4 h)`, so the blackout is always
on. With `Broker.closed_equity` put back to the original
`sum(t.pnl for t in self.trades)` (monkeypatched in memory), the guard measures
**1.05×** growth against a 3.0× threshold and passes. It still guards the
MacroFeed instance. It cannot guard the trade-list instance, which is the first
bug its own docstring cites. The fix is about a 15-minute fixture change plus
`assert len(trades) > N`.

---

## 1. Cross-cutting

### How much of the repo serves paths no strategy executes

| | Production LOC | Tests (count) | Test LOC | Measured test time |
|---|---|---|---|---|
| Macro layer (`btlab/macro/` + `macro_feed.py`) | 2,380 (25%) | 129 | 1,893 | ~2 s |
| Dashboard (+ ma_cross plugin page) | 2,154 (23%) | 26 | 440 | ~15 s |
| D1NY + fixtures + dump tool | 1,192 (13%) | 83 | 893 | ~54 s |
| Engine core that every strategy runs (broker, contract, costs, engine, feed, metrics, registry, runner, results) | 1,421 (15%) | ~170 | — | ~8 s |
| **Total** | **9,365** | **516** | **5,767** | 190 s wall |

- **~48% of production code (macro + dashboard) is executed by no strategy**,
  and it carries ~30% of tests and ~40% of test LOC. D1NY/fixtures add another
  13%, which PCR Layer 1 will be the first consumer of, so it is "not yet"
  rather than "never".
- Markdown under `CLAUDE.md`, `context/`, `docs/` and `instructions/` comes to
  **6,357 lines against 9,365 lines of code**. `CLAUDE.md` alone is 667 lines.
  That prose is the repo's memory, and it is also where two of the three §0
  errors were written down as facts.
- `uses_macro = True` appears in **no strategy**. It is used only in tests.

### The `Strategy` / `ctx` API: what has one real use behind it

`ma_cross` exercises: `ctx.bars(n=)` on one timeframe, `ctx.position is None`, a
long `EntrySignal` with a stop and fixed size, `ExitSignal`. That is the whole
proven surface.

**Nothing real has exercised:** shorts, `tp`, `overlays` (the trade-inspector
contract), multi-timeframe `ctx.bars(tf)`, `ctx.macro` / `ctx.macro_ahead`,
`ctx.equity` (needed for sizing), `size ≠ 1.0`, `ctx.position.sl = x` (the
undocumented trailing stop, audit C2), and any strategy that keeps state across
bars.

**The PCR brief deliberately keeps Layer 1 off this API.** It is a standalone
pandas script (brief §1, §10). So the first real touch is **bucket 3**, and it
will hit, in order:

1. **Sizing.** `ctx` exposes no `contract_size`, so the strategy has to hard-code
   it and duplicate `config/costs.yaml`.
2. **Categorical params.** `strict|inclusive` and `touch|close` cannot be
   expressed in `params.yaml`, because `registry.py` compares with `<` and `>`.
3. **The breakeven-stop capability** the brief says the broker lacks.
4. **No load-time hook.** A strategy cannot precompute anything (COT deltas,
   swing registries) once per run. It only has `on_bar`, and `with_deltas`
   parses JSON per row, which inside `on_bar` is exactly the per-bar O(n) the
   repo has been bitten by twice.

### Is the layering enforced?

**No, it is prose.** There is no test that fails if `btlab/data/` imports
`btlab/engine/`. Today it happens to be clean (grepped: `data/` and `macro/`
import nothing from `engine/`, `results/` or `dashboard/`; `engine/` imports
only `btlab.macro.loader.MACRO_COLUMNS`). An AST import-graph test is about 30
lines and turns three prose rules into code: data↛engine, dashboard↛runner, and
only `runner`/`results` write under `results/`.

### Rules encoded twice

| Rule | Sites | Agreement guarded? | Cheapest fix |
|---|---|---|---|
| `impact` filter keeps non-calendar rows | `macro/loader.py:150`, `engine/macro_feed.py:293` | Tests on each side; nothing feeds both the same frame | Extract one predicate function (≈10 lines) |
| Timeframe duration | `timeframes.TIMEFRAMES` and `resample._RULES` | Only H4 is cross-checked (`test_resample.py:73`) | A parametrized test over all TFs (5 min) |
| Holdout refusal | candle loader, macro loader, runner | Each tested | Fine as is: defence in depth |
| Split bounds | `get_splits()` shared; `apply_warmup` shared | Structural | Fine: already collapsed |
| Point size | `instruments.yaml`, with the importer's derivation as a cross-check | Raises on mismatch | Fine: the model to copy |
| Contract size | `costs.yaml` only, but bucket 3 sizing will need it in the strategy | — | Expose `ctx.contract_size` before the second copy appears |
| **Rollover instant** | `costs.rollovers_between` uses **UTC midnight**; the venue rolls at **17:00 New York** (Exness: 21:00/22:00 GMT, the same instant the D1NY grid was built on) | No | See §4. This is a live mismatch, not merely a duplication |
| Data "hash" on a run | `runner._data_hash` reads the meta's `sha256`, which for Dukascopy and D1NY stores is the **raw CSV hashes** | — | Record the sha256 of the parquet actually loaded (the loader already computes it) |

### Invariants: code vs test vs prose only

| Enforced by CODE (raises) | Enforced by a TEST | PROSE ONLY — the risk register |
|---|---|---|
| 1 split truncation + holdout flag | 1b warmup never tradable | Layering (data↛engine, dashboard read-only, runner sole writer) |
| 2b payload whitelist (fail-closed) | 2 closed candles (`test_feed`) | 7 one timezone bridge. Holds today: tz code exists only in `resample`/`session_store` (sanctioned), `macro/loader` and macro import-time providers. Nothing stops a third site |
| 5 missing cost/instrument refuses | 2b released-only + partition | "Every run reproducible from a config in `config/runs/`": the row records neither config path nor `start`/`end` |
| 8 density abort | 3 worst-case fills | "Validation is one-shot": no flag, no count, no pre-registration |
| 9 single-sided refused | 4 self-test | "Holdout: one look". The flag gates access, not repetition |
| 10 D1NY anchor abort | 10 anchor guard | "Kill criteria before testing": the doc is empty |
| Runner refuses `display` | O(1) per bar: **partially** (see §0.3) | "Worked examples are a withdrawal": `burned_region: true` is enforced, but there is no running total |
| | | "Strategies import terms, never re-implement": no `concepts/` exists |
| | | "Mark before Layer 1 code": the mechanism exists, and §0.2 breaks it |
| | | Rollover at the venue's instant (§4): not modelled |
| | | Reproducibility across code changes: no git sha on the run row |

### Fails loudly or degrades silently? Where else is a key too coarse?

Asked deliberately of the three places the prompt named:

- **Fixtures.** §0.2: a HEAD-vs-working-tree distinction is collapsed into one
  sha. Also, `marks.json` addresses bars by `bar_index` plus `session_date`, and
  the cross-check between the two is good. Fine.
- **Trial ledger.** It is a hand-edited integer in a markdown file
  (`interpretation_log.md`: "Configurations evaluated: 4", nothing run). The PCR
  study writes **no run row by design** (brief §9), so the one ledger that
  matters has no mechanism behind it at all. It is also blind to research
  outside PCR. The COT-decile query run for §3 below is a trial on the COT idea
  that no ledger records.
- **`concepts/`**: empty, so nothing to be coarse yet.
- **Also found:** the run row's data hash (raw CSVs, not the derived store). A
  change to `FEED_EXCLUSIONS`, density thresholds or the D1NY anchor rewrites
  the store and leaves the recorded hash unchanged.

### What a hostile reviewer would call an assumption presented as a measurement

1. "The COT data is now causal" (`PROJECT_CONTEXT.md`, Part 6). §0.1 shows ~290
   rows that are not.
2. "Validated as an actual git object sha" (2026-08-19 logbook). It is a regex.
3. "The realistic hot path … takes a trade now and then" (scaling guard). Zero
   trades.
4. "Swap dominates: 97% of all costs". Measured on one 28-day-hold toy, stated
   as a project fact. For PCR's intraday holds it inverts (§4).
5. "Costs essentially real now". Slippage is a guess, and EURUSD's `scale`
   2.667 has a cross-check reading 2.00 (a 33% disagreement), where gold's two
   estimates agreed to 1%.
6. "Every run reproducible from a config". True today (§5), but only because I
   read `start` out of a yaml file. The row alone does not carry it.
7. Density thresholds "read off the real stores" is honest, but it describes two
   24-hour instruments (see §2).

---

## 2. Data layer

**D1NY and the four-check guard: cost, and was it necessary?** Cost: the
2026-08-19 session (three wrong turns) and part of 2026-08-20. 585 LOC in
`session_store.py`, ~100 in `resample.py`, 27 tests / 428 LOC, and **40 s, the
single slowest test file (~43% of measured test time)**.

- By the logbook's own account, the **close offset per DST regime** is the
  primary proof and caught every wrong anchor measured. The **sliver test**
  covers its one blind spot (an anchor inside a daily break).
- **Open-offset constancy over (regime × year)** was built after gold's
  legitimate 60-minute open tripped a level check. So it is partly an artifact
  of chasing a true positive. No document claims an anchor that only this check
  catches, and I did not re-measure one.
- The cheapest correct version was binning + per-regime close offset + sliver
  test, about 200 LOC. What was built is about 3× that. It is **built and
  working, so it is sunk cost. KEEP, frozen.** Revisit only when an instrument
  with a different session arrives.

**`session_date` outside `CANONICAL_COLUMNS`.** It scales per session **family**,
not per instrument. GBPUSD on D1NY needs nothing new. An index on a different
session needs one `_SESSION_ANCHORS` entry and reuses the same column. Low risk.

**Is the MT5 importer dead?** The **pipeline** has one consumer: `XAUUSDm`, a
reference store. The **module** is load-bearing, because `store_path` and
`_sha256` are imported by 7 modules (loader, runner, dukascopy, session_store,
fixtures, dump tool). Delete it and `test_importer` fails plus every loader
import breaks. Move the two utilities into `paths.py`, and the remaining ~150
LOC of MT5 parsing can stay for the reference store.

**`FEED_EXCLUSIONS` in code rather than config.** Inconsistent with
`cot_release_overrides`, which is config for the same reason. Moving the file is
not the real fix, though. Whichever file it lives in, changing it rewrites the
store without changing the hash a run records (§1). Move it when GBPUSD needs
its first entry, and record the derived-store hash regardless.

**Are the density thresholds fitted to two stores?** The aborts are loose, not
tight. D1 aborts below **2%** of slot median (~29 minutes) against a legitimate
minimum of 14.2%, so GBPUSD will not trip them. The risk is the other
instrument class: W1 aborts below 40%, and a venue with multi-day holiday
closures (a European index at Christmas: 2 of 5 days = 40%) sits on the line.
Slot-relative normalises session **length**, not holiday **calendars**.

**Coverage.**

- `validate_candles` (OHLC sanity, duplicates, ordering) has run on **100% of
  bars in every store** at write time.
- The density guard covers H1/H4/D1/D1NY/W1. M5–M30 (~1.3 M bars per pair)
  have **no density check**.
- `docs/data_quality.md` classifies H1/H4/D1/W1 of the two Dukascopy pairs:
  about **7% of derived bars** by count. It omits XAUUSDm and **omits D1NY**.

**That last gap blocks Layer 1.** Brief §5 tells it to skip "retained-but-clipped
bars (`docs/data_quality.md`)", and that document lists no D1NY bar.

**Is the epoch grid re-verified on re-import?** It holds by construction (a
fixed `origin`), plus a unit test, plus one manual measurement (2026-08-08: gold
byte-identical across two re-imports). No import compares overlapping bars
against the previous store.

---

## 3. Macro layer: the scope question

**Smallest version that would have supported the COT regime idea:**
`providers/cot.py` + `events.py` + a release-time-filtered loader + `positioning.py`,
about 960 LOC. What was built is 2,380 LOC, plus a 542-line dashboard page. The
calendar half (MT5 export `.mq5`, `mt5_calendar.py`, the collision/re-key
machinery, `macro_feed.upcoming()` masking) serves news blackouts, which no
planned strategy uses.

**Counterfactual on the bugs.** Of payload masking, the event-time forward view,
dedup keys, COT release derivation and the stable sort, **one** mattered to the
strategy actually planned: the COT release derivation. Payload masking would
only matter via `macro_ahead(kind="cot")`. The other three are calendar-only.
So the lesson is about *when* to build, as you suspected.

**The twist:** the over-built calendar holds the independent record that
exposes the one COT bug still live (§0.1). It pays for itself if and only if
check 8 gets written.

**The 43k rows in never-traded currencies.** The store is 2.4 MB, so size and
speed cost nothing. An import-time scope filter would have avoided the JPY MOF
collisions but not the USD PCE ones.

**`with_deltas` warmup: already closed, and the docs never noticed.** `warmup=`
on `load_macro` (built 2026-08-09) is exactly the "reach back with a declared
warmup" option; its own docstring says so. `positioning.py`'s header and
`PROJECT_CONTEXT.md` Part 6 still describe it as open, and still say reaching
back is what invariant 1 forbids (1b now sanctions it). The live gap is
different: there is **no load-time hook**, so a strategy cannot run
`with_deltas` once. Decision space: warmup sized to the lookback (built) **and**
a refuse-to-score-until-N-valid-weeks gate. The second is ~5 lines, and it
belongs to the regime design.

**Is there a research affordance? Yes. The tap exists, and nobody has turned
it.** "Gold's forward 5-day return by decile of 6-week change in commercial
net", on **train only**, took ~15 lines of pandas on the existing loaders and
ran in under 2 seconds. Result: n=410, non-monotonic, top decile +0.54% with
t=2.35 and bottom decile −0.40% with t=−1.49. One of ten deciles at |t|>2 is
what chance produces. That is **one trial on the COT idea**, on training data.
It sits in no ledger, which is the point made in §1. And the release times it
used carry the §0.1 look-ahead.

---

## 4. Engine, costs, broker

**Is sizing and margin misfiled?** Partly. Fixed-fractional risk sizing plus an
equity floor is a **single-position risk rule**, not portfolio construction.
Filing it under a Grinold–Kahn stage is how it got deferred. But it does **not**
block the next step: PCR Layer 1 has no P&L by design. It blocks the drawdown
line of `kill_criteria.md` and all of bucket 3.

**Minimum version.** Expose `ctx.contract_size`; have the strategy compute
`size = risk_frac × equity / (|entry − sl| × contract_size)`; add a broker
equity floor that halts the run and records `halted_at`; add one test. **3–5
hours** including tests. It hasn't been built because the 2026-08-16 decision
put sizing inside "the new strategy", and no new strategy exists.

**Warmup and `on_bar`.** Unchanged since the 2026-08-16 decision (engine.py
unmodified). Layer 1 does not use the engine, so it does not bite yet. Swing
detection can be recomputed from a bounded window (look-back, which warmup
serves). A liquidity-pool registry or a COT regime cannot. **DEFER, trigger:
the first `Strategy` that keeps state across bars.**

**Spread at entry vs exit: quantified for PCR's entry time rather than
accepted.** PCR's entry is the D1NY bar open (interpretation entry 12), which
is the **daily rollover minute**:

- The store charges a fill at a D1NY open a median of **17 points on EURUSD
  (p90 48)**, against **3** during the London/NY session: 5.7×. After
  `scale: 2.667` that is ~4.5 pips at the median.
- Gold's first minute is 18:00 NY (after its maintenance break): **454 vs 287
  points**, 1.6×.

So entry-at-bar-open is not only "the worst realistic price". It is the widest
spread of the day, and at entry that is correctly charged. The exit-regime
question is secondary. The first-order point is that entry 12 (an ADDITION) is
a cost choice, and it should be logged as such.

**The rollover boundary is wrong for intraday holds.** `rollovers_between`
counts **UTC midnights**. Exness rolls at **21:00/22:00 GMT = 17:00 New York**,
the same instant D1NY is anchored to. (Source: Exness help-centre and broker
guides found by search, not a signed spec. Corroborated in-repo by the spread
spike at exactly that minute and by `config/costs.yaml:143`.) For ma_cross's multi-week holds the error
washes out. For a PCR trade entered at 17:00 NY and closed within the trading
day:

- The venue charges **0** rollovers.
- The model charges **1** (it crosses 00:00 UTC).
- A Tuesday-evening entry is charged **Wednesday's triple** (long gold:
  3 × $48.25 = **$145/lot**) for a trade that never crossed a rollover.

**"Swap is 97%" inverts for PCR.** An intraday strategy entered just after the
rollover pays near-zero real swap and a peak spread.

Fixing the boundary may move `test_selftest_ma_cross.py`'s constants. Decide
first whether a cost-semantics change counts as an "engine change" under
invariant 4.

**Slippage 0.10.** It cannot be meaningfully bounded from M1 mid bars. Mids
have no depth, and the spread spike already carries most of the 17:00 effect. A
sensitivity run at {0, 1×, 3×} is cheaper and more honest. It costs three run
rows.

**Is holding period a visible cost driver?** No. Swap appears only as a column
after the fact. The dashboard's "Costs paid" tile **still omits swap**
(`run_detail.py:103`, audit B1, unfixed for six weeks).

**`metrics.py` test coverage.** Still **zero** (grepped: no test references
`compute_stats`, `profit_factor`, `max_drawdown`, `pf_strip_best3`). The
known-answer test: a hand-written 6-trade list including a breakeven trade, one
trade larger than the peak (drawdown fraction ≠ fraction at the cash maximum),
and a ≤3-trade case for `pf_strip_best3`. About 1–2 hours. It wasn't written
with the ma_cross self-test because that one asserts *trades*, and metrics were
assumed to be arithmetic.

**Is PF the right headline?** Not for PCR. Layer 1's statistic is a
**proportion** (survival rate), so its interval is a binomial (Wilson) CI. At
n=300 and p=0.9 the 95% half-width is about **±3.4 pp**: enough to tell 90% from
82%, not enough to tell 90% from 87%. `metrics.py` has no R-multiples (`avg_rr`
is a cash ratio), no bootstrap and no CI. A PF-based kill criterion would be
written against a statistic you have already said you distrust. Write the
criterion on the statistic the study produces.

---

## 5. Results, runs, trial accounting

**Correction to the premise: `runs.sqlite` has 6 rows, not 429–516.** Those are
test counts. All 6 are `ma_cross`, `mode=train`, D1, `bankrupt=1`, created
2026-08-09. Distinct configurations per split: train 6 (5 distinct param/pair
combinations plus one warmup variant), validation 0, holdout 0. The count is
computable today only because every row is obviously a smoke test.

**Missing columns, all still retroactively free because every row is smoke:**

- `purpose` (smoke | exploration | hypothesis)
- `config_path` + `config_sha`
- `start` / `end` as requested
- `git_sha` + `dirty`
- the sha256 of each **parquet loaded**, not the raw CSVs

The PCR study bypasses the ledger by design (brief §9), so for the work that
matters most the trial count lives only in `interpretation_log.md`.

**Can validation be run casually?** Yes. `mode: validation` needs no flag.
**Recommendation:** `--allow-validation` plus a required
`preregistration: path/to/file.md` in the config, whose sha is stored on the
row, and a refusal if the file is not committed. About 1–2 hours. This turns the
one-way door from discipline into mechanism.

**Reproducibility, actually tested.** All **6 runs rebuilt in memory and match
bit-for-bit**: trades (entry/exit time and price, pnl, swap, spread) and equity
curves. The cost snapshots show zero drift from current config. Two caveats:

- The two `smoke_warmup` runs reproduce **only** because I read
  `start: 2016-01-01` from the yaml. The row does not record it.
- No run exercises D1NY, M1 or macro, so this proves the D1 path only.

**Is "every run comes from a config" enforced?** No. `run_one` is public and
config-free, and the row records no config.

---

## 6. Strategies, concepts, definitions

- **`docs/definitions.md`: complete, reviewed, and UNCOMMITTED.** 431 lines,
  zero open markers since 2026-08-20. HEAD still holds the 77-line stub from
  `7dfcc6c`. Nothing is implemented, correctly, because the gate is marking.
  The actual blocker is **one `git commit`**, then §0.2.
- **Blind fixtures: 0.** `data/fixtures/blind/` and `worked_examples/` hold only
  READMEs. The ordering is not yet provable, and per §0.2 the tooling would
  currently record the wrong sha.
- **Can a fixture be backdated?** A blob sha cannot be forged to match text
  that did not exist, but it says nothing about time. Commit timestamps can be
  set freely (`GIT_COMMITTER_DATE`). DAG order plus a push to `origin` is the
  only third-party evidence of "before". That means committing definitions and
  marks and **pushing them before any Layer 1 code commit**.
- **Validation budget burned so far. No running total exists anywhere.**
  Reconstructed:
  1. EURUSD Oct 2024 and Dec 2024 feed-exclusion investigations (validation,
     data quality)
  2. D1NY split-population counts (trivial)
  3. **The video's worked examples, 19 Nov 2024 → 3 Jan 2025.** Already SEEN,
     because you watched them, whether or not they are ever transcribed
  4. Holdout-side: the 2025-02-21 / 03-03 / 03-07 feed-stall investigation
  5. This session: COT release timestamps across all splits (metadata only, no
     returns)

  Item 3 is the big one. Validation's window around the worked examples is
  spent regardless.
- **Excel reconciliation.** Nothing in the repo refers to an Excel Layer 1 run,
  so I cannot check it. **Decide the tiebreak now:** the repo run is
  authoritative *if and only if* it passes fixture conformance. Every
  Excel-vs-repo disagreement is resolved **day by day against the written
  definition**, never by averaging and never by picking the better number. Each
  resolution that changes a rule is logged in the rule-change table of
  `interpretation_log.md`, dated.
- **Interpretation log:** exists. 19 entries (13 transcribed + 6 new), of which
  3 are ADDITIONS/DECISIONS (11 C4 guard, 12 entry timing, 19 gold anchor).
  Trial ledger 4, **0 evaluated**. Rule changes from worked examples: 0.
- **Per-instrument bounds.** PCR Layer 1 has **no price-unit parameters**:
  `swing_lookback` and `pool_lookback` are bar counts, strictness and trigger
  are categorical, `min_rr` is a ratio. It is not blocking now. The categorical
  gap (§1) blocks bucket 3.
- **Is `concepts/` the right abstraction?** Not yet. The brief itself says
  Layer 1 needs "no concepts library". The only evidence of sharing is that
  Layer 2's terms are reused *within* PCR (displacement inside CSD and inside
  inversion FVG). **CUT the promise, and create `concepts/` when a second
  strategy imports a term.** Until then, terms live in the PCR package and
  point at `definitions.md`.

---

## 7. Dashboard

- **What decision has it changed?** The logbooks record the dashboard exposing
  its own display defects (the 26-report cap, the event-time axis), plus the
  bankrupt flag. None of those is a research decision. Supporting evidence: the
  "Costs paid" tile has understated cost 22× for six weeks and nobody has hit
  it.
- **Which pages were opened last month?** There is no usage signal in the repo.
  Only you know. Given 6 degenerate runs, I would expect the run pages to be
  unused.
- **Macro page:** a data viewer. It cannot slice returns by macro state. The
  §3 query is the research tool, and it fits in a notebook.
- **Test cost:** 26 tests, ~15 s in isolation (~15% of measured test time,
  including an 11–19 s first-render setup). That is acceptable for a render
  guard. The real cost of the dashboard is the ~2,150 LOC that follows every
  schema change.
- **Verdict: DEFER. Freeze it,** fix or delete the costs tile (5 minutes), and
  add no page until a strategy produces a result worth looking at.

---

## 8. Tests and process

**Split of the 516 tests (approximate):**

- **Invariant guards** (~150): feed, broker, costs modes, loader splits,
  selftest, macro partition, anchor.
- **Regressions for bugs found** (~120): dedup, stable sort, payload, COT
  release, density, point size, display mode.
- **Code no strategy runs** (~155): macro + dashboard. Plus 83 in the D1NY
  family, pending Layer 1.

**Which tests have never failed?** There is no CI history, so it is unknowable
from the repo. What *is* knowable is which tests **would pass against a wrong
implementation**. Three were found this session:

1. The scaling guard vs the trade-list quadratic (§0.3)
2. `test_definitions_sha_reads_the_committed_file` vs the stub sha (§0.2)
3. `verify.py` check 7 vs holiday and ION releases (§0.1). Not a pytest, but
   the verifier the store is signed off by

A fourth class: `verify.py` and `data_quality_audit.py` have **no tests at all**.

**Branch.** `macro-layer-audit-2026-08-03` is 7 commits ahead of `main`, 0
behind, and pushed (HEAD == origin). Nothing is abandoned or duplicated. The
real exposure is **everything since 2026-08-16 living only in the working
tree**, about 40 days and ~3,000 lines across `session_store`, `fixtures`,
definitions, the interpretation log, tests and D1NY stores. Committing it is
also the precondition for marking. `costs/measured-spread-and-real-swap` is
merged and can be deleted.

---

## 9. The edge lens

**The last five sessions** (08-08 data hardening, 08-09 splits and warmup, 08-16
audit, 08-19 D1NY/fixtures/definitions, 08-20 review and marking tool): four
moved "a found edge is correctly measured". Only the definitions drafting moved
"find an edge", and even that is upstream of any test. Across all **15 logged
sessions, no hypothesis has been run against data**. The last repo activity was
2026-08-20, 38 days ago.

**The cheapest experiment that could falsify PCR this week.** Not Layer 1: a
**base-rate null for the benchmark itself**.

- Before any detector exists, compute on EURUSD D1NY train the *unconditional*
  rate at which a day's extreme survives the next day unbreached (the same
  touch/close rules), over **all** days and over random 3-day windows.
- If the unconditional rate is already ~85–90%, then hitting "90% / 82%" proves
  the interpretation conforms but says **nothing** about directional
  information. The brief conflates the two: conformance is not edge.
- It is ~30 lines, needs none of the six terms, and cannot bias a mark (it
  measures outcomes on arbitrary days, not structures). Pre-register the reading
  first: "if base rate ≥ X, the benchmark is uninformative".
- Suggested order: commit definitions → fix §0.2 → mark → run the null → Layer 1.

**Distributions held but never looked at:**

- M1 spread by minute of the New York day. §4 took one slice of it and it
  changed the cost picture for PCR.
- Sunday-open gap distribution, which matters because D1NY's first bar opens on
  it.
- COT-conditional returns: now looked at once on train, and noise-shaped.
- Calendar-event-day return dispersion.

Each is a half-day at most.

**Null strategy.** None exists. A `random_entry` strategy (seeded; entry
probability, holding period and stop distance as declared params; `seed` as a
param so each seed is its own run row) is ~50 lines. For Layer 1 the null is the
base-rate computation above. For bucket 3 it is this strategy. It is the
single highest-value missing piece for edge work, because it is what every
future number gets compared to.

**What would make you abandon PCR?** Yours to write, before Layer 1 finishes.
The questions it needs to answer:

1. What fixture precision and recall ends it at step 6 of the brief?
2. How close to the base-rate null does the close-trigger survival have to be
   to count as "no information"?
3. How many rule changes from worked examples make validation dead? The log
   says two vs fifteen; pick the number.
4. After the 17:00 spread (§4), what median offered R:R makes bucket 3
   pointless?

---

## Scorecard — the rubric, per module

Consumers = non-test callers today. Verdict triggers are events, not "later".

| Module | Consumers | Delete → what breaks | Market question it enables | Design fit | Scope vs cheapest correct | Verdict |
|---|---|---|---|---|---|---|
| `data/dukascopy.py` | 1 (sole producer of both research stores) | 47 tests; no intraday data | Every intraday TF; measured spread | Right | ~2× (density and exclusions, each earned by a real defect) | **KEEP**. FEED_EXCLUSIONS → config at GBPUSD's first exclusion |
| `data/importer.py` (MT5) | pipeline 1 (XAUUSDm ref); utilities 7 | 12 tests; every loader import | None today (it did cross-validate Dukascopy) | Utilities misplaced | Small | **KEEP**. Move `store_path`/`_sha256` to `paths.py` next time touched |
| `data/resample.py` | 2 | Everything above M1 | All derived TFs | Right | Right | **KEEP** |
| `data/session_store.py` (D1NY) | store built; Layer 1 next | 27 tests; D1NY unrebuildable | The source's daily candle | Right | ~3× | **KEEP, frozen**. Revisit on a new session family |
| `data/fixtures.py` | 0 | 39 tests | Evidence mechanism, not a market question | Right, with §0.2 | ~1.5× | **FINISH** this week, before the first mark |
| `tools/dump_d1_fixture.py` | 0 (input to marking) | 17 tests | Same | Right | Right | **KEEP** |
| `tools/data_quality_audit.py` | CLI | Nothing (0 tests) | None | Right | Right | **FINISH**: add D1NY before Layer 1 (brief §5 depends on it) |
| `macro/providers/cot.py` + `positioning.py` | dashboard, verify; 0 strategies | ~22 tests; COT store unrebuildable | COT regime: answerable today in 2 s | Right | Near cheapest | **FINISH**: holiday + ION releases (§0.1) before any COT result is trusted |
| Macro calendar (`mt5_calendar`, `.mq5`, collision machinery) | 0 strategies | ~40 tests | News blackout (not asked); COT cross-check (unexploited) | Right | Well past needed | **DEFER / freeze** until a strategy declares `kinds=["calendar"]` |
| `macro/verify.py` | CLI | Nothing (0 tests) | None | Check 7 tests the rule, not the truth | — | **FINISH**: add check 8 (COT vs MT5 CFTC release) |
| `engine/macro_feed.py` | 0 strategies | 38 tests | Release-time gating | Right | Built ahead of need | **DEFER / freeze** until first `uses_macro` strategy |
| `engine/broker.py` | engine | Everything | Fills | One position, no floor | Right for v1 | **FINISH**: equity floor, at bucket 3 start |
| `engine/costs.py` | broker | Everything | Cost realism | Rollover boundary wrong for intraday | Right | **FINISH**: 17:00 NY rollover before any bucket 3 P&L |
| `engine/metrics.py` | engine | Stats | Every kill criterion | No CI, no R | Minimal | **FINISH**: known-answer test before `kill_criteria.md` gets thresholds |
| `engine/engine.py` warmup | runner | 20 tests | — | Half-feature for stateful strategies | — | **DEFER**: first stateful `Strategy` |
| `engine/registry.py` | runner | Param enforcement | — | No categorical params | — | **FINISH** at bucket 3; **CUT** `list_strategies`/`build_strategy` (dead) |
| `results/store.py` + `runner.py` | CLI | The ledger | Trial accounting | Missing purpose/config/git/start | — | **FINISH** before the first validation run |
| `dashboard/` (all) | you | 26 tests | None (viewer) | Plugin system for one plugin | ~5× a notebook | **DEFER / freeze**. Fix or remove the costs tile |
| `btlab/concepts/` | — | Nothing (empty dir) | — | Premature | — | **CUT** the promise; create on a second consumer |
| `strategies/ma_cross` | tests + smoke | Invariant 4 | None (by design) | Right | Right | **KEEP, frozen** |
| `XAUUSDm` store | smoke batch | 2 runs | Reconciliation only | — | — | **KEEP** as reference; drop from `smoke.yaml` next time it is run |

**Tally for question 3 ("what market question does it let me ask?"):** of 21
rows, **5** enable a market question someone has actually asked (dukascopy,
resample, D1NY, COT provider, costs). The rest is legitimate infrastructure, or
answers a question nobody has asked yet.

---

## Suggested order (smallest first)

**Status, end of 2026-09-27:** steps 1, 2 and 6 are DONE and step 5's check is
DONE (the store correction is not). Steps 3 and 4 are the author's. Details are
in the logbook entry, part 2. Test count 557.

1. **Commit and push** the working tree, definitions included. (Minutes. Unblocks
   marking; removes 40 days of single-copy risk.)
2. **Fix `definitions_sha()`**: refuse when `docs/definitions.md` differs from
   HEAD, and have the loader resolve the sha with `git cat-file -e`. Fix its
   test. (≈30 min.)
3. **Mark the blind fixtures; commit and push before any Layer 1 code.**
4. **Pre-register and run the base-rate null** (§9). (≈1 h.)
5. **COT check 8**, then decide on overrides from the MT5 CFTC rows or the CFTC
   schedule (re-import with `--replace`). (1–2 h.)
6. **D1NY into `data_quality_audit.py`** (needed by brief §5). **Scaling
   fixture** that actually trades. **Layering test.** (≈1.5 h total.)
7. Before bucket 3: `metrics.py` known-answer test, run-row columns +
   validation pre-registration gate, 17:00 NY rollover, equity floor + sizing,
   categorical params.

Sources consulted for §0.1 and §4:
[CFTC COT Release Schedule](https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm) ·
[CFTC press release 8662-23 (ION postponement)](https://www.cftc.gov/PressRoom/PressReleases/8662-23) ·
[Exness Help Center: About swap](https://get.exness.help/hc/en-us/articles/360014709151-About-swap)
