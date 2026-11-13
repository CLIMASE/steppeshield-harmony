"""Import a pilot snapshot (harmony_observation_pilot_v1) into SQLite.

Everything is validated before the first write (manifest hashes, CSV headers,
every record of the profile platforms); then the whole snapshot is written in
one transaction. Empty rows are stored as NULL counts, never 0.
"""
import csv
import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .db import PLATFORM_NAME, meta

SAT = {"Aqua": "aqua", "A": "aqua", "N": "snpp", "N20": "noaa20"}
EXCLUDED_SAT = {"Terra", "T"}
VIIRS_CONFIDENCE = {"l", "n", "h", "low", "nominal", "high"}
REQUIRED_COLUMNS = {"latitude", "longitude", "acq_date", "acq_time", "satellite",
                    "confidence", "version", "frp", "daynight"}


class IngestError(Exception):
    def __init__(self, errors):
        super().__init__(f"{len(errors)} contract violation(s); first: {errors[0]}")
        self.errors = errors


@dataclass(frozen=True)
class IngestResult:
    contract_sha256: str
    detections: int
    rows: int
    empty_rows: int
    excluded: dict
    conflicts: tuple = ()   # duplicate key with differing metadata: all source rows kept, reported here


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def det_id(platform_id, date_utc, hhmm, daynight, lat, lon):
    """Contract/T1 detection id: sha256 of compact JSON [platform,date,hhmm,daynight,lat,lon]."""
    key = [platform_id, date_utc, hhmm, daynight, lat, lon]
    return hashlib.sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()


def grid_cell(grid, lat, lon):
    c50 = math.cos(math.radians(grid["standard_parallel_degrees"]))
    r, size = grid["radius_km"], grid["cell_km"]
    return (math.floor(r * c50 * math.radians(lon) / size),
            math.floor(r * math.sin(math.radians(lat)) / c50 / size))


def _record_error(rec, platform_id):
    try:
        lat, lon = float(rec["latitude"]), float(rec["longitude"])
    except (TypeError, ValueError):
        return "invalid coordinates"
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return "coordinates out of range"
    t = rec["acq_time"]
    if not (re.fullmatch(r"[0-9]{1,4}", t) and int(t.zfill(4)[:2]) < 24 and int(t.zfill(4)[2:]) < 60):
        return f"invalid acq_time {t!r}"
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", rec["acq_date"]):
            raise ValueError
        date.fromisoformat(rec["acq_date"])
    except ValueError:
        return f"invalid acq_date {rec['acq_date']!r}"
    if rec["daynight"] not in ("D", "N"):
        return f"invalid daynight {rec['daynight']!r}"
    c = rec["confidence"]
    if platform_id == "aqua":
        if not re.fullmatch(r"[0-9]{1,3}", c) or int(c) > 100:
            return f"invalid MODIS confidence {c!r}"
    elif c not in VIIRS_CONFIDENCE:
        return f"invalid VIIRS confidence {c!r}"
    if rec["frp"]:
        try:
            if not math.isfinite(float(rec["frp"])):
                raise ValueError
        except ValueError:
            return f"invalid frp {rec['frp']!r}"
    return None


def _days(start, end_exclusive):
    d, e = date.fromisoformat(start), date.fromisoformat(end_exclusive)
    while d < e:
        yield d.isoformat()
        d += timedelta(days=1)


def _manifest(root, path):
    m = json.loads((root / path).read_text(encoding="utf-8"))
    return {e["path"]: e for e in (m if isinstance(m, list) else m.values())}


