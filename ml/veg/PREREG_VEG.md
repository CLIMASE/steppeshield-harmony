# Vegetation after fire: forecast model. Plan fixed before any result (2026-11-14)

Owner's request: an ML model that learns from NDVI history, weather and fire information and forecasts the state of
vegetation 1, 2 and 3 years after a fire. Written before the data are downloaded; nothing below is tuned on results.

## Data

- Fires: FIRMS VIIRS S-NPP archive for Kazakhstan (`HARMONY_NEXT/incoming/firms_country`), 2018–2023, `type = 0`,
  confidence `n` or `h`, April–October.
- Unit: a 0.01° cell with at least 2 detections in one year and no detection in the cell or its 8 neighbours in any
  other year 2015–2025 (single-fire cells only).
- Sample (seed 20261114): 80 cells per fire year 2018–2022, 100 cells of 2023 of which 40 from the Semey ormany box
  (80.2–81.4°E, 50.15–50.95°N, 8–14 June 2023). 500 cells in total.
- NDVI: MOD13Q1.061 250 m, 16-day, pixel reliability 0 or 1 only, 2015-01-01 … 2026-10-31, NASA AppEEARS point sample.
  Land cover: MCD12Q1.061 LC_Type1 of the year before the fire; cropland cells are dropped.
- Weather: ERA5 via Open-Meteo archive API (daily mean temperature, precipitation sum, mean relative humidity),
  one series per 0.25° cell, 2015–2026.

## Target

`R_k` = median NDVI of May–September (at least 5 clean composites) in year fire + k, divided by the baseline
(mean of the season medians of the 3 years before the fire; at least 2 of them), k = 1, 2, 3. `R = 1` means the
greenness of the years before the fire.
Cells with a baseline of 0.05 or less (bare ground, water) are dropped: the ratio has no meaning there. (Clarification added before any NDVI was downloaded.)

## Features (all known at forecast time unless marked)

Baseline NDVI and its spread before the fire; immediate drop (lowest clean NDVI within 64 days after the fire divided by
the baseline); fire month, number of detections, sum and maximum FRP, share of night detections; latitude, longitude,
land-cover class; weather of the year before the fire and of the fire year (season precipitation, temperature,
humidity, and October–April precipitation, each as an anomaly from the 2015–2025 mean of that cell).
Marked "needs the future": the same weather anomalies of the target year.

## Models and comparison

- Split by fire year: train 2018–2021, validation 2022, test 2023 (never used for any choice).
- LightGBM regressor with the horizon k as a feature; settings chosen on validation only from a fixed small grid
  (num_leaves 7 or 15, learning_rate 0.05, n_estimators by early stopping on validation, min_data_in_leaf 10 or 20).
- Two variants: F (forecast: no target-year weather) and W (with target-year weather: shows what weather explains,
  not a forecast).
- Baselines: B0 `R = 1`; B1 the train mean of `R_k` per horizon; B2 ridge regression on the same forecast features.
- Metric: mean absolute error of `R_k` on the test year, per horizon and pooled; 90 % bootstrap interval (2000
  resamples of test cells) of the MAE difference to the best baseline.

## What counts as success, and what we say otherwise

Variant F beats the best baseline on the pooled test MAE and the 90 % interval of the difference excludes zero.
If it does not, the report says so in plain words and the app does not show model forecasts as better than the simple
rule. Any outcome is reported. Limits stated with the result: one sensor, 250 m pixels over fires seen at 375 m,
500 cells, three test horizons from a single fire year (2023).

## In the app

Only after the report exists: the forecast is shown as experimental, with the test error next to it, never as a fact.
The rules of the post-fire layer (statuses, "деградация" wording) do not change.

## Amendment 1 (2026-11-14, after an independent review, before any NDVI was downloaded and before any result)

The review found information from after the forecast time in variant F. Fixed here; where this section differs from
the text above, this section holds.

- **Forecast time** = fire date + 64 days. Variant F may use only what is known by then.
- **Fire-year weather**: only the October–April precipitation before the fire season. The May–September weather of the
  fire year is removed from F (part of it comes after the forecast time).
- **Weather values are raw** (precipitation sums, mean temperature, mean humidity), not anomalies from a 2015–2025
  mean: that mean contained future years.
