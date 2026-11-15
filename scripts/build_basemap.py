"""Map context layers for Kazakhstan -> data/basemap/ (settlements, rivers, lakes, forest).

    python scripts/build_basemap.py vector <ne_dir>    # -> data/basemap/vector_v1.json
    python scripts/build_basemap.py forest <ne_dir>    # -> data/basemap/forest_v1.png + forest_v1.json
    python scripts/build_basemap.py imagery <work_dir> # -> data/basemap/imagery_v1.jpg + imagery_v1.json

<ne_dir> holds Natural Earth 5.1.2 GeoJSON (public domain), from
https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/<name>.geojson :
ne_10m_populated_places, ne_10m_rivers_lake_centerlines, ne_10m_lakes, ne_10m_admin_0_countries.

Forest: ESA WorldCover 10 m 2021 v200 (CC-BY 4.0) read from Microsoft Planetary Computer (collection
esa-worldcover, COG overview level 4 = 2250 px per 3° tile, ~150 m), class 10 "Tree cover". Share of tree pixels
per 2 x 2 scene km cell, inside the Kazakhstan polygon of Natural Earth admin-0, written as a green PNG whose
alpha grows with the share. Already in the map projection (sphere CEA lat 50, scene km, harmony.app.project).
Imagery: MODIS MCD43A4 v061 (NBAR, daily 16-day BRDF-adjusted reflectance; NASA LP DAAC, no restrictions on use)
from Planetary Computer (collection modis-43A4-061), COG overview level 1 (1200 px per tile, ~926 m). Bands 1/4/3
(red/green/blue), per-pixel median of four non-overlapping 16-day windows of summer 2024 (IMAGERY_DOYS), resampled
nearest-neighbour from the sinusoidal grid onto the map projection at 1 km per px, fixed stretch, JPEG. <work_dir>
caches the downloaded overviews (.npy, ~3 MB each), so a rerun only redoes the picture.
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


# MODIS sinusoidal grid (ml/veg/fetch_veg_pc.py)
R_M, TILE_M = 6371007.181, 1111950.5197665
X_MIN, Y_MAX = -20015109.355798, 10007554.677899
IMAGERY_BOX = (46.0, 40.3, 88.0, 55.7)               # lon/lat: Kazakhstan with a margin, inside tile rows v03-v04
IMAGERY_KM = 1.0
IMAGERY_YEAR, IMAGERY_DOYS = 2024, (185, 201, 217, 234)   # 3 Jul .. 21 Aug, 16+ days apart (233 is not on PC)
BANDS_RGB = ("Nadir_Reflectance_Band1", "Nadir_Reflectance_Band4", "Nadir_Reflectance_Band3")
NODATA, STRETCH_MAX, GAMMA = 32767, 3000, 1 / 1.6    # reflectance x 1e4; 0.30 maps to white
MISSING_GREY = 128


def read_page(href, level):
    """One page (0 = full, 1.. = overviews) of a tiled deflate COG as a numpy array, a range request per tile."""
    import numpy as np
    import tifffile
    sys.path.insert(0, str(REPO / "ml" / "veg"))
    from fetch_veg_pc import Ranged, get  # noqa: E402
    with tifffile.TiffFile(io.BufferedReader(Ranged(href), 1 << 16)) as tf:
        p = tf.pages[level]
        assert p.compression == 8 and p.predictor == 1 and p.samplesperpixel == 1, href
        h, w, tw, th, dt = p.imagelength, p.imagewidth, p.tilewidth, p.tilelength, p.dtype
        offs, cnts = p.dataoffsets, p.databytecounts
    across, down = math.ceil(w / tw), math.ceil(h / th)
    img = np.zeros((down * th, across * tw), dt)
    for k, (o, c) in enumerate(zip(offs, cnts)):
        r_, c_ = divmod(k, across)
        if c:
            img[r_ * th:(r_ + 1) * th, c_ * tw:(c_ + 1) * tw] = np.frombuffer(
                zlib.decompress(get(href, {"Range": f"bytes={o}-{o + c - 1}"})), dt).reshape(th, tw)
    return img[:h, :w]


def imagery_grid(box=IMAGERY_BOX, km=IMAGERY_KM):
    """(x0, y0, W, H) of the output raster in scene km: the bounding box of `box` in the map projection."""
    x0, y0 = project(box[0], box[3])
    x1, y1 = project(box[2], box[1])
    return x0, y0, math.ceil((x1 - x0) / km), math.ceil((y1 - y0) / km)


def resample(tiles, grid, km=IMAGERY_KM):
    """Nearest-neighbour sample of sinusoidal tiles onto the scene-km grid. tiles: {(h, v): array (n, n, bands)},
    one MODIS tile each at n px per side. Returns (H, W, bands) int32, -1 where no tile or NODATA."""
    import numpy as np
    x0, y0, W, H = grid
    xs = x0 + (np.arange(W) + 0.5) * km
    ys = y0 + (np.arange(H) + 0.5) * km
    lon = np.degrees(xs / (R_KM * C50))[None, :]                       # inverse of project()
    lat = np.degrees(np.arcsin(np.clip(-ys * C50 / R_KM, -1, 1)))[:, None]
    sx = R_M * np.radians(lon) * np.cos(np.radians(lat))
    sy = np.broadcast_to(R_M * np.radians(lat), sx.shape)
    h = ((sx - X_MIN) // TILE_M).astype(np.int64)
    v = ((Y_MAX - sy) // TILE_M).astype(np.int64)
    out = np.full((H, W, next(iter(tiles.values())).shape[2]), -1, np.int32)
    for (th, tv), arr in tiles.items():
        n = arr.shape[0]
        px = TILE_M / n
        sel = (h == th) & (v == tv)
        col = np.clip(((sx[sel] - (X_MIN + th * TILE_M)) // px).astype(np.int64), 0, n - 1)
        row = np.clip((((Y_MAX - tv * TILE_M) - sy[sel]) // px).astype(np.int64), 0, n - 1)
        val = arr[row, col].astype(np.int32)
        val[(val == NODATA) | (val < 0)] = -1
        out[sel] = val
    return out


def composite(stack):
    """Per-pixel, per-band median over dates of (dates, H, W, bands) values, -1 = missing; -1 where all missing."""
    import warnings
    import numpy as np
    a = np.where(stack < 0, np.nan, stack.astype(np.float64))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)          # all-missing pixels
        m = np.nanmedian(a, axis=0)
    return np.where(np.isnan(m), -1, np.round(m)).astype(np.int32)


def fill(rgb, passes=8):
    """Missing pixels (-1 in any band) take the mean of their valid 3 x 3 neighbours, up to `passes` rounds;
    returns (array, pixels still missing)."""
    import numpy as np
    a = rgb.astype(np.float64)
    miss = (rgb < 0).any(axis=2)
    H, W = miss.shape
    for _ in range(passes):
        if not miss.any():
            break
        p = np.pad(np.where(miss[..., None], 0, a), ((1, 1), (1, 1), (0, 0)))
        q = np.pad((~miss).astype(np.float64), 1)
        s = sum(p[dy:dy + H, dx:dx + W] for dy in range(3) for dx in range(3))
        n = sum(q[dy:dy + H, dx:dx + W] for dy in range(3) for dx in range(3))
        new = miss & (n > 0)
        a[new] = s[new] / n[new][:, None]
        miss &= ~new
    a[miss] = -1
    return np.round(a).astype(np.int32), int(miss.sum())


def stretch(refl):
    """Reflectance x 1e4 -> 0..255: linear to STRETCH_MAX, gamma GAMMA; missing (-1) -> MISSING_GREY, so a gap
    (no retrieval on any date, e.g. part of the Aral Sea) reads as "no image", not as black water."""
    import numpy as np
    v = np.clip(refl / STRETCH_MAX, 0, 1) ** GAMMA
    return np.where(refl < 0, MISSING_GREY, np.round(v * 255)).astype(np.uint8)


def imagery(work_dir):
    import numpy as np
    import pystac_client
    from PySide6.QtGui import QImage
    sys.path.insert(0, str(REPO / "ml" / "veg"))
    from fetch_veg_pc import STAC  # noqa: E402
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    grid = imagery_grid()
    want = {f"A{IMAGERY_YEAR}{d:03d}" for d in IMAGERY_DOYS}
    items = [it for it in pystac_client.Client.open(STAC).search(
        collections=["modis-43A4-061"], bbox=list(IMAGERY_BOX),
        datetime=f"{IMAGERY_YEAR}-06-01/{IMAGERY_YEAR}-09-30").items() if it.id.split(".")[1] in want]
    by_date = {}
    for it in items:
        hv = int(it.properties["modis:horizontal-tile"]), int(it.properties["modis:vertical-tile"])
        by_date.setdefault(it.id.split(".")[1], {})[hv] = it
    assert set(by_date) == want, sorted(by_date)
    jobs = [(work / f"{it.id}.{b}.L1.npy", it.assets[b].href) for d in by_date.values() for it in d.values()
            for b in BANDS_RGB]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:                        # ~17 s per overview, mostly waiting on HTTP
        list(ex.map(lambda j: j[0].exists() or np.save(j[0], read_page(j[1], 1)), jobs))
    stack, ids = [], []
    for d in sorted(by_date):
        tiles = {}
        for hv, it in sorted(by_date[d].items()):
            bands = []
            for b in BANDS_RGB:
                cache = work / f"{it.id}.{b}.L1.npy"
                if not cache.exists():
                    np.save(cache, read_page(it.assets[b].href, 1))
                bands.append(np.load(cache))
            tiles[hv] = np.stack(bands, axis=2)
            ids.append(it.id)
            print(it.id, flush=True)
        stack.append(resample(tiles, grid))
    comp = composite(np.stack(stack))
    missing_before = int((comp < 0).any(axis=2).sum())
    comp, missing = fill(comp)
    rgb = np.ascontiguousarray(stretch(comp))
    x0, y0, W, H = grid
    img = QImage(rgb.data, W, H, 3 * W, QImage.Format_RGB888).copy()
    OUT.mkdir(parents=True, exist_ok=True)
    img.save(str(OUT / "imagery_v1.jpg"), "JPG", 85)
    meta = {"schema": "harmony_basemap_imagery_v1",
            "source": "MODIS MCD43A4 v061 Nadir BRDF-Adjusted Reflectance, bands 1/4/3 (true colour). Schaaf, C., "
                      "Wang, Z. (2021). MODIS/Terra+Aqua BRDF/Albedo Nadir BRDF Adjusted Ref Daily L3 Global 500m "
                      "V061. NASA EOSDIS Land Processes DAAC. doi:10.5067/MODIS/MCD43A4.061",
            "license": "NASA EOSDIS data use guidance: no restrictions on use (NASA-mission data CC0 unless marked); "
                       "cite the DOI. The Planetary Computer STAC labels the collection \"proprietary\"",
            "via": "Microsoft Planetary Computer, collection modis-43A4-061, COG overview level 1 (~926 m)",
            "dates": sorted(want), "items": sorted(ids), "composite": "per-pixel per-band median of the dates",
            "built": date.today().isoformat(), "projection": "sphere_cea_lat50 scene km (harmony.app.project)",
            "box_lonlat": IMAGERY_BOX, "px_km": IMAGERY_KM, "resample": "nearest neighbour",
            "stretch": f"min(1, refl / {STRETCH_MAX / 1e4}) ** (1/{round(1 / GAMMA, 2)})",
            "scene_rect_km": [round(x0, 4), round(y0, 4), W * IMAGERY_KM, H * IMAGERY_KM], "size_px": [W, H],
            "missing_px_before_fill": missing_before, "missing_px_after_fill": missing,
            "missing": f"no value on any date: neighbour mean (8 passes), the rest grey {MISSING_GREY}"}
    (OUT / "imagery_v1.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("size_px", "missing_px_before_fill", "missing_px_after_fill")}),
          (OUT / "imagery_v1.jpg").stat().st_size, "B")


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
    {"vector": vector, "forest": forest, "imagery": imagery}[sys.argv[1]](sys.argv[2])