def ingest_pilot(conn, snapshot_dir):
    root = Path(snapshot_dir)
    contract_path = root / "completion/pilot_contract.json"
    contract_sha = file_sha256(contract_path)
    if meta(conn, "pilot_contract_sha256"):
        raise IngestError(["snapshot already imported into this database"])
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    if contract.get("schema_version") != "harmony_observation_pilot_v1":
        raise IngestError([f"unsupported contract schema {contract.get('schema_version')!r}"])
    grid, areas = contract["grid"], contract["geography"]["areas"]
    errors, batches, dets, rows, excluded, conflicts = [], {}, {}, [], {}, []
    sums = root / "SHA256SUMS.txt"
    if not sums.is_file():
        raise IngestError(["SHA256SUMS.txt: missing"])
    for line in sums.read_bytes().decode("ascii").splitlines():  # contract + manifests, not only CSVs
        if line.strip():
            digest, name = line.split(None, 1)
            name = name.strip().lstrip("*")
            if not (root / name).is_file() or file_sha256(root / name) != digest:
                errors.append(f"{name}: sha256 does not match SHA256SUMS.txt")
    events = []
    for ev in contract.get("availability_events", []):
        stop = datetime.fromisoformat(ev["delivery_stop_utc"])
        if stop.utcoffset() != timedelta(0):
            errors.append(f"contract: event {ev['id']} is not UTC")
        events.append((ev, stop.astimezone(timezone.utc)))

    for w in contract["windows"]:
        wdays = list(_days(w["start_inclusive"], w["end_exclusive"]))
        manifest = _manifest(root, w["input_manifest"])
        hits, src_platforms = {}, {}
        for src in w["sources"]:
            path, entry = root / src, manifest.get(src)
            src_platforms[src] = set()
            if entry is None:
                errors.append(f"{src}: not listed in {w['input_manifest']}")
                continue
            if not path.is_file():
                errors.append(f"{src}: missing")
                continue
            sha = file_sha256(path)
            if sha != entry["sha256"]:
                errors.append(f"{src}: sha256 does not match manifest")
                continue
            with open(path, newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                header = reader.fieldnames or []
                missing = REQUIRED_COLUMNS - set(header)
                if missing or len(set(header)) != len(header):
                    errors.append(f"{src}: bad header (missing {sorted(missing)}, duplicates "
                                  f"{len(header) - len(set(header))})")
                    continue
                n = 0
                for rec in reader:
                    n += 1
                    if None in rec or None in rec.values():
                        errors.append(f"{src}:{reader.line_num}: wrong number of fields")
                        continue
                    sat = rec["satellite"]
                    p = SAT.get(sat)
                    if sat in EXCLUDED_SAT or (p is not None and p not in w["platforms"]):
                        excluded[sat] = excluded.get(sat, 0) + 1
                        continue
                    if p is None:
                        errors.append(f"{src}:{reader.line_num}: unknown satellite {sat!r}")
                        continue
                    src_platforms[src].add(p)
                    err = _record_error(rec, p)
                    if err:
                        errors.append(f"{src}:{reader.line_num}: {err}")
                        continue
                    if rec["acq_date"] not in wdays:
                        continue
                    lat, lon = float(rec["latitude"]), float(rec["longitude"])
                    for a in w["areas"]:
                        west, south, east, north = areas[a]
                        if not (west <= lon < east and south <= lat < north):
                            continue
                        hhmm = rec["acq_time"].zfill(4)
                        i = det_id(p, rec["acq_date"], hhmm, rec["daynight"], lat, lon)
                        cell = grid_cell(grid, lat, lon)
                        hits.setdefault((a, rec["acq_date"], rec["daynight"], p), {})[i] = cell
                        prev = dets.get(i)
                        if prev and (prev["frp"], prev["confidence"], prev["type"], prev["version"]) != (
                                float(rec["frp"]) if rec["frp"] else None, rec["confidence"],
                                rec.get("type"), rec["version"]):
                            conflicts.append(f"{i}: {prev['sources'][0]} vs {src}:{reader.line_num}")
                        d = dets.setdefault(i, {
                            "platform": PLATFORM_NAME[p], "product": w["data_kind"],
                            "acq_utc": f"{rec['acq_date']}T{hhmm[:2]}:{hhmm[2:]}:00Z",
                            "acq_date": rec["acq_date"], "daynight": rec["daynight"],
                            "lat": lat, "lon": lon, "cell": cell,
                            "frp": float(rec["frp"]) if rec["frp"] else None,
                            "confidence": rec["confidence"], "type": rec.get("type"),
                            "version": rec["version"], "region_id": a,
                            "batch_id": sha[:16], "sources": []})
                        d["sources"].append((src, reader.line_num))
                if entry.get("rows") is not None and n != entry["rows"]:
                    errors.append(f"{src}: {n} rows, manifest says {entry['rows']}")
                batches[sha[:16]] = (src, sha, f"firms_csv:{','.join(sorted(reader.fieldnames))}", n)

        partial = w.get("source_partial_dates", {})
        for a in w["areas"]:
            for d in wdays:
                for dn in ("D", "N"):
                    for p in w["platforms"]:
                        found = hits.get((a, d, dn, p), {})
                        srcs = [s for s in w["sources"] if p in src_platforms[s]]
                        if not srcs:
                            errors.append(f"{w['id']}: no source snapshot for platform {p}")
                        flags = ["positive_records_present" if found else "positive_records_absent_in_snapshot"]
                        ev_ids = []
                        for ev, stop in events:
                            stop_day = stop.date().isoformat()
                            if ev["platform"] == p and d >= stop_day:
                                flags.append("delivery_stop_during_date" if d == stop_day
                                             else "delivery_stop_before_date")
                                ev_ids.append(ev["id"])
                        versions = sorted({v for s in srcs for v in manifest.get(s, {}).get("versions", [])})
                        rows.append((
                            w["id"], a, d, dn, PLATFORM_NAME[p], w["data_kind"],
                            len(found) or None, len(set(found.values())) or None,
                            "coverage_unknown",
                            "positive_detection_present" if found else "positive_record_absent_observation_unknown",
                            json.dumps(flags), json.dumps(ev_ids),
                            json.dumps([s for s in srcs if d in partial.get(s, [])]),
                            json.dumps(srcs), json.dumps(versions)))

    if errors:
        raise IngestError(errors)

    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    with conn:
        conn.executemany("INSERT INTO ingest_batch VALUES(?,?,?,?,?,?)",
                         [(b, s, sha, schema, n, now) for b, (s, sha, schema, n) in batches.items()])
        for i, d in dets.items():
            cur = conn.execute(
                "INSERT INTO detection(det_id,platform,product,acq_utc,acq_date,daynight,lat,lon,"
                "cell_i,cell_j,frp,confidence,type,version,region_id,batch_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (i, d["platform"], d["product"], d["acq_utc"], d["acq_date"], d["daynight"], d["lat"],
                 d["lon"], d["cell"][0], d["cell"][1], d["frp"], d["confidence"], d["type"],
                 d["version"], d["region_id"], d["batch_id"]))
            conn.executemany("INSERT INTO detection_source VALUES(?,?,?)",
                             [(i, s, line) for s, line in d["sources"]])
            if meta(conn, "rtree") == "1":
                conn.execute("INSERT INTO detection_rtree VALUES(?,?,?,?,?)",
                             (cur.lastrowid, d["lon"], d["lon"], d["lat"], d["lat"]))
        conn.executemany("INSERT INTO observation_row VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.executemany("INSERT INTO source_event VALUES(?,?,?,?,?,?)", [
            (ev["id"], PLATFORM_NAME[ev["platform"]], ev["delivery_stop_utc"], None,
             "delivery_stop", ev.get("meaning")) for ev, _ in events])
        conn.execute("INSERT INTO meta VALUES('pilot_contract_sha256', ?)", (contract_sha,))
        conn.execute("INSERT INTO meta VALUES('pilot_duplicate_conflicts', ?)", (json.dumps(conflicts),))
    return IngestResult(contract_sha, len(dets), len(rows),
                        sum(1 for r in rows if r[6] is None), excluded, tuple(conflicts))


