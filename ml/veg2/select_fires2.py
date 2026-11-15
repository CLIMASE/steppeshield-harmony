"""Pick the v2 cells and their controls (ml/veg2/PREREG_VEG2.md, "Data" and "Burn and control values").

  python -X utf8 ml/veg2/select_fires2.py <firms_dir> <v1_points_csv> <out_csv>

Output: v1 columns (point_id, lat, lon, fire_year, fire_date, fire_month, n_det, frp_sum, frp_max, night_share,
late_det) plus h, v, row, col of the MOD13Q1 pixel and c0..c7 = 1 when that control's own 0.01-degree cell had no
VIIRS detection in 2012-2025 (amendment 1) (the land-cover half of the control rule is checked while reading).
"""
import csv
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "veg"))
from fetch_veg_pc import PIX_M, R, TILE_M, X_MIN, Y_MAX, sinusoidal  # noqa: E402

SEED, WINDOW_DAYS = 20261115, 64
N = {2015: 80, 2016: 80, 2017: 80, 2018: 80, 2019: 80, 2020: 80, 2021: 80, 2022: 100, 2023: 100}
GUARD = range(2012, 2026)
OFFSETS = [(-9, 0), (-9, 9), (0, 9), (9, 9), (9, 0), (9, -9), (0, -9), (-9, -9)]    # N, NE, E, SE, S, SW, W, NW


def cell(lat, lon):
    return round(lat * 100), round(lon * 100)


def near(c):
    return [(c[0] + a, c[1] + b) for a in (-1, 0, 1) for b in (-1, 0, 1)]


def pixel_latlon(h, v, row, col):
    """Centre of a MOD13Q1 pixel (inverse of fetch_veg_pc.sinusoidal)."""
    y = Y_MAX - v * TILE_M - (row + 0.5) * PIX_M
    x = X_MIN + h * TILE_M + (col + 0.5) * PIX_M
    lat = math.degrees(y / R)
    return lat, math.degrees(x / (R * math.cos(math.radians(lat))))


def main(firms_dir, v1_csv, out_csv):
    fires, seen_any, seen = {}, set(), {}
    for y in GUARD:
        seen[y] = set()
        with open(Path(firms_dir) / f"viirs-snpp_{y}_Kazakhstan.csv", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                c = cell(float(r["latitude"]), float(r["longitude"]))
                seen[y].add(c)
                if (y in N and r.get("type", "0") == "0" and r["confidence"] in ("n", "h")
                        and 4 <= int(r["acq_date"][5:7]) <= 10):
                    fires.setdefault(y, {}).setdefault(c, []).append(
                        (r["acq_date"], float(r["frp"] or 0), r["daynight"], float(r["latitude"]), float(r["longitude"])))
        seen_any |= seen[y]
    with open(v1_csv, newline="", encoding="utf-8") as f:
        v1 = {n for p in csv.DictReader(f) for n in near(cell(float(p["lat"]), float(p["lon"])))}
    rnd, rows = random.Random(SEED), []
    for y in sorted(N):
        cand = sorted(c for c, d in fires.get(y, {}).items() if len(d) >= 2 and c not in v1
                      and not any(n in seen[g] for g in GUARD if g != y for n in near(c)))
        chosen = rnd.sample(cand, min(N[y], len(cand)))
        for c in sorted(chosen):
            every = sorted(fires[y][c])
            limit = (date.fromisoformat(every[0][0]) + timedelta(days=WINDOW_DAYS)).isoformat()
            d = [x for x in every if x[0] <= limit]
            lat, lon = sum(x[3] for x in every) / len(every), sum(x[4] for x in every) / len(every)
            h, v, row, col = sinusoidal(lat, lon)
            ctrl = {}
            for k, (dr, dc) in enumerate(OFFSETS):
                r2, c2 = row + dr, col + dc
                ok = 0 <= r2 < 4800 and 0 <= c2 < 4800
                if ok:
                    ok = cell(*pixel_latlon(h, v, r2, c2)) not in seen_any      # amendment 1: its own cell only
                ctrl[f"c{k}"] = int(ok)
            rows.append({"point_id": f"w{y}_{c[0]}_{c[1]}", "lat": round(lat, 5), "lon": round(lon, 5),
                         "fire_year": y, "fire_date": d[0][0], "fire_month": int(d[0][0][5:7]), "n_det": len(d),
                         "frp_sum": round(sum(x[1] for x in d), 2), "frp_max": max(x[1] for x in d),
                         "night_share": round(sum(x[2] == "N" for x in d) / len(d), 3),
                         "late_det": len(every) - len(d), "semey": 0, "h": h, "v": v, "row": row, "col": col, **ctrl})
        print(y, "candidates", len(cand), "chosen", len(chosen), flush=True)
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "points ->", out_csv)


if __name__ == "__main__":
    main(*sys.argv[1:4])
