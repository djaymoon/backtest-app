# data/reference/

Files kept for **evidence and calibration only**. Nothing here is tradeable
data, and nothing here is an import source — that is the whole reason the
directory exists. `data/raw/` is swept by `python -m btlab.data.importer` and
`python -m btlab.data.dukascopy`; this directory is swept by neither.

## `EURUSDm_Daily_201401140000_202608070000.csv`

Exness MT5 D1 export, 2014-01-14 → 2026-08-07. **Spread reference only.**

Used once, to calibrate `spread.scale` for `EURUSD` in `config/costs.yaml` —
the same role the Exness gold export played for XAUUSD's 0.56. Over the 2,850
overlapping days with a non-zero `<SPREAD>` (26.5% of rows record 0, all before
2023-02-03):

    Exness EURUSDm median    8 points = 0.00008
    Dukascopy EURUSD median  3 points = 0.00003
                             ---------------------
    scale                            2.667

Cross-check against Dukascopy's 00:00 minute only gives 2.00; per-day ratio IQR
is 1.80–2.67. The spread is quantised to a few integer points on both sides, so
this scale is less precisely pinned than gold's — see the comment on the EURUSD
block in `config/costs.yaml`.

It lives here rather than in `data/raw/` because its filename matches the MT5
importer's pattern (`{PAIR}_{TF}_{start}_{end}.csv`), so leaving it in place
meant the next routine `python -m btlab.data.importer` would have imported it
into `data/store/EURUSDm/D1.parquet` as a tradeable series. It is a daily bar
series over an arbitrary range and is not intended for backtesting.

## `EURUSD_1 Min_{Ask,Bid}_2024.10.09_2024.10.11.csv`

Dukascopy re-download of the corrupt window, pulled to test whether the defect
had been fixed upstream. **It had not.** The re-download is byte-identical to
the same span of the 12.5-year export: max OHLC difference 0.0 across all 2,870
common minutes, carrying the same 213 rows whose open/close fall outside
[low, high].

That is the evidence behind `FEED_EXCLUSIONS["EURUSD"]` in
`btlab/data/dukascopy.py` — the corruption is in Dukascopy's archive, not in
any one download, so re-pulling it will not help and the window is excluded by
declaration instead.

Kept out of `data/raw/` because these DO match `FILENAME_RE`, and `discover()`
maps one file per pair+side — two files claiming `EURUSD`/`ask` would leave the
later-sorted one silently winning.
