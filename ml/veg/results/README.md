# Vegetation forecast: result (15.11.2026)

Run: `python -X utf8 ml/veg/train.py %LOCALAPPDATA%\SteppeShield\veg ml\veg\results veg_pc`, protocol
`ml/veg/PREREG_VEG.md` with amendments 1–5. Data: MOD13Q1 v061 NDVI and ESA CCI land cover read from Microsoft
Planetary Computer (`ml/veg/fetch_veg_pc.py`), weather NASA POWER. Full numbers: `report_veg.json`.

**The success rule is not met.** The LightGBM forecast (variant F) is not better than the best baseline chosen on
validation, "no change" (R = 1):

| Test (fires of 2023, 135 rows, 34 clusters) | MAE of R |
|---|---|
| B0, no change (best baseline on 2022) | 0.228 |
| B1, train mean by horizon | 0.233 |
| B2, ridge | 0.244 |
| LightGBM F (forecast, 64 days after the fire) | 0.231 |
| LightGBM W (uses the weather of the target year: explains, does not forecast) | 0.231 |

F minus B0: +0.003, 90 % interval −0.025 … +0.060 (0.5° clusters) and −0.026 … +0.058 (1° clusters).

Observations, not results (not part of the success rule): F is worse than B0 one year after the fire (0.261 vs
0.240) and better three years after (0.201 vs 0.216); on the Semey cells F 0.269 vs B0 0.336.

Limits beyond those in `report_veg.json`:
- Planetary Computer has no MOD13Q1 composites for July–October 2025 (checked in its STAC catalogue on 15.11), so
  no 2025 season median exists: horizon k = 2 of the test year (2025) and k = 3 of the validation year are missing.
- Land cover of fires in 2022 and 2023 comes from the 2020 CCI map (amendment 5).
- 381 of 500 cells used: 102 cropland, 14 without a clean composite inside 64 days, 2 second fires, 1 short history.
- Two interim runs (150 and 300 points, amendment 4) were looked at before this run; neither met the rule.

## Accuracy in plain terms (computed after the result, descriptive only, not part of the protocol)

Same 135 test rows, model_F.txt and rows.csv of this folder. "Recovered" = R ≥ 0.9 (an illustration threshold chosen
after the run; 55 % of test rows are recovered).

| | MAE | RMSE | error ≤ 0.1 | error ≤ 0.2 | recovered / not guessed right |
|---|---|---|---|---|---|
| LightGBM F | 0.231 | 0.289 | 29 % | 53 % | 41 % |
| No change (R = 1) | 0.228 | 0.295 | 34 % | 58 % | 55 % |
| Train mean by horizon | 0.233 | 0.289 | 30 % | 52 % | 45 % |

## Version 2 (after the talk, owner's decision of 15.11)

A new protocol written before any new data, with a new untouched test set (another part of the country or the
2024 fires), never re-tuned on the 2023 test above. Planned changes: R relative to an unburned neighbour (the
control rule of `recovery.py`, removes the weather of the year), several pixels per burn instead of one, more
fires and years (MODIS since 2000, `fetch_veg_pc.py`), burn severity dNBR from the MOD13Q1 bands, the July–October
2025 composites from AppEEARS.
