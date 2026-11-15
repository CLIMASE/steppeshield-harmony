"""Train and score vegetation forecast v2 exactly as fixed in ml/veg2/PREREG_VEG2.md.

  python -X utf8 ml/veg2/train2.py <work_dir> <out_dir>

<work_dir>: points.csv (select_fires2.py), pc/*.json (fetch_veg2.py), weather/*.json (NASA POWER, 2011-2026).
Writes <out_dir>/report_veg2.json, model_F.txt and rows.csv. Helpers shared with v1 come from ml/veg/train.py.
"""
import csv
import json
import math
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "veg"))
import train as t  # noqa: E402

t.TRAIN, t.VAL, t.TEST = range(2015, 2021), (2021,), (2022, 2023)
CROPLAND = (10, 11, 12, 20, 30)
MIN_BURN, MIN_CTRL, MIN_CONTROLS = 5, 2, 2
FIRE_F = ["baseline", "pre_sd", "ctrl_baseline", "drop_q", "dnbr", "fire_month", "n_det", "frp_sum", "frp_max",
          "night_share", "lat", "lon", "lc"]
FORECAST_F = ["k"] + FIRE_F + [f"{w}_prev" for w in t.WX] + ["p_winter_fire"]


def clean(vals, rels):
    return [v * 0.0001 for v, q in zip(vals, rels) if v is not None and q is not None and q in (0, 1)
            and -2000 <= v <= 10000]


def series(rec, lc):
    """Burn, control and q = burn / control series; NBR of the burn block where NIR and MIR exist."""
    burn, ctrl, q, nbr = [], [], [], []
    for ds, r in sorted(rec["dates"].items()):
        d = date.fromisoformat(ds)
        b = clean(r["ndvi"], r["rel"])
        bv = statistics.median(b) if len(b) >= MIN_BURN else None
        cs = clean([v if rec["c_lc"][k] == lc else None for k, v in enumerate(r["c_ndvi"])], r["c_rel"])
        cv = statistics.median(cs) if len(cs) >= MIN_CTRL else None
        if bv is not None:
            burn.append((d, bv))
        if cv is not None:
            ctrl.append((d, cv))
        if bv is not None and cv is not None and cv > 0.05:
            q.append((d, bv / cv))
        if "nir" in r:
            n = [(a - m) / (a + m) for a, m, rel in zip(r["nir"], r["mir"], r["rel"])
                 if a is not None and m is not None and rel in (0, 1) and a + m > 0]
            if len(n) >= MIN_BURN:
                nbr.append((d, statistics.median(n)))
    return burn, ctrl, q, nbr


def pre_mean(s, year):
    m = [x for x in (t.season_median(s, y) for y in range(year - 3, year)) if x is not None]
    return (statistics.fmean(m), statistics.pstdev(m)) if len(m) >= 2 else (None, None)


def build_rows(points, recs, weather):
    rows, dropped = [], {}
    for p in points:
        pid, year = p["point_id"], int(p["fire_year"])
        fire = date.fromisoformat(p["fire_date"])
        rec = recs.get(pid)
        lc = rec and rec["lc"]
        usable = rec and sum(c == lc for c in rec["c_lc"] if c is not None)
        why = ("second fire in the same year" if int(p["late_det"] or 0) > 0 else "no data" if not rec
               else "no land cover" if lc is None else "cropland" if lc in CROPLAND
               else "fewer than 2 usable controls" if usable < MIN_CONTROLS else None)
        if not why:
            burn, ctrl, q, nbr = series(rec, lc)
            base, sd = pre_mean(burn, year)
            cbase, _ = pre_mean(ctrl, year)
            qbase, _ = pre_mean(q, year)
            after = lambda s: [v for d, v in s if fire < d and d + timedelta(days=t.COMPOSITE_DAYS) <= fire + timedelta(days=t.DROP_DAYS)]
            qa = after(q)
            monthly = weather.get(t.era_cell(float(p["lat"]), float(p["lon"])))
            why = ("pre-fire seasons" if qbase is None or base is None or cbase is None
                   else "baseline <= 0.05" if base <= 0.05 else "no clean composite after the fire" if not qa
                   else "no weather" if monthly is None else None)
        if not why:
            prev, winter = t.weather_year(monthly, year - 1), t.winter_precip(monthly, year)
            if prev is None or winter is None:
                why = "incomplete weather"
        if why:
            dropped[why] = dropped.get(why, 0) + 1
            continue
        pre_nbr = [v for d, v in nbr if d.year == year - 1 and 5 <= d.month <= 9]
        post_nbr = after(nbr)
        dnbr = statistics.median(pre_nbr) - min(post_nbr) if pre_nbr and post_nbr else math.nan
        feat = {"baseline": base, "pre_sd": sd, "ctrl_baseline": cbase, "drop_q": min(qa) / qbase, "dnbr": dnbr,
                "fire_month": fire.month, "n_det": float(p["n_det"]), "frp_sum": float(p["frp_sum"]),
                "frp_max": float(p["frp_max"]), "night_share": float(p["night_share"]), "lat": float(p["lat"]),
                "lon": float(p["lon"]), "lc": lc, **{f"{w}_prev": prev[w] for w in t.WX}, "p_winter_fire": winter}
        for k in (1, 2, 3):
            target = t.season_median(q, year + k)
            if target is None:
                continue
            cell = t.era_cell(float(p["lat"]), float(p["lon"]))
            rows.append({"point_id": pid, "fire_year": year, "k": k, "cluster": "%s_%s" % cell,
                         "cluster_1deg": "%d_%d" % tuple(math.floor(x) for x in cell), "y": target / qbase, **feat})
    return rows, dropped


