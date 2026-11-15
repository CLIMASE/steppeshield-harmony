"""Read the v2 data from Microsoft Planetary Computer (ml/veg2/PREREG_VEG2.md). Resumable.

  python -X utf8 ml/veg2/fetch_veg2.py <work_dir>

<work_dir>/points.csv comes from select_fires2.py. One JSON per cell in <work_dir>/pc/: for every MOD13Q1 composite
of fire year - 3 ... + 3 (May-October) the raw NDVI and pixel reliability of the 3 x 3 burn block and of the
8 controls (null where a control is not fire-free or off the tile), NIR and MIR of the burn block inside the burn
window, and the ESA CCI class of the burn pixel and of each control.
"""
import csv
import io
import json
import sys
import threading
import time
import zlib
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pystac_client
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "veg"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_veg_pc import BBOX, STAC, Ranged, get  # noqa: E402
from select_fires2 import OFFSETS, pixel_latlon  # noqa: E402

YEARS = range(2012, 2027)
B = {"ndvi": "250m_16_days_NDVI", "rel": "250m_16_days_pixel_reliability",
     "nir": "250m_16_days_NIR_reflectance", "mir": "250m_16_days_MIR_reflectance"}
_head, _lock = {}, threading.Lock()
_blocks, BLOCKS_MAX = OrderedDict(), 400


def header(href):
    with _lock:
        if href in _head:
            return _head[href]
    with tifffile.TiffFile(io.BufferedReader(Ranged(href), 1 << 16)) as tf:
        p = tf.pages[0]
        assert p.compression == 8 and p.predictor == 1 and p.samplesperpixel == 1, href
        tags = p.tags
        info = {"tw": p.tilewidth, "th": p.tilelength, "w": p.imagewidth, "h": p.imagelength, "dtype": p.dtype,
                "offs": p.dataoffsets, "counts": p.databytecounts,
                "tie": tags["ModelTiepointTag"].value[3:5], "scale": tags["ModelPixelScaleTag"].value[:2]}
    with _lock:
        _head[href] = info
    return info


def block(href, t):
    with _lock:
        if (href, t) in _blocks:
            _blocks.move_to_end((href, t))
            return _blocks[(href, t)]
    i = header(href)
    raw = get(href, {"Range": f"bytes={i['offs'][t]}-{i['offs'][t] + i['counts'][t] - 1}"})
    arr = np.frombuffer(zlib.decompress(raw), dtype=i["dtype"]).reshape(i["th"], i["tw"])
    with _lock:
        _blocks[(href, t)] = arr
        while len(_blocks) > BLOCKS_MAX:
            _blocks.popitem(last=False)
    return arr


def values(href, cells):
    """{(row, col): raw value}; cells outside the image are left out."""
    i = header(href)
    per_row = (i["w"] + i["tw"] - 1) // i["tw"]
    out = {}
    for r, c in cells:
        if 0 <= r < i["h"] and 0 <= c < i["w"]:
            out[(r, c)] = int(block(href, (r // i["th"]) * per_row + c // i["tw"])[r % i["th"], c % i["tw"]])
    return out


def cci(items, year, lat, lon):
    for it in items[min(year, 2020)]:
        w, s, e, n = it.bbox
        if w <= lon < e and s <= lat < n:
            href = it.assets["lccs_class"].href
            i = header(href)
            rc = (int((i["tie"][1] - lat) // i["scale"][1]), int((lon - i["tie"][0]) // i["scale"][0]))
            return values(href, [rc]).get(rc)
    return None


def lc_items(cat):
    """{year: [item]} of ESA CCI land cover over Kazakhstan, 2011-2020 (fire year - 1 of 2015-2023 fires)."""
    out = defaultdict(list)
    for it in cat.search(collections=["esa-cci-lc"], bbox=BBOX, datetime="2011-01-01/2020-12-31").items():
        out[int(it.properties["start_datetime"][:4])].append(it)
    return out


def vi_index(cat):
    idx = defaultdict(list)
    for y in YEARS:
        for it in cat.search(collections=["modis-13Q1-061"], bbox=BBOX, datetime=f"{y}-05-01/{y}-10-31").items():
            if it.id.startswith("MOD13Q1."):
                idx[(int(it.properties["modis:horizontal-tile"]), int(it.properties["modis:vertical-tile"]))].append(
                    (date.fromisoformat(it.properties["start_datetime"][:10]), it))
    return idx


def one(p, vi, lc):
    h, v, row, col, y = (int(p[k]) for k in ("h", "v", "row", "col", "fire_year"))
    fire = date.fromisoformat(p["fire_date"])
    burn = [(row + a, col + b) for a in (-1, 0, 1) for b in (-1, 0, 1)]
    ctrl = [(row + dr, col + dc) if p[f"c{k}"] == "1" else None for k, (dr, dc) in enumerate(OFFSETS)]
    cells = burn + [c for c in ctrl if c]
    out = {"point_id": p["point_id"], "dates": {},
           "lc": cci(lc, y - 1, float(p["lat"]), float(p["lon"])),
           "c_lc": [cci(lc, y - 1, *pixel_latlon(h, v, *c)) if c else None for c in ctrl]}
    for d, it in sorted(vi.get((h, v), []), key=lambda x: x[0]):
        if not y - 3 <= d.year <= y + 3:
            continue
        rec = {}
        for band in ("ndvi", "rel"):
            got = values(it.assets[B[band]].href, cells)
            rec[band] = [got.get(c) for c in burn]
            rec["c_" + band] = [got.get(c) if c else None for c in ctrl]
        window = (d.year == y - 1 and 5 <= d.month <= 9) or fire <= d <= fire + timedelta(days=64)
        if window:
            for band in ("nir", "mir"):
                got = values(it.assets[B[band]].href, burn)
                rec[band] = [got.get(c) for c in burn]
        out["dates"][d.isoformat()] = rec
    return out


def main(work):
    work = Path(work)
    out = work / "pc"
    out.mkdir(exist_ok=True)
    with open(work / "points.csv", newline="", encoding="utf-8") as f:
        pts = sorted(csv.DictReader(f), key=lambda p: (p["h"], p["v"], p["row"]))   # neighbours share blocks
    todo = [p for p in pts if not (out / f"{p['point_id']}.json").exists()]
    print(f"points {len(pts)}, to read {len(todo)}", flush=True)
    cat = pystac_client.Client.open(STAC)
    vi, lc = vi_index(cat), lc_items(cat)
    print(f"items: vi {sum(map(len, vi.values()))}", flush=True)

    def job(p):
        res = one(p, vi, lc)
        tmp = out / f"{p['point_id']}.json.part"
        tmp.write_text(json.dumps(res), encoding="utf-8")
        tmp.replace(out / f"{p['point_id']}.json")

    done = 0
    with ThreadPoolExecutor(24) as pool:
        for _ in pool.map(job, todo):
            done += 1
            if done % 20 == 0 or done == len(todo):
                print(f"{time.strftime('%H:%M:%S')} read {done}/{len(todo)}", flush=True)
    print("pc2: done", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
