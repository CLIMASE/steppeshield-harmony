"""NDVI and land cover for the vegetation forecast from Microsoft Planetary Computer (PREREG_VEG.md, amendments 4-5).

  python -X utf8 ml/veg/fetch_veg_pc.py <work_dir> [max_points]

Reads <work_dir>/points.csv and writes one AppEEARS-shaped CSV per point into <work_dir>/veg_pc/: ID, Date, the
MOD13Q1 v061 NDVI and pixel reliability as raw integers, and the ESA CCI land-cover class (row dated 1 January of
fire year - 1, the year ml/veg/train.py looks up). Resumable: a point whose file exists is skipped. Only the
512 x 512 COG tile that holds a point is downloaded. Pure Python plus numpy and tifffile: rasterio's DLLs are
blocked by Windows application control on this machine.
"""
import csv
import io
import math
import random
import sys
import time
import urllib.error
import urllib.request
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import numpy as np
import planetary_computer
import pystac_client
import tifffile

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
BBOX = [46.0, 40.0, 88.0, 56.0]                       # Kazakhstan
YEARS_VI, LC_LAST = range(2015, 2027), 2020          # amendment 3 dates; ESA CCI on PC ends in 2020 (amendment 5)
R, TILE_M, PIX_M = 6371007.181, 1111950.5197665, 231.65635826395825
X_MIN, Y_MAX = -20015109.355798, 10007554.677899
SEED = 20261114
NDVI, REL = "250m_16_days_NDVI", "250m_16_days_pixel_reliability"
COLS = ["ID", "Date", f"MOD13Q1_061_{NDVI}", f"MOD13Q1_061_{REL}", "ESA_CCI_LC"]


