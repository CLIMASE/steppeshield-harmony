"""Export the current FilterState as the pilot trio: calendar CSV + metadata.json + trace.json (spec T3, contract
"exports"). Same fields and encoding as the shipped pilot files: lists are compact JSON strings, null is an empty
field, booleans are true/false, CRLF line ends. With the filter covering the whole pilot, the CSV is byte-identical
to pilot_calendar.csv and the trace equals pilot_trace.json.
"""
import csv
import io
import json
from datetime import timedelta
from pathlib import Path

from .db import PLATFORM_NAME
from .paths import data_dir

FILES = ("calendar.csv", "metadata.json", "trace.json")


def _pilot():
    # ponytail: reads the bundled pilot snapshot (the only data source today); switch to the DB once other
    # snapshots are imported.
    root = data_dir() / "pilot_v1/completion"
    cal = json.loads((root / "pilot_calendar.json").read_text(encoding="utf-8"))
    trace = json.loads((root / "pilot_trace.json").read_text(encoding="utf-8"))
    header = (root / "pilot_calendar.csv").read_text(encoding="utf-8").splitlines()[0].split(",")
    return cal, trace, header


def select_rows(rows, fs):
    if fs.bbox is not None or fs.min_confidence is not None:   # same refusals as the window calendar
        raise ValueError("export works per region and for all confidence classes; clear bbox / confidence")
    d0, d1 = fs.date_from.isoformat(), fs.date_to.isoformat()
    return [r for r in rows
            if d0 <= r["date_utc"] < d1 and PLATFORM_NAME[r["platform"]] in fs.platforms
            and r["daynight"] in fs.daynight and r["data_kind"] in fs.products
            and (fs.region_ids is None or r["area_id"] in fs.region_ids)
            and (fs.show_empty_rows or r["positive_count"] is not None)]


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return str(v)


def build(fs):
    """Return {file name: bytes} for the three export files."""
    cal, trace, header = _pilot()
    rows = select_rows(cal["rows"], fs)
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow([_cell(r[k]) for k in header])
    refs = {d for r in rows for d in r["detection_refs"]}
    meta = {k: v for k, v in cal.items() if k != "rows"}
    last = (fs.date_to - timedelta(days=1)).isoformat()
    meta["export_filter"] = {**fs.to_json(), "dates_inclusive": [fs.date_from.isoformat(), last],
                             "digest": fs.digest(), "rows": len(rows), "detections": len(refs)}
    # trace input_audit and metadata manifests/events stay whole-pilot: they describe the snapshot, not the subset
    sub = {**trace, "detections": {k: v for k, v in trace["detections"].items() if k in refs}}
    # same encoding as the shipped JSON: indent 2, CRLF, trailing CRLF
    dump = lambda o: (json.dumps(o, ensure_ascii=False, indent=2) + "\n").replace("\n", "\r\n").encode("utf-8")  # noqa: E731
    return {"calendar.csv": buf.getvalue().encode("utf-8"), "metadata.json": dump(meta), "trace.json": dump(sub)}


