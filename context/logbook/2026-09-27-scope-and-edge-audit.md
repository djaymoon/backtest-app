# 2026-09-27 — Scope and edge audit

**Headline.** A read-only audit against the author's six-question per-module
rubric turned up three live defects, each of the repo's recurring "representation
too coarse" shape:

- The COT store still carries look-ahead on 41 weeks per scope.
- `definitions_sha()` would stamp fixtures with the stub's sha.
- The scaling guard makes zero trades, so it cannot see the quadratic it cites.

No code or data was changed. The full write-up is
`context/2026-09-27-scope-and-edge-audit.md`. 516 tests green (190 s).

## What changed

Only documents: the audit file, this entry, and two corrections to
`PROJECT_CONTEXT.md`, whose "the COT data is now causal" claim is false.

## The findings worth carrying

**COT release derivation, round two.** The MT5 calendar already holds 11,855
CFTC rows with actual print times. Matched against the COT store: 610 of 651 XAU
weeks agree to the minute, and the 2018-19 overrides agree exactly. The other 41
disagree in two ways:

- **Federal-holiday weeks publish Monday, not Friday (38 weeks, 72 h early).**
  Confirmed on CFTC's own release schedule, whose 2026 Mondays match three
  stored rows.
- **The Feb 2023 ION ransomware postponement is missing from the overrides**
  (CFTC press release 8662-23). 14–21 days early, in validation.

Per scope: train 25, validation 11, holdout 5; ~290 rows over 7 scopes.
`verify.py` check 7 passed all of it, because it checks that the Friday rule was
applied, not that the rule is true. **Why it matters:** the regime system is the
next planned phase, and it would have been fitted on releases up to three weeks
early. The detector (a check comparing against the MT5 CFTC rows) costs an hour
and needs no new data.

**`definitions_sha()` reads HEAD, and HEAD holds the 77-line stub.**
`docs/definitions.md` was reviewed on 2026-08-20 and never committed. Its test
(`len == 40 or ""`) passes on the wrong value, and the loader only regex-checks
the sha. Commit, then make the function refuse when the working copy differs
from HEAD.

**Scaling guard.** Its probe blocks on `macro_ahead(4h)` against events every
20 minutes, so it never trades. With the original `closed_equity` quadratic put
back, it reports 1.05× against a 3× threshold.

**Two cost facts for PCR specifically.**

- A fill at the D1NY open is charged a median **17 points on EURUSD against 3**
  in session (5.7×). Entry 12 (bar-open entry) is therefore a cost choice as
  well as a timing one.
- `rollovers_between` counts UTC midnights, while the venue rolls at 17:00 New
  York. An intraday PCR trade would be charged one rollover it never incurs, and
  a Tuesday-evening entry is charged Wednesday's triple. "Swap is 97% of cost"
  was a ma_cross fact, and it inverts for PCR.

**Measured, not assumed:**

- All 6 recorded runs rebuild **bit-for-bit** (trades and equity). The two
  warmup runs needed `start` read from the yaml, because the row does not
  record it.
- A COT-decile conditional-return query on train takes ~15 lines and 2 s. The
  research affordance exists and had never been used. The one look is
  noise-shaped (one decile of ten at |t|>2), and it is an unledgered trial on
  the COT idea.

**Scope numbers:** macro + dashboard are 48% of production LOC and are executed
by no strategy. The `with_deltas` warmup "open question" was already closed by
`warmup=` on 2026-08-09; the docs had not caught up.

## Open after this session

- Commit and push the ~40 days of working-tree changes, definitions included.
  That is the precondition for marking.
- Fix `definitions_sha()` before the first mark.
- The author decides on the COT fix (check 8 + corrected releases,
  `--replace` re-import).
- Before Layer 1: D1NY in `data_quality_audit.py`, which brief §5 relies on; a
  pre-registered base-rate null for the 90%/82% benchmark.
- Before bucket 3: `metrics.py` known-answer test, the 17:00 NY rollover,
  sizing + equity floor, categorical params, run-row provenance columns, and a
  validation pre-registration gate.
- `docs/kill_criteria.md` is still empty, and there is no written PCR-abandon
  criterion.
