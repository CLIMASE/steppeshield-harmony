"""Post-fire recovery data for the Semey burn from Microsoft Planetary Computer instead of NASA AppEEARS.

  python -X utf8 scripts/fetch_recovery_pc.py [work_dir] [--appeears DIR] [--db PATH]

Fills the same DB tables as scripts/fetch_recovery.py (burn_area, recovery_point, recovery_obs, recovery_result via
ingest.ingest_recovery + recovery.run) with the same point rules:
  survey  MCD64A1 burn days of the 1 km grid: the AppEEARS survey already downloaded by fetch_recovery.py
          (<appeears>/survey_burn_p*/, checked against its SHA256.json); same burned / interior / ring / sample
  site    ESA CCI land cover (year before the fire, capped at 2020: PC has no MCD12Q1 and no CCI after 2020),
          NASADEM elevation (SRTM reprocessed; PC has no SRTMGL1), MCD64A1 Burn_Date fire year - 10 .. fire year
  vi      MOD13Q1.061 NDVI, EVI, pixel reliability May-October 2018-2026; NIR and MIR in June-August of the year
          before and of the fire year (dNBR window of analyze_recovery.py). Written as one AppEEARS-shaped CSV in
          <work>/vegetation_index/ so ingest and analyze_recovery.py read it unchanged.
landcover_now stays empty (unknown): every CCI map on PC predates the fire, so cover_change cannot be assigned.
Resumable: site.json and one JSON per STAC item in <work>/pc/. Readers come from ml/veg and ml/veg2.
"""
import csv
import hashlib
import json
import os
import random
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
for p in (REPO / "scripts", REPO / "ml/veg", REPO / "ml/veg2", REPO / "src"):
    sys.path.insert(0, str(p))
import fetch_recovery as fr  # noqa: E402

VI = ("250m_16_days_NDVI", "250m_16_days_EVI", "250m_16_days_pixel_reliability")
NBR = ("250m_16_days_NIR_reflectance", "250m_16_days_MIR_reflectance")
VI_YEARS, VI_MONTHS = range(2018, 2027), (5, 10)          # season May-September + October, as fetch_recovery's range
COL = {b: f"MOD13Q1_061__{b}" for b in VI + NBR}          # AppEEARS column names
# ESA CCI LCCS class -> recovery vocabulary (DECISIONS.md 2026-11-15); unknown codes -> "other"
CCI = {**{c: "cropland" for c in (10, 11, 12, 20, 30)}, 40: "other",
       **{c: "forest" for c in (50, 60, 61, 62, 70, 71, 72, 80, 81, 82, 90, 160, 170)}, 100: "savanna",
       110: "grassland", 120: "shrubland", 121: "shrubland", 122: "shrubland", 130: "grassland", 140: "other",
       **{c: "barren" for c in (150, 151, 152, 153, 200, 201, 202)}, 180: "wetland", 190: "urban", 210: "water",
       220: "other"}
BURN = {**fr.BURN, "source": "MCD64A1 grid survey via NASA AppEEARS; MOD13Q1.061, MCD64A1.061, NASADEM, ESA CCI "
                             "via Microsoft Planetary Computer",
        "note": "landcover_now unknown (ESA CCI on Planetary Computer ends in 2020); MOD13Q1 July-October 2025 "
                "missing on Planetary Computer"}


# ---- pure parts (tested) --------------------------------------------------------------------------------------
def survey(appeears):
    """{grid id: [(date, burn day)]} from the AppEEARS survey CSVs; refuses a file whose sha256 differs."""
    files = {}
    for folder in sorted(Path(appeears).glob("survey_burn_p*")):
        if not folder.is_dir():
            continue
        sums = json.loads((folder / "SHA256.json").read_text(encoding="utf-8"))
        for name, want in sums.items():
            path = folder / name
            if hashlib.sha256(path.read_bytes()).hexdigest() != want:
                sys.exit(f"{path}: sha256 differs from SHA256.json")
            if fr.is_sample(path):
                files[f"{folder.name}/{name}"] = path
    if not files:
        sys.exit(f"no survey_burn_p*/ CSVs in {appeears}: run scripts\\fetch_recovery.py survey first")
    return fr.column(files, "Burn_Date")


def tile_of(item_id):
    m = re.search(r"\.h(\d\d)v(\d\d)\.", item_id)
    return int(m.group(1)), int(m.group(2))


