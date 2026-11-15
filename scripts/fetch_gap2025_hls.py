"""Semey 2025 season from HLS v2.0 (Sentinel-2 S30 + Landsat L30) — docs/gap2025_plan.md, fixed before the data.

  python -X utf8 scripts/fetch_gap2025_hls.py <db_copy> [work_dir]

Reads the points and MOD13Q1 rows of the Semey burn from <db_copy> (a COPY: rows are added to it), reads HLS on
Microsoft Planetary Computer for the MODIS 250 m pixel of every point, builds 16-day max-NDVI composites, fits
HLS -> MODIS on control points in 2022/2024/2026, checks the fit on 2025 May-June, and — only when the plan's
threshold holds — writes product MOD13Q1.061+HLS.2.0 (MODIS rows + calibrated HLS rows for the 2025 periods
missing from MOD13Q1) and recomputes statuses with recovery.run. Writes gap2025_summary.json into work_dir.
Pure Python + numpy + tifffile (rasterio is blocked by Windows application control). Cache: one JSON per HLS item.
"""
import functools
import io
import json
import math
import os
import statistics
import sys
import threading
import time
import zlib
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
for p in (REPO / "scripts", REPO / "ml/veg", REPO / "src"):
    sys.path.insert(0, str(p))

BURN_ID = "semey_ormany_2023"
PRODUCT, MODIS = "MOD13Q1.061+HLS.2.0", "MOD13Q1.061"
CAL_YEARS, GAP_YEAR = (2022, 2024, 2026), 2025
SEASON = (5, 9)                                   # May..September, as recovery.SEASON_MONTHS
NIR = {"S30": "B8A", "L30": "B05"}
CLEAN_SHARE, FILL, SCALE = 0.8, -9999, 1e-4
# plan threshold
MIN_PAIRS, MIN_R2, MAX_SD, SLOPE, MIN_HOLD, MAX_HOLD_BIAS = 200, 0.75, 0.05, (0.7, 1.3), 30, 0.025

# ---- geometry (pure) ------------------------------------------------------------------------------------------
A_WGS, F_WGS, K0 = 6378137.0, 1 / 298.257223563, 0.9996
E2 = F_WGS * (2 - F_WGS)
EP2 = E2 / (1 - E2)


def _arc(phi):
    """Meridian arc length from the equator (WGS84)."""
    e4, e6 = E2 * E2, E2 ** 3
    return A_WGS * ((1 - E2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi - (3 * E2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024)
                    * math.sin(2 * phi) + (15 * e4 / 256 + 45 * e6 / 1024) * math.sin(4 * phi)
                    - (35 * e6 / 3072) * math.sin(6 * phi))


def utm_forward(lat, lon, zone):
    """WGS84 lat/lon -> UTM easting, northing (northern hemisphere), Snyder 1987 series."""
    phi, lam0 = math.radians(lat), math.radians(zone * 6 - 183)
    n = A_WGS / math.sqrt(1 - E2 * math.sin(phi) ** 2)
    t, c = math.tan(phi) ** 2, EP2 * math.cos(phi) ** 2
    a = math.cos(phi) * (math.radians(lon) - lam0)
    x = K0 * n * (a + (1 - t + c) * a ** 3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * EP2) * a ** 5 / 120)
    y = K0 * (_arc(phi) + n * math.tan(phi) * (a * a / 2 + (5 - t + 9 * c + 4 * c * c) * a ** 4 / 24
                                               + (61 - 58 * t + t * t + 600 * c - 330 * EP2) * a ** 6 / 720))
    return x + 500000.0, y


def utm_inverse(e, n_, zone):
    """UTM (northern hemisphere) -> WGS84 lat, lon."""
    mu = n_ / K0 / (A_WGS * (1 - E2 / 4 - 3 * E2 ** 2 / 64 - 5 * E2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - E2)) / (1 + math.sqrt(1 - E2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32)
            * math.sin(4 * mu) + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    c1, t1 = EP2 * math.cos(phi1) ** 2, math.tan(phi1) ** 2
    n1 = A_WGS / math.sqrt(1 - E2 * math.sin(phi1) ** 2)
    r1 = A_WGS * (1 - E2) / (1 - E2 * math.sin(phi1) ** 2) ** 1.5
    d = (e - 500000.0) / (n1 * K0)
    lat = phi1 - (n1 * math.tan(phi1) / r1) * (d * d / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 * c1 - 9 * EP2) * d ** 4 / 24
                                               + (61 + 90 * t1 + 298 * c1 + 45 * t1 * t1 - 252 * EP2 - 3 * c1 * c1)
                                               * d ** 6 / 720)
    lon = (d - (1 + 2 * t1 + c1) * d ** 3 / 6 + (5 - 2 * c1 + 28 * t1 - 3 * c1 * c1 + 8 * EP2 + 24 * t1 * t1)
           * d ** 5 / 120) / math.cos(phi1)
    return math.degrees(lat), zone * 6 - 183 + math.degrees(lon)