ML_FIELDS = ("cell_i", "cell_j", "iso_week", "platform", "daynight", "model_version", "expected", "p_lower", "p_upper",
             "observed", "above_norm", "source_sensitive", "in_training")


def ingest_ml_layer(conn, path):
    """Replace the experimental ML layer (anomaly_score) with data/ml/layer_v1.json; validated before writing."""
    sha = file_sha256(path)
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    errors = [] if doc.get("layer") == "harmony_ml_layer_v1" and doc.get("is_anomaly") is False else ["bad layer header"]
    rows = doc.get("rows", [])
    labels = {(r.get("cell_i"), r.get("cell_j"), r.get("iso_week"), r.get("daynight"), r.get("platform")):
              r.get("above_norm") for r in rows}
    for n, r in enumerate(rows):
        if set(r) != set(ML_FIELDS):
            errors.append(f"row {n}: fields {sorted(set(r) ^ set(ML_FIELDS))}")
            continue
        week_ok = bool(re.fullmatch(r"[0-9]{4}-W[0-9]{2}", r["iso_week"]))
        try:
            date.fromisocalendar(int(r["iso_week"][:4]), int(r["iso_week"][6:]), 1)
        except ValueError:
            week_ok = False
        k = (r["cell_i"], r["cell_j"], r["iso_week"], r["daynight"])
        a, b = labels.get(k + ("S-NPP",)), labels.get(k + ("NOAA-20",))
        sens = None if a is None or b is None or r["platform"] == "Aqua" else a != b
        if not (week_ok and r["platform"] in PLATFORM_NAME.values() and r["daynight"] in ("D", "N")
                and r["observed"] > 0 and r["p_lower"] <= r["expected"] <= r["p_upper"]
                and r["above_norm"] == (r["observed"] > r["p_upper"] and r["observed"] >= 3)
                and r["source_sensitive"] == sens):
            errors.append(f"row {n}: invalid values or labels")
    if errors:
        raise IngestError(errors)
    with conn:
        conn.execute("DELETE FROM anomaly_score")
        conn.executemany("INSERT INTO anomaly_score VALUES(?,?,?,?,?,?,?,?,?,?,?,0,?,?)", [
            (r["cell_i"], r["cell_j"], r["iso_week"], r["platform"], r["daynight"], r["model_version"], r["expected"],
             r["p_lower"], r["p_upper"], r["observed"], int(r["above_norm"]),
             None if r["source_sensitive"] is None else int(r["source_sensitive"]), int(r["in_training"]))
            for r in doc["rows"]])
        conn.execute("INSERT OR REPLACE INTO meta VALUES('ml_layer_sha256', ?)", (sha,))
    return len(doc["rows"])


