"""Pick single-fire 0.01-degree cells from the FIRMS VIIRS S-NPP archive (ml/veg/PREREG_VEG.md, "Data").

  python -X utf8 ml/veg/select_fires.py <firms_dir> <out_csv>

Output columns: point_id, lat, lon, fire_year, fire_date (first detection), fire_month, n_det, frp_sum, frp_max,
night_share (these four over the first detection ... + 64 days only: the forecast time), late_det (detections more
than 64 days after the first one in the same year: a second fire, such cells are dropped in training), semey (1 for the Semey ormany box, June 8-14 2023).
"""
import csv
import random
from datetime import date, timedelta
import sys
from pathlib import Path

SEED, PER_YEAR, TEST_N, SEMEY_N = 20261114, 80, 100, 40
YEARS, TEST_YEAR, GUARD = range(2018, 2024), 2023, range(2015, 2026)
SEMEY = (80.2, 50.15, 81.4, 50.95)
WINDOW_DAYS = 64


def cell(lat, lon):
    return round(lat * 100), round(lon * 100)


def load(firms_dir):
    """{year: {cell: [(date, frp, daynight, lat, lon)]}} for vegetation fires, and every cell seen per guard year."""
    fires, seen = {}, {}
    for y in GUARD:
        path = Path(firms_dir) / f"viirs-snpp_{y}_Kazakhstan.csv"
        seen[y] = set()
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                c = cell(float(r["latitude"]), float(r["longitude"]))
                seen[y].add(c)
                if (y in YEARS and r.get("type", "0") == "0" and r["confidence"] in ("n", "h")
                        and 4 <= int(r["acq_date"][5:7]) <= 10):
                    fires.setdefault(y, {}).setdefault(c, []).append(
                        (r["acq_date"], float(r["frp"] or 0), r["daynight"], float(r["latitude"]), float(r["longitude"])))
    return fires, seen


def single_fire(c, year, seen):
    near = [(c[0] + a, c[1] + b) for a in (-1, 0, 1) for b in (-1, 0, 1)]
    return not any(n in seen[y] for y in GUARD if y != year for n in near)


def pick(fires, seen):
    rnd, rows = random.Random(SEED), []
    for y in YEARS:
        cand = sorted(c for c, d in fires.get(y, {}).items() if len(d) >= 2 and single_fire(c, y, seen))

        def in_semey(c):
            dets = fires[y][c]
            return (y == TEST_YEAR and SEMEY[0] <= c[1] / 100 <= SEMEY[2] and SEMEY[1] <= c[0] / 100 <= SEMEY[3]
                    and "2023-06-08" <= min(d[0] for d in dets) <= "2023-06-14")
        if y == TEST_YEAR:
            semey = [c for c in cand if in_semey(c)]
            rest = [c for c in cand if not in_semey(c)]
            chosen = rnd.sample(semey, min(SEMEY_N, len(semey)))
            chosen += rnd.sample(rest, min(TEST_N - len(chosen), len(rest)))
        else:
            semey, chosen = [], rnd.sample(cand, min(PER_YEAR, len(cand)))
        for c in sorted(chosen):
            every = sorted(fires[y][c])
            limit = (date.fromisoformat(every[0][0]) + timedelta(days=WINDOW_DAYS)).isoformat()
            d = [x for x in every if x[0] <= limit]              # known at the forecast time
            rows.append({"point_id": f"v{y}_{c[0]}_{c[1]}", "lat": round(sum(x[3] for x in every) / len(every), 5),
                         "lon": round(sum(x[4] for x in every) / len(every), 5), "fire_year": y, "fire_date": d[0][0],
                         "fire_month": int(d[0][0][5:7]), "n_det": len(d), "frp_sum": round(sum(x[1] for x in d), 2),
                         "frp_max": max(x[1] for x in d), "night_share": round(sum(x[2] == "N" for x in d) / len(d), 3),
                         "late_det": len(every) - len(d), "semey": int(c in semey)})
        print(y, "candidates", len(cand), "chosen", len(chosen), "semey", sum(c in semey for c in chosen))
    return rows


if __name__ == "__main__":
    fires, seen = load(sys.argv[1])
    rows = pick(fires, seen)
    if not rows:
        sys.exit("no cells selected")
    with open(sys.argv[2], "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "points ->", sys.argv[2])