@functools.lru_cache(maxsize=None)
def footprint(lat, lon, zone, tie, res=30.0, half=20):
    """HLS (row, col) whose pixel centres fall in the MOD13Q1 pixel holding (lat, lon); tie = UL corner (x, y).
    The window is wide: the sinusoidal pixel is sheared ~14 HLS columns at 80° E and the point need not be central."""
    from fetch_veg_pc import sinusoidal
    target = sinusoidal(lat, lon)
    x, y = utm_forward(lat, lon, zone)
    r0, c0 = int((tie[1] - y) // res), int((x - tie[0]) // res)
    out = []
    for r in range(r0 - half, r0 + half + 1):
        for c in range(c0 - half, c0 + half + 1):
            if sinusoidal(*utm_inverse(tie[0] + (c + 0.5) * res, tie[1] - (r + 0.5) * res, zone)) == target:
                out.append((r, c))
    return tuple(out)


# ---- COG reading ----------------------------------------------------------------------------------------------
def decode(raw, dtype, th, tw, predictor):
    """Deflate tile -> array; predictor 2 = horizontal differencing (undone with a wrapping cumulative sum)."""
    arr = np.frombuffer(zlib.decompress(raw), dtype=dtype).reshape(th, tw)
    if predictor == 2:
        return np.cumsum(arr, axis=1, dtype=arr.dtype)
    if predictor != 1:
        raise ValueError(f"predictor {predictor} not supported")
    return arr


_head, _lock, _blocks = {}, threading.Lock(), OrderedDict()


def header(href):
    import tifffile
    from fetch_veg_pc import Ranged
    with _lock:
        if href in _head:
            return _head[href]
    with tifffile.TiffFile(io.BufferedReader(Ranged(href), 1 << 16)) as tf:
        p = tf.pages[0]
        if p.compression != 8 or p.predictor not in (1, 2) or p.samplesperpixel != 1:
            raise ValueError(f"{href}: compression {p.compression} predictor {p.predictor} not supported")
        info = {"tw": p.tilewidth, "th": p.tilelength, "w": p.imagewidth, "h": p.imagelength, "dtype": p.dtype,
                "pred": int(p.predictor), "offs": p.dataoffsets, "counts": p.databytecounts,
                "tie": tuple(p.tags["ModelTiepointTag"].value[3:5]),
                "res": float(p.tags["ModelPixelScaleTag"].value[0])}
    with _lock:
        _head[href] = info
    return info


def values(href, cells):
    """{(row, col): raw} for cells inside the image, one range request per tile."""
    from fetch_veg_pc import get
    i = header(href)
    per_row = (i["w"] + i["tw"] - 1) // i["tw"]
    by_tile = defaultdict(list)
    for r, c in cells:
        if 0 <= r < i["h"] and 0 <= c < i["w"]:
            by_tile[(r // i["th"]) * per_row + c // i["tw"]].append((r, c))
    out = {}
    for t, rcs in by_tile.items():
        raw = get(href, {"Range": f"bytes={i['offs'][t]}-{i['offs'][t] + i['counts'][t] - 1}"})
        blk = decode(raw, i["dtype"], i["th"], i["tw"], i["pred"])
        for r, c in rcs:
            out[(r, c)] = int(blk[r % i["th"], c % i["tw"]])
    return out


# ---- per footprint, per period (pure) -------------------------------------------------------------------------
def fmask_clean(v):
    """HLS v2 Fmask: bits 1 cloud, 2 adjacent, 3 shadow, 4 snow/ice all 0; aerosol (bits 6-7) not high."""
    return v is not None and not (v & 0b11110) and (v >> 6) & 3 != 3


def footprint_vi(fmask, red, nir, blue):
    """Lists over the footprint pixels (raw HLS ints). -> (ndvi, evi) from mean reflectances of clean pixels,
    or None when clean pixels are < 80 % of the footprint."""
    clean = [i for i, f in enumerate(fmask) if fmask_clean(f)
             and all(b[i] is not None and 0 <= b[i] <= 10000 for b in (red, nir, blue))]
    if not fmask or len(clean) < CLEAN_SHARE * len(fmask):
        return None
    r, n, b = (statistics.fmean(x[i] for i in clean) * SCALE for x in (red, nir, blue))
    if n + r <= 0:
        return None
    den = n + 6 * r - 7.5 * b + 1
    return (n - r) / (n + r), (2.5 * (n - r) / den if den > 0 else None)


def period_start(d):
    """Start of the MOD13Q1 16-day period holding d (DOY 1 + 16k)."""
    doy = d.timetuple().tm_yday
    return date(d.year, 1, 1) + timedelta(days=16 * ((doy - 1) // 16))


def composites(obs):
    """obs: [(date, (ndvi, evi))] of one point -> {period start: (ndvi, evi)} of the max-NDVI clean observation."""
    out = {}
    for d, v in obs:
        if v is None:
            continue
        k = period_start(d)
        if k not in out or v[0] > out[k][0]:
            out[k] = v
    return out


def fit(pairs):
    """OLS y = a + b x over [(x, y)] -> {a, b, r2, sd, n} (sd = sample st. dev. of residuals)."""
    n = len(pairs)
    if n < 3:
        return {"n": n, "a": None, "b": None, "r2": None, "sd": None}
    mx, my = statistics.fmean(x for x, _ in pairs), statistics.fmean(y for _, y in pairs)
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    b = sum((x - mx) * (y - my) for x, y in pairs) / sxx
    a = my - b * mx
    res = [y - a - b * x for x, y in pairs]
    syy = sum((y - my) ** 2 for _, y in pairs)
    return {"n": n, "a": a, "b": b, "r2": 1 - sum(e * e for e in res) / syy if syy else None,
            "sd": statistics.stdev(res)}


def holdout(cal, pairs):
    res = [y - cal["a"] - cal["b"] * x for x, y in pairs]
    return {"n": len(res), "median": statistics.median(res) if res else None,
            "sd": statistics.stdev(res) if len(res) > 1 else None}


def gate(cal, hold_ctrl, hold_burn):
    """Plan threshold -> list of failed conditions (empty = 2025 may be used)."""
    if cal["b"] is None:
        return ["fewer than 3 calibration pairs"]
    bad = []
    if cal["n"] < MIN_PAIRS:
        bad.append(f"N {cal['n']} < {MIN_PAIRS}")
    if cal["r2"] is None or cal["r2"] < MIN_R2:
        bad.append(f"R2 {cal['r2']} < {MIN_R2}")
    if cal["sd"] > MAX_SD:
        bad.append(f"residual SD {cal['sd']:.4f} > {MAX_SD}")
    if not SLOPE[0] <= cal["b"] <= SLOPE[1]:
        bad.append(f"slope {cal['b']:.3f} outside {SLOPE}")
    for name, h in (("control", hold_ctrl), ("burn", hold_burn)):
        if h["n"] < MIN_HOLD:
            bad.append(f"hold-out {name}: {h['n']} pairs < {MIN_HOLD}")
        elif abs(h["median"]) > MAX_HOLD_BIAS:
            bad.append(f"hold-out {name}: |median residual| {abs(h['median']):.4f} > {MAX_HOLD_BIAS}")
    return bad


def in_season(d):
    return SEASON[0] <= d.month <= SEASON[1]


def calibration_pairs(hls, modis, ids, years, vi):
    """hls {point: {period: (ndvi, evi)}}, modis {point: {date: (ndvi, evi, reliability)}} -> [(hls, modis)]."""
    k = 0 if vi == "ndvi" else 1
    out = []
    for p in ids:
        for d, (nd, ev, rel) in modis.get(p, {}).items():
            m = nd if vi == "ndvi" else ev
            h = hls.get(p, {}).get(d)
            if d.year in years and in_season(d) and rel in (0, 1) and m is not None and h and h[k] is not None:
                out.append((h[k], m))
    return out


def gap_rows(hls, modis, ids, cals):
    """Rows (point, date, ndvi, evi, reliability) for 2025 May-Sep periods with no MODIS row of the point.
    cals: {"ndvi": cal or None, "evi": cal or None}; an index without a passed calibration stays None."""
    rows = []
    for p in ids:
        have = set(modis.get(p, {}))
        for d in sorted(hls.get(p, {})):
            if d.year != GAP_YEAR or not in_season(d) or d in have:
                continue
            nd, ev = hls[p][d]
            vals = [cals[v]["a"] + cals[v]["b"] * x if cals.get(v) and x is not None else None
                    for v, x in (("ndvi", nd), ("evi", ev))]
            rows.append((p, d, vals[0], vals[1], 0 if vals[0] is not None or vals[1] is not None else 3))
    return rows


# ---- Planetary Computer ---------------------------------------------------------------------------------------
def hls_items(cat, bbox, years):
    out = []
    for coll in ("hls2-s30", "hls2-l30"):
        for y in years:
            out += list(cat.search(collections=[coll], bbox=bbox,
                                   datetime=f"{y}-{SEASON[0]:02d}-01/{y}-{SEASON[1]:02d}-30").items())
    return out


def read_item(it, pts, cache):
    """{point: [ndvi, evi] or None} for points whose footprint lies on this item. Fmask first, bands only where
    a footprint is clean enough. One JSON per item in cache."""
    f = cache / f"{it.id}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    sensor, tile = it.id.split(".")[1], it.id.split(".")[2]
    zone = int(tile[1:3])
    hm = header(it.assets["Fmask"].href)
    fps = {}
    for p, (lat, lon) in pts.items():
        fp = footprint(lat, lon, zone, hm["tie"], hm["res"])
        if fp and all(0 <= r < hm["h"] and 0 <= c < hm["w"] for r, c in fp):
            fps[p] = fp
    out = {}
    if fps:
        fm = values(it.assets["Fmask"].href, sorted({rc for fp in fps.values() for rc in fp}))
        good = {p: fp for p, fp in fps.items() if sum(fmask_clean(fm.get(rc)) for rc in fp) >= CLEAN_SHARE * len(fp)}
        cells = sorted({rc for fp in good.values() for rc in fp})
        bands = {b: values(it.assets[a].href, cells) if cells else {}
                 for b, a in (("red", "B04"), ("nir", NIR[sensor]), ("blue", "B02"))}
        for p, fp in fps.items():
            v = footprint_vi([fm.get(rc) for rc in fp], *([bands[b].get(rc) for rc in fp] for b in
                                                           ("red", "nir", "blue"))) if p in good else None
            out[p] = list(v) if v else None
    tmp = f.with_suffix(".part")
    tmp.write_text(json.dumps(out), encoding="utf-8")
    tmp.replace(f)
    return out


def main(db_copy, work=None):
    import pystac_client
    from fetch_veg_pc import STAC
    from harmony import db, recovery
    work = Path(work or Path(db_copy).parent / "gap2025")
    cache = work / "hls"
    cache.mkdir(parents=True, exist_ok=True)
    conn = db.connect(db_copy)
    rows = conn.execute("SELECT point_id, role, lat, lon FROM recovery_point WHERE burn_id=?", (BURN_ID,)).fetchall()
    role = {r["point_id"]: r["role"] for r in rows}
    ctrl = sorted(p for p, r in role.items() if r == "control")
    burn = sorted(p for p, r in role.items() if r == "burn")
    pts = {r["point_id"]: (r["lat"], r["lon"]) for r in rows}
    modis = defaultdict(dict)
    for r in conn.execute("SELECT point_id, obs_date, ndvi, evi, reliability FROM recovery_obs "
                          "WHERE burn_id=? AND product=?", (BURN_ID, MODIS)):
        modis[r["point_id"]][date.fromisoformat(r["obs_date"])] = (r["ndvi"], r["evi"], r["reliability"])

    lats, lons = [v[0] for v in pts.values()], [v[1] for v in pts.values()]
    bbox = [min(lons) - 0.01, min(lats) - 0.01, max(lons) + 0.01, max(lats) + 0.01]
    cat = pystac_client.Client.open(STAC)
    items = hls_items(cat, bbox, CAL_YEARS + (GAP_YEAR,))
    print(f"HLS items: {len(items)}", flush=True)
    obs = defaultdict(list)                       # point -> [(date, (ndvi, evi))]

    def job(it):
        year = it.datetime.year
        sub = {p: pts[p] for p in (ctrl + burn if year == GAP_YEAR else ctrl)}
        return it, read_item(it, sub, cache)

    with ThreadPoolExecutor(12) as pool:
        for k, (it, got) in enumerate(pool.map(job, items), start=1):
            d = it.datetime.date()
            for p, v in got.items():
                obs[p].append((d, tuple(v) if v else None))
            if k % 25 == 0 or k == len(items):
                print(f"{time.strftime('%H:%M:%S')} items {k}/{len(items)}", flush=True)
    hls = {p: composites(o) for p, o in obs.items()}

    summary = {"plan": "docs/gap2025_plan.md", "items": len(items), "calibration": {}, "used": {}}
    cals = {}
    for vi in ("ndvi", "evi"):
        cal = fit(calibration_pairs(hls, modis, ctrl, CAL_YEARS, vi))
        hc = holdout(cal, calibration_pairs(hls, modis, ctrl, (GAP_YEAR,), vi)) if cal["b"] is not None else {"n": 0}
        hb = holdout(cal, calibration_pairs(hls, modis, burn, (GAP_YEAR,), vi)) if cal["b"] is not None else {"n": 0}
        bad = gate(cal, hc, hb)
        summary["calibration"][vi] = {**cal, "holdout_control": hc, "holdout_burn": hb, "failed": bad}
        summary["used"][vi] = not bad
        cals[vi] = cal if not bad else None
        print(vi, json.dumps(summary["calibration"][vi]), flush=True)

    def statuses():
        return {(r["unit"], r["vi"]): (r["status"], json.loads(r["flags"]).get("source_sensitive"))
                for r in conn.execute("SELECT unit, vi, status, flags FROM recovery_result WHERE burn_id=? "
                                      "AND product=?", (BURN_ID, MODIS))}

    before = statuses()
    gap = gap_rows(hls, modis, burn + ctrl, cals) if any(cals.values()) else []
    summary["gap_rows"] = len(gap)
    summary["gap_rows_clean"] = sum(1 for g in gap if g[4] == 0)
    if gap:
        with conn:
            conn.execute("DELETE FROM recovery_obs WHERE burn_id=? AND product=?", (BURN_ID, PRODUCT))
            conn.execute("INSERT INTO recovery_obs SELECT burn_id, point_id, ?, obs_date, ndvi, evi, reliability "
                         "FROM recovery_obs WHERE burn_id=? AND product=?", (PRODUCT, BURN_ID, MODIS))
            conn.executemany("INSERT INTO recovery_obs VALUES(?,?,?,?,?,?,?)",
                             [(BURN_ID, p, PRODUCT, d.isoformat(), nd, ev, rel) for p, d, nd, ev, rel in gap])
        recovery.run(conn, BURN_ID)
        after = {(r["unit"], r["vi"]): (r["status"], json.loads(r["flags"]).get("source_sensitive"))
                 for r in conn.execute("SELECT unit, vi, status, flags FROM recovery_result WHERE burn_id=? "
                                       "AND product=?", (BURN_ID, PRODUCT))}
        summary["flips"] = sorted([u, v, before[(u, v)][0], s] for (u, v), (s, _) in after.items()
                                  if before.get((u, v), (None,))[0] != s)
        summary["source_sensitive"] = sum(1 for _, f in after.values() if f)
        summary["status_counts"] = {
            name: {vi: dict(sorted(_count(t, vi).items()))
                   for vi in ("ndvi", "evi")} for name, t in (("modis", before), ("modis_hls", after))}
        summary["area"] = {vi: {"modis": before.get(("area", vi)), "modis_hls": after.get(("area", vi))}
                           for vi in ("ndvi", "evi")}
    conn.close()
    (work / "gap2025_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str),
                                               encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "flips"}, ensure_ascii=False, default=str))


def _count(table, vi):
    out = defaultdict(int)
    for (u, v), (s, _) in table.items():
        if v == vi and u != "area":
            out[s] += 1
    return out


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
