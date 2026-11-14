"""Train and score the vegetation-after-fire forecast exactly as fixed in ml/veg/PREREG_VEG.md.

  python -X utf8 ml/veg/train.py <work_dir> <out_dir>

<work_dir>: points.csv, veg_train/*.csv (AppEEARS) or, with a third argument veg_pc, veg_pc/*.csv (Planetary
Computer, amendments 4-5), weather/*.json (NASA POWER daily, amendment 2). Writes <out_dir>/report_veg.json,
model_F.txt, model_W.txt and rows.csv (one row per cell and horizon, with the split).
"""
import csv
import json
import math
import random
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

SEASON = range(5, 10)
MIN_CLEAN, MIN_PRE, PRE_YEARS, DROP_DAYS, COMPOSITE_DAYS = 5, 2, 3, 64, 15
TRAIN, VAL, TEST = range(2018, 2022), (2022,), (2023,)
CROPLAND = {"veg_train": (12, 14), "veg_pc": (10, 11, 12, 20, 30)}   # IGBP (MCD12Q1); ESA CCI, amendment 5
GRID = [{"num_leaves": nl, "min_data_in_leaf": md} for nl in (7, 15) for md in (10, 20)]
FIRE_F = ["baseline", "pre_sd", "drop", "fire_month", "n_det", "frp_sum", "frp_max", "night_share", "lat", "lon", "lc"]
WX = ["p_season", "t_season", "rh_season", "p_winter"]
FORECAST_F = ["k"] + FIRE_F + [f"{w}_prev" for w in WX] + ["p_winter_fire"]     # amendment 1: nothing after
FUTURE_F = [f"{w}_target" for w in WX]
SEED = 20261114


# ---- loading ------------------------------------------------------------------------------------------------------
def load_appeears(folder):
    """({point: [(date, ndvi)]} clean composites only, {point: {year: lc}})."""
    ndvi, lc, seen = {}, {}, set()
    for path in sorted(Path(folder).glob("*.csv")):
        with open(path, newline="", encoding="utf-8-sig") as f:
            r = csv.DictReader(f)
            cols = r.fieldnames or []
            if not {"ID", "Date"} <= set(cols):
                continue
            v = next((c for c in cols if c.endswith("_250m_16_days_NDVI")), None)
            q = next((c for c in cols if c.endswith("_250m_16_days_pixel_reliability")), None)
            c_lc = next((c for c in cols if c.endswith(("LC_Type1", "ESA_CCI_LC"))), None)
            for row in r:
                d = date.fromisoformat(row["Date"][:10])
                if (row["ID"], d, bool(v)) in seen:          # the same point and date in two files: read once
                    continue
                seen.add((row["ID"], d, bool(v)))
                if v and q and row[v] != "" and row[q] != "":
                    val = float(row[v])
                    if abs(val) > 1.5:                       # raw integers: scale factor 0.0001
                        val *= 0.0001
                    if int(float(row[q])) in (0, 1) and -0.2 <= val <= 1.0:
                        ndvi.setdefault(row["ID"], []).append((d, val))
                if c_lc and row[c_lc] != "":
                    lc.setdefault(row["ID"], {})[d.year] = int(float(row[c_lc]))
    return {p: sorted(s) for p, s in ndvi.items()}, lc


def era_cell(lat, lon):
    """0.5-degree weather cell, the same rounding as ml/veg/fetch_veg.py."""
    return round(round(lat * 2) / 2, 2), round(round(lon * 2) / 2, 2)


def load_weather(folder):
    """{(lat, lon): {(year, month): (precip sum, mean temp, mean rh)}}."""
    out = {}
    for path in Path(folder).glob("*.json"):
        d = json.loads(path.read_text(encoding="utf-8"))["properties"]["parameter"]     # NASA POWER daily
        acc, days = {}, {}
        for t in sorted(d["T2M"]):
            temp, pr, rh = d["T2M"][t], d["PRECTOTCORR"][t], d["RH2M"][t]
            key = (int(t[:4]), int(t[4:6]))
            days[key] = days.get(key, 0) + 1
            if min(temp, pr, rh) <= -900:                 # fill value -999
                continue
            a = acc.setdefault(key, [0.0, 0.0, 0.0, 0])
            a[0] += pr
            a[1] += temp
            a[2] += rh
            a[3] += 1
        lat, lon = path.stem.split("_")
        # a month counts only when every day has data (a partial month would understate precipitation)
        out[(float(lat), float(lon))] = {k: (a[0], a[1] / a[3], a[2] / a[3]) for k, a in acc.items()
                                         if a[3] == days[k] and a[3] >= 28}
    return out


# ---- pure parts (tested) ------------------------------------------------------------------------------------------
def season_median(series, year):
    vals = [v for d, v in series if d.year == year and d.month in SEASON]
    return statistics.median(vals) if len(vals) >= MIN_CLEAN else None


def winter_precip(monthly, year):
    """Precipitation of October (year - 1) .. April (year): before the fire season of `year`."""
    w = [monthly.get((year - 1, m)) for m in (10, 11, 12)] + [monthly.get((year, m)) for m in (1, 2, 3, 4)]
    return None if any(x is None for x in w) else sum(x[0] for x in w)


