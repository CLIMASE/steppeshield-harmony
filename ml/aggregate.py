"""Aggregate the FIRMS Kazakhstan archive to cell x ISO week x series x day/night (ml/PREREG.md §1–2).

  python -X utf8 ml/aggregate.py <firms_country_dir> [out.sqlite]

Series (never summed): S-NPP v2, NOAA-20 v2, Aqua per version branch (6.2 / 6.03 / 61.03). Terra is excluded.
Unique detections use the pilot duplicate key; cells use the pilot grid. Only positive cell-weeks exist in the
output — an absent cell-week is unknown, never zero. 2025 rows are written but flagged `holdout = 1`; training code
must filter `holdout = 0` (ml/models.py does).
"""
import csv
import hashlib
import json
import math
import sqlite3
import sys
from datetime import date
from pathlib import Path

R, C50, CELL = 6371.0088, math.cos(math.radians(50)), 10.0
SERIES = {"N": "snpp", "N20": "noaa20", "1": "noaa20", "Aqua": "aqua", "A": "aqua"}   # Terra/T excluded
HOLDOUT_YEAR = 2025
SCHEMA = """
CREATE TABLE IF NOT EXISTS cell_week(
  series TEXT NOT NULL, branch TEXT NOT NULL, dn TEXT NOT NULL CHECK(dn IN ('D','N')),
  cell_i INTEGER NOT NULL, cell_j INTEGER NOT NULL, iso_year INTEGER NOT NULL, iso_week INTEGER NOT NULL,
  n INTEGER NOT NULL CHECK(n > 0), tile TEXT NOT NULL, holdout INTEGER NOT NULL,
  PRIMARY KEY(series, branch, dn, cell_i, cell_j, iso_year, iso_week)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS source_file(name TEXT PRIMARY KEY, sha256 TEXT NOT NULL, rows INTEGER NOT NULL,
  used INTEGER NOT NULL, excluded TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


def cell(lat, lon, size=CELL, shift=0.0):
    """Pilot grid; `size` (km) and `shift` (fraction of a cell, both axes) only for the PREREG §7 robustness runs."""
    return (math.floor(R * C50 * math.radians(lon) / size + shift),
            math.floor(R * math.sin(math.radians(lat)) / C50 / size + shift))


def tile_of(ci, cj, size=CELL, shift=0.0):
    """1°x1° block of the cell centre (bootstrap blocks, PREREG §5): one tile per cell, never per detection."""
    lon = math.degrees((ci + 0.5 - shift) * size / (R * C50))
    lat = math.degrees(math.asin(max(-1.0, min(1.0, (cj + 0.5 - shift) * size * C50 / R))))
    return f"{math.floor(lat)}_{math.floor(lon)}"


def keep_record(rec, series, variant):
    """Quality/type filters of the robustness variants (PREREG §1, §7). The main run keeps everything."""
    if variant.get("type0") and rec.get("type", "0") != "0":
        return False
    conf = rec["confidence"].strip().lower()
    if variant.get("confidence") == "nominal_high":       # VIIRS n,h / MODIS >= 30
        return conf in ("n", "h", "nominal", "high") if series != "aqua" else conf.isdigit() and int(conf) >= 30
    if variant.get("confidence") == "high":               # VIIRS h / MODIS >= 80
        return conf in ("h", "high") if series != "aqua" else conf.isdigit() and int(conf) >= 80
    return True


def branch_of(series, version):
    if series != "aqua":
        return "v2" if version.split(".")[0] == "2" else f"v{version}"
    return {"6.2": "6.2", "6.03": "6.03", "61.03": "61.03"}.get(version, f"other:{version}")


def main(src, out="ml/cellweek.sqlite", variant=None):
    variant = variant or {}
    size, shift = float(variant.get("cell_km", CELL)), float(variant.get("shift", 0.0))
    src, out = Path(src), Path(out)
    if out.exists():
        out.unlink()
    db = sqlite3.connect(out)
    db.executescript(SCHEMA)
    counts, seen = {}, set()
    for f in sorted(src.glob("*_Kazakhstan.csv")):
        data = f.read_bytes()
        rows = used = 0
        excluded = {}
        with open(f, newline="", encoding="utf-8") as fh:
            for rec in csv.DictReader(fh):
                rows += 1
                series = SERIES.get(rec["satellite"])
                if series is None:
                    excluded[rec["satellite"]] = excluded.get(rec["satellite"], 0) + 1
                    continue
                if rec["daynight"] not in ("D", "N"):
                    excluded["bad_daynight"] = excluded.get("bad_daynight", 0) + 1
                    continue
                if not keep_record(rec, series, variant):
                    excluded["variant_filter"] = excluded.get("variant_filter", 0) + 1
                    continue
                lat, lon = float(rec["latitude"]), float(rec["longitude"])
                key = (series, rec["acq_date"], rec["acq_time"].zfill(4), rec["daynight"], lat, lon)
                if key in seen:
                    continue
                seen.add(key)
                y, w, _ = date.fromisoformat(rec["acq_date"]).isocalendar()
                ci, cj = cell(lat, lon, size, shift)
                k = (series, branch_of(series, rec["version"]), rec["daynight"], ci, cj, y, w)
                counts[k] = counts.get(k, 0) + 1
                used += 1
        db.execute("INSERT INTO source_file VALUES(?,?,?,?,?)",
                   (f.name, hashlib.sha256(data).hexdigest(), rows, used, json.dumps(excluded)))
        print(f"{f.name}: {rows} rows, {used} used, excluded {excluded}", flush=True)
    db.executemany("INSERT INTO cell_week VALUES(?,?,?,?,?,?,?,?,?,?)",
                   [(s, b, dn, ci, cj, y, w, n, tile_of(ci, cj, size, shift), int(y >= HOLDOUT_YEAR))
                    for (s, b, dn, ci, cj, y, w), n in counts.items()])
    prereg = Path(__file__).with_name("PREREG.md").read_bytes()
    db.execute("INSERT INTO meta VALUES('variant', ?)", (json.dumps(variant, sort_keys=True),))
    db.executemany("INSERT INTO meta VALUES(?,?)", [("prereg_sha256", hashlib.sha256(prereg).hexdigest()),
                                                    ("holdout_year", str(HOLDOUT_YEAR))])
    db.commit()
    summary = db.execute("SELECT series, branch, dn, MIN(iso_year), MAX(iso_year), COUNT(*), SUM(n) FROM cell_week "
                         "GROUP BY 1,2,3 ORDER BY 1,2,3").fetchall()
    for r in summary:
        print(r)
    db.close()


if __name__ == "__main__":
    main(*sys.argv[1:])
