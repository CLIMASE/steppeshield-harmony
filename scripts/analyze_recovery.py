"""R4 for one burn (research «Гипотезы, записанные до расчёта» and «чувствительность на пилоте»), after
scripts/fetch_recovery.py has imported the burn into the user DB.

  .venv\\Scripts\\python -X utf8 scripts\\analyze_recovery.py [work_dir] [--db PATH]

Writes <work_dir>/semey_summary.json and prints it. Nothing is tuned here: the rules are recovery.assess as written.
- Per burn point: status by the rules on MOD13Q1 (EVI for forest before the fire, NDVI otherwise).
- Sensitivity: MIN_COMPOSITES 6 -> 3 / 9, MIN_CONTROL 20 -> 10 / 30, MIN_PRE 2 -> 1 / 3; share of points whose status
  changes; above 10 % the research says the threshold must be reviewed (we report, we do not change it).
- dNBR x 1000 per point from MOD13Q1 NIR and MIR (band 7): median NBR of clean composites starting 10 June – 5 August
  of the year before the fire minus the same window after the fire. MODIS 250/500 m, not the 30 m HLS of the method:
  severity classes are approximate and this is stated in the summary.
- H1 steppe (grassland before the fire) caught up by 2025–2026: refuted if most evaluable steppe points have d > τ in
  every 2025–2026 season they have. H2 forest of high severity keeps an EVI deficit in 2026: refuted if most such
  points have d ≤ τ in 2026. H3 higher dNBR, larger 2026 deficit (NDVI for every point, one scale): refuted if
  Spearman ≤ 0. H4 some forest gets cover_change: refuted if no forest point does.
"""
import csv
import json
import math
import os
import statistics
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import db, recovery  # noqa: E402

BURN_ID = "semey_ormany_2023"
PRODUCT = "MOD13Q1.061"
SENSITIVITY = {"MIN_COMPOSITES": (3, 9), "MIN_CONTROL": (10, 30), "MIN_PRE": (1, 3)}
REVIEW_SHARE = 0.10
NBR_WINDOW = ((6, 10), (8, 5))           # composites starting 10 June .. 5 August


def spearman(xs, ys):
    """Spearman rank correlation with average ranks for ties; None for fewer than 3 pairs or no spread."""
    if len(xs) < 3:
        return None

    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if sx == 0 or sy == 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (sx * sy)


def nbr_by_point(csv_paths, fire_year):
    """{point: dNBR x 1000} from AppEEARS MOD13Q1 rows with NIR, MIR and pixel reliability (clean = 0 or 1)."""
    def window(y):
        (m1, d1), (m2, d2) = NBR_WINDOW
        return date(y, m1, d1), date(y, m2, d2)
    pre_w, post_w = window(fire_year - 1), window(fire_year)
    vals = {}
    for path in csv_paths:
        with open(path, newline="", encoding="utf-8-sig") as f:
            r = csv.DictReader(f)
            cols = r.fieldnames or []
            nir = next((c for c in cols if c.startswith("MOD13Q1") and c.endswith("NIR_reflectance")), None)
            mir = next((c for c in cols if c.startswith("MOD13Q1") and c.endswith("MIR_reflectance")), None)
            rel = next((c for c in cols if c.startswith("MOD13Q1") and c.endswith("pixel_reliability")), None)
            if not (nir and mir and rel):
                continue
            for row in r:
                try:
                    n, m, q = float(row[nir]), float(row[mir]), int(float(row[rel]))
                    d = date.fromisoformat(row["Date"][:10])
                except ValueError:
                    continue
                if q not in (0, 1) or n <= 0 or m <= 0:       # fill values are negative
                    continue
                for key, (a, b) in (("pre", pre_w), ("post", post_w)):
                    if a <= d <= b:
                        vals.setdefault(row["ID"], {}).setdefault(key, []).append((n - m) / (n + m))
    return {p: round((statistics.median(v["pre"]) - statistics.median(v["post"])) * 1000, 1)
            for p, v in vals.items() if v.get("pre") and v.get("post")}


