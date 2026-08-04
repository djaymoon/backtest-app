# 2026-08-05 — Making the COT data causal enough to build a regime on

**Headline:** Three look-ahead defects, all on COT, all silent — the forward
view leaked the entire positioning report because it masked only `actual` and
COT has no `actual`; the release date assumed every report is dated Tuesday, so
42 holiday-week reports went public a day early; and two government shutdowns
put up to **50 days** of fabricated release history into the store. Fixed,
re-imported, and the payload accessor moved out of the dashboard so the engine
can use it (366 tests green, was 336).

---

## Why this session happened

The next phase is a COT-driven regime system — commercial net, ~6-week change.
Before designing any of that, the question was whether the data underneath it is
actually causal. It was not, in three separate ways, and none of them would have
raised anything or looked wrong in a result. All three land on COT specifically,
which is to say on exactly the series the regime would be made of.

## What changed, and why

### 1. `macro_ahead()` was returning unpublished positioning

`MacroFeed.upcoming()` masked one column, `actual`, and documented that as "the
entire safety property of this method". It is — for the calendar. **COT's
`actual` is null on all 4,592 rows**: positioning has no single headline number,
so the provider records all three trader legs in `payload`. So the mask was a
complete no-op for COT, and `ctx.macro_ahead(kind="cot")` handed a strategy
`noncomm_net`, `comm_net` and `open_interest` for a report the CFTC had not yet
published. Three days of look-ahead, every week, on the one source the whole
two-timestamp layer exists for.

It survived because the test fixture set every payload to `"{}"` — a fixture too
coarse to express the thing it was guarding. That is the same shape as the four
bugs found on 2026-08-03 and named in PROJECT_CONTEXT Part 3; this is the fifth.
The fixture now carries real payloads, and the test that catches it is a COT-
shaped row with `actual=NaN`.

The fix masks `payload` too, by **fail-closed whitelist**
(`SCHEDULE_SAFE_PAYLOAD_KEYS`): a kind with no entry loses its whole payload.
The alternative — blocking known-measured fields — leaks any new field until
somebody remembers to add it, invisibly. `calendar` keeps `time_mode` and
`event_id` (a blackout rule legitimately needs to know whether a release clock
is fixed *before* the release); `cot` has no entry at all. `forecast` and
`previous` stay visible as before, correctly.

The masked frame is now built **once, in `__init__`**, alongside the released
one, sharing one set of filter positions. `upcoming()` had been copying its
window every bar; adding payload masking to that would have put a json
round-trip in the per-bar path — the exact cost `released()` had to shed in
August. Both views are now `.iloc` slices of cached frames, and
`test_engine_scaling.py` pins it.

### 2. The release date assumed every report is dated Tuesday

`release_utc()` was `report_tuesday + timedelta(days=3)`. But 42 rows are dated
**Monday** — the CFTC moves the snapshot back when a holiday falls in the
reporting week, while still publishing on the same Friday. `+3` put those
releases on a **Thursday**: visible to a backtest a full day before they
existed, and only ever in holiday weeks, which is where a positioning strategy
behaves oddly anyway.

Now it advances to the next Friday (Tuesday +3, Monday +4), and **raises** on
any other weekday — that would be a misread date column, which shifts the entire
series rather than 42 rows of it. One existing test had to change: it generated
28 report dates as consecutive calendar days purely to get 28 rows, which the
new guard correctly refuses. It now uses real Tuesdays.

### 3. Two shutdowns' worth of fabricated release dates

The deeper problem: **the release instant is not in the CFTC's data at all.**
The files carry the report's as-of date and nothing about publication, so
`release_ts_utc` is derived — and a derivation cannot know about a week the
agency was shut. Both federal appropriations lapses in this store's range
suspended COT and released the backlog later, in order:

- **2018-12-22 .. 2019-01-25.** Publication resumed Friday 2019-02-01 with the
  2018-12-24 report, then one report Tuesday and one Friday until current
  (CFTC press release 7864-19). The store claimed 2018-12-24 was public on
  2018-12-27; it was public on 2019-02-01 — **36 days early**, in the middle of
  the **training** split.
- **2025-10-01 .. 2025-11-12.** Here the CFTC published the catch-up table
  outright (press release 9147-25, superseding 9138-25). The 2025-09-30 report
  was stamped 2025-10-03 and actually printed 2025-11-19 — **47 days early**,
  in the **holdout** split.

`cot_release_overrides` in `config/macro.yaml` now carries all 23 corrected
report dates with their sources cited. Two independent checks say the tables are
right: every report date in the overrides already exists in the store with a
matching as-of date, and **both chains close on a `derived` row at exactly 3
days** (2019-03-05 → 2019-03-08 and 2025-12-30 → 2026-01-02), i.e. the
corrections end precisely where the normal schedule resumes rather than
somewhere chosen. For 2019 the intermediate dates come from the CFTC's stated
Tue/Fri cadence pinned at both ends — 11 slots for 11 backlogged reports,
landing on the published "current by 8 March" date. For 2025 every row is read
straight off the CFTC's own table.

Every COT row now records `release_derived` in its payload, for the same reason
`nonrept_derived` exists: a computed value cannot corroborate anything, and a
reader weighing a positioning timestamp should know which kind it is looking at.
161 rows (23 dates × 7 scopes) are declared; 4,431 are derived.

**A correction re-keys the row.** `release_ts_utc` is in `DEDUP_KEYS`, so
changing it changes the key — a merge would ADD the corrected row and KEEP the
stale one, leaving one report with two releases and the earlier of them still a
look-ahead. This is the identical failure `check_rekeyed_calendar` already
guards for from the *other* timestamp, and the importer was blind to it here.
`check_rekeyed_cot` now refuses that merge and says to use `--replace`. It is
scoped to COT deliberately: a calendar period legitimately carries several
releases (flash then final, 10,158 of them), so the same signature there is data,
not a re-key.

