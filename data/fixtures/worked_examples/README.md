# `worked_examples/` — days the source marked, with the source's verdicts

Ground truth from the teaching material. This set answers a different question
from `blind/`: **can the written rule reproduce the source's own examples?** If
it cannot, the rule is wrong regardless of how clean the methodology is.

- **These dates are whatever the source used, and they fall in the VALIDATION
  split. That is forced, not a choice.**
- Every fixture here therefore carries `burned_region: true` and a `source`
  field in its `meta.json`, and `load_fixture()` **refuses to load without
  them**. Each day is a recorded withdrawal from validation's one-shot budget;
  unrecorded withdrawals are how a one-shot budget silently reaches zero.
- The marks are the **source's**, not the reader's. Labelled as such.

## Do not redraw the splits to move these dates into train

It is technically still available — no run has touched validation yet — but
moving a split boundary for a strategy's convenience is fitting the split to the
strategy, and it is invisible in every run thereafter.

## Never merged with `blind/`

`blind/` proves the rule is mechanical; this set proves the rule is *the
source's* rule. A comparison harness must report them separately: a rule that
scores well here and badly there has been fitted to the examples, and a rule
that scores well there and badly here is mechanical but is not the rule taught.