def weather_year(monthly, year):
    """Raw values: season (May-Sep) precipitation, temperature, humidity and the Oct-Apr precipitation before it."""
    s = [monthly.get((year, m)) for m in SEASON]
    winter = winter_precip(monthly, year)
    if winter is None or any(x is None for x in s):
        return None
    return {"p_season": sum(x[0] for x in s), "t_season": statistics.fmean(x[1] for x in s),
            "rh_season": statistics.fmean(x[2] for x in s), "p_winter": winter}


def build_rows(points, ndvi, lc, weather, cropland=CROPLAND["veg_train"]):
    """One row per cell and horizon k = 1..3 that has a target. Returns (rows, why cells were dropped)."""
    rows, dropped = [], {}
    for p in points:
        pid, year = p["point_id"], int(p["fire_year"])
        fire = date.fromisoformat(p["fire_date"])
        series = ndvi.get(pid, [])
        cls = (lc.get(pid) or {}).get(year - 1)
        pre = [m for m in (season_median(series, y) for y in range(year - PRE_YEARS, year)) if m is not None]
        after = [v for d, v in series                      # composites wholly inside fire .. fire + 64 days
                 if fire < d and d + timedelta(days=COMPOSITE_DAYS) <= fire + timedelta(days=DROP_DAYS)]
        monthly = weather.get(era_cell(float(p["lat"]), float(p["lon"])))
        why = ("second fire in the same year" if int(p.get("late_det", 0) or 0) > 0
               else "no ndvi" if not series else "cropland" if cls in cropland else "no land cover" if cls is None
               else "pre-fire seasons" if len(pre) < MIN_PRE else "baseline <= 0.05" if statistics.fmean(pre) <= 0.05
               else "no clean composite after the fire" if not after else "no weather" if monthly is None else None)
        prev = None if why else weather_year(monthly, year - 1)
        winter = None if why else winter_precip(monthly, year)
        if not why and (prev is None or winter is None):
            why = "incomplete weather"
        if why:
            dropped[why] = dropped.get(why, 0) + 1
            continue
        base = statistics.fmean(pre)
        feat = {"baseline": base, "pre_sd": statistics.pstdev(pre), "drop": min(after) / base,
                "fire_month": fire.month, "n_det": float(p["n_det"]), "frp_sum": float(p["frp_sum"]),
                "frp_max": float(p["frp_max"]), "night_share": float(p["night_share"]), "lat": float(p["lat"]),
                "lon": float(p["lon"]), "lc": cls}
        feat.update({f"{w}_prev": prev[w] for w in WX})
        feat["p_winter_fire"] = winter
        for k in (1, 2, 3):
            target = season_median(series, year + k)
            fut = weather_year(monthly, year + k)
            if target is None or fut is None:
                continue
            rows.append({"point_id": pid, "fire_year": year, "semey": int(p.get("semey", 0)), "k": k,
                         "cluster": "%s_%s" % era_cell(float(p["lat"]), float(p["lon"])),
                         "cluster_1deg": "%d_%d" % tuple(     # from the weather cell: nested in the 0.5-degree clusters
                             math.floor(x) for x in era_cell(float(p["lat"]), float(p["lon"]))),
                         "y": target / base, **feat, **{f"{w}_target": fut[w] for w in WX}})
    return rows, dropped


def split(rows):
    return ([r for r in rows if r["fire_year"] in TRAIN], [r for r in rows if r["fire_year"] in VAL],
            [r for r in rows if r["fire_year"] in TEST])


def mae(y, pred):
    return sum(abs(a - b) for a, b in zip(y, pred)) / len(y)


def bootstrap_diff(rows, err_model, err_base, n=2000, seed=SEED, key="cluster"):
    """90 % interval of MAE(model) - MAE(baseline), resampling clusters of test cells (0.5-degree weather cell: fires
    of one event stay together, all horizons of a cell too)."""
    by = {}
    for r, a, b in zip(rows, err_model, err_base):
        by.setdefault(r.get(key, r["point_id"]), []).append((a, b))
    ids, rnd, diffs = sorted(by), random.Random(seed), []
    for _ in range(n):
        pick = [x for i in (rnd.choice(ids) for _ in ids) for x in by[i]]
        diffs.append(sum(a - b for a, b in pick) / len(pick))
    diffs.sort()
    return diffs[int(0.05 * n)], diffs[int(0.95 * n) - 1]


# ---- models ---------------------------------------------------------------------------------------------------------
def matrix(rows, feats):
    import numpy as np
    return np.array([[float(r[f]) for f in feats] for r in rows], dtype=float)


def fit_lgbm(train, val, feats):
    import lightgbm as lgb
    best = None
    for g in GRID:
        m = lgb.LGBMRegressor(objective="l1", learning_rate=0.05, n_estimators=2000, random_state=SEED, verbose=-1,
                              subsample=1.0, colsample_bytree=1.0, **g)
        m.fit(matrix(train, feats), [r["y"] for r in train], eval_set=[(matrix(val, feats), [r["y"] for r in val])],
              callbacks=[lgb.early_stopping(50, verbose=False)])
        score = mae([r["y"] for r in val], m.predict(matrix(val, feats)))
        if best is None or score < best[0]:
            best = (score, g, m)
    return best


