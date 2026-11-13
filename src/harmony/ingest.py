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
