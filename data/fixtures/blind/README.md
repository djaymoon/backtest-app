# `blind/` — days marked from the written definition alone

Days chosen and marked from `docs/definitions.md` **before any detector existed
and before any output was seen**, having never seen them marked by anyone.

This set answers one question: **is the written rule mechanical?** If a person
applying only the text reaches the same verdict the code does, the text is a
specification. If not, it is a description.

- **Train split only** (`< 2022-01-01`, per `config/splits.yaml`). The dates are
  chosen freely, so nothing forces them anywhere else.
- Marked before Layer 1 code exists. Once the code is written, hand-marking
  becomes an imitation of the implementation rather than an independent
  application of the definition — in perfect good faith, without looking at a
  single output. There is no version of "mark it later" that preserves this.
- Selected to contain the **contested** configurations, then **every day in each
  chosen week is marked**, not only the contested ones. Selection alone measures
  whether the detector agrees on days someone flagged; it cannot measure the
  detector firing on days nobody looked at.
- `reason` is filled on every mark, including the obvious ones.

## Never merged with `worked_examples/`

See that directory's README. The two sets answer different questions and
collapsing them silently destroys the second one. `load_fixture()` refuses a
bare name for this reason — the set is always named explicitly.