def point_results(conn, overrides=None, burn_id=BURN_ID):
    """{point_id: assess() result} for every burn point; overrides = {module constant: value} for sensitivity."""
    burn = conn.execute("SELECT * FROM burn_area WHERE burn_id=?", (burn_id,)).fetchone()
    fire = date.fromisoformat(burn["fire_date"])
    reburns = [date.fromisoformat(x) for x in json.loads(burn["reburn_dates"] or "[]")]
    pts = conn.execute("SELECT * FROM recovery_point WHERE burn_id=?", (burn_id,)).fetchall()
    control = {p["point_id"] for p in pts if p["role"] == "control"}
    loaded = {vi: recovery._load(conn, burn_id, PRODUCT, vi) for vi in ("ndvi", "evi")}
    saved = {k: getattr(recovery, k) for k in (overrides or {})}
    out = {}
    try:
        for k, v in (overrides or {}).items():
            setattr(recovery, k, v)
        for p in pts:
            if p["role"] != "burn":
                continue
            vi = "evi" if p["landcover_before"] == "forest" else "ndvi"
            series = recovery._series(loaded[vi], {p["point_id"]}, control)
            try:
                res = recovery.assess(series, fire, len(control), p["landcover_before"], p["landcover_now"],
                                      cropland=p["landcover_before"] == "cropland", reburn_dates=reburns)
            except statistics.StatisticsError:        # MIN_PRE = 1: σ needs two pre-fire seasons
                res = {"status": "insufficient", "reason": "sigma undefined with one pre-fire season"}
            out[p["point_id"]] = dict(res, vi=vi, landcover_before=p["landcover_before"],
                                      landcover_now=p["landcover_now"])
    finally:
        for k, v in saved.items():
            setattr(recovery, k, v)
    return out


def ndvi_deficit_2026(conn, burn_id=BURN_ID):
    """{point: d in the 2026 season} on NDVI for every burn point the rules can judge on NDVI (one scale for H3)."""
    out = {}
    burn = conn.execute("SELECT * FROM burn_area WHERE burn_id=?", (burn_id,)).fetchone()
    fire = date.fromisoformat(burn["fire_date"])
    reburns = [date.fromisoformat(x) for x in json.loads(burn["reburn_dates"] or "[]")]
    pts = conn.execute("SELECT * FROM recovery_point WHERE burn_id=?", (burn_id,)).fetchall()
    control = {p["point_id"] for p in pts if p["role"] == "control"}
    ndvi = recovery._load(conn, burn_id, PRODUCT, "ndvi")
    for p in pts:
        if p["role"] == "burn" and p["landcover_before"] != "cropland":
            res = recovery.assess(recovery._series(ndvi, {p["point_id"]}, control), fire, len(control),
                                  reburn_dates=reburns)
            if res["status"] != "insufficient" and res.get("tau") is not None and 2026 in res["deficit"]:
                out[p["point_id"]] = res["deficit"][2026]
    return out


def _majority(n_yes, n):
    return None if not n else n_yes * 2 > n           # "most" = strictly more than half; a tie is not "most"


