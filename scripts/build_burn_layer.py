"""Build data/ml/burns_veg2_v1.json: measured recovery of the 463 vegetation-study-v2 burns, for the map layer.

  python -X utf8 scripts/build_burn_layer.py

Measurements only (R_k from rows.csv, see ml/veg2/PREREG_VEG2.md); the v2 forecast model is not used.
ml/veg2/results/fire_dates.csv (point_id, fire_date; copied once from points.csv of the v2 work dir) adds the fire date.
"""
import csv
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "data/ml/burns_veg2_v1.json"
ROWS, DATES = REPO / "ml/veg2/results/rows.csv", REPO / "ml/veg2/results/fire_dates.csv"


def build(rows_csv=ROWS, dates_csv=DATES):
    with open(dates_csv, encoding="utf-8", newline="") as f:
        dates = {r["point_id"]: r["fire_date"] for r in csv.DictReader(f)}
    burns = {}
    with open(rows_csv, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            b = burns.setdefault(r["point_id"], {
                "point_id": r["point_id"], "lat": float(r["lat"]), "lon": float(r["lon"]),
                "fire_year": int(r["fire_year"]), "fire_date": dates[r["point_id"]],
                "R_1": None, "R_2": None, "R_3": None, "drop_q": round(float(r["drop_q"]), 3)})
            b[f"R_{int(r['k'])}"] = round(float(r["y"]), 3)
    return {"source": "ml/veg2/results/rows.csv (vegetation study v2, measured R_k; not a forecast)",
            "R_k": "season (May-Sep) median of burn/control NDVI in fire year + k over its 3-year pre-fire mean; "
                   "null = not measured (no MOD13Q1 July-October 2025 on Planetary Computer, or season not over)",
            "burns": sorted(burns.values(), key=lambda b: b["point_id"])}


if __name__ == "__main__":
    doc = build()
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(doc['burns'])} burns -> {OUT}")