def fit_ridge(train, feats):
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    m = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    m.fit(matrix(train, feats), [r["y"] for r in train])
    return m


def main(work, out, source="veg_train"):
    work, out = Path(work), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with open(work / "points.csv", newline="", encoding="utf-8") as f:
        points = list(csv.DictReader(f))
    ndvi, lc = load_appeears(work / source)
    rows, dropped = build_rows(points, ndvi, lc, load_weather(work / "weather"), CROPLAND[source])
    train, val, test = split(rows)
    if min(len(train), len(val), len(test)) < 30:
        sys.exit(f"too few rows: train {len(train)}, val {len(val)}, test {len(test)}; dropped {dropped}")
    y_test = [r["y"] for r in test]
    mean_k = {k: statistics.fmean(r["y"] for r in train if r["k"] == k) for k in (1, 2, 3)}
    ridge = fit_ridge(train, FORECAST_F)
    preds = {"B0_R_equals_1": [1.0] * len(test), "B1_train_mean": [mean_k[r["k"]] for r in test],
             "B2_ridge": list(ridge.predict(matrix(test, FORECAST_F)))}
    models = {}
    for name, feats in (("F", FORECAST_F), ("W", FORECAST_F + FUTURE_F)):
        score, grid, m = fit_lgbm(train, val, feats)
        preds[f"LGBM_{name}"] = list(m.predict(matrix(test, feats)))
        m.booster_.save_model(str(out / f"model_{name}.txt"))
        models[name] = {"features": feats, "grid": grid, "trees": int(m.best_iteration_ or m.n_estimators),
                        "val_mae": round(score, 4),
                        "importance_gain": dict(sorted(zip(feats, (round(float(x), 1) for x in
                                                                   m.booster_.feature_importance("gain"))),
                                                       key=lambda kv: -kv[1])[:8])}

    def table(sel):
        idx = [i for i, r in enumerate(test) if sel(r)]
        return {n: round(mae([y_test[i] for i in idx], [p[i] for i in idx]), 4) for n, p in preds.items()} if idx else None

    pooled = table(lambda r: True)
    y_val = [r["y"] for r in val]                    # the best baseline is chosen on validation, never on the test
    val_base = {"B0_R_equals_1": mae(y_val, [1.0] * len(val)), "B1_train_mean": mae(y_val, [mean_k[r["k"]] for r in val]),
                "B2_ridge": mae(y_val, list(ridge.predict(matrix(val, FORECAST_F))))}
    best_base = min(val_base, key=val_base.get)
    err = {n: [abs(a - b) for a, b in zip(y_test, p)] for n, p in preds.items()}
    lo, hi = bootstrap_diff(test, err["LGBM_F"], err[best_base])
    lo1, hi1 = bootstrap_diff(test, err["LGBM_F"], err[best_base], key="cluster_1deg")   # one big fire = few clusters
    report = {
        "prereg": "ml/veg/PREREG_VEG.md", "seed": SEED,
        "cells": {"selected": len(points), "dropped": dropped, "used": len({r["point_id"] for r in rows})},
        "rows": {"train": len(train), "val": len(val), "test": len(test)},
        "target": "R_k = season median NDVI in year fire+k / pre-fire baseline",
        "test_mean_R": {str(k): round(statistics.fmean(r["y"] for r in test if r["k"] == k), 4) for k in (1, 2, 3)
                        if any(r["k"] == k for r in test)},
        "test_mae": {"pooled": pooled, **{f"k{k}": table(lambda r, k=k: r["k"] == k) for k in (1, 2, 3)},
                     "semey_cells": table(lambda r: r["semey"] == 1)},
        "best_baseline": best_base, "baseline_val_mae": {k: round(v, 4) for k, v in val_base.items()},
        "test_clusters": len({r["cluster"] for r in test}),
        "test_clusters_1deg": len({r["cluster_1deg"] for r in test}),
        "F_minus_best_baseline": {"mae_diff": round(pooled["LGBM_F"] - pooled[best_base], 4),
                                  "ci90": [round(lo, 4), round(hi, 4)],
                                  "ci90_1deg_clusters": [round(lo1, 4), round(hi1, 4)]},
        "success_rule_met": bool(pooled["LGBM_F"] < pooled[best_base] and hi < 0 and hi1 < 0),
        "models": models,
        "limits": ["one sensor (MODIS 250 m) over fires seen by VIIRS at 375 m", f"{len(points)} cells selected",
                   "test horizons come from one fire year (2023)",
                   "only places that did not burn again through 2025",
                   "few 1-degree clusters make that interval unstable: read it together with test_clusters_1deg",
                   "training labels of 2020-2021 fires fall in 2023-2024, calendar years shared with test targets",
                   "variant W uses the weather of the target year: it explains, it does not forecast"],
    }
    (out / "report_veg.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    with open(out / "rows.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:4])