def main(work, out):
    work, out = Path(work), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with open(work / "points.csv", newline="", encoding="utf-8") as f:
        points = list(csv.DictReader(f))
    recs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (work / "pc").glob("*.json")}
    rows, dropped = build_rows(points, recs, t.load_weather(work / "weather"))
    train, val, test = t.split(rows)
    if min(len(train), len(val), len(test)) < 30:
        sys.exit(f"too few rows: train {len(train)}, val {len(val)}, test {len(test)}; dropped {dropped}")
    med = statistics.median(r["dnbr"] for r in train if not math.isnan(r["dnbr"]))
    filled = lambda rs: [dict(r, dnbr=med if math.isnan(r["dnbr"]) else r["dnbr"]) for r in rs]   # ridge only
    y_test, y_val = [r["y"] for r in test], [r["y"] for r in val]
    mean_k = {k: statistics.fmean(r["y"] for r in train if r["k"] == k) for k in (1, 2, 3)}
    ridge = t.fit_ridge(filled(train), FORECAST_F)
    score, grid, m = t.fit_lgbm(train, val, FORECAST_F)
    m.booster_.save_model(str(out / "model_F.txt"))
    preds = {"B0_R_equals_1": [1.0] * len(test), "B1_train_mean": [mean_k[r["k"]] for r in test],
             "B2_ridge": list(ridge.predict(t.matrix(filled(test), FORECAST_F))),
             "LGBM_F": list(m.predict(t.matrix(test, FORECAST_F)))}
    val_base = {"B0_R_equals_1": t.mae(y_val, [1.0] * len(val)),
                "B1_train_mean": t.mae(y_val, [mean_k[r["k"]] for r in val]),
                "B2_ridge": t.mae(y_val, list(ridge.predict(t.matrix(filled(val), FORECAST_F))))}
    best = min(val_base, key=val_base.get)

    def table(sel):
        idx = [i for i, r in enumerate(test) if sel(r)]
        return {n: round(t.mae([y_test[i] for i in idx], [p[i] for i in idx]), 4) for n, p in preds.items()} if idx else None

    pooled = table(lambda r: True)
    err = {n: [abs(a - b) for a, b in zip(y_test, p)] for n, p in preds.items()}
    lo, hi = t.bootstrap_diff(test, err["LGBM_F"], err[best])
    lo1, hi1 = t.bootstrap_diff(test, err["LGBM_F"], err[best], key="cluster_1deg")
    report = {
        "prereg": "ml/veg2/PREREG_VEG2.md", "seed": t.SEED,
        "cells": {"selected": len(points), "read": len(recs), "dropped": dropped,
                  "used": len({r["point_id"] for r in rows})},
        "rows": {"train": len(train), "val": len(val), "test": len(test)},
        "target": "R_k = season median of q = burn / unburned controls in year fire+k, over its pre-fire mean",
        "test_mae": {"pooled": pooled, **{f"k{k}": table(lambda r, k=k: r["k"] == k) for k in (1, 2, 3)}},
        "best_baseline": best, "baseline_val_mae": {k: round(v, 4) for k, v in val_base.items()},
        "lgbm": {"grid": grid, "val_mae": round(score, 4), "trees": int(m.best_iteration_ or m.n_estimators),
                 "importance_gain": dict(sorted(zip(FORECAST_F, (round(float(x), 1) for x in
                                                                 m.booster_.feature_importance("gain"))),
                                                key=lambda kv: -kv[1])[:8])},
        "dnbr_missing_filled_with_train_median_for_ridge": sum(math.isnan(r["dnbr"]) for r in rows),
        "test_clusters": len({r["cluster"] for r in test}), "test_clusters_1deg": len({r["cluster_1deg"] for r in test}),
        "F_minus_best_baseline": {"mae_diff": round(pooled["LGBM_F"] - pooled[best], 4),
                                  "ci90": [round(lo, 4), round(hi, 4)], "ci90_1deg_clusters": [round(lo1, 4), round(hi1, 4)]},
        "success_rule_met": bool(pooled["LGBM_F"] < pooled[best] and hi < 0 and hi1 < 0),
    }
    (out / "report_veg2.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    with open(out / "rows.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:3])
