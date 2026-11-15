"""Map context layers for Kazakhstan -> data/basemap/ (settlements, rivers, lakes, forest).

    python scripts/build_basemap.py vector <ne_dir>    # -> data/basemap/vector_v1.json
    python scripts/build_basemap.py forest <ne_dir>    # -> data/basemap/forest_v1.png + forest_v1.json

<ne_dir> holds Natural Earth 5.1.2 GeoJSON (public domain), from
https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/<name>.geojson :
ne_10m_populated_places, ne_10m_rivers_lake_centerlines, ne_10m_lakes, ne_10m_admin_0_countries.

Forest: ESA WorldCover 10 m 2021 v200 (CC-BY 4.0) read from Microsoft Planetary Computer (collection
esa-worldcover, COG overview level 4 = 2250 px per 3° tile, ~150 m), class 10 "Tree cover". Share of tree pixels
per 2 x 2 scene km cell, inside the Kazakhstan polygon of Natural Earth admin-0, written as a green PNG whose
alpha grows with the share. Already in the map projection (sphere CEA lat 50, scene km, harmony.app.project).
Dev only: numpy, tifffile, pystac_client, planetary_computer, PySide6 (QImage draws the mask and writes the PNG).
"""
import io
import json
import math
import sys
import zlib
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "data" / "basemap"
R_KM, C50 = 6371.0088, math.cos(math.radians(50))   # harmony.app.project
BOX = (45.0, 39.0, 89.0, 57.0)                       # rivers and lakes kept inside (lon/lat), a margin round Kazakhstan
NE = "Natural Earth 5.1.2 (public domain), naturalearthdata.com"
# Natural Earth 5.1.2 still carries the old Russian names of two cities (renamed 2022 and 1993 in Russian usage)
RENAME = {"Нур-Султан": "Астана", "Алма-Ата": "Алматы", "Капчагай": "Конаев"}   # Konaev: renamed 2022
# Tier 0 = the three cities of republican significance and the centres of the 17 oblasts after the 2022 reform
# (Abai: Semey, Zhetisu: Taldykorgan, Ulytau: Zhezkazgan, Almaty oblast moved to Konaev). Natural Earth's
# "Admin-1 capital" flag is older (it still marks Torghay), so it is not used.
CENTRES = {"Астана", "Алматы", "Шымкент", "Семей", "Кокшетау", "Актобе", "Конаев", "Атырау", "Усть-Каменогорск",
           "Тараз", "Талдыкорган", "Уральск", "Караганда", "Костанай", "Кызылорда", "Актау", "Павлодар",
           "Петропавловск", "Туркестан", "Жезказган"}
PX_KM = 2.0
TREE = 10                                            # WorldCover class "Tree cover"


def project(lon, lat):
    return R_KM * C50 * math.radians(lon), -R_KM * math.sin(math.radians(lat)) / C50


def load(ne_dir, name):
    return json.loads((Path(ne_dir) / f"{name}.geojson").read_text(encoding="utf-8"))["features"]


def lines_of(geom):
    t, c = geom["type"], geom["coordinates"]
    return [c] if t in ("LineString",) else c if t in ("MultiLineString", "Polygon") else [r for p in c for r in p]


def inside(lon, lat):
    return BOX[0] <= lon <= BOX[2] and BOX[1] <= lat <= BOX[3]


def thin(line, km=1.0):
    """Drop vertices closer than km (scene) to the last kept one; keep both ends; round to 1e-3 degrees."""
    out = [line[0]]
    for p in line[1:-1]:
        a, b = project(*out[-1]), project(*p)
        if math.hypot(a[0] - b[0], a[1] - b[1]) >= km:
            out.append(p)
    out.append(line[-1])
    return [[round(lon, 3), round(lat, 3)] for lon, lat in out]


def clip(line):
    """Runs of the line inside BOX (a run of 2+ vertices each)."""
    runs, cur = [], []
    for p in line:
        if inside(*p[:2]):
            cur.append(p[:2])
        else:
            if len(cur) > 1:
                runs.append(cur)
            cur = []
    if len(cur) > 1:
        runs.append(cur)
    return runs


