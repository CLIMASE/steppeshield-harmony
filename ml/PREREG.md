# ML pre-registration — seasonal norm, NB regression, LightGBM (FROZEN 2026-11-14)

Status: **frozen**, approved by the owner on 2026-11-14. Its SHA-256 is recorded in `DECISIONS.md` and in every
computation report; any change needs a new owner decision and a new version of this file. Nothing in 2025 is looked at before that (only the file profile — row counts, versions,
date range — is already known from `data/archive_manifest/`).

Sources: spec T9, strategy "ML-модель: научная часть", owner decisions in `DECISIONS.md` (training 2012–2024,
holdout 2025; unit cell × ISO week × platform; VIIRS primary, MODIS per version branch; no anomaly flag without
coverage masks).

## 1. Data

- FIRMS yearly country files for Kazakhstan (`HARMONY_NEXT/incoming/firms_country/`, hashes in
  `data/archive_manifest/firms_country_fetch_2026-11-14.json`). Standard (SP) archive only, no NRT.
- Series, each modelled separately (platforms, day/night and versions are never summed):
  - **S-NPP** (VIIRS 375 m, version 2): 2012-01-20 … 2025.
  - **NOAA-20** (VIIRS 375 m, version 2): 2018 … 2025.
  - **Aqua** (MODIS, version branches): 6.03 = 2018–2022 and 61.03 = 2023–2025 are separate models; 6.2
    (2001–2017) is used only for the 6.2 branch. Terra is excluded (no counterpart in the pilot).
- Day and night are separate series (D, N).
- All confidence classes and all `type` values are kept (pilot method `all_confidence_all_types`); the robustness
  check repeats the main result with `type = 0` only and with VIIRS `n,h` / MODIS ≥ 30.

## 2. Unit and target

- Unit: 10 km cell (`sphere_cea_lat50_origin0_10km_v1`) × ISO week × series × D/N.
- Target: number of unique detections (pilot duplicate key) in the unit.
- **Empty is not zero.** A cell-week without records has unknown observability and is never used as a 0.
  Models describe *positive* cell-weeks only: zero-truncated counts, i.e. "how much activity, given that the
  satellite recorded any". The share of weeks with records is published next to every error metric.

## 3. Models (in order; a later model is kept only if it beats the earlier one on the pre-set margin)

0. **Seasonal norm.** For each cell × D/N × series: median and 5/95 % quantiles of positive counts in the same ISO
   week ±1 over all previous years of the training period.
1. **Negative binomial regression** (statsmodels, zero-truncated): week-of-year harmonics (sin/cos, k = 1, 2),
   D/N, cell random effect approximated by a cell mean-encoding fitted on training years only, year trend term.
   No overpass offset (coverage unknown).
2. **LightGBM** with quantile loss (q = 0.05, 0.5, 0.95) on the same features plus the previous week's count of the
   same series in the cell (only if known).

## 4. Protocol

- Training 2012–2024 (NOAA-20: 2018–2024; Aqua per branch), holdout = all of 2025. Nothing is tuned on 2025.
- Minimum history for a prediction: ≥ 2 previous years and ≥ 20 positive weeks of the series in the cell;
  otherwise the output is "insufficient history", not an estimate.
- Year volume varies strongly (S-NPP 2024 ≈ half of 2023): the norm pools years; no "previous year only" baselines.

## 5. Metrics (on 2025, positive cell-weeks)

- Mean log score and CRPS of the predictive distribution.
- Coverage of the 90 % interval (5–95 %): target 88–92 % (owner decision; replaces T9's 95 % / 93–97 % so the
  interval matches the 95th-percentile above-the-norm label).
- Block bootstrap CIs: 4-week blocks, resampled by region (17 oblasts once the boundaries are in; until then by
  1°×1° tiles).
- LightGBM is kept only if its log score is ≥ 2 % better than NB **and** its interval coverage is not worse.

## 6. "Above the norm" and source_sensitive

- A positive cell-week is **above the norm** if its count exceeds the 95th percentile of the kept model's
  predictive distribution and it has ≥ 3 detections. Label: "выше нормы, покрытие неизвестно". `is_anomaly` stays
  false until coverage masks exist (owner decision 2026-11-14).
- **source_sensitive**: for weeks where S-NPP and NOAA-20 both have data (2018–2025), the above-the-norm label is
  computed for each series on its own frozen norm. If the labels differ, the week is source_sensitive and both
  results are shown. Weeks with a delivery event (S-NPP after 2026-11-02 15:40 UTC) are always evaluated with and
  without S-NPP.
- Reported: share of source_sensitive weeks, list of such weeks, share of cell-weeks with insufficient history.

## 7. Robustness (reported, not used for selection)

- Grid shifted by half a cell in x and y; 5 / 20 km grids.
- `type = 0` only; high-confidence only.
- Independent recount of the 2025 metrics by separate code that does not import the model code.

## 8. Owner decisions (2026-11-14)

1. Interval 5–95 % with an 88–92 % coverage target — approved.
2. Zero-truncated (positive-only) modelling as the reading of "empty is not zero" — approved.
3. Spatial blocks: 1°×1° tiles until oblast boundaries are added — approved.
