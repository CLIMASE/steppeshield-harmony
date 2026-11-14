"""Static heat source mask from the FIRMS VIIRS archive for Kazakhstan (rule: data/static_mask/README.md).

  .venv\\Scripts\\python scripts\\build_static_mask.py [FIRMS_COUNTRY_DIR]

FIRMS_COUNTRY_DIR defaults to ..\\HARMONY_NEXT\\incoming\\firms_country (yearly viirs-snpp_* and viirs-jpss1_* files).
Writes data/static_mask/static_mask_v1.json. The FIRMS `type` field is not used by the rule, only compared.
"""
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony.static_mask import cell  # noqa: E402  (one cell definition for the build and the app)

OUT = REPO / "data/static_mask/static_mask_v1.json"
DEFAULT_DIR = REPO.parent / "HARMONY_NEXT/incoming/firms_country"
FILES = [(f"viirs-snpp_{y}_Kazakhstan.csv", "N") for y in range(2012, 2026)] + \
        [(f"viirs-jpss1_{y}_Kazakhstan.csv", "N20") for y in range(2018, 2026)]
SEASON = {12: "DJF", 1: "DJF", 2: "DJF", 3: "MAM", 4: "MAM", 5: "MAM",
          6: "JJA", 7: "JJA", 8: "JJA", 9: "SON", 10: "SON", 11: "SON"}
MIN_YEARS, MIN_RUN, MIN_WINTER_YEARS = 5, 3, 2
DATE = re.compile(r"(\d{4})-(\d{2})-\d{2}")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def longest_run(years):
    best = run = 0
    prev = None
    for y in sorted(years):
        run = run + 1 if prev is not None and y == prev + 1 else 1
        best, prev = max(best, run), y
    return best


def is_static_cell(c):
    """The pre-registered rule (README): >= 5 years with >= 3 in a row, all four seasons, winter in >= 2 years."""
    return (len(c["years"]) >= MIN_YEARS and longest_run(c["years"]) >= MIN_RUN and len(c["seasons"]) == 4
            and len(c["winter_years"]) >= MIN_WINTER_YEARS)


def accumulate(cells, path, satellite):
    """Add the file's detections to `cells` {(i, j): stats}; returns the row count. Fails on anything unexpected."""
    n = 0
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for rec in reader:
            n += 1
            where = f"{path.name}:{reader.line_num}"
            if None in rec or None in rec.values():
                raise ValueError(f"{where}: wrong number of fields")
            m = DATE.fullmatch(rec["acq_date"])
            if not m or rec["satellite"] != satellite or rec["type"] not in ("0", "1", "2", "3"):
                raise ValueError(f"{where}: unexpected acq_date/satellite/type "
                                 f"{rec['acq_date']!r} {rec['satellite']!r} {rec['type']!r}")
            year, month = int(m[1]), int(m[2])
            c = cells.setdefault(cell(float(rec["latitude"]), float(rec["longitude"])),
                                 {"n": 0, "n_type2": 0, "years": set(), "seasons": set(), "winter_years": set()})
            c["n"] += 1
            c["n_type2"] += rec["type"] == "2"
            c["years"].add(year)
            c["seasons"].add(SEASON[month])
            if SEASON[month] == "DJF":
                c["winter_years"].add(year)
    return n


def build(src_dir, files=FILES):
    cells, sources = {}, []
    for name, sat in files:
        path = Path(src_dir) / name
        rows = accumulate(cells, path, sat)
        sources.append({"file": name, "sha256": sha256(path), "rows": rows})
    static = sorted(k for k, c in cells.items() if is_static_cell(c))
    type2_cells = {k for k, c in cells.items() if c["n_type2"]}
    out_cells = [{"i": i, "j": j, "lat": round(i / 100 + 0.005, 3), "lon": round(j / 100 + 0.005, 3),
                  "n": cells[i, j]["n"], "n_type2": cells[i, j]["n_type2"], "years": sorted(cells[i, j]["years"]),
                  "seasons": sorted(cells[i, j]["seasons"]), "winter_years": sorted(cells[i, j]["winter_years"])}
                 for i, j in static]
    n_type2 = sum(c["n_type2"] for c in cells.values())
    return {
        "schema": "harmony_static_mask_v1",
        "note": "Пометка, не фильтр: подсчёты пилота маска не меняет. Правило зафиксировано в README до просмотра "
                "результата.",
        "rule": {"cell_deg": 0.01, "cell": "i = floor(lat*100), j = floor(lon*100)", "min_years": MIN_YEARS,
                 "min_consecutive_years": MIN_RUN, "seasons": "все 4 (DJF, MAM, JJA, SON по месяцу UTC-даты)",
                 "min_winter_years": MIN_WINTER_YEARS, "year": "календарный год UTC-даты детекции",
                 "uses_firms_type": False},
        "sources": sources,
        "comparison": {
            "cells_with_detections": len(cells),
            "static_cells": len(static),
            "static_cells_with_type2": sum(1 for k in static if k in type2_cells),
            "static_cells_mostly_type2": sum(1 for k in static if 2 * cells[k]["n_type2"] > cells[k]["n"]),
            "cells_with_type2": len(type2_cells),
            "type2_cells_static": len(type2_cells & set(static)),
            "detections": sum(c["n"] for c in cells.values()),
            "detections_in_static_cells": sum(cells[k]["n"] for k in static),
            "detections_type2": n_type2,
            "detections_type2_in_static_cells": sum(cells[k]["n_type2"] for k in static)},
        "cells": out_cells}


def dump(out):
    return json.dumps(out, ensure_ascii=False, indent=1) + "\n"


if __name__ == "__main__":
    out = build(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DIR)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(dump(out), encoding="utf-8")
    print(json.dumps(out["comparison"], indent=1))