def write(fs, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in build(fs).items():
        (folder / name).write_bytes(data)
    return [folder / n for n in FILES]


# ---- GeoJSON (RFC 7946): WGS84, [lon, lat], UTF-8; opens in QGIS / ArcGIS ------------------------------------------
# Shapefile: the same layers as one .zip each, by the stdlib writer in shapefile.py (DECISIONS.md 2026-11-15).
GEOJSON_FILES = ("detections.geojson", "burns_recovery.geojson", "recovery_points.geojson")


def collection(features, source, description_ru):
    """FeatureCollection with foreign members `source`, `generated_utc`, `description_ru` (RFC 7946 §6.1)."""
    from datetime import datetime, timezone
    return {"type": "FeatureCollection", "source": source, "description_ru": description_ru,
            "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "features": features}


def point(lon, lat, props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


def geojson_bytes(fc):
    return json.dumps(fc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def detections_geojson(fs):
    """Fire detections behind the exported calendar rows: the same set as trace.json of build(fs)."""
    cal, trace, _ = _pilot()
    refs = {d for r in select_rows(cal["rows"], fs) for d in r["detection_refs"]}
    feats = []
    for k in sorted(refs):
        d = trace["detections"][k]
        raw = d["source_rows"][0]
        rec = raw["raw_record"]
        hhmm = d["time_utc_hhmm"]
        feats.append(point(d["longitude"], d["latitude"], {
            "id": k, "date_utc": d["date_utc"], "time_utc": f"{hhmm[:2]}:{hhmm[2:]}", "platform": d["platform"],
            "satellite": rec.get("satellite"), "instrument": rec.get("instrument"), "version": rec.get("version"),
            "frp_mw": _num(rec.get("frp")), "confidence": rec.get("confidence") or None, "daynight": d["daynight"],
            "source": f"{raw['source']}:{raw['line']}",
            "description_ru": f"Термоточка {d['date_utc']} {hhmm[:2]}:{hhmm[2:]} UTC, {rec.get('satellite')} "
                              f"{rec.get('instrument')}, FRP {rec.get('frp') or '—'} МВт"}))
    return collection(feats, "NASA FIRMS MODIS/VIIRS, pilot_v1 snapshot; filter " + fs.digest(),
                      "Термоточки текущего фильтра (обнаружения спутников, не подтверждённые пожары)")


def burns_geojson():
    """463 burns with measured recovery R_k (vegetation study v2), or None when the data file is absent."""
    p = data_dir() / "ml/burns_veg2_v1.json"
    if not p.is_file():
        return None
    doc = json.loads(p.read_text(encoding="utf-8"))
    feats = [point(b["lon"], b["lat"], {
        "id": b["point_id"], "fire_year": b["fire_year"], "fire_date": b["fire_date"],
        "r_1": b["R_1"], "r_2": b["R_2"], "r_3": b["R_3"], "source": "veg2",
        "description_ru": "Гарь: зелень относительно несгоревших соседей (NDVI), до пожара = 1; измерение, не прогноз"})
        for b in doc["burns"]]
    return collection(feats, doc.get("source", "ml/veg2"), "Восстановление гарей (измерено MODIS NDVI)")


def recovery_points_geojson(conn):
    """Burn and control points of the recovery study (e.g. Semey) from the DB, or None when there are none."""
    rs = conn.execute("SELECT p.*, b.name, b.fire_date FROM recovery_point p JOIN burn_area b USING(burn_id) "
                      "ORDER BY p.burn_id, p.point_id").fetchall()
    if not rs:
        return None
    feats = [point(r["lon"], r["lat"], {
        "id": f"{r['burn_id']}/{r['point_id']}", "burn_id": r["burn_id"], "burn_name": r["name"],
        "fire_date": r["fire_date"], "role": r["role"], "landcover_before": r["landcover_before"],
        "landcover_now": r["landcover_now"], "source": "recovery_point",
        "description_ru": f"{r['name']}: {'точка гари' if r['role'] == 'burn' else 'контрольная точка'}"}) for r in rs]
    return collection(feats, "HARMONY DB recovery_point", "Точки исследования восстановления гарей")


def _layers(fs, conn):
    fcs = (detections_geojson(fs), burns_geojson(), recovery_points_geojson(conn) if conn is not None else None)
    return [(name.removesuffix(".geojson"), fc) for name, fc in zip(GEOJSON_FILES, fcs) if fc is not None]


def write_geojson(fs, folder, conn=None, shapefile=False):
    """detections.geojson always; burns_recovery / recovery_points only when that data exists. With shapefile=True
    the same layers go to <layer>_shp.zip instead. Returns paths."""
    from . import shapefile as shp
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for stem, fc in _layers(fs, conn):
        name, data = (f"{stem}_shp.zip", shp.zip_bytes(fc, stem)) if shapefile else (f"{stem}.geojson",
                                                                                    geojson_bytes(fc))
        (folder / name).write_bytes(data)
        out.append(folder / name)
    return out
