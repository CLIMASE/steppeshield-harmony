"""Pilot data oracle for SteppeShield HARMONY.

Independently recomputes the pilot calendar (harmony_observation_pilot_v1) from
the raw FIRMS CSV snapshots, manifests and pilot_contract.json, then compares it
field by field with the shipped calendar CSV/JSON and trace. Standard library
only. Never imports the application package and never runs the research
scripts in the snapshot.

Usage: python -X utf8 oracle/pilot_oracle.py [snapshot_dir]
Exit code 0 = all checks pass, 1 = at least one failure (JSON report on stdout).
"""
import csv
import hashlib
import json
import math
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent / "data" / "pilot_v1"
# Pinned: SHA256SUMS.txt lives next to the data, so its own hash must come from outside.
SHA256SUMS_SHA256 = "9cd8f75966fe380316e87d209a6a6824ec414b7931530f674461fdc659945eac"
EXPECTED = {"hashes_checked": 31, "rows": 152, "detections": 3395, "empty_rows": 98,
            "excluded_records": {"Terra": 7241, "T": 2797}}
# Source satellite codes -> canonical platform.
SAT = {"Aqua": "aqua", "A": "aqua", "N": "snpp", "N20": "noaa20"}
EXCLUDED_SAT = {"Terra", "T"}  # outside the pilot profile: excluded with count
PRODUCT = {"aqua": "NASA FIRMS MODIS active-fire point records",
           "snpp": "NASA FIRMS VIIRS 375m active-fire point records",
           "noaa20": "NASA FIRMS VIIRS 375m active-fire point records"}
