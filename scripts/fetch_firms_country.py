"""Download FIRMS yearly country CSVs for Kazakhstan (no key needed) into an incoming folder.

  python -X utf8 scripts/fetch_firms_country.py <dest_dir>

Groups (HARMONY_NEXT/data_requests/DOWNLOAD_LIST.md): A = research inputs 2022-2025 (MODIS, VIIRS S-NPP),
B = multi-year archive (MODIS 2001-2021, VIIRS S-NPP 2012-2021, VIIRS NOAA-20 2018-2025).
Existing files are not overwritten. A per-file log (url, status, bytes, sha256) goes to <dest>/fetch_log.json.
"""
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://firms.modaps.eosdis.nasa.gov/data/country/{p}/{y}/{p}_{y}_Kazakhstan.csv"
PLAN = ([("modis", y) for y in range(2022, 2026)] + [("viirs-snpp", y) for y in range(2022, 2026)]      # group A
        + [("modis", y) for y in range(2001, 2022)] + [("viirs-snpp", y) for y in range(2012, 2022)]    # group B
        + [("viirs-noaa20", y) for y in range(2018, 2026)])
ALIASES = {"viirs-noaa20": ["viirs-noaa20", "viirs-jpss1"]}   # NOAA-20 folder name is not confirmed


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "steppeshield-harmony-fetch/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def main(dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    log = []
    for product, year in PLAN:
        entry = {"product": product, "year": year}
        for folder in ALIASES.get(product, [product]):
            url = BASE.format(p=folder, y=year)
            out = dest / Path(url).name
            entry["url"] = url
            if out.exists():
                data = out.read_bytes()
                entry.update(status="exists", file=out.name, bytes=len(data),
                             sha256=hashlib.sha256(data).hexdigest())
                break
            try:
                data = fetch(url)
            except urllib.error.HTTPError as e:
                entry.update(status=f"http {e.code}")
                continue
            except Exception as e:  # network trouble: record and go on
                entry.update(status=f"error {type(e).__name__}")
                continue
            if not data.startswith(b"latitude"):
                entry.update(status="not a FIRMS CSV")
                continue
            out.write_bytes(data)
            entry.update(status="ok", file=out.name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            break
        log.append(entry)
        print(f"{product} {year}: {entry['status']} {entry.get('bytes', '')}", flush=True)
        time.sleep(0.5)                 # be gentle with the FIRMS server
    (dest / "fetch_log.json").write_text(json.dumps(log, indent=1) + "\n", encoding="utf-8")
    ok = sum(e["status"] in ("ok", "exists") for e in log)
    print(f"{ok}/{len(log)} files, {sum(e.get('bytes', 0) for e in log) / 1e6:.1f} MB -> {dest}")


if __name__ == "__main__":
    main(sys.argv[1])