def half(where):
    """250 m (h, v, row, col) -> the 500 m pixel holding it (MCD64A1: 2400 x 2400 per tile)."""
    return {i: (h, v, r // 2, c // 2) for i, (h, v, r, c) in where.items()}


def read_items(idx, where, bands, cache, read, threads=16):
    """{date: {band: {point: raw}}} for the points `where` = {id: (h, v, row, col)} over STAC items
    idx = {(h, v): [(date, item)]}; bands(date) -> asset names (empty = skip). read(href, cells) -> {(r, c): raw}.
    One JSON per item in `cache`, named with a digest of the points, so a re-run reads only what is missing."""
    cache.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(json.dumps(sorted(where.items())).encode()).hexdigest()[:8]
    by_tile = defaultdict(dict)
    for i, (h, v, r, c) in where.items():
        by_tile[(h, v)][i] = (r, c)
    jobs = [(d, it, by_tile[t]) for t, lst in sorted(idx.items()) if t in by_tile for d, it in lst if bands(d)]

    def job(j):
        d, it, cells = j
        f = cache / f"{it.id}_{digest}.json"
        if f.exists():
            return d, json.loads(f.read_text(encoding="utf-8"))
        out = {}
        for b in bands(d):
            got = read(it.assets[b].href, sorted(set(cells.values())))
            out[b] = {i: got.get(rc) for i, rc in cells.items()}
        tmp = f.with_suffix(".part")
        tmp.write_text(json.dumps(out), encoding="utf-8")
        tmp.replace(f)
        return d, out

    merged = defaultdict(lambda: defaultdict(dict))
    with ThreadPoolExecutor(threads) as pool:
        for k, (d, out) in enumerate(pool.map(job, jobs), start=1):
            for b, vals in out.items():
                merged[d][b].update(vals)
            if k % 25 == 0 or k == len(jobs):
                print(f"{time.strftime('%H:%M:%S')} {cache.name}: {k}/{len(jobs)} items", flush=True)
    return merged


def site_info(ids, pts, candidates, lc_at, dem_at, fire_hist, threads=16):
    """{id: {"lc": CCI code, "elev": m or None, "fire": burned in the history window}} (fire only for candidates)."""
    def one(i):
        lat, lon = pts[i][:2]
        z = dem_at(lat, lon)
        return i, {"lc": lc_at(lat, lon), "elev": z if z is not None and z > -1000 else None,
                   "fire": bool(fire_hist.get(i)) if i in candidates else None}
    with ThreadPoolExecutor(threads) as pool:
        return dict(pool.map(one, ids))


def fired(merged):
    """{point: True} where any MCD64A1 Burn_Date in the history is a burn day (> 0)."""
    out = {}
    for bands in merged.values():
        for i, v in bands.get("Burn_Date", {}).items():
            if v is not None and v > 0:
                out[i] = True
    return out


def write_points(path, pts, burn_pts, ctrl, site):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["point_id", "role", "lat", "lon", "landcover_before", "landcover_now"])
        for role, ids in (("burn", burn_pts), ("control", ctrl)):
            for i in ids:
                w.writerow([i, role, pts[i][0], pts[i][1], CCI.get(site[i]["lc"], "other"), ""])


def write_vi(path, merged, ids):
    """AppEEARS-shaped point sample: ID, Date, MOD13Q1_061__<band> raw integers; a row per point and composite
    that has an NDVI or a reliability value (off-tile points get no row)."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["ID", "Date", *COL.values()])
        w.writeheader()
        n = 0
        for i in ids:
            for d in sorted(merged):
                row = {COL[b]: v[i] for b, v in merged[d].items() if v.get(i) is not None}
                if COL[VI[0]] in row or COL[VI[2]] in row:
                    w.writerow({"ID": i, "Date": d.isoformat(), **row})
                    n += 1
    return n


# ---- Planetary Computer ---------------------------------------------------------------------------------------
def modis_index(cat, collection, prefix, ranges):
    idx = defaultdict(list)
    for dt in ranges:
        for it in cat.search(collections=[collection], bbox=list(fr.BBOX), datetime=dt).items():
            if it.id.startswith(prefix):        # modis-13Q1-061 also holds Aqua's MYD13Q1
                idx[tile_of(it.id)].append((date.fromisoformat(it.properties["start_datetime"][:10]), it))
    return idx


def geo_reader(items, asset):
    """lat, lon -> raw value of the pixel holding the point in a geographic COG (NASADEM), None off every item."""
    from fetch_veg2 import header, values

    def at(lat, lon):
        for it in items:
            w, s, e, n = it.bbox
            if w <= lon < e and s <= lat < n:
                href = it.assets[asset].href
                i = header(href)
                rc = (int((i["tie"][1] - lat) // i["scale"][1]), int((lon - i["tie"][0]) // i["scale"][0]))
                return values(href, [rc]).get(rc)
        return None
    return at


def main(work=None, appeears=None, db_path=None):
    import pystac_client
    from fetch_veg2 import cci, lc_items, values
    from fetch_veg_pc import STAC, sinusoidal

    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteppeShield/recovery"
    work = Path(work or base / f"{BURN['burn_id']}_pc")
    appeears = Path(appeears or base / BURN["burn_id"])
    work.mkdir(parents=True, exist_ok=True)
    fire = date.fromisoformat(BURN["fire_date"])
    pts = fr.grid()
    burned = fr.burned_points(survey(appeears), fire)
    est, ref = fr.area_ha(len(burned)), BURN["reference_area_ha"]
    print(f"grid {len(pts)}, burned grid points {len(burned)}, area ≈ {est:.0f} ha (reference {ref} ha)", flush=True)
    if not (1 - fr.AREA_TOL) * ref <= est <= (1 + fr.AREA_TOL) * ref:
        print(f"STOP: area {est:.0f} ha outside ±{fr.AREA_TOL:.0%} of {ref} ha — needs the owner's decision")
        sys.exit(2)
    rnd = random.Random(fr.SEED)
    core, burn_pts, candidates = fr.sample_burn(burned, pts, rnd)
    site_ids = sorted(set(burn_pts) | candidates)
    where = {i: sinusoidal(*pts[i][:2]) for i in site_ids}
    cat = pystac_client.Client.open(STAC)

    site_file = work / "site.json"
    if site_file.exists():
        site = json.loads(site_file.read_text(encoding="utf-8"))
    else:
        fidx = modis_index(cat, "modis-64A1-061", "MCD64A1.", [f"{fire.year - 10}-01-01/{fire.year}-12-31"])
        hist = fired(read_items(fidx, half({i: where[i] for i in candidates}), lambda d: ("Burn_Date",),
                                work / "pc", values))
        lc = lc_items(cat)
        dem = geo_reader(list(cat.search(collections=["nasadem"], bbox=list(fr.BBOX)).items()), "elevation")
        site = site_info(site_ids, pts, candidates, lambda la, lo: cci(lc, fire.year - 1, la, lo), dem, hist)
        site_file.write_text(json.dumps(site, indent=0), encoding="utf-8")
    lc_first = {i: s["lc"] for i, s in site.items() if s["lc"] is not None}
    elev = {i: s["elev"] for i, s in site.items() if s["elev"] is not None}
    recent = {i for i, s in site.items() if s["fire"]}
    dominant, burn_elev, ctrl = fr.choose_controls(burn_pts, candidates, lc_first, elev, recent, rnd, classes=CCI)
    if dominant is None:
        print("STOP: no interior burn points with land cover and elevation — needs the owner's decision")
        sys.exit(2)
    print(f"interior burn points {len(core)} (using {len(burn_pts)}), dominant CCI class {dominant}, "
          f"burn elevation {burn_elev} m, ring candidates {len(candidates)}, burned in 10 years {len(recent)}, "
          f"controls {len(ctrl)}", flush=True)
    if len(ctrl) < 20 or len(burn_pts) < 20:
        print("STOP: fewer than 20 burn or control points — needs the owner's decision")
        sys.exit(2)
    write_points(work / "points.csv", pts, burn_pts, ctrl, site)

    ids = burn_pts + ctrl
    vidx = modis_index(cat, "modis-13Q1-061", "MOD13Q1.",
                       [f"{y}-{VI_MONTHS[0]:02d}-01/{y}-{VI_MONTHS[1]:02d}-31" for y in VI_YEARS])
    nbr_years = (fire.year - 1, fire.year)
    merged = read_items(vidx, {i: where[i] for i in ids},
                        lambda d: VI + (NBR if d.year in nbr_years and 6 <= d.month <= 8 else ()), work / "pc", values)
    out_dir = work / "vegetation_index"
    out_dir.mkdir(exist_ok=True)
    rows = write_vi(out_dir / "semey-pc-MOD13Q1-061.csv", merged, ids)
    print(f"vegetation_index: {rows} rows, {len(merged)} composites", flush=True)

    from harmony import db, ingest, recovery
    from harmony.paths import user_db_path
    conn = db.connect(db_path or user_db_path())
    out = ingest.ingest_recovery(conn, {**BURN, "area_ha": est}, work / "points.csv",
                                 sorted(out_dir.glob("*.csv")))
    recovery.run(conn, BURN["burn_id"])
    conn.close()
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("work_dir", nargs="?")
    ap.add_argument("--appeears", help="fetch_recovery.py work dir with survey_burn_p*/")
    ap.add_argument("--db", help="database (default: the user's DB, as fetch_recovery.py)")
    a = ap.parse_args()
    main(a.work_dir, a.appeears, a.db)
