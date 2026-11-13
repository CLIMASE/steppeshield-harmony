"""Post-fire recovery data for one burn via NASA AppEEARS point samples (research "Данные" steps, done by code
instead of hand-placed QGIS points). Resumable: every step keeps its task id and files in the work folder.

  .venv\\Scripts\\python scripts\\fetch_recovery.py [work_dir]       # default %LOCALAPPDATA%\\SteppeShield\\recovery

Needs the AppEEARS token from scripts\\appeears_login.py (keyring "harmony"/"appeears_token").
Steps:
  survey  1 km grid around the FIRMS cluster: MCD64A1 Burn_Date (fire months), MCD12Q1 LC_Type1, SRTM DEM
  pick    burn points (burned in the fire month, edge removed) and control candidates (ring 1–5 km)
  history MCD64A1 2013–fire year at control candidates: drop anything burned in 10 years
  vi      MOD13Q1.061 + VNP13A1.002 NDVI / EVI / pixel reliability 2018-01-01 … 2026-10-31 at the chosen points
  import  ingest_recovery + recovery.run into the user DB; area check against the reference area (±20 %)
Stops (exit 2) instead of guessing when the area check fails or a step returns too few points.
"""
import csv
import hashlib
import json
import math
import os
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

API = "https://appeears.earthdatacloud.nasa.gov/api"
BURN = {"burn_id": "semey_ormany_2023", "name": "Семей орманы", "fire_date": "2023-06-08",
        "reference_area_ha": 63333, "source": "NASA AppEEARS point samples (MCD64A1, MCD12Q1, SRTM, MOD13Q1, VNP13A1)"}
BBOX = (80.2, 50.15, 81.4, 50.95)        # FIRMS cluster of 2023-06-08..14 (pilot) + ~15 km margin: W, S, E, N
GRID_KM, RING_KM, MAX_BURN, MAX_CONTROL, ELEV_M, AREA_TOL = 1.0, (1.0, 5.0), 200, 200, 100.0, 0.20
SEED = 20261114
# MCD12Q1 LC_Type1 (IGBP) -> recovery vocabulary
IGBP = {**{c: "forest" for c in range(1, 6)}, 6: "shrubland", 7: "shrubland", 8: "savanna", 9: "savanna",
        10: "grassland", 11: "wetland", 12: "cropland", 13: "urban", 14: "cropland", 15: "other", 16: "barren",
        17: "water"}


# ---- pure parts (tested) --------------------------------------------------------------------------------------
def grid(bbox=BBOX, km=GRID_KM):
    """Regular grid in km steps; ids g<row>_<col>; returns {id: (lat, lon, row, col)}."""
    w, s, e, n = bbox
    dlat = km / 111.195
    out, row, lat = {}, 0, s
    while lat <= n:
        dlon = km / (111.195 * math.cos(math.radians(lat)))
        col, lon = 0, w
        while lon <= e:
            out[f"g{row}_{col}"] = (round(lat, 5), round(lon, 5), row, col)
            col, lon = col + 1, lon + dlon
        row, lat = row + 1, lat + dlat
    return out


def km_between(a, b):
    """Equirectangular distance in km between (lat, lon) pairs (fine at 5 km scale)."""
    x = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return 6371.0088 * math.hypot(x, math.radians(b[0] - a[0]))


def interior(burned, pts):
    """Burned grid points whose 8 neighbours are all burned (research: drop the outer pixel of the burn)."""
    rc = {(pts[i][2], pts[i][3]) for i in burned}
    return {i for i in burned if all((pts[i][2] + dr, pts[i][3] + dc) in rc
                                     for dr in (-1, 0, 1) for dc in (-1, 0, 1))}


def ring(burned, pts, lo=RING_KM[0], hi=RING_KM[1]):
    """Unburned grid points whose distance to the nearest burned point is within [lo, hi] km."""
    bl = [(pts[i][0], pts[i][1]) for i in burned]
    out = set()
    for i, p in pts.items():
        if i in burned:
            continue
        d = min(km_between(p[:2], q) for q in bl)
        if lo <= d <= hi:
            out.add(i)
    return out


def area_ha(n_burned, km=GRID_KM):
    return n_burned * km * km * 100.0


def pick_controls(candidates, burn_class, elev, burn_elev, recent_fire):
    """Research control rules: same MCD12Q1 class, not burned for 10 years, elevation within 100 m, not cropland."""
    return sorted(i for i in candidates if IGBP.get(burn_class.get(i)) == burn_class["_dominant"]
                  and burn_class["_dominant"] != "cropland" and i not in recent_fire
                  and elev.get(i) is not None and abs(elev[i] - burn_elev) < ELEV_M)