# ---- post-fire recovery: AppEEARS point samples ---------------------------------------------------------------
VI_FILL_LIMIT = 1.5     # AppEEARS CSV values are scaled (-0.2..1); raw integers (x10000) are scaled here


VI_FILLS = {-3000.0, -15000.0, -13000.0}


def _vi(value, raw=False):
    """raw = the column holds stored integers (x10000), decided per column, never per cell."""
    if value in (None, ""):
        return None
    v = float(value)
    if v in VI_FILLS:
        return None
    if raw:
        v = v * 0.0001
    return v if -0.2 <= v <= 1.0 else None          # out-of-range becomes unknown, never 0


def _raw_column(values):
    return any(abs(float(x)) > VI_FILL_LIMIT and float(x) not in VI_FILLS for x in values if x not in (None, ""))


def _product_columns(header):
    """{product: {"ndvi": col, "evi": col, "reliability": col}} from AppEEARS names like
    MOD13Q1_061__250m_16_days_NDVI (EVI2 is ignored)."""
    out = {}
    for col in header:
        parts = col.split("_")
        if len(parts) < 3 or not parts[1].isdigit():
            continue
        product = f"{parts[0]}.{parts[1]}"
        low = col.lower()
        key = ("ndvi" if low.endswith("_ndvi") else "evi" if low.endswith("_evi")
               else "reliability" if low.endswith("pixel_reliability") else None)
        if key:
            out.setdefault(product, {})[key] = col
    return out


