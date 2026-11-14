"""Download Copernicus DEM GLO-90 tiles (1° × 1°, 90 m) around the two pilot areas, for scripts/build_relief.py.

Source: AWS Open Data bucket copernicus-dem-90m (public, no login). Licence: Copernicus DEM GLO-90, free use with
attribution "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the
European Union and ESA; all rights reserved".
Tiles over areas without land data do not exist (HTTP 404): skipped. Existing files are kept.
Usage: python scripts/fetch_dem.py <out_dir>
"""
import sys
import urllib.error
import urllib.request
from pathlib import Path

URL = "https://copernicus-dem-90m.s3.amazonaws.com/{n}/{n}.tif"
BOXES = {"east": (77, 48, 83, 53), "north": (63, 49, 72, 54)}     # pilot areas plus 1° margin: (W, S, E, N)


def tile_name(lat, lon):
    return f"Copernicus_DSM_COG_30_N{lat:02d}_00_E{lon:03d}_00_DEM"


def tiles():
    for w, s, e, n in BOXES.values():
        for lat in range(s, n):
            for lon in range(w, e):
                yield tile_name(lat, lon)


def main(out):
    out.mkdir(parents=True, exist_ok=True)
    got = missing = 0
    for name in tiles():
        path = out / f"{name}.tif"
        if path.exists():
            got += 1
            continue
        try:
            with urllib.request.urlopen(URL.format(n=name), timeout=60) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                missing += 1
                continue
            raise
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.rename(path)
        got += 1
        print(name, len(data))
    print(f"tiles: {got}, absent in the bucket: {missing}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