def hypotheses(results, dnbr, d2026):
    """Verdicts exactly as pre-registered; every reading choice is written into the result ("reading")."""
    def evaluable(r):
        return r["status"] not in ("insufficient", "cropland") and r.get("tau") is not None

    def h1_for(classes):
        late = [r for r in results.values() if r["landcover_before"] in classes and evaluable(r)
                and any(y in r["deficit"] for y in (2025, 2026))]
        readings = {
            "every_2025_2026_season": [r for r in late if all(r["deficit"][y] > r["tau"]
                                                              for y in (2025, 2026) if y in r["deficit"])],
            "any_2025_2026_season": [r for r in late if any(r["deficit"][y] > r["tau"]
                                                            for y in (2025, 2026) if y in r["deficit"])],
            "season_2026": [r for r in late if 2026 in r["deficit"] and r["deficit"][2026] > r["tau"]],
        }
        n26 = sum(2026 in r["deficit"] for r in late)
        out = {}
        for name, behind in readings.items():
            n = n26 if name == "season_2026" else len(late)
            m = _majority(len(behind), n)
            out[name] = {"tested_on": n, "behind": len(behind),
                         "verdict": None if m is None else ("refuted" if m else "supported")}
        return out

    by = h1_for({"grassland"})
    h1 = {"reading": "steppe = MCD12Q1 grassland before the fire; 'behind' = d > tau in every 2025-2026 season the "
                     "point has (other readings shown); 'most' = more than half",
          "verdict": by["every_2025_2026_season"]["verdict"], "by_reading": by,
          "depends_on_reading": len({v["verdict"] for v in by.values()}) > 1,
          "with_shrubland_savanna": h1_for({"grassland", "shrubland", "savanna"})["every_2025_2026_season"]}

    high = [(p, r) for p, r in results.items() if r["landcover_before"] == "forest" and evaluable(r)
            and r["status"] != "cover_change" and recovery.severity_class(dnbr.get(p)) == "high"
            and 2026 in r["deficit"]]
    below = [p for p, r in high if r["deficit"][2026] <= r["tau"]]
    m = _majority(len(below), len(high))
    h2 = {"reading": "pine = MCD12Q1 forest before the fire (no species map; the Semey ormany are pine); cover_change "
                     "points left out (they are H4); high = dNBR x 1000 >= 660 from MODIS",
          "tested_on": len(high), "evi_deficit_at_or_below_tau_2026": len(below),
          "verdict": None if m is None else ("refuted" if m else "supported")}

    pairs = [(dnbr[p], d2026[p]) for p in d2026 if p in dnbr]
    rho = spearman([x for x, _ in pairs], [y for _, y in pairs])
    h3 = {"reading": "NDVI deficit of 2026 vs dNBR x 1000 for every point the rules can judge on NDVI (one scale "
                     "for steppe and forest; forest is judged on NDVI here, not on EVI)",
          "pairs": len(pairs), "spearman": None if rho is None else round(rho, 3),
          "verdict": None if rho is None else ("refuted" if rho <= 0 else "supported")}

    forest = [r for r in results.values() if r["landcover_before"] == "forest"]
    judged = [r for r in forest if evaluable(r)]
    changed = [r for r in forest if r["status"] == "cover_change"]
    now_known = sum(bool(r.get("landcover_now")) for r in forest)
    h4 = {"reading": "forest = land cover forest before the fire; no verdict when no forest point could be judged "
                     "or when no forest point has a land-cover class after the fire (cover_change cannot be set)",
          "forest_points": len(forest), "evaluable_forest_points": len(judged), "cover_change": len(changed),
          "forest_points_with_landcover_now": now_known,
          "verdict": None if not judged or not (changed or now_known) else ("supported" if changed else "refuted")}
    return {"H1": h1, "H2": h2, "H3": h3, "H4": h4}