def ingest_recovery(conn, burn, points_csv, results_csvs):
    """burn: {"burn_id", "name", "fire_date", "area_ha", "reference_area_ha", "source", "note"}.
    points_csv: point_id, role (burn|control), lat, lon, landcover_before, landcover_now.
    results_csvs: AppEEARS point-sample CSVs (ID, Category, Latitude, Longitude, Date, <product layers>).
    Validated before the first write; re-importing the same file is a no-op."""
    from .recovery import LANDCOVER
    errors, points, obs, sources, keys = [], {}, [], [], set()
    with open(points_csv, newline="", encoding="utf-8-sig") as f:      # Excel CSVs carry a BOM
        for n, r in enumerate(csv.DictReader(f), start=2):
            try:
                if r["role"] not in ("burn", "control"):
                    raise ValueError(f"role {r['role']!r}")
                lcs = (r.get("landcover_before") or None, r.get("landcover_now") or None)
                bad = [x for x in lcs if x is not None and x not in LANDCOVER]
                if bad:
                    raise ValueError(f"landcover {bad} not in {sorted(LANDCOVER)}")
                if r["point_id"] in points:
                    raise ValueError(f"duplicate point_id {r['point_id']!r}")
                points[r["point_id"]] = (r["role"], float(r["lat"]), float(r["lon"]), *lcs)
            except (KeyError, ValueError) as e:
                errors.append(f"{Path(points_csv).name}:{n}: {e}")
    roles = {v[0] for v in points.values()}
    if not errors and roles != {"burn", "control"}:
        errors.append(f"{Path(points_csv).name}: needs burn and control points, got {sorted(roles)}")
    try:
        date.fromisoformat(burn["fire_date"])
    except (KeyError, ValueError):
        errors.append("burn: fire_date must be YYYY-MM-DD")
    for path in results_csvs:
        sha = file_sha256(path)
        rows = 0
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            cols = _product_columns(reader.fieldnames or [])
            records = list(reader)
        incomplete = [p for p, c in cols.items() if not {"ndvi", "reliability"} <= set(c)]
        if incomplete:
            errors.append(f"{Path(path).name}: products without NDVI or pixel reliability: {incomplete}")
            continue
        if not cols or not {"ID", "Date"} <= set(reader.fieldnames or []):
            errors.append(f"{Path(path).name}: not an AppEEARS point sample with NDVI and pixel reliability")
            continue
        raw = {col: _raw_column([r[col] for r in records]) for c in cols.values() for k, col in c.items()
               if k in ("ndvi", "evi")}
        for n, r in enumerate(records, start=2):
            rows += 1
            if r["ID"] not in points:
                errors.append(f"{Path(path).name}:{n}: point {r['ID']!r} not in the points file")
                continue
            try:
                d = date.fromisoformat(r["Date"][:10]).isoformat()
                for product, c in cols.items():
                    key = (r["ID"], product, d)
                    if key in keys:
                        raise ValueError(f"duplicate observation {key}")
                    keys.add(key)
                    rel = r[c["reliability"]]
                    obs.append((burn["burn_id"], r["ID"], product, d, _vi(r[c["ndvi"]], raw[c["ndvi"]]),
                                _vi(r[c["evi"]], raw[c["evi"]]) if "evi" in c else None,
                                int(float(rel)) if rel != "" else None))
            except ValueError as e:
                errors.append(f"{Path(path).name}:{n}: {e}")
        sources.append((burn["burn_id"], Path(path).name, sha, rows))
    if errors:
        raise IngestError(errors)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    reburns = sorted(burn.get("reburn_dates") or [])
    for x in reburns:
        try:
            date.fromisoformat(x)
        except (TypeError, ValueError):
            raise IngestError([f"burn: reburn date {x!r} must be YYYY-MM-DD"]) from None
    with conn:   # an import replaces the whole burn: nothing stale survives a changed points or results file
        for table in ("recovery_result", "recovery_obs", "recovery_source", "recovery_point", "burn_area"):
            conn.execute(f"DELETE FROM {table} WHERE burn_id=?", (burn["burn_id"],))
        conn.execute("INSERT INTO burn_area VALUES(?,?,?,?,?,?,?,?)",
                     (burn["burn_id"], burn["name"], burn["fire_date"], burn.get("area_ha"),
                      burn.get("reference_area_ha"), burn["source"], burn.get("note"), json.dumps(reburns)))
        conn.executemany("INSERT INTO recovery_point VALUES(?,?,?,?,?,?,?)",
                         [(burn["burn_id"], pid, *v) for pid, v in points.items()])
        conn.executemany("INSERT INTO recovery_obs VALUES(?,?,?,?,?,?,?)", obs)
        conn.executemany("INSERT INTO recovery_source VALUES(?,?,?,?,?)",
                         [(*s, now) for s in sources])
    return {"points": len(points), "observations": len(obs), "products": sorted({o[2] for o in obs})}
