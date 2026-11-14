"""Oblast borders of Kazakhstan (OSM admin_level 4, current after the 2022 reform) as a small display layer.

  .venv\\Scripts\\python scripts\\build_boundaries.py RAW_DIR      # fetch once from Overpass into RAW_DIR, then build
  .venv\\Scripts\\python scripts\\build_boundaries.py RAW_DIR --offline   # rebuild from RAW_DIR/overpass.json

Writes data/boundaries/kz_oblasts.json: unique border lines (each OSM way once, simplified to ~100 m) and one label
point per oblast. Display only: the pilot regions "east"/"north" stay the contract rectangles; nothing is counted
by these borders. Data © OpenStreetMap contributors, ODbL 1.0 (the file carries the notice).
"""
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "data/boundaries/kz_oblasts.json"
OVERPASS = "https://overpass-api.de/api/interpreter"
QUERY = """[out:json][timeout:300];
area["ISO3166-1"="KZ"][admin_level=2]->.kz;
rel(area.kz)["boundary"="administrative"]["admin_level"="4"];
out geom;"""
TOL_KM = 0.1


def simplify(pts, tol_km=TOL_KM):
    """Douglas–Peucker on lon/lat with an equirectangular km metric (fine for 100 m tolerance)."""
    if len(pts) < 3:
        return pts
    k = math.cos(math.radians(sum(p[1] for p in pts) / len(pts))) * 111.195
    xy = [(p[0] * k, p[1] * 111.195) for p in pts]
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = xy[a], xy[b]
        dx, dy = bx - ax, by - ay
        n2 = dx * dx + dy * dy
        best, idx = -1.0, None
        for i in range(a + 1, b):
            px, py = xy[i]
            t = 0.0 if n2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / n2))
            d = math.hypot(px - ax - t * dx, py - ay - t * dy)     # to the segment, not the infinite line
            if d > best:
                best, idx = d, i
        if idx is not None and best > tol_km:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k_ in zip(pts, keep) if k_]


def build(raw):
    lines, seen, oblasts = [], set(), []
    for rel in sorted(raw["elements"], key=lambda e: e["id"]):
        if rel.get("type") != "relation":
            continue
        tags = rel.get("tags", {})
        if not tags.get("ISO3166-2", "").startswith("KZ-"):   # area queries also return neighbours across the border
            continue
        verts, centre = [], None
        for m in rel.get("members", []):
            if m.get("type") == "node" and m.get("role") in ("label", "admin_centre") and "lat" in m:
                if centre is None or m["role"] == "label":
                    centre = [round(m["lon"], 3), round(m["lat"], 3)]
                continue
            # inner ways are skipped on purpose: every enclave (Almaty, Astana, ...) has its own relation
            if m.get("type") != "way" or m.get("role") not in ("outer", ""):
                continue
            if not m.get("geometry"):
                sys.exit(f"relation {rel['id']}: way {m.get('ref')} has no geometry; re-fetch")
            pts = [(round(g["lon"], 5), round(g["lat"], 5)) for g in m["geometry"]]
            verts += pts
            if m["ref"] not in seen:                 # a border shared by two oblasts is drawn once
                seen.add(m["ref"])
                lines.append(simplify(pts))
        if verts:
            oblasts.append({"osm_relation": rel["id"], "name": tags.get("name:ru") or tags.get("name"),
                            "name_kk": tags.get("name:kk") or tags.get("name"),
                            # label node, else the oblast capital (inside by definition), else the vertex mean
                            "label": centre or [round(sum(p[0] for p in verts) / len(verts), 3),
                                                round(sum(p[1] for p in verts) / len(verts), 3)]})
    return {"schema": "harmony_boundaries_v1", "source": "OpenStreetMap, Overpass API, admin_level=4 in KZ",
            "attribution": "© OpenStreetMap contributors", "license": "ODbL 1.0 (opendatacommons.org/licenses/odbl/)",
            "osm_base": raw.get("osm3s", {}).get("timestamp_osm_base"), "simplify_km": TOL_KM,
            "oblasts": oblasts, "lines": [[list(p) for p in ln] for ln in lines]}


def main(raw_dir, offline=False):
    raw_path = Path(raw_dir) / "overpass.json"
    if not offline:
        Path(raw_dir).mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": QUERY}).encode(),
                                     headers={"User-Agent": "harmony-boundaries-build"})
        for attempt in range(6):
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    raw_path.write_bytes(r.read())
                break
            except OSError as e:                     # network drops here are common; retry
                print(f"overpass: {e}; retry", flush=True)
                time.sleep(30 * (attempt + 1))
        else:
            sys.exit("overpass: no answer after retries")
    out = build(json.loads(raw_path.read_text(encoding="utf-8")))
    if not 17 <= len(out["oblasts"]) <= 20:          # 17 oblasts since 2022 (+ cities of republican status)
        sys.exit(f"unexpected oblast count {len(out['oblasts'])}: {[o['name'] for o in out['oblasts']]}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(out['oblasts'])} oblasts, {len(out['lines'])} lines, "
          f"{sum(map(len, out['lines']))} vertices, {OUT.stat().st_size // 1024} KB, osm_base {out['osm_base']}")


if __name__ == "__main__":
    main(sys.argv[1], "--offline" in sys.argv)