def vector(ne_dir):
    towns = []
    for f in load(ne_dir, "ne_10m_populated_places"):
        p = f["properties"]
        if p["ADM0_A3"] != "KAZ":
            continue
        name = RENAME.get(p["NAME_RU"], p["NAME_RU"])
        tier = 0 if name in CENTRES else 1 if p["POP_MAX"] >= 50000 else 2
        towns.append({"name": name, "lon": round(p["LONGITUDE"], 4),
                      "lat": round(p["LATITUDE"], 4), "pop_max": p["POP_MAX"], "tier": tier})
    towns.sort(key=lambda t: (t["tier"], -t["pop_max"]))
    missing = CENTRES - {t["name"] for t in towns}
    assert not missing, missing
    rivers = []
    for f in load(ne_dir, "ne_10m_rivers_lake_centerlines"):
        for ln in lines_of(f["geometry"]):
            rivers += [thin(r) for r in clip(ln)]
    lakes = []
    for f in load(ne_dir, "ne_10m_lakes"):
        p = f["properties"]
        rings = lines_of(f["geometry"])
        if not any(inside(*q[:2]) for r in rings for q in r):
            continue
        rings = [r for r in (thin(r) for r in rings if len(r) > 3) if len(r) > 3]
        if not rings:                                # too small to keep a ring after thinning
            continue
        lakes.append({"name": p.get("name_ru") or p.get("name") or "", "scalerank": p["scalerank"],
                      "rings": rings})
    meta = {"schema": "harmony_basemap_vector_v1", "source": NE, "license": "public domain",
            "built": date.today().isoformat(), "box_lonlat": BOX,
            "renamed": RENAME, "thin_km": 1.0,
            "towns": towns, "rivers": rivers, "lakes": lakes}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "vector_v1.json"
    path.write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{path}: towns {len(towns)}, river runs {len(rivers)}, lakes {len(lakes)}, {path.stat().st_size} B")


def kz_rings(ne_dir):
    f = next(f for f in load(ne_dir, "ne_10m_admin_0_countries") if f["properties"]["ADM0_A3"] == "KAZ")
    return lines_of(f["geometry"])


