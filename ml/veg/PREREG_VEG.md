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