def main(work=None, db_path=None):
    from harmony.paths import user_db_path
    work = Path(work or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteppeShield/recovery" / BURN_ID)
    conn = db.connect(db_path or user_db_path())
    burn = conn.execute("SELECT * FROM burn_area WHERE burn_id=?", (BURN_ID,)).fetchone()
    if burn is None:
        sys.exit(f"{BURN_ID} is not imported: run scripts\\fetch_recovery.py first")
    fire = date.fromisoformat(burn["fire_date"])
    if fire >= date(fire.year, *NBR_WINDOW[0]):
        sys.exit(f"fire {fire} is not before the post-fire NBR window start: set NBR_WINDOW for this burn")
    vi_csvs = sorted((work / "vegetation_index").glob("*.csv"))
    if not vi_csvs:
        sys.exit(f"no vegetation_index CSVs in {work}: wrong work dir or the fetch is not finished")
    dnbr = nbr_by_point(vi_csvs, fire.year)
    if not dnbr:
        sys.exit("no dNBR for any point: MOD13Q1 NIR/MIR/pixel reliability columns missing or no clean composites")
    base = point_results(conn, burn_id=BURN_ID)
    counts = {s: sum(r["status"] == s for r in base.values()) for s in recovery.STATUSES}
    # the stored per-point results (recovery.run) must be the same rules on the same series
    stored = {r["unit"]: r["status"] for r in conn.execute(
        "SELECT unit, status, vi FROM recovery_result WHERE burn_id=? AND product=? AND unit != 'area'",
        (BURN_ID, PRODUCT)) if r["vi"] == base.get(r["unit"], {}).get("vi")}
    mismatch = sorted(p for p in base if p in stored and stored[p] != base[p]["status"])
    compared = sum(p in stored for p in base)
    if not compared:
        sys.exit("no stored per-point results to compare: run recovery.run (scripts\\fetch_recovery.py) first")
    non_crop = [p for p in base if base[p]["landcover_before"] != "cropland"]
    sens = {}
    for name, values in SENSITIVITY.items():
        for v in values:
            if name == "MIN_PRE" and v < 2:
                sens[f"{name}={v}"] = {"evaluable": False,
                                       "why": "sigma (sample st. dev.) needs two pre-fire seasons; one season cannot "
                                              "be judged, so this arm cannot change a status"}
                continue
            alt = point_results(conn, {name: v}, burn_id=BURN_ID)
            changed = [p for p in base if alt[p]["status"] != base[p]["status"]]
            share = len(changed) / len(non_crop) if non_crop else 0.0
            sens[f"{name}={v}"] = {"evaluable": True, "changed_points": len(changed),
                                   "share_of_non_cropland_points": round(share, 3),
                                   "share_of_all_burn_points": round(len(changed) / len(base), 3) if base else 0.0,
                                   "review_threshold": share > REVIEW_SHARE}
    sev = {}
    for p in base:
        c = recovery.severity_class(dnbr.get(p))
        sev[c or "no_data"] = sev.get(c or "no_data", 0) + 1
    keep = ("deficit", "d_first", "d_last", "tau", "sigma", "seasons_pre", "seasons_post", "seasons_dropped",
            "recovery_forecast", "forecast_reason", "flags", "by_sensor")
    area = [{"status": r["status"], "reason": r["reason"], "product": r["product"], "vi": r["vi"],
             **{k: v for k, v in json.loads(r["result_json"]).items() if k in keep}}      # R5: stored forecast
            for r in conn.execute("SELECT * FROM recovery_result WHERE burn_id=? AND unit='area'", (BURN_ID,))]
    summary = {
        "burn_id": BURN_ID, "fire_date": burn["fire_date"], "area_ha_mcd64a1_grid": burn["area_ha"],
        "reference_area_ha": burn["reference_area_ha"], "method_version": recovery.METHOD_VERSION,
        "area_results": [dict(r) for r in area], "burn_points": len(base),
        "points_by_status": counts,
        "points_by_landcover": {lc: sum(r["landcover_before"] == lc for r in base.values())
                                for lc in sorted({r["landcover_before"] for r in base.values()})},
        "rules_vs_stored": {"compared_points": compared, "mismatch": mismatch},
        "sensitivity": sens, "sensitivity_note": "share over non-cropland burn points (cropland never changes); "
                                                 "research: above 10 % the threshold is reviewed",
        "severity_classes": sev,
        "severity_note": "dNBR from MODIS MOD13Q1 NIR/MIR (250 m, not 30 m HLS) on max-NDVI composites, which pick "
                         "the greenest day and so understate burn severity: classes are approximate",
        "hypotheses": hypotheses(base, dnbr, ndvi_deficit_2026(conn, burn_id=BURN_ID)),
    }
    (work / "semey_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str) + "\n",
                                             encoding="utf-8")
    conn.close()
    print(json.dumps(summary, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("work_dir", nargs="?")
    ap.add_argument("--db")
    a = ap.parse_args()
    main(a.work_dir, a.db)
