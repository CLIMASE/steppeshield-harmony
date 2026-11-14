"""Observed satellite passes for the pilot windows: groups of FIRMS detections of one satellite a few minutes apart.

  .venv\\Scripts\\python scripts\\build_passes.py

Reads the windows and source CSVs of data/pilot_v1/completion/pilot_contract.json (the 2023 country files are
byte-identical to HARMONY_NEXT/incoming/firms_country/*_2023_Kazakhstan.csv) and writes data/passes/passes_v1.json.
Only passes in which the satellite recorded at least one detection are known: no orbit prediction, nothing else.
"""
import csv
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PILOT = REPO / "data/pilot_v1"
OUT = REPO / "data/passes/passes_v1.json"
GAP = timedelta(minutes=20)        # a gap of more than this between two detections of one satellite = a new pass
SAT = {"Aqua": "aqua", "A": "aqua", "N": "snpp", "N20": "noaa20"}
EXCLUDED_SAT = {"Terra", "T"}      # not a pilot platform
NAME = {"aqua": "Aqua", "snpp": "S-NPP", "noaa20": "NOAA-20"}
# The near-real-time files cover the whole Russia–Asia release, not Kazakhstan: keep a box around the country.
# It also takes in parts of Russia, Uzbekistan, Kyrgyzstan, China and the Caspian coast (the file says so).
KZ_BOX = (46.4, 40.5, 87.4, 55.5)  # west, south, east, north; half-open like the contract areas
NOTE = ("Наблюдённые пролёты: только те, в которых спутник что-то зафиксировал над Казахстаном (для ноября 2026 — "
        "над прямоугольником вокруг Казахстана, вместе с соседними районами, см. windows[].kazakhstan и "
        "passes[].geo). Пролёт, в котором спутник ничего не обнаружил, сюда не попадает, поэтому отсутствие "
        "пролёта не значит, что спутника не было. Это не расчётная полоса обзора: был ли пролёт над пилотной "
        "областью, если в ней нет обнаружений, неизвестно. Сведений об облачности нет.")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME = re.compile(r"\d{4}")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inside(box, lat, lon):
    west, south, east, north = box
    return west <= lon < east and south <= lat < north


def read_detections(path, platforms, start, end_exclusive, box=None):
    """(platform, utc, daynight, lat, lon) of the rows of `platforms` on dates in [start, end), plus the first and
    last acquisition time of the whole file (the release boundary). Fails on anything it cannot read for sure."""
    out, first, last = [], None, None
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for rec in reader:
            where = f"{path}:{reader.line_num}"
            if None in rec or None in rec.values():
                raise ValueError(f"{where}: wrong number of fields")
            hhmm = rec["acq_time"].zfill(4)
            if not DATE.fullmatch(rec["acq_date"]) or not TIME.fullmatch(hhmm) or hhmm[:2] > "23" or hhmm[2:] > "59":
                raise ValueError(f"{where}: bad acq_date/acq_time {rec['acq_date']!r} {rec['acq_time']!r}")
            t = datetime.fromisoformat(rec["acq_date"]).replace(hour=int(hhmm[:2]), minute=int(hhmm[2:]),
                                                                tzinfo=timezone.utc)
            first, last = min(first or t, t), max(last or t, t)
            sat = rec["satellite"]
            if sat in EXCLUDED_SAT:
                continue
            if sat not in SAT:
                raise ValueError(f"{where}: unknown satellite {sat!r}")
            if SAT[sat] not in platforms or not start <= t.date() < end_exclusive:
                continue        # window edge: a pass across midnight would be cut; none cross 00 UTC over Kazakhstan
            if rec["daynight"] not in ("D", "N"):
                raise ValueError(f"{where}: bad daynight {rec['daynight']!r}")
            lat, lon = float(rec["latitude"]), float(rec["longitude"])
            if box and not inside(box, lat, lon):
                continue
            out.append((SAT[sat], t, rec["daynight"], lat, lon))
    return out, first, last


