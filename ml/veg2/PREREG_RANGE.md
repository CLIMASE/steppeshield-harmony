# Recovery range of similar past burns. Plan fixed before scoring the test (2026-11-15)

Vegetation forecast v2 (`ml/veg2/results/README.md`) is no better than the train mean per horizon. This study does
not try another point forecast. It asks a smaller question: is the empirical range of `R_k` of SIMILAR past burns
(P10–P90, median) an honest expectation, i.e. calibrated on years it never saw, and sharper than the plain range of
all past burns?

## What was already known when this plan was written

- The v2 report: test MAE of B0/B1/B2/LightGBM (pooled and per k), the strongest feature `drop_q`.
- Train rows only (2015–2020, 945 rows, 315 per k): land-cover class counts per cell. CCI classes in train:
  130 grassland 159 cells, 150 sparse vegetation 132, 40 mosaic natural vegetation 21, 120 shrubland 2,
  100 mosaic tree/shrub 1. No forest class at all, so the "forest / non-forest" split from the task is replaced by
  "grassland (130) / other".
- No range, quantile or coverage was computed on validation or test before this file was committed.

## Data

`ml/veg2/results/rows.csv` as committed (one row per cell × horizon k = 1, 2, 3, target `y = R_k`). No new data.
Split by fire year as in v2: train 2015–2020, validation 2021, test 2022 and 2023.

## Bins (all edges from train only)

- `drop_q` terciles: cut points = P33.3 and P66.7 of `drop_q` over train CELLS (one value per cell, not per row),
  `statistics.quantiles(n=3, method="inclusive")`. Bin = 0 if `drop_q` < cut 1, 1 if < cut 2, else 2.
- Land cover: `grass` if CCI class = 130, else `other` (classes unseen in train go to `other`).
- Horizon k = 1, 2, 3.
- 3 × 2 × 3 = 18 bins. A bin with fewer than 20 train rows falls back to the `drop_q` tercile × k bin pooled over
  land cover. The fallback is decided from train counts only.

## Quantiles

- Per bin, P10 / P50 / P90 of train `y` with `statistics.quantiles(n=10, method="inclusive")` (linear interpolation,
  same as numpy default), cut points 1, 5 and 9.
- Reference ("unconditional"): the same three quantiles of all train rows of the same k (the range analogue of B1).
- Validation 2021: only bin counts (rows per bin, empty bins) are checked. Validation coverage is reported too but
  changes nothing: no bin edge, quantile level or fallback is changed after it.

## Test metrics (2022–2023, all test rows)

1. Coverage: share of rows with P10 ≤ y ≤ P90. Target about 80 %.
2. Mean width P90 − P10, conditional and unconditional.
3. Pinball loss, averaged over τ = 0.1, 0.5, 0.9 per row: `L_τ(y, q) = max(τ (y − q), (τ − 1)(y − q))`.
   Difference = mean loss (conditional) − mean loss (unconditional). 90 % interval by bootstrap over 0.5° clusters
   and again over 1° clusters (2000 resamples, seed 20261114, helper `bootstrap_diff` of `ml/veg/train.py`, same as v2).
4. Reported, not part of the rule: coverage per k, coverage of P10–P90 of the unconditional range, cluster
   bootstrap interval of the coverage.

## Success rule

**Success** if all hold: test coverage of the conditional P10–P90 between 70 % and 90 % inclusive, AND the pinball
difference is below 0, AND the upper ends of both cluster intervals are below 0. Otherwise the result is reported
as negative and nothing is shown in the window.

## If it holds

The burns layer tooltip gets one line per horizon not yet measured or as context: «у похожих гарей через k лет:
обычно X–Y (медиана Z)», labelled «по истории похожих гарей, не прогноз модели». The table shown is the train
(2015–2020) table that was scored, not refitted on more years.

## Known limits, written in advance

- Same as v2: 2025 composites missing for July–October, so k = 3 of 2022 and k = 2 of 2023 are not in the test;
  CCI after 2020 is the 2020 map; only places that did not burn again through 2025.
- Bins of about 50 train rows: P10 and P90 rest on about 5 rows each side.
- One seed, no re-run with other bin counts: three terciles and two land-cover groups are the only design.
