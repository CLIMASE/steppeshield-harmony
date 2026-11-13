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
