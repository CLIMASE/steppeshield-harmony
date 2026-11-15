"""Build the shipped files of the map layer «Семей 2023: восстановление» from the Semey recovery run.

  python -X utf8 scripts/build_semey_layer.py [work_dir] [--appeears DIR]

Reads (read-only): <work>/harmony_copy.sqlite (fetch_recovery_pc.py + analyze_recovery.py, docs/semey_recovery.md) and the
MCD64A1 1 km survey <appeears>/survey_burn_p*/ (sha256 checked by fetch_recovery_pc.survey). Writes:
  data/recovery/semey_2023_v1.json            whole-burn result per index + 200 burn points, primary index per point
                                              (forest -> EVI, else NDVI, as analyze_recovery.point_results)
  data/recovery/semey_2023_outline.geojson    burn outline: union of the 556 burned 1 km cells, traced cell edges
The rough recovery forecast (P50 from 2 seasons) is not copied: the layer must never show it as a date.
"""
import argparse
import json
import math
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import fetch_recovery as fr  # noqa: E402

OUT = REPO / "data/recovery"
BURN_ID, PRODUCT = "semey_ormany_2023", "MOD13Q1.061"


def outline(cells):
    """Closed rings around a set of (row, col) grid cells, cell (r, c) spanning [c-0.5, c+0.5] x [r-0.5, r+0.5].
    Vertices are integer corners: corner (vx, vy) is at col vx - 0.5, row vy - 0.5. Interior on the left (rows grow north): outer rings counter-clockwise, holes clockwise."""
    nxt = defaultdict(list)
    for r, c in cells:
        for (dr, dc), a, b in (((-1, 0), (c, r), (c + 1, r)), ((0, 1), (c + 1, r), (c + 1, r + 1)),
                               ((1, 0), (c + 1, r + 1), (c, r + 1)), ((0, -1), (c, r + 1), (c, r))):
            if (r + dr, c + dc) not in cells:
                nxt[a].append(b)
    rings = []
    while nxt:
        start = next(iter(nxt))
        ring, v = [start], start
        while True:
            w = nxt[v].pop()
            if not nxt[v]:
                del nxt[v]
            if w == start:
                break
            ring.append(w)
            v = w
        # drop straight-through corners
        rings.append([p for i, p in enumerate(ring)
                      if (ring[i - 1][0] - p[0]) * (ring[(i + 1) % len(ring)][1] - p[1])
                      != (ring[i - 1][1] - p[1]) * (ring[(i + 1) % len(ring)][0] - p[0])])
    return rings


def signed_area(ring):
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1])) / 2


def corner_lonlat(vx, vy, bbox=fr.BBOX, km=fr.GRID_KM):
    """Grid corner -> (lon, lat). fr.grid() steps lon per row by km at the row latitude; the corner uses its own
    latitude (differs from the neighbouring rows by < 10 m across the bbox)."""
    w, s = bbox[0], bbox[1]
    lat = s + (vy - 0.5) * km / 111.195
    return round(w + (vx - 0.5) * km / (111.195 * math.cos(math.radians(lat))), 5), round(lat, 5)


def build_outline(appeears):
    import fetch_recovery_pc as fpc
    pts = fr.grid()
    burned = fr.burned_points(fpc.survey(appeears), date.fromisoformat(fr.BURN["fire_date"]))
    rings = outline({(pts[i][2], pts[i][3]) for i in burned})
    lines = [[list(corner_lonlat(*v)) for v in ring + ring[:1]] for ring in rings]
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature",
        "properties": {"burn_id": BURN_ID, "fire_date": fr.BURN["fire_date"], "burned_cells_1km": len(burned),
                       "area_ha_grid": fr.area_ha(len(burned)),
                       "source": "MCD64A1.061 Burn_Date, 1 km point grid via NASA AppEEARS; burn day from 15 days "
                                 "before to 45 days after the fire day",
                       "method": "union of 1 km cells around burned grid points, traced cell edges; "
                                 "rings: outer counter-clockwise, holes clockwise",
                       "outer_rings": sum(signed_area(r) > 0 for r in rings),
                       "holes": sum(signed_area(r) < 0 for r in rings)},
        "geometry": {"type": "MultiLineString", "coordinates": lines}}]}


def build_points(db_path):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    burn = conn.execute("SELECT * FROM burn_area WHERE burn_id=?", (BURN_ID,)).fetchone()
    res = {(r["unit"], r["vi"]): json.loads(r["result_json"]) for r in conn.execute(
        "SELECT unit, vi, result_json FROM recovery_result WHERE burn_id=? AND product=?", (BURN_ID, PRODUCT))}

    def brief(r):
        d = r.get("deficit") or {}
        r4 = lambda x: None if x is None else round(x, 4)  # noqa: E731
        return {"status": r["status"], "d2024": r4(d.get("2024")), "d2026": r4(d.get("2026")), "tau": r4(r.get("tau"))}

    area = {vi: brief(res[("area", vi)]) for vi in ("evi", "ndvi")}
    a = res[("area", "evi")]
    points = []
    for p in conn.execute("SELECT * FROM recovery_point WHERE burn_id=? AND role='burn' ORDER BY point_id",
                          (BURN_ID,)):
        vi = "evi" if p["landcover_before"] == "forest" else "ndvi"
        points.append({"id": p["point_id"], "lat": p["lat"], "lon": p["lon"], "landcover": p["landcover_before"],
                       "vi": vi, **brief(res[(p["point_id"], vi)])})
    conn.close()
    return {"burn_id": BURN_ID, "name": burn["name"], "fire_date": burn["fire_date"], "product": PRODUCT,
            "area_ha_grid": burn["area_ha"], "reference_area_ha": burn["reference_area_ha"],
            "seasons_pre": a["seasons_pre"], "seasons_post": a["seasons_post"], "seasons_dropped": a["seasons_dropped"],
            "method": "recovery_rules_v1; d = burn minus control median of the season, pre-fire baseline removed; "
                      "point status on its primary index (forest EVI, else NDVI)",
            "area": area, "points": points}


if __name__ == "__main__":
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteppeShield/recovery"
    ap = argparse.ArgumentParser()
    ap.add_argument("work_dir", nargs="?", default=str(base / f"{BURN_ID}_pc"))
    ap.add_argument("--appeears", default=str(base / BURN_ID))
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    doc = build_points(Path(a.work_dir) / "harmony_copy.sqlite")
    (OUT / "semey_2023_v1.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    geo = build_outline(a.appeears)
    (OUT / "semey_2023_outline.geojson").write_text(json.dumps(geo, ensure_ascii=False), encoding="utf-8")
    print(f"{len(doc['points'])} points; outline {geo['features'][0]['properties']} -> {OUT}")