`verify.py` gains **check 7**, and the split in it is the point — only
**derived** releases are held to the Friday rule, because a declared release is
by definition one the CFTC did not publish on schedule. My first version
asserted "always Friday" and duly flagged 98 correct rows as broken; the
shutdown backlogs came out on Mondays, Tuesdays and Wednesdays as the agency
worked the queue.

### 4. The positioning accessor moved out of the dashboard

`dashboard/common.py: cot_df()` already unpacked the payload and computed
week-over-week deltas, correctly — including the two subtle parts (series
identity is the **scope**, not the market name, so the NYMEX → WTI-PHYSICAL
rename week keeps its delta; and `step_days` distinguishes a holiday-shifted
6-day step from a genuinely missing report). It sat in the read-only layer,
where the engine could not reach it, so a regime strategy would have had to
write a second implementation — and the second one is the one that quietly
disagrees.

It is now `btlab/macro/positioning.py`. Named for what it returns rather than
its source, and deliberately not `cot.py`, since `providers/cot.py` already owns
that name and does the opposite job. `cot_df()` is a thin wrapper; the dashboard
smoke tests (which really execute `app.py`) are the guard that nothing moved.
One thing was added on the way: ordering is by **event_time**, the week each
report describes, which is what makes consecutive rows adjacent weeks. Release
order gives the same answer in normal operation and comes apart exactly during a
shutdown backlog — the case that now exists in the data.

### 5. The positioning card was hiding half of a filtered year

Reported from the dashboard right after the above: filter Macro to XAU + 2025
and the per-scope COT card showed 26 reports out of the year's 52, with nothing
on screen indicating the other 26 existed. `COT_ROWS` was a fixed newest-26 cut
and, unlike the events table below it, the card had no "Load N older" control.

`COT_ROWS` is now **52** — one year of weekly reports, which is the natural page
for a card sitting under a Year filter — and the card pages with the same
`mono_button` the events table has always used. Measured on the real store:
XAU 2025 shows all 52 with no button; XAU 2024+2025 shows 52 with "Load 52
older"; unfiltered shows 52 of 656. Filter changes reset both pagers, so a depth
reached in one view does not silently carry into the next.

`theme.mono_button` gained an optional `marker`, because without one a test can
only find the button by its visible text — which contains a row count and so
changes with the data. Both pagers now carry one (`cot-more`, `events-more`).

Two things worth recording from writing that test, since both make a broken
pager pass:

- `await user.should_see("NEWEST 62 OF 62")` matched the **events** card, which
  counts the same rows and reaches its total on first render. It returned
  instantly, the assertions then read a card that had never refreshed, and the
  test failed for a reason that looked like a product bug. The await has to be
  scoped to the card under test — here by including the contract name.
- `user.find(marker=...)` **raises** when nothing matches rather than returning
  an empty set, so "the button is gone" cannot be asserted on `.elements`.

**Not changed, and deliberately:** the EVENTS table still renders COT rows with
"—" under ACTUAL / FORECAST / PREVIOUS. Those are calendar concepts and a COT
report has none of them — 0 of 4,592 rows carry any — which is the same fact
that made the payload leak invisible. The positioning cards above are where COT
is readable, and they now show the whole filtered range.

## Verified, not assumed

- **367 tests green** (was 336). `test_selftest_ma_cross.py` unmoved — none of
  this touches the fill path.
- **The leak is closed on real data**, not just in a fixture: walked the whole
  H4 train split (14,339 bars) with the real XAU COT universe — 0 payload fields
  in any `upcoming()` row, and `released()` still carries `noncomm_net` on 2,049
  sampled bars. The schedule is visible, the numbers are not.
- **Store rebuilt** (`--replace --allow-collisions`): 179,826 rows, identical
  per-source counts (4,592 COT / 175,234 calendar) and the same 4 documented
  residual collisions, so nothing but the release timestamps moved. New sha256
  `47b2870e…`. **No recorded run is invalidated** — all four runs in
  `runs.sqlite` are `ma_cross` with `macro_spec: None`.
- **Verifier exits 0.** Anchor unmoved at 99.9% (1,399/1,401), chain integrity
  0.01%, zero-sum exact on all 4,592 rows, and check 7 now reports 4,431 derived
  releases **all on a Friday** — the 42 Thursdays are gone.

## Open after this session

- **The regime system itself is still to be designed** — measure, lookback,
  scoring, how a strategy consumes it. Deliberately not touched here.
- **One question the regime phase has to answer:** `with_deltas` diffs against
  the previous row *in the frame it is given*. The dashboard passes the whole
  store, so every delta is real; a backtest passes a frame already truncated at
  the split boundary, so the first rows' deltas are NaN even though those weeks
  were genuinely public. That is a warm-up question — how much pre-split history
  does a 6-week change need before its first honest verdict — and reaching
  outside the split to fill it in is what invariant 1 forbids. Left to the
  caller on purpose.
- **`release_utc` still assumes 15:30 ET** for the declared dates too. Only the
  DAY was ever in question (the corrections are 6-50 days); the hour is the
  standard release time and 9138-25 restates it for the resumption. Worth
  revisiting only if a strategy ever trades within hours of a COT print.
- `macro-layer-audit-2026-08-03` is now **5 commits ahead of `main`** and still
  unmerged.
- `docs/definitions.md` and `docs/kill_criteria.md` — unchanged, still yours.