# ---- AppEEARS ---------------------------------------------------------------------------------------------------
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):     # bundle files redirect to S3, which must not get our token
        return None


def call(path, token, body=None, raw=False):
    req = urllib.request.Request(f"{API}/{path}", data=None if body is None else json.dumps(body).encode(),
                                 method="POST" if body is not None else "GET",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(4):
        try:
            with opener.open(req, timeout=120) as r:
                data = r.read()
            return data if raw else json.loads(data)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307):
                with urllib.request.urlopen(e.headers["Location"], timeout=600) as r:   # no auth header
                    return r.read()
            if e.code in (401, 403):
                sys.exit("AppEEARS token missing or expired: run scripts\\appeears_login.py")
            if (e.code < 500 and e.code != 429) or attempt == 3:      # 429 = slow down, retried
                raise
        time.sleep(30 * (attempt + 1))


def task(work, name, token, layers, coords, start, end):
    """Submit once (task id kept in work/<name>.task), wait, download CSVs. Returns {file name: path}."""
    folder = work / name
    folder.mkdir(parents=True, exist_ok=True)
    id_file = work / f"{name}.task"
    if not id_file.exists():
        body = {"task_type": "point", "task_name": name, "params": {
            "dates": [{"startDate": start.strftime("%m-%d-%Y"), "endDate": end.strftime("%m-%d-%Y")}],
            "layers": [{"product": p, "layer": l} for p, l in layers],
            "coordinates": [{"id": i, "category": c, "latitude": la, "longitude": lo} for i, c, la, lo in coords]}}
        id_file.write_text(call("task", token, body)["task_id"], encoding="utf-8")
    tid = id_file.read_text(encoding="utf-8").strip()
    while True:
        status = call(f"task/{tid}", token)["status"]
        print(f"{name}: {status}", flush=True)
        if status == "done":
            break
        if status == "error":
            id_file.unlink()                     # the next run submits the task again
            sys.exit(f"AppEEARS task {name} failed; its id was removed, re-run to submit it again")
        time.sleep(120)
    files = {}
    for f in call(f"bundle/{tid}", token)["files"]:
        if not f["file_name"].endswith(".csv"):
            continue
        path = folder / Path(f["file_name"]).name
        want = f.get("sha256")
        if not path.exists() or (want and hashlib.sha256(path.read_bytes()).hexdigest() != want):
            part = path.with_suffix(".part")
            part.write_bytes(call(f"bundle/{tid}/{f['file_id']}", token, raw=True))
            got = hashlib.sha256(part.read_bytes()).hexdigest()
            if want and got != want:
                part.unlink()
                sys.exit(f"{path.name}: sha256 differs from the AppEEARS bundle listing; re-run")
            os.replace(part, path)               # never leave a truncated CSV under the final name
        files[path.name] = path
    manifest = {n: hashlib.sha256(p.read_bytes()).hexdigest() for n, p in files.items()}
    (folder / "SHA256.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return files


def column(files, suffix):
    """{point id: [(date, value)]} from the CSV that has a column ending with `suffix`."""
    for path in files.values():
        with open(path, newline="", encoding="utf-8-sig") as f:
            r = csv.DictReader(f)
            col = next((c for c in r.fieldnames if c.endswith(suffix)), None)
            if col:
                out = {}
                for row in r:
                    v = row[col]
                    out.setdefault(row["ID"], []).append((row["Date"][:10], None if v == "" else float(v)))
                return out
    sys.exit(f"no column *{suffix} in {list(files)}")


def main(work=None):
    import keyring
    token = keyring.get_password("harmony", "appeears_token")
    if not token:
        sys.exit("no AppEEARS token: run scripts\\appeears_login.py first")
    work = Path(work or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteppeShield/recovery" / BURN["burn_id"])
    work.mkdir(parents=True, exist_ok=True)
    fire = date.fromisoformat(BURN["fire_date"])
    pts = grid()
    coords = [(i, "grid", p[0], p[1]) for i, p in pts.items()]
    print(f"grid: {len(pts)} points", flush=True)

    burn_f = task(work, "survey_burn", token, [("MCD64A1.061", "Burn_Date")], coords,
                  date(fire.year, fire.month, 1), date(fire.year, min(12, fire.month + 2), 28))
    lc_f = task(work, "survey_landcover", token, [("MCD12Q1.061", "LC_Type1")], coords,
                date(fire.year - 1, 1, 1), date(2025, 12, 31))
    dem_f = task(work, "survey_dem", token, [("SRTMGL1_NC.003", "SRTMGL1_DEM")], coords,
                 date(2000, 2, 11), date(2000, 2, 21))
    burn_doy = column(burn_f, "Burn_Date")
    lo, hi = (fire.timetuple().tm_yday - 15, fire.timetuple().tm_yday + 45)     # fire date + up to 6 weeks
    burned = {i for i, vals in burn_doy.items() if any(v is not None and lo <= v <= hi for _, v in vals)}
    est = area_ha(len(burned))
    ref = BURN["reference_area_ha"]
    print(f"burned grid points: {len(burned)}, area ≈ {est:.0f} ha (reference {ref} ha)", flush=True)
    if not (1 - AREA_TOL) * ref <= est <= (1 + AREA_TOL) * ref:
        print(f"STOP: area {est:.0f} ha outside ±{AREA_TOL:.0%} of {ref} ha — needs the owner's decision")
        sys.exit(2)
    lc = column(lc_f, "LC_Type1")
    lc_first = {i: int(v[0][1]) for i, v in lc.items() if v and v[0][1] is not None}
    lc_last = {i: int(v[-1][1]) for i, v in lc.items() if v and v[-1][1] is not None}
    elev = {i: v[0][1] for i, v in column(dem_f, "SRTMGL1_DEM").items()
            if v and v[0][1] is not None and v[0][1] > -1000}         # SRTM void fill -32768 = unknown
    core = interior(burned, pts)
    rnd = random.Random(SEED)
    burn_pts = sorted(rnd.sample(sorted(core), min(MAX_BURN, len(core))))
    classes = [IGBP.get(lc_first.get(i)) for i in burn_pts]
    dominant = statistics.mode([c for c in classes if c]) if any(classes) else None
    known = [elev[i] for i in burn_pts if i in elev]
    if not burn_pts or not known:
        print("STOP: no interior burn points with elevation — needs the owner's decision")
        sys.exit(2)
    burn_elev = statistics.median(known)
    candidates = ring(burned, pts)
    print(f"interior burn points: {len(core)} (using {len(burn_pts)}), dominant class {dominant}, "
          f"ring candidates {len(candidates)}", flush=True)

    hist_f = task(work, "control_history", token, [("MCD64A1.061", "Burn_Date")],
                  [(i, "candidate", pts[i][0], pts[i][1]) for i in sorted(candidates)],
                  date(fire.year - 10, 1, 1), date(fire.year, 12, 31))
    hist = column(hist_f, "Burn_Date")
    recent = {i for i, vals in hist.items() if any(v is not None and v > 0 for _, v in vals)}
    ctrl = pick_controls(candidates, {**lc_first, "_dominant": dominant}, elev, burn_elev, recent)
    ctrl = sorted(rnd.sample(ctrl, min(MAX_CONTROL, len(ctrl))))
    print(f"control points: {len(ctrl)} (burned in 10 years: {len(recent)})", flush=True)
    if len(ctrl) < 20 or len(burn_pts) < 20:
        print("STOP: fewer than 20 burn or control points — needs the owner's decision")
        sys.exit(2)

    with open(work / "points.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["point_id", "role", "lat", "lon", "landcover_before", "landcover_now"])
        for role, ids in (("burn", burn_pts), ("control", ctrl)):
            for i in ids:
                w.writerow([i, role, pts[i][0], pts[i][1], IGBP.get(lc_first.get(i), "other"),
                            IGBP.get(lc_last.get(i), "other")])
    vi_f = task(work, "vegetation_index", token,
                [("MOD13Q1.061", l) for l in ("_250m_16_days_NDVI", "_250m_16_days_EVI", "_250m_16_days_pixel_reliability")]
                + [("VNP13A1.002", l) for l in ("500_m_16_days_NDVI", "500_m_16_days_EVI", "500_m_16_days_pixel_reliability")],
                [(i, r, pts[i][0], pts[i][1]) for r, ids in (("burn", burn_pts), ("control", ctrl)) for i in ids],
                date(2018, 1, 1), date(2026, 10, 31))

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from harmony import db, ingest, recovery
    from harmony.paths import user_db_path
    conn = db.connect(user_db_path())
    out = ingest.ingest_recovery(conn, {**BURN, "area_ha": est}, work / "points.csv", list(vi_f.values()))
    recovery.run(conn, BURN["burn_id"])
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main(*sys.argv[1:])