def forest(ne_dir):
    import numpy as np
    import pystac_client
    import tifffile
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF
    sys.path.insert(0, str(REPO / "ml" / "veg"))
    from fetch_veg_pc import STAC, Ranged, get  # noqa: E402  (Planetary Computer signing, retries)

    rings = kz_rings(ne_dir)
    lons = [p[0] for r in rings for p in r]
    lats = [p[1] for r in rings for p in r]
    w, s, e, n = min(lons), min(lats), max(lons), max(lats)
    x0, y0 = project(w, n)[0], project(w, n)[1]
    x1, y1 = project(e, s)
    W, H = math.ceil((x1 - x0) / PX_KM), math.ceil((y1 - y0) / PX_KM)
    mask = QImage(W, H, QImage.Format_Grayscale8)
    mask.fill(0)
    qp = QPainter(mask)
    qp.setPen(Qt.NoPen)
    qp.setBrush(QColor(255, 255, 255))
    for r in rings:
        qp.drawPolygon(QPolygonF([QPointF((project(*q[:2])[0] - x0) / PX_KM, (project(*q[:2])[1] - y0) / PX_KM)
                                  for q in r]))
    qp.end()
    m = np.frombuffer(mask.constBits(), np.uint8).reshape(H, mask.bytesPerLine())[:, :W] > 127
    tree = np.zeros(W * H, np.int64)
    total = np.zeros(W * H, np.int64)
    cat = pystac_client.Client.open(STAC)
    items = list(cat.search(collections=["esa-worldcover"], bbox=[w, s, e, n],
                            datetime="2021-01-01/2021-12-31").items())
    used = 0
    for it in items:
        tw, ts, te, tn = it.bbox
        cols = slice(max(0, int((project(tw, 0)[0] - x0) // PX_KM)), int((project(te, 0)[0] - x0) // PX_KM) + 1)
        rows = slice(max(0, int((project(0, tn)[1] - y0) // PX_KM)), int((project(0, ts)[1] - y0) // PX_KM) + 1)
        if not m[rows, cols].any():
            continue
        href = it.assets["map"].href
        with tifffile.TiffFile(io.BufferedReader(Ranged(href), 1 << 16)) as tf:
            p = tf.pages[4]
            assert p.compression == 8 and p.predictor == 1 and p.dtype == np.uint8, href
            size, tl, offs, cnts = p.imagewidth, p.tilewidth, p.dataoffsets, p.databytecounts
        across = math.ceil(size / tl)
        img = np.zeros((across * tl, across * tl), np.uint8)
        for k, (o, c) in enumerate(zip(offs, cnts)):
            r_, c_ = divmod(k, across)
            img[r_ * tl:(r_ + 1) * tl, c_ * tl:(c_ + 1) * tl] = np.frombuffer(
                zlib.decompress(get(href, {"Range": f"bytes={o}-{o + c - 1}"})), np.uint8).reshape(tl, tl)
        img = img[:size, :size]
        step = (te - tw) / size
        lon = tw + (np.arange(size) + 0.5) * step
        lat = tn - (np.arange(size) + 0.5) * step
        ix = ((R_KM * C50 * np.radians(lon) - x0) // PX_KM).astype(np.int64)
        iy = ((-R_KM * np.sin(np.radians(lat)) / C50 - y0) // PX_KM).astype(np.int64)
        ok = (img > 0) & ((ix >= 0) & (ix < W))[None, :] & ((iy >= 0) & (iy < H))[:, None]
        idx = (iy[:, None] * W + ix[None, :])[ok]
        total += np.bincount(idx, minlength=W * H)
        tree += np.bincount(idx, weights=(img[ok] == TREE).astype(np.float64), minlength=W * H).astype(np.int64)
        used += 1
        print(f"{it.id}: {int((img == TREE).sum())} tree px", flush=True)
    share = np.where(total > 0, tree / np.maximum(total, 1), 0.0).reshape(H, W) * m
    alpha = np.where(share >= 0.05, np.clip(60 + share * 300, 0, 200), 0).astype(np.uint8)
    rgba = np.zeros((H, W, 4), np.uint8)
    rgba[..., 0], rgba[..., 1], rgba[..., 2], rgba[..., 3] = 46, 139, 72, alpha
    out = QImage(rgba.data, W, H, 4 * W, QImage.Format_RGBA8888).copy()
    OUT.mkdir(parents=True, exist_ok=True)
    out.save(str(OUT / "forest_v1.png"), "PNG", 9)
    meta = {"schema": "harmony_basemap_forest_v1",
            "source": "ESA WorldCover 10 m 2021 v200, © ESA WorldCover project 2021 / Contains modified Copernicus "
                      "Sentinel data (2021) processed by ESA WorldCover consortium",
            "license": "CC-BY-4.0", "via": "Microsoft Planetary Computer, collection esa-worldcover, COG overview 4",
            "class": "10 Tree cover", "clip": "Kazakhstan, Natural Earth 5.1.2 admin-0 (public domain)",
            "built": date.today().isoformat(), "projection": "sphere_cea_lat50 scene km (harmony.app.project)",
            "px_km": PX_KM, "scene_rect_km": [round(x0, 4), round(y0, 4), W * PX_KM, H * PX_KM], "size_px": [W, H],
            "alpha": "share < 0.05: 0; else min(200, 60 + 300 * share)", "tiles_used": used,
            "cells_ge_05": int((share >= 0.05).sum()), "cells_ge_30": int((share >= 0.30).sum())}
    (OUT / "forest_v1.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("size_px", "tiles_used", "cells_ge_05", "cells_ge_30")}),
          (OUT / "forest_v1.png").stat().st_size, "B")


if __name__ == "__main__":
    {"vector": vector, "forest": forest}[sys.argv[1]](sys.argv[2])
