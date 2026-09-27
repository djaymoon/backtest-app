# 2026-08-20 — The author's review closes, and the tool marking happens from

**Headline.** The six drafted D1NY terms are through review with every question
answered — the last one resolved against the drafter, correctly. And
`tools/dump_d1_fixture.py` now produces the CSV a blind mark is made from, with
the two properties that make the mark evidence rather than a claim. 516 tests
green, up from 499.

---

## The umbrella doji case — closed, and my symmetry argument was false

The draft left one question open: with containment `inclusive` (resolution 4)
and a zero-height **wick** excluded (resolution 5), what happens when C2 is a
doji with real wicks and C3's body is zero-height at exactly the price where
those wicks meet? Both wicks qualify.

I proposed closing it by extending resolution 5 symmetrically — a zero-height
**body** cannot sit inside anything either. **That was wrong, and the author
rejected it on the right grounds.**

The two cases are not the same shape:

- **Resolution 5 is about the CONTAINER.** A wick with no extent is not an
  interval. It cannot contain anything, so there is no umbrella because there is
  nothing to be inside of.
- **The doji case is about the CONTENTS.** A zero-height body is an ordinary
  point, and a point either lies inside a real interval or it does not. Under
  inclusive containment it does. The container is fine; only the contents are
  degenerate, and a degenerate content is still a content.

**The error direction settles it independently**, on the same §ME-A1 asymmetry
that decided sandwich-over-umbrella and inclusive containment: inclusive creates
*more* umbrellas, opposing umbrellas cancel setups, so an error in that
direction **suppresses** results. Excluding the zero-height body pushes the
other way — it would *add* setups — which is the direction this project does not
accept errors in. My "symmetric extension" had exactly the wrong sign.

And it is not a curiosity: on a 5-decimal FX quote exact ties are common enough
that §ME-C makes them a **mandatory blind-fixture category**.

The asymmetry is now written into `docs/definitions.md` and expanded in
`docs/interpretation_log.md` entry 17, explicitly labelled so that a later
reader does not "tidy" the two rules into agreement — doing so would either kill
a legitimate umbrella or admit a container with no extent.

**The residual closed with no new rule.** When both wicks qualify the umbrella
has two draws at the same rate, which is the `umbrella_oppose` condition by
definition and resolves the way it already does: no trade. Nothing invented.

`docs/definitions.md` now carries **zero** open markers.

## `tools/dump_d1_fixture.py`

The input side of the fixture mechanism. `btlab/data/fixtures.py` reads marks
back; this emits the CSV they are made from. It writes nothing into the repo.

    python tools/dump_d1_fixture.py --pair EURUSD --tf D1NY \
        --start 2019-03-04 --end 2019-03-16 --truncate-at 2019-03-06 --out week.csv

Columns: `session_date, bin_label, open, high, low, close, source_minutes`.

**Why `session_date` leads.** On this store the label is the bin OPEN, so the
bin covering Monday's session is *labelled* Sunday. Marking is done in
trading-day terms, so the trading day is the first thing on the row and the
label rides alongside for traceability. This is not cosmetic — nine EURUSD bars
are labelled Dec 24 and are Christmas **Day** sessions, and a CSV led by the
label would invite marking all nine wrong.

**Why `--truncate-at` is a guard.** It cuts the file at a trading day so C1–C3
can be marked with C4 physically absent. The C4 guard is a rule the source does
not state (interpretation entry 11), so a mark made while its outcome was on
screen is not independent evidence about it. "The file I marked from ended at
C3" is a record; "I didn't look" is a claim.

**Splits are enforced by delegation, not re-implementation.** It goes through
`load_candles`, so a window reaching outside the requested split raises rather
than clamping and holdout needs `--allow-holdout`. Default mode is `train`,
because blind fixtures are train-only.

### One thing worth keeping: the rounding is a tie guard

Prices are rounded to the instrument's **half-point** — one decimal past the
point, because a mid series is the mean of two prices on the point grid.

This started as cosmetics (`1.1339899999999998` is miserable to mark from) and
turned out to be load-bearing. Float representation can make two prices that are
**equal as quoted** print differently, which **hides an exact tie** — and ties
are exactly what the strict-vs-inclusive rules turn on, and the category §ME-C
makes mandatory. Rounding surfaces them.

It is lossless in the only sense a float allows, and that was measured rather
than asserted: every stored price sits on its instrument's half-point grid to
within **2.2e-16** (EURUSD) and **9.1e-13** (gold) — 4.4e-11 and 1.8e-09 of a
half-point. The test uses `math.nextafter` to build a one-ULP difference, which
is the same magnitude as the real deviation.

A first attempt asserted the *store* was on-grid using the synthetic fixture.
That failed, correctly: `make_m1` builds prices on a 1e-6 grid, so the fixture
could not have shown the property either way. Replaced with a test of what the
tool actually promises.

## Tests

**516 passed** (was 499). New: `tests/test_dump_fixture.py` (17), covering the
column order, the truncation boundary, split delegation, the CLI's
stdout/stderr split, and the tie guard.

`tools/` had no test coverage at all before this — noted in the 2026-08-16 audit
for `data_quality_audit.py`, which still has none. This tool got tests because
it is upstream of every blind mark.

## Open after this session

- **Marking.** `docs/definitions.md` is complete and needs committing — the
  fixture `meta.json` records its git sha, so nothing can be marked until it is.
  Then `data/fixtures/blind/` (train only) and `worked_examples/`.
- **§ME-D: classify `2025-02-21 09:43`** — still the author's call. Holdout-side,
  and one of only three single-side feed stalls in 12.5 years.
- `docs/kill_criteria.md` still a stub; the brief gates its §8 on it.
- `tools/data_quality_audit.py` still does not know about `D1NY`, so
  `docs/data_quality.md` omits it.
- Interpretation-log numbering discrepancy (brief §2 says entry 13 for the feed
  mismatch, bucket 1 §ME-E calls it entry 15) recorded but not resolved.