- **Immediate drop**: lowest clean NDVI among composites that start after the fire and end (start + 15 days) no later
  than fire + 64 days.
- **Fire information** (number of detections, FRP sum and maximum, night share): only detections from the first
  detection to + 64 days. A cell with a detection more than 64 days after its first detection in the same year is
  dropped (a second fire); detections inside the 64 days belong to the same fire. The sample of
  500 cells is unchanged.
- **Best baseline** is chosen on validation (2022), not on the test year.
- **LightGBM settings not stated above**: objective L1, at most 2000 trees, early stopping after 50 rounds without
  improvement on validation.
- **Interval**: bootstrap over clusters of test cells (cluster = 0.25° ERA5 cell), so the 40 Semey cells do not count
  as 40 independent fires. Because one large fire can span many such cells, the same bootstrap is repeated with
  1° clusters. The success rule needs both intervals to exclude zero.
- **Duplicate rows** (same point and date) in the downloaded files are read once.
- **Limits added to the report**: the cells are places that did not burn again through 2025; training labels of
  2020–2021 fires fall in 2023–2024, the same calendar years as part of the test targets (shared weather years);
  one test fire year.

## Amendment 2 (2026-11-14, before any NDVI was downloaded and before any result)

- **Weather source**: NASA POWER daily point data (MERRA-2: T2M, PRECTOTCORR, RH2M), one series per 0.5° cell,
  instead of ERA5 via Open-Meteo. Reason: the free Open-Meteo limit allowed about a quarter of the cells per day.
  The 44 files already downloaded from Open-Meteo are not used.
- A month of weather counts only when every day has data.
- Bootstrap clusters follow the weather grid: 0.5° cells, and 1° cells for the second interval.

## Amendment 3 (2026-11-14, before any NDVI was downloaded and before any result)

- **NDVI dates**: only composites of 1 May – 31 October of 2015–2026 are requested (and 1 January of 2017–2022 for
  the yearly land cover). Reason: the AppEEARS queue. A request with every date of 2015–2026 would not finish before
  the result is needed; the owner approved cancelling the earlier request.
- Consequence: a fire after about mid-September has no composite inside its 64-day window in the data, so such
  cells are dropped ("no clean composite after the fire"). The report counts them. Targets and baselines use
  May–September only and are not affected.

## Amendment 4 (2026-11-15, before any NDVI was read and before any result)

- **NDVI server**: the same product, MOD13Q1 v061 (NDVI and pixel reliability) and MCD12Q1 v061 (LC_Type1), is read
  from Microsoft Planetary Computer (STAC collections `modis-13Q1-061`, `modis-12Q1-061`) instead of AppEEARS.
  Reason: after 7 hours the AppEEARS task was still in its queue on the day of the talk. Same dates as amendment 3.
  The value of the 250 m pixel that contains the point is used (AppEEARS point samples use the same nearest pixel).
  The AppEEARS task is not cancelled; if it arrives, the two sources are compared value by value and the comparison
  is reported.
- **Order of reading**: points are read in a fixed order (seed 20261114, shuffled within each fire year, then taken
  one year after another in turn), so that any first part of the sample keeps the fire years balanced.
- **Interim run**: if all 500 points are not read in time, the model is trained and scored on the first part that
  gives at least 30 rows in each of train, validation and test. Such a result is labelled "interim, N of 500 points"
  and is replaced by the run on all 500 points when it is ready. Nothing else in the protocol changes.

## Amendment 5 (2026-11-15, before any NDVI was read and before any result)

- **Land cover**: Planetary Computer has no MCD12Q1. The land-cover class comes from ESA CCI / C3S Land Cover v2.1.1
  (300 m, yearly, STAC collection `esa-cci-lc`, class of the 1/360° pixel that contains the point). Planetary
  Computer has its years up to 2020, so the class of the year before the fire is taken from min(fire year − 1, 2020):
  fires of 2022 and 2023 use the 2020 map. This is a limit and is written into the report.
- **Cropland rule** in CCI classes: 10, 11, 12, 20, 30 (rainfed, herbaceous, tree-crop, irrigated cropland, and
  mosaic with more than 50 % cropland). The feature `lc` is the CCI class code.
- If the AppEEARS task with MCD12Q1 arrives, the run on AppEEARS data uses the original rule (IGBP 12 and 14).
