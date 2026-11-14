"""Shaded relief for the map: Copernicus DEM GLO-90 (scripts/fetch_dem.py) -> data/relief/<area>.jpg + relief.json.

Each image is already in the map's projection (sphere CEA, standard parallel 50°, scene km, harmony.app.project),
square pixels of PX_KM scene km, so the window only places it: no warping at run time. Hillshade: two light
directions (NW and W), heights exaggerated EXAG times (the steppe is flat; the map is a picture, not a measurement),
tinted by height from dark olive (low) to light brown (high). Tiles absent in the bucket are left flat.
Dev only: numpy, scipy, tifffile, PySide6 (QImage writes the JPEG). Usage:
    python scripts/build_relief.py <dem_dir> [out_dir=data/relief]
"""
import json
import math
import sys
import zlib
from pathlib import Path

import numpy as np
import tifffile
from scipy import ndimage

R_KM, C50 = 6371.0088, math.cos(math.radians(50))   # harmony.app.project
PX_KM = 0.15
EXAG = 10.0
BOXES = {"east": (77, 48, 83, 53), "north": (63, 49, 72, 54)}    # scripts/fetch_dem.py
TILE_PX = 1200                                       # GLO-90 below 50°N; 50–60°N tiles are 800 px wide
SRC = "Copernicus DEM GLO-90 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA"


def read_tile(path):
    """Float32 heights of one COG tile (DEFLATE + floating-point predictor, decoded here: no imagecodecs)."""
    with tifffile.TiffFile(path) as t:
        p, fh = t.pages[0], t.filehandle
        h, w, tw, tl = p.imagelength, p.imagewidth, p.tilewidth, p.tilelength
        out = np.zeros((math.ceil(h / tl) * tl, math.ceil(w / tw) * tw), np.float32)
        across = math.ceil(w / tw)
        for k, (off, n) in enumerate(zip(p.dataoffsets, p.databytecounts)):
            fh.seek(off)
            b = np.frombuffer(zlib.decompress(fh.read(n)), np.uint8).reshape(tl, tw * 4)
            b = np.cumsum(b, axis=1, dtype=np.uint8).reshape(tl, 4, tw).transpose(0, 2, 1)   # undo predictor 3
            r, c = divmod(k, across)
            out[r * tl:(r + 1) * tl, c * tw:(c + 1) * tw] = b.copy().view(">f4").reshape(tl, tw)
        return out[:h, :w]


def mosaic(dem_dir, box):
    """Heights on a 3" lat × 3" lon grid over the box (wider tiles at 50–60°N resampled to 3"), NaN where absent."""
    w, s, e, n = box
    out = np.full(((n - s) * TILE_PX, (e - w) * TILE_PX), np.nan, np.float32)
    for lat in range(s, n):
        for lon in range(w, e):
            f = Path(dem_dir) / f"Copernicus_DSM_COG_30_N{lat:02d}_00_E{lon:03d}_00_DEM.tif"
            if not f.exists():
                continue
            a = read_tile(f)
            if a.shape[1] != TILE_PX:
                a = ndimage.zoom(a, (TILE_PX / a.shape[0], TILE_PX / a.shape[1]), order=1)
            r0, c0 = (n - 1 - lat) * TILE_PX, (lon - w) * TILE_PX
            out[r0:r0 + TILE_PX, c0:c0 + TILE_PX] = a
    return out


def project(lon, lat):
    return R_KM * C50 * math.radians(lon), -R_KM * math.sin(math.radians(lat)) / C50


def relief(dem, box):
    """RGB image in scene pixels and its scene rect (x0, y0, width, height) in km."""
    w, s, e, n = box
    x0, y0 = project(w, n)
    x1, y1 = project(e, s)
    cols, rows = round((x1 - x0) / PX_KM), round((y1 - y0) / PX_KM)
    ys = y0 + (np.arange(rows) + 0.5) * PX_KM
    lats = np.degrees(np.arcsin(np.clip(-ys * C50 / R_KM, -1, 1)))
    lons = w + (np.arange(cols) + 0.5) / cols * (e - w)
    src_r = (n - lats) * TILE_PX - 0.5
    src_c = (lons - w) * TILE_PX - 0.5
    valid = ~np.isnan(dem)
    filled = np.where(valid, dem, np.nanmedian(dem))
    filled = ndimage.uniform_filter(filled, size=3)        # light prefilter before 3"-> 150 m resampling
    rr, cc = np.meshgrid(src_r, src_c, indexing="ij")
    z = ndimage.map_coordinates(filled, [rr, cc], order=1, mode="nearest").astype(np.float32)
    known = ndimage.map_coordinates(valid.astype(np.float32), [rr, cc], order=1) > 0.5
    # ground metres per pixel: east-west scene km × cos(lat)/C50, north-south × C50/cos(lat)
    cl = np.cos(np.radians(lats))[:, None]
    dx_m, dy_m = PX_KM * 1000 * cl / C50, PX_KM * 1000 * C50 / cl
    gy, gx = np.gradient(z * EXAG)
    gx, gy = gx / dx_m, -gy / dy_m                          # gy: north positive
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    shade = np.zeros_like(z)
    for az, alt, wgt in ((315, 40, 0.65), (270, 30, 0.35)):  # NW key light, W fill
        a, h = math.radians(az), math.radians(alt)
        shade += wgt * (math.sin(h) * np.cos(slope) + math.cos(h) * np.sin(slope) * np.cos(a - aspect))
    flat = sum(wgt * math.sin(math.radians(alt)) for _, alt, wgt in ((315, 40, 0.65), (270, 30, 0.35)))
    shade = np.clip(0.55 + (shade - flat) * 2.2, 0, 1)      # flat ground mid-grey, slopes stretched
    lo, hi = np.percentile(z[known], (2, 98)) if known.any() else (0, 1)
    t = np.clip((z - lo) / max(1.0, hi - lo), 0, 1)[..., None]
    low, high = np.array([78, 76, 58], np.float32), np.array([150, 136, 108], np.float32)  # olive -> light brown
    base = low + (high - low) * t
    rgb = base * (0.25 + 1.05 * shade[..., None])
    rgb[~known] = low * 0.55
    return np.clip(rgb, 0, 255).astype(np.uint8), (x0, y0, x1 - x0, y1 - y0)


def save_jpeg(rgb, path):
    from PySide6.QtGui import QImage
    h, w, _ = rgb.shape
    img = QImage(np.ascontiguousarray(rgb).data, w, h, 3 * w, QImage.Format_RGB888)
    if not img.save(str(path), "JPG", 86):
        raise RuntimeError(f"cannot write {path}")


def main(dem_dir, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"schema": "harmony_relief_v1", "source": SRC, "projection": "sphere_cea_lat50 scene km (harmony.app.project)",
            "px_km": PX_KM, "height_exaggeration": EXAG, "areas": {}}
    for name, box in BOXES.items():
        dem = mosaic(dem_dir, box)
        rgb, rect = relief(dem, box)
        save_jpeg(rgb, out_dir / f"{name}.jpg")
        meta["areas"][name] = {"file": f"{name}.jpg", "lonlat_box": box, "scene_rect_km": [round(v, 4) for v in rect],
                               "size_px": [rgb.shape[1], rgb.shape[0]],
                               "tiles_missing": int(np.isnan(dem).mean() * (box[2] - box[0]) * (box[3] - box[1]) + 0.5)}
        print(name, rgb.shape, (out_dir / f"{name}.jpg").stat().st_size)
    (out_dir / "relief.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[1] / "data/relief")