def sinusoidal(lat, lon):
    """MODIS tile (h, v) and pixel (row, col) of a point; 4800 x 4800 pixels of 231.66 m per tile (MOD13Q1)."""
    x = R * math.radians(lon) * math.cos(math.radians(lat))
    y = R * math.radians(lat)
    h, v = int((x - X_MIN) // TILE_M), int((Y_MAX - y) // TILE_M)
    return h, v, int(((Y_MAX - v * TILE_M) - y) // PIX_M), int((x - (X_MIN + h * TILE_M)) // PIX_M)


def order(points):
    """Amendment 4: shuffled within each fire year (fixed seed), then one year after another in turn."""
    rng = random.Random(SEED)
    by_year = defaultdict(list)
    for p in points:
        by_year[p["fire_year"]].append(p)
    queues = []
    for y in sorted(by_year):
        rng.shuffle(by_year[y])
        queues.append(by_year[y])
    out = []
    while any(queues):
        out += [q.pop(0) for q in queues if q]
    return out


def get(url, headers=None, tries=8):
    for i in range(tries):
        try:
            req = urllib.request.Request(planetary_computer.sign_url(url), headers=headers or {})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 416:                               # read past the end of the file
                return b""
            if (e.code < 500 and e.code != 429) or i == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if i == tries - 1:
                raise
        time.sleep(min(60, 2 ** i))


class Ranged(io.RawIOBase):
    """Read-only file over HTTP range requests (only TIFF headers go through it)."""
    def __init__(self, url):
        self.url, self.pos = url, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        if whence == 2:                                     # file size from the Content-Range of a 1-byte read
            req = urllib.request.Request(planetary_computer.sign_url(self.url), headers={"Range": "bytes=0-0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                self.pos = int(r.headers["Content-Range"].rsplit("/", 1)[1]) + off
        else:
            self.pos = off if whence == 0 else self.pos + off
        return self.pos

    def readinto(self, b):
        data = get(self.url, {"Range": f"bytes={self.pos}-{self.pos + len(b) - 1}"})
        b[:len(data)] = data
        self.pos += len(data)
        return len(data)


def tile_values(href, cells=None, latlon=None):
    """{(row, col): raw value} for pixels of one COG, one download per 512 x 512 tile. With latlon instead of
    cells (a geographic COG such as ESA CCI): the value of the pixel that holds the point, or None outside."""
    with tifffile.TiffFile(io.BufferedReader(Ranged(href), 1 << 16)) as tf:
        p = tf.pages[0]
        tw, th, width = p.tilewidth, p.tilelength, p.imagewidth
        offs, counts, dtype = p.dataoffsets, p.databytecounts, p.dtype
        assert p.compression == 8 and p.predictor == 1 and p.samplesperpixel == 1, href
        if latlon is not None:
            tx, ty = p.tags["ModelTiepointTag"].value[3:5]
            sx, sy = p.tags["ModelPixelScaleTag"].value[:2]
            rc = (int((ty - latlon[0]) // sy), int((latlon[1] - tx) // sx))
            if not (0 <= rc[0] < p.imagelength and 0 <= rc[1] < width):
                return None
            cells = {rc}
    per_row = (width + tw - 1) // tw
    by_tile = defaultdict(list)
    for rc in cells:
        by_tile[(rc[0] // th) * per_row + rc[1] // tw].append(rc)
    out = {}
    for t, rcs in by_tile.items():
        raw = get(href, {"Range": f"bytes={offs[t]}-{offs[t] + counts[t] - 1}"})
        block = np.frombuffer(zlib.decompress(raw), dtype=dtype).reshape(th, tw)
        for r, c in rcs:
            out[(r, c)] = int(block[r % th, c % tw])
    return next(iter(out.values())) if latlon is not None else out


def vi_index(cat):
    """{(h, v): [(date, item)]} of MOD13Q1 over Kazakhstan, May-October 2015-2026."""
    idx = defaultdict(list)
    for y in YEARS_VI:
        for it in cat.search(collections=["modis-13Q1-061"], bbox=BBOX, datetime=f"{y}-05-01/{y}-10-31").items():
            if not it.id.startswith("MOD13Q1."):            # the collection also holds Aqua's MYD13Q1
                continue
            h, v = int(it.properties["modis:horizontal-tile"]), int(it.properties["modis:vertical-tile"])
            idx[(h, v)].append((date.fromisoformat(it.properties["start_datetime"][:10]), it))
    return idx


def lc_items(cat):
    """{year: [item]} of ESA CCI land cover over Kazakhstan, 2016-2020."""
    out = defaultdict(list)
    for it in cat.search(collections=["esa-cci-lc"], bbox=BBOX, datetime="2016-01-01/2020-12-31").items():
        out[int(it.properties["start_datetime"][:4])].append(it)
    return out


def lc_value(items, year, lat, lon):
    """CCI class of the pixel holding the point in the map of min(year, 2020); None when no map holds it."""
    for it in items[min(year, LC_LAST)]:
        w, s, e, n = it.bbox
        if w <= lon < e and s <= lat < n:
            return tile_values(it.assets["lccs_class"].href, latlon=(lat, lon))
    return None


def main(work, max_points=None):
    work = Path(work)
    out = work / "veg_pc"
    out.mkdir(exist_ok=True)
    with open(work / "points.csv", newline="", encoding="utf-8") as f:
        pts = order(list(csv.DictReader(f)))[:max_points]
    todo = [p for p in pts if not (out / f"{p['point_id']}.csv").exists()]
    print(f"points: {len(pts)}, to read: {len(todo)}", flush=True)
    if not todo:
        return
    cat = pystac_client.Client.open(STAC)
    vi, lc = vi_index(cat), lc_items(cat)
    print(f"items: vi {sum(map(len, vi.values()))}, lc {sum(map(len, lc.values()))}", flush=True)
    with ThreadPoolExecutor(16) as pool:
        for b in range(0, len(todo), 25):                   # batches keep the balanced order of amendment 4
            batch = todo[b:b + 25]
            need, where = defaultdict(set), {}              # (href, band, date) -> pixels
            for p in batch:
                h, v, row, col = sinusoidal(float(p["lat"]), float(p["lon"]))
                where[p["point_id"]] = (h, v, row, col)
                y = int(p["fire_year"])
                for d, it in vi.get((h, v), []):
                    if y - 3 <= d.year <= y + 3:
                        for band in (NDVI, REL):
                            need[(it.assets[band].href, band, d)].add((row, col))
            keys = list(need)
            res = dict(zip(keys, pool.map(lambda k: tile_values(k[0], need[k]), keys)))
            lcs = list(pool.map(lambda p: lc_value(lc, int(p["fire_year"]) - 1, float(p["lat"]), float(p["lon"])),
                                batch))
            for p, cls in zip(batch, lcs):
                pid = p["point_id"]
                h, v, row, col = where[pid]
                hrefs = {it.assets[band].href for _, it in vi.get((h, v), []) for band in (NDVI, REL)}
                rows = defaultdict(dict)
                for (href, band, d), vals in res.items():
                    if href in hrefs and (row, col) in vals:
                        rows[d][f"MOD13Q1_061_{band}"] = vals[(row, col)]
                if cls is not None:
                    rows[date(int(p["fire_year"]) - 1, 1, 1)]["ESA_CCI_LC"] = cls
                tmp = out / f"{pid}.csv.part"
                with open(tmp, "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, COLS)
                    w.writeheader()
                    for d in sorted(rows):
                        w.writerow({"ID": pid, "Date": d.isoformat(), **rows[d]})
                tmp.replace(out / f"{pid}.csv")
            print(f"{time.strftime('%H:%M:%S')} read {min(b + 25, len(todo))}/{len(todo)}", flush=True)
    print("pc: done", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else None)