VIIRS_CONFIDENCE = {"l", "n", "h", "low", "nominal", "high"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_hashes(root):
    """SHA256SUMS.txt is CRLF: strip \\r before parsing. Returns (checked, failures)."""
    sums = root / "SHA256SUMS.txt"
    if not sums.is_file():
        return 0, ["missing: SHA256SUMS.txt"]
    failures, checked = [], 0
    if sha256(sums) != SHA256SUMS_SHA256:
        failures.append("sha256 mismatch: SHA256SUMS.txt (pinned)")
    for line in sums.read_bytes().decode("ascii").splitlines():
        line = line.strip()
        if not line:
            continue
        digest, name = line.split(None, 1)
        name = name.lstrip("*")
        checked += 1
        path = root / name
        if not path.is_file():
            failures.append(f"missing: {name}")
        elif sha256(path) != digest:
            failures.append(f"sha256 mismatch: {name}")
    return checked, failures


def det_id(platform, date_utc, hhmm, daynight, lat, lon):
    key = [platform, date_utc, hhmm, daynight, lat, lon]
    return hashlib.sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()


def make_cell(grid):
    r, c50, size = grid["radius_km"], math.cos(math.radians(grid["standard_parallel_degrees"])), grid["cell_km"]

    def cell(lat, lon):
        return [math.floor(r * c50 * math.radians(lon) / size),
                math.floor(r * math.sin(math.radians(lat)) / c50 / size)]
    return cell


def days(start, end_exclusive):
    d, e = date.fromisoformat(start), date.fromisoformat(end_exclusive)
    while d < e:
        yield d.isoformat()
        d += timedelta(days=1)


def manifest_versions(root, manifest_path):
    m = json.loads((root / manifest_path).read_text(encoding="utf-8"))
    entries = m if isinstance(m, list) else list(m.values())
    return {e["path"]: e["versions"] for e in entries}


def record_problem(rec, p):
    """Contract: invalid schema/coordinate/time/confidence must fail, not be dropped."""
    try:
        lat, lon = float(rec["latitude"]), float(rec["longitude"])
    except (TypeError, ValueError):
        return "bad coordinates"
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return "coordinates out of range"
    t = rec["acq_time"] or ""
    if not (re.fullmatch(r"[0-9]{1,4}", t) and int(t.zfill(4)[:2]) < 24 and int(t.zfill(4)[2:]) < 60):
        return f"bad acq_time {t!r}"
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", rec["acq_date"] or ""):
        return f"bad acq_date {rec['acq_date']!r}"
    try:
        date.fromisoformat(rec["acq_date"])
    except ValueError:
        return f"bad acq_date {rec['acq_date']!r}"
    if None in rec or None in rec.values():
        return "wrong number of fields"
    if rec["daynight"] not in ("D", "N"):
        return f"bad daynight {rec['daynight']!r}"
    c = rec["confidence"]
    if p == "aqua":
        if not re.fullmatch(r"[0-9]{1,3}", c or "") or int(c) > 100:
            return f"bad MODIS confidence {c!r}"
    elif c not in VIIRS_CONFIDENCE:
        return f"bad VIIRS confidence {c!r}"
    return None


def recount(root, contract, failures):
    """Return ({row_key: row}, {det_id: detection}, excluded_counts) computed from raw CSVs."""
    cell = make_cell(contract["grid"])
    areas = contract["geography"]["areas"]
    events = []
    for ev in contract.get("availability_events", []):
        stop = datetime.fromisoformat(ev["delivery_stop_utc"])
        if stop.utcoffset() != timedelta(0):
            failures.append(f"contract: event {ev['id']} delivery_stop_utc is not UTC")
        events.append((ev, stop.astimezone(timezone.utc).date().isoformat()))
    rows, dets, excluded = {}, {}, {}
    for w in contract["windows"]:
        wdays = list(days(w["start_inclusive"], w["end_exclusive"]))
        versions = manifest_versions(root, w["input_manifest"])
        hits = {}                      # (area, date, dn, platform) -> {det_id: cell}
        src_platforms = {}             # source -> platforms present in profile
        for src in w["sources"]:
            src_platforms[src] = set()
            with open(root / src, newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for rec in reader:
                    sat = rec["satellite"]
                    if sat in EXCLUDED_SAT:
                        excluded[sat] = excluded.get(sat, 0) + 1
                        continue
                    p = SAT.get(sat)
                    if p is None:
                        failures.append(f"{src}:{reader.line_num}: unknown satellite {sat!r}")
                        continue
                    if p not in w["platforms"]:
                        excluded[sat] = excluded.get(sat, 0) + 1
                        continue
                    src_platforms[src].add(p)
                    problem = record_problem(rec, p)
                    if problem:
                        failures.append(f"{src}:{reader.line_num}: {problem}")
                        continue
                    if rec["acq_date"] not in wdays:
                        continue
                    lat, lon = float(rec["latitude"]), float(rec["longitude"])
                    hhmm = rec["acq_time"].zfill(4)
                    for a in w["areas"]:
                        west, south, east, north = areas[a]
                        if not (west <= lon < east and south <= lat < north):
                            continue
                        i = det_id(p, rec["acq_date"], hhmm, rec["daynight"], lat, lon)
                        hits.setdefault((a, rec["acq_date"], rec["daynight"], p), {})[i] = cell(lat, lon)
                        dets.setdefault(i, {"cell": cell(lat, lon), "rows": []})["rows"].append(
                            {"source": src, "line": reader.line_num, "raw": dict(rec)})
        partial = w.get("source_partial_dates", {})
        for a in w["areas"]:
            for d in wdays:
                next_day = (date.fromisoformat(d) + timedelta(days=1)).isoformat()
                for dn in ("D", "N"):
                    for p in w["platforms"]:
                        found = hits.get((a, d, dn, p), {})
                        srcs = [s for s in w["sources"] if p in src_platforms[s]]
                        if not srcs:
                            failures.append(f"recount: no source snapshot for {w['id']}/{p}")
                        flags = ["positive_records_present" if found else "positive_records_absent_in_snapshot"]
                        ev_ids = []
                        for ev, stop in events:
                            if ev["platform"] == p and d >= stop:
                                flags.append("delivery_stop_during_date" if d == stop else "delivery_stop_before_date")
                                ev_ids.append(ev["id"])
                        part = [s for s in srcs if d in partial.get(s, [])]
                        rows[(w["id"], a, d, dn, p)] = {
                            "schema_version": contract["schema_version"],
                            "method_version": contract["method_version"],
                            "period_kind": "UTC_day_partitioned_by_daynight",
                            "period_start_utc": f"{d}T00:00:00Z",
                            "period_end_utc": f"{next_day}T00:00:00Z",
                            "data_kind": w["data_kind"],
                            "grid_id": contract["grid"]["id"],
                            "positive_count": len(found) or None,
                            "positive_cells": len({tuple(c) for c in found.values()}) or None,
                            "observation_state": "positive_detection_present" if found
                            else "positive_record_absent_observation_unknown",
                            "detection_refs": sorted(found),
                            "availability_flags": flags,
                            "availability_event_ids": ev_ids,
                            "partial_snapshot_date": bool(part),
                            "partial_snapshot_source_refs": part,
                            "source_refs": srcs,
                            "record_versions": sorted({v for s in srcs for v in versions.get(s, [])}),
                            "observation_product": PRODUCT[p],
                            "coverage": None,
                            "harmonized_index": None,
                            "seasonal_anomaly": None,
                            "uncertainty": None,
                            "comparability_status": "coverage_unknown",
                            "reason_codes": ["NO_MATCHED_COVERAGE_MASK"],
                            "_cells": sorted({tuple(c) for c in found.values()}),
                        }
    return rows, dets, excluded


def key_of(r):
    return (r["window_id"], r["area_id"], r["date_utc"], r["daynight"], r["platform"])


def decode_csv_row(r):
    """Decode CSV per contract: JSON lists in cells, empty = null, true/false booleans."""
    row = {}
    for k, v in r.items():
        if v == "":
            row[k] = None
        elif v in ("true", "false"):
            row[k] = v == "true"
        elif v.startswith("["):
            row[k] = json.loads(v)
        elif k in ("positive_count", "positive_cells"):
            row[k] = int(v)
        else:
            row[k] = v
    return row


def index_rows(raw_rows, label, failures):
    """Index shipped rows by key; duplicates and wrong row counts are failures, not overwrites."""
    out = {}
    for r in raw_rows:
        k = key_of(r)
        if k in out:
            failures.append(f"{label}: duplicate row {k}")
        out[k] = r
    if len(raw_rows) != EXPECTED["rows"]:
        failures.append(f"{label}: {len(raw_rows)} rows, expected {EXPECTED['rows']}")
    return out


def compare(mine, shipped, label, failures):
    for k in sorted(set(mine) | set(shipped)):
        if k not in shipped or k not in mine:
            failures.append(f"{label}: row {k} present on one side only")
            continue
        s = shipped[k]
        for field, mv in mine[k].items():
            if field.startswith("_"):
                continue
            sv = s.get(field, "<absent>")
            if field == "detection_refs" and isinstance(sv, list):
                sv = sorted(sv)
            if mv != sv:
                failures.append(f"{label}: {k} {field} oracle={mv!r} shipped={sv!r}")
        extra = set(s) - set(mine[k]) - {"window_id", "area_id", "date_utc", "daynight", "platform"}
        if extra:
            failures.append(f"{label}: {k} unexpected fields {sorted(extra)}")


def check_trace(root, dets, cell, failures):
    trace = json.loads((root / "completion/pilot_trace.json").read_text(encoding="utf-8"))["detections"]
    if set(trace) != set(dets):
        failures.append(f"trace: ids differ (trace={len(trace)}, oracle={len(dets)})")
    for i, t in trace.items():
        if det_id(t["platform"], t["date_utc"], t["time_utc_hhmm"], t["daynight"], t["latitude"], t["longitude"]) != i:
            failures.append(f"trace: id formula mismatch {i}")
        if cell(t["latitude"], t["longitude"]) != t["grid_cell"]:
            failures.append(f"trace: grid cell mismatch {i}")
        mine = {(r["source"], r["line"]): r["raw"] for r in dets.get(i, {"rows": []})["rows"]}
        theirs = {(sr["source"], sr["line"]): sr["raw_record"] for sr in t["source_rows"]}
        if mine != theirs:
            failures.append(f"trace: source rows mismatch {i}")
    return len(trace)


# HANDOFF_START.md acceptance table, rows 1-7. Row 8 (export key/counts identical in all
# views, date not shifted by timezone) is covered by the full field comparison of
# calendar.json and calendar.csv, including period_start_utc / period_end_utc.
def check_acceptance(rows, failures):
    W23, W26 = "semey_context_20230608_14", "source_delivery_change_20261102_09"

    def row(w, a, d, p):
        return rows[(w, a, d, "D", p)]

    def cnt(r):
        return r["positive_count"], r["positive_cells"]

    checks = {
        "A1 east 2023-06-08 D aqua: 18 detections, 1 cell":
            cnt(row(W23, "east", "2023-06-08", "aqua")) == (18, 1),
        "A2 north 2023-06-08 D aqua: unknown, no refs, has source":
            row(W23, "north", "2023-06-08", "aqua")["positive_count"] is None
            and not row(W23, "north", "2023-06-08", "aqua")["detection_refs"]
            and bool(row(W23, "north", "2023-06-08", "aqua")["source_refs"]),
        "A3 east 2026-11-02 D aqua: partial snapshot -> modis_rolling7":
            "data/modis_rolling7.csv" in row(W26, "east", "2026-11-02", "aqua")["partial_snapshot_source_refs"],
        "A4 north 2026-11-02 D snpp: 3 detections, 1 cell, stop during date":
            cnt(row(W26, "north", "2026-11-02", "snpp")) == (3, 1)
            and "delivery_stop_during_date" in row(W26, "north", "2026-11-02", "snpp")["availability_flags"],
        "A5 east 2026-11-03 D snpp: unknown, stop before date":
            row(W26, "east", "2026-11-03", "snpp")["positive_count"] is None
            and "delivery_stop_before_date" in row(W26, "east", "2026-11-03", "snpp")["availability_flags"],
        "A6 east 2026-11-06 D: snpp unknown + event, noaa20 5 in 2 cells":
            row(W26, "east", "2026-11-06", "snpp")["positive_count"] is None
            and bool(row(W26, "east", "2026-11-06", "snpp")["availability_event_ids"])
            and cnt(row(W26, "east", "2026-11-06", "noaa20")) == (5, 2),
        "A7 north 2026-11-02 D: aqua [503,765], snpp [494,777]":
            row(W26, "north", "2026-11-02", "aqua")["_cells"] == [(503, 765)]
            and row(W26, "north", "2026-11-02", "snpp")["_cells"] == [(494, 777)],
    }
    for name, ok in checks.items():
        if not ok:
            failures.append(f"acceptance failed: {name}")
    return len(checks)


def run(root=DEFAULT_ROOT):
    root = Path(root)
    failures = []
    n_hashes, hash_failures = check_hashes(root)
    failures += hash_failures
    contract_path = root / "completion/pilot_contract.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    rows, dets, excluded = recount(root, contract, failures)

    cal_json = json.loads((root / "completion/pilot_calendar.json").read_text(encoding="utf-8"))
    if cal_json["contract_sha256"] != sha256(contract_path):
        failures.append("calendar.json contract_sha256 does not match pilot_contract.json")
    if cal_json.get("availability_events") != contract.get("availability_events"):
        failures.append("calendar.json availability_events differ from contract")
    metadata = json.loads((root / "completion/pilot_metadata.json").read_text(encoding="utf-8"))
    if metadata != {k: v for k, v in cal_json.items() if k != "rows"}:
        failures.append("pilot_metadata.json differs from calendar.json without rows")
    json_rows = index_rows(cal_json["rows"], "calendar.json", failures)
    with open(root / "completion/pilot_calendar.csv", newline="", encoding="utf-8") as f:
        csv_rows = index_rows([decode_csv_row(r) for r in csv.DictReader(f)], "calendar.csv", failures)
    compare(rows, json_rows, "calendar.json", failures)
    compare(rows, csv_rows, "calendar.csv", failures)
    n_trace = check_trace(root, dets, make_cell(contract["grid"]), failures)
    n_accept = check_acceptance(rows, failures)

    report = {
        "hashes_checked": n_hashes,
        "rows": len(rows),
        "detections": sum(r["positive_count"] or 0 for r in rows.values()),
        "empty_rows": sum(r["positive_count"] is None for r in rows.values()),
        "trace_detections": n_trace,
        "acceptance_checks": n_accept,
        "excluded_records": excluded,
    }
    for k, v in EXPECTED.items():
        if report[k] != v:
            failures.append(f"expected {k}={v}, got {report[k]}")
    report["failures"] = failures
    report["ok"] = not failures
    return report


if __name__ == "__main__":
    rep = run(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ROOT)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    sys.exit(0 if rep["ok"] else 1)
