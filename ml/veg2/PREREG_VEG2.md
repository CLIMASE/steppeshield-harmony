# Vegetation after fire, version 2. Plan fixed before any v2 data (2026-11-15)

Version 1 (`ml/veg/`, result in `ml/veg/results/README.md`) did not beat the "no change" baseline. Version 2 changes
the target and the data in ways chosen from general knowledge of the problem (weather of the year, single-pixel
noise, burn severity), not by trying them on the v1 test. The v1 test (2023 cells) is never used here: every v1
cell and its neighbours are excluded, and v2 is scored on new cells only. Nothing below is tuned on v2 results.

## Data

- Fires: FIRMS VIIRS S-NPP archive for Kazakhstan, fire years 2015–2023, `type = 0`, confidence `n` or `h`,
  April–October. Unit: a 0.01° cell with at least 2 detections in one year and no detection in the cell or its
  8 neighbours in any other year 2012–2025 (single-fire cells). The 500 v1 cells and their 8 neighbours are excluded.
- Sample (seed 20261115): 80 cells per fire year 2015–2021 and 100 per fire year 2022 and 2023. 760 cells.
- NDVI: MOD13Q1 v061 (Terra), 250 m, 16-day, May–October, fire year − 3 … fire year + 3, read from Microsoft
  Planetary Computer; pixel reliability 0 or 1 only. NIR and MIR reflectance of the same composites for the
  burn window only (May–September of fire year − 1 and the 64 days after the first detection).
- Land cover: ESA CCI v2.1.1 class of min(fire year − 1, 2020); cropland (10, 11, 12, 20, 30) is dropped.
- Weather: NASA POWER daily (T2M, PRECTOTCORR, RH2M) per 0.5° cell, 2011–2026.

## Burn and control values

- Burn value of a composite: median of the clean pixels of the 3 × 3 block (750 m) centred on the cell's pixel;
  at least 5 of 9 clean, else missing.
- Controls: the 8 pixels 9 pixels away (≈ 2 km) to N, NE, E, SE, S, SW, W, NW. A control is usable when its 0.01°
  cell and the 8 neighbours have no VIIRS detection in 2012–2025 and its CCI class equals the burn's. Control value
  of a composite: median of the usable controls that are clean, at least 2, else missing. A cell with fewer than
  2 usable controls is dropped.

## Target

`q(d)` = burn value / control value on composites where both exist. `R_k` = median of `q` over May–September of
fire year + k (at least 5 composites) divided by the mean of the season medians of `q` over the 3 years before the
fire (at least 2). `R = 1`: the burn is as green relative to its unburned neighbours as before the fire.

## Features (known 64 days after the first detection)

v1 features (burn baseline NDVI and its spread, fire month, detections, FRP sum and max, night share, latitude,
longitude, CCI class, weather of the year before the fire, October–April precipitation before the fire season)
plus: control baseline NDVI; immediate drop of `q` (lowest `q` within 64 days / its baseline); dNBR = median NBR
over May–September of fire year − 1 minus the lowest NBR within 64 days, NBR = (NIR − MIR) / (NIR + MIR) of the
3 × 3 median.

## Models and comparison

- Split by fire year: train 2015–2020, validation 2021, test 2022 and 2023.
- Baselines: B0 `R = 1`; B1 train mean per horizon; B2 ridge on the same features. Best baseline chosen on validation.
- LightGBM regressor, objective L1, horizon k as a feature, grid num_leaves {7, 15} × min_data_in_leaf {10, 20},
  learning rate 0.05, at most 2000 trees, early stopping 50 on validation.
- Metric: MAE of `R_k` over all test rows. Interval: bootstrap over 0.5° clusters and again over 1° clusters
  (2000 resamples, 90 %).
- **Success**: LightGBM MAE lower than the best baseline and the upper ends of both intervals of
  (LightGBM error − baseline error) below 0. Otherwise the result is reported as negative.

## Known limits, written in advance

- Planetary Computer has no MOD13Q1 composites for July–October 2025: the 2025 season median is missing, so
  k = 3 of 2022 fires and k = 2 of 2023 fires cannot be scored.
- CCI land cover after 2020 is the 2020 map.
- Only places that did not burn again through 2025.

## Amendment 1 (2026-11-15, after the cells were picked, before any NDVI was read)

- Control rule: a control is fire-free when its own 0.01° cell had no VIIRS detection in 2012–2025; its
  8 neighbours are not checked. Reason: with the neighbours checked only 47 % of the 760 cells had 2 or more
  fire-free controls (steppe burns often); with the cell itself 96 % do. Only the count of usable controls was
  looked at, no vegetation value.
