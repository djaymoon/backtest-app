# Logbook — index

Newest first. One file per working session.

**How to use this:** after a session, open the newest entry and paste it into
the Claude chat project to tell it *what changed*. To re-sync the project from
scratch instead, paste `context/PROJECT_CONTEXT.md` — the living full document.

| Date | Title | Headline |
|---|---|---|
| 2026-08-01 | [Measured spread cost model](2026-08-01-measured-spread-cost-model.md) | Gold spread stops being a guess: each fill charged the bar's own recorded spread × 0.56, calibrated against Exness's own `<SPREAD>` over 2,817 matched days; 47 distinct spreads on a 54-trade run where a session model gives 4; resample `spread` now `first` not `max` (205 tests green) |
| 2026-08-01 | [COT expansion + MacroFeed quadratic](2026-08-01-cot-expansion-and-macrofeed-quadratic.md) | COT now covers XAU/DXY/GBP/EUR/SPX/NDX/WTI (656 weeks each, 5 renames bridged); impact filter was silently deleting 100% of positioning data; `MacroFeed.released()` was O(bars×events) — M5 61 min → 14s; macro page rebuilt for 7 scopes with a cross-scope positioning card (183 tests green) |
| 2026-08-01 | [Dukascopy M1 provider](2026-08-01-dukascopy-m1-provider.md) | Gold imported as **mid** from paired bid+ask M1 — 4.43M M1 bars + 7 derived TFs, H1 train goes 2,786 → 52,960 bars; clock verified genuine UTC, mid cross-validated against Exness at r=0.9999999; fixed an O(bars×trades) quadratic in `Broker.closed_equity` that made M1 impossible (165 tests green) |
| 2026-07-31 | [COT positioning and context system](2026-07-31-cot-positioning-and-context-system.md) | `context/` created; repo state re-verified (127 tests green); COT read as week-over-week change on the macro page (uncommitted) |
| 2026-07-28 | [Macro layer and git init](2026-07-28-macro-layer-and-git-init.md) | Economic calendar built (a v2 item, pulled forward); two-timestamp look-ahead discipline; repo put under git; Multifactor Machine frame adopted |
