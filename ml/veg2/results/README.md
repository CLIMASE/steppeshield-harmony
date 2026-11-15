# Vegetation forecast v2: result (2026-11-15)

Plan: `ml/veg2/PREREG_VEG2.md` (fixed before any v2 NDVI was read, amendment 1 before NDVI too).
Run: `python -X utf8 ml/veg2/train2.py <work_dir> ml/veg2/results`. Full numbers: `report_veg2.json`.

## Data

- 760 cells selected (fire years 2015–2023), all 760 read from Planetary Computer.
- Dropped: cropland 141, fewer than 2 usable controls 138, no clean composite after the fire 12,
  second fire in the same year 4, too few pre-fire seasons 2. **463 cells used.**
- Rows (cell × horizon): train 945 (2015–2020), validation 165 (2021), test 186 (2022–2023).
- Test: 67 clusters of 0.5°, 57 of 1°.

## Test MAE of R_k (lower is better)

| Model | all | k = 1 | k = 2 | k = 3 |
|---|---|---|---|---|
| B0 "no change" (R = 1) | 0.0770 | 0.0877 | 0.0627 | 0.0707 |
| B1 train mean per horizon (best on validation) | 0.0752 | 0.0850 | 0.0619 | 0.0698 |
| B2 ridge | 0.0753 | 0.0782 | 0.0636 | 0.0836 |
| **LightGBM** | **0.0743** | 0.0832 | 0.0611 | 0.0709 |

LightGBM minus B1: −0.0009; 90 % interval [−0.0024, +0.0007] over 0.5° clusters,
[−0.0025, +0.0008] over 1° clusters. Both intervals include zero.

**Success rule not met.** LightGBM has the lowest MAE, but the gain is within noise. Reported as negative.

## What changed against v1

- The control-relative target removed most of the noise: MAE fell from about 0.23 (v1) to about 0.075.
  The two numbers are not directly comparable (different target and cells), so this is not a model gain.
- Strongest features by gain: immediate drop of q, previous-season temperature, previous-winter precipitation,
  control baseline, dNBR.
- Model: num_leaves 15, min_data_in_leaf 10, 16 trees (early stop): little signal beyond the mean.

## Limits

- No MOD13Q1 for July–October 2025 on Planetary Computer: k = 3 of 2022 and k = 2 of 2023 fires are not scored.
- CCI land cover after 2020 is the 2020 map. Only places that did not burn again through 2025.
- Seeds: cell sample 20261115 (as in the plan); LightGBM and bootstrap use the v1 seed 20261114 from
  `ml/veg/train.py` (the report field `seed`). Not re-run with another seed, to avoid seed shopping.

## Plain terms

R = 1 means the burn is as green relative to its unburned neighbours as before the fire. A typical error of 0.075
is about 7 % of that level. The model is as good as "take the average recovery for this horizon", not better.
It is not shown in the window.

## Диапазон восстановления похожих гарей (15.11.2026)

Вместо точечного прогноза проверен честный ориентир: P10–P90 и медиана `R_k` у ПОХОЖИХ прошлых гарей.
План: `ml/veg2/PREREG_RANGE.md` (зафиксирован коммитом `3864f6b` до расчёта на тесте). Запуск:
`python -X utf8 ml/veg2/range2.py`. Все числа: `range_report.json`.

- Похожие = та же треть по мгновенному падению `drop_q` (границы 0,8606 и 0,9726 по ячейкам обучения),
  та же группа покрова (луг CCI 130 / прочее; леса в выборке нет), тот же горизонт k. 18 корзин, 48–57 строк
  обучения в каждой, запасной путь (объединение по покрову) не понадобился. Квантили — по обучению 2015–2020.
- Сравнение — с общим диапазоном всех гарей обучения на том же k.

| Тест 2022–2023, 186 строк | похожие гари | все гари |
|---|---|---|
| Попадание в P10–P90 (цель ≈ 80 %) | **69,4 %** (90 % интервал по кластерам 63,0–75,6 %) | 71,0 % |
| Средняя ширина P90 − P10 | 0,174 | 0,185 |
| Pinball (среднее по τ = 0,1 / 0,5 / 0,9) | 0,02485 | 0,02614 |

Разница pinball −0,00129; 90 % интервал [−0,00304; +0,00040] по кластерам 0,5° и [−0,00322; +0,00039] по 1°.
Попадание по горизонтам: k = 1 — 69,9 %, k = 2 — 73,1 %, k = 3 — 63,4 %. Проверка 2021 (только для справки):
78,8 %, pinball не лучше общего (+0,00005).

**Правило успеха не выполнено**: попадание 69,4 % ниже 70 %, интервалы pinball включают ноль. Результат
отрицательный, в окне диапазон не показывается.

Простыми словами: диапазон похожих гарей лишь немного уже общего и в годы теста оказался слишком узким —
2022–2023 разбросаны сильнее, чем 2015–2020 (даже общий диапазон накрыл только 71 % вместо 80 %). Знать,
насколько сильно гарь «просела» сразу после пожара, мало, чтобы честно сузить ожидание. Для гари на карте
остаются только измеренные значения R.