def group(dets, areas, gap=GAP, bounds=None):
    """Split each satellite's detections into passes where the time gap to the previous one is more than `gap`.
    bounds = {platform: (first, last)} of its file: a pass within `gap` of either end may be cut (partial)."""
    passes = []
    for p, t, dn, lat, lon in sorted(dets, key=lambda d: (d[0], d[1])):
        cur = passes[-1] if passes else None
        if cur is None or cur["_p"] != p or t - cur["_end"] > gap:
            cur = {"_p": p, "_start": t, "_end": t, "n": 0, "_dn": set(), **{f"n_{a}": 0 for a in areas}}
            passes.append(cur)
        cur["_end"] = t
        cur["n"] += 1
        cur["_dn"].add(dn)
        for a, box in areas.items():
            cur[f"n_{a}"] += inside(box, lat, lon)
    out = []
    for c in passes:
        first, last = (bounds or {}).get(c["_p"], (None, None))
        out.append({"platform": NAME[c["_p"]], "start_utc": c["_start"].strftime("%Y-%m-%dT%H:%M:00Z"),
                    "end_utc": c["_end"].strftime("%Y-%m-%dT%H:%M:00Z"), "n": c["n"],
                    **{f"n_{a}": c[f"n_{a}"] for a in areas}, "daynight": "".join(sorted(c["_dn"])),
                    "partial": bool(first and c["_start"] - first <= gap or last and last - c["_end"] <= gap)})
    return out


def build():
    contract = json.loads((PILOT / "completion/pilot_contract.json").read_text(encoding="utf-8"))
    areas = contract["geography"]["areas"]
    sources, windows, passes = [], [], []
    for w in contract["windows"]:
        manifest = json.loads((PILOT / w["input_manifest"]).read_text(encoding="utf-8"))
        manifest = {e["path"]: e for e in (manifest if isinstance(manifest, list) else manifest.values())}
        nrt = w["data_kind"] == "nrt"
        start, end = date.fromisoformat(w["start_inclusive"]), date.fromisoformat(w["end_exclusive"])
        dets, bounds = [], {}
        for src in w["sources"]:
            path = PILOT / src
            digest = sha256(path)
            if src not in manifest or digest != manifest[src]["sha256"]:
                raise SystemExit(f"{src}: sha256 does not match {w['input_manifest']}")
            found, first, last = read_detections(path, set(w["platforms"]), start, end, KZ_BOX if nrt else None)
            sources.append({"path": f"pilot_v1/{src}", "sha256": digest,
                            "first_utc": first.strftime("%Y-%m-%dT%H:%M:00Z"),
                            "last_utc": last.strftime("%Y-%m-%dT%H:%M:00Z")})
            dets += found
            for p in {d[0] for d in found}:
                bounds[p] = (first, last)
        for ps in group(dets, areas, bounds=bounds):
            ps.update(window=w["id"], product=w["data_kind"], geo="kz_box" if nrt else "kz_country_file")
            passes.append(ps)
        windows.append({
            "id": w["id"], "start_inclusive": w["start_inclusive"], "end_exclusive": w["end_exclusive"],
            "platforms": [NAME[p] for p in w["platforms"]], "product": w["data_kind"],
            "kazakhstan": (f"прямоугольник {KZ_BOX[0]}–{KZ_BOX[2]}° в.д., {KZ_BOX[1]}–{KZ_BOX[3]}° с.ш. внутри "
                           "выпуска Russia–Asia; в него попадают и соседние страны") if nrt
                          else "годовой файл FIRMS по Казахстану (граница страны поставщика)",
            "partial_dates": w.get("source_partial_dates", {})})
    passes.sort(key=lambda ps: (ps["start_utc"], ps["platform"]))
    return {"schema": "harmony_passes_v1", "note": NOTE,
            "method": f"обнаружения одного спутника, между которыми не больше {GAP.seconds // 60} минут, = один "
                      "пролёт; время UTC с точностью до минуты (acq_time FIRMS); n = число обнаружений "
                      "(geo: kz_country_file — в годовом файле по Казахстану, kz_box — в прямоугольнике вокруг "
                      "него), n_east / n_north = из них внутри пилотных областей (правило west <= lon < east, "
                      "south <= lat < north); partial = пролёт ближе 20 минут к началу или концу файла-источника "
                      "и может быть обрезан",
            "areas": areas, "sources": sources, "windows": windows, "passes": passes}


def dump(out):
    return json.dumps(out, ensure_ascii=False, indent=1) + "\n"


if __name__ == "__main__":
    out = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(dump(out), encoding="utf-8")
    for w in out["windows"]:
        counts = {p: sum(1 for ps in out["passes"] if ps["window"] == w["id"] and ps["platform"] == p)
                  for p in w["platforms"]}
        print(w["id"], counts, "partial:", sum(ps["partial"] for ps in out["passes"] if ps["window"] == w["id"]))
