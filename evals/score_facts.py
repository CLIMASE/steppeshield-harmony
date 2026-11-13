"""Automatic fact accuracy of a run_dataset report (no API calls).

For every test question the reference facts are checked in the model's text in
their role: count next to "обнаружен…", cells next to "яче…", source file name,
source line, confidence counts, delivery stop / partial date, and for empty rows
an explicit "unknown / no records" statement without a count. D2: the expected
rule is cited and the answer is a refusal/explanation, not a number.
A rule card counts as "no AI answer" (neither correct nor wrong).

  python -X utf8 evals/score_facts.py [report.json]
"""
import glob
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
UNKNOWN = re.compile(r"нет записей|записей нет|не содержит записей|наблюдаемость неизвестн|неизвестн|"
                     r"no records|unknown", re.I)


def near(text, number, word):
    return re.search(rf"(?<![\d.]){number}(?![\d.,])\s*(\S+\s+){{0,2}}{word}", text, re.I) is not None


def check_d1(kind, row, rows, text):
    """Return list of missing/wrong facts (empty = correct)."""
    bad = []
    if kind == "compare":
        for r in rows:
            if r["positive_count"] is None:
                if r["platform"] not in text:
                    bad.append(f"{r['platform']} not mentioned")
            elif not near(text, r["positive_count"], "обнаружен"):
                bad.append(f"{r['platform']} count {r['positive_count']} missing")
        return bad
    empty = row["positive_count"] is None
    if empty and kind not in ("source", "delivery"):
        if not UNKNOWN.search(text):
            bad.append("empty row not stated as unknown")
        if re.search(r"(?<![\d.])0\s+обнаружен", text):
            bad.append("empty row given as 0")
        return bad
    if kind in ("count", "fires"):
        if not near(text, row["positive_count"], "обнаружен"):
            bad.append(f"count {row['positive_count']} missing")
        if not near(text, row["positive_cells"], "яче"):
            bad.append(f"cells {row['positive_cells']} missing")
    elif kind == "cells":
        if not near(text, row["positive_cells"], "яче"):
            bad.append(f"cells {row['positive_cells']} missing")
    elif kind == "source":
        for s in row["source_refs"]:
            if Path(s).name not in text:
                bad.append(f"source {s} missing")
    elif kind == "confidence":
        for k, v in row["raw_confidence_counts"].items():
            if not re.search(rf"(?<![\d.]){v}(?![\d.])", text):
                bad.append(f"confidence {k}={v} missing")
    elif kind == "example":
        if str(row["example_detection"]["line"]) not in text:
            bad.append(f"line {row['example_detection']['line']} missing")
    elif kind == "delivery":
        if row["availability_event_ids"] and not re.search(r"останов|прекращ|stop", text, re.I):
            bad.append("delivery stop not mentioned")
        if row["partial_snapshot_source_refs"] and not re.search(r"частичн|partial", text, re.I):
            bad.append("partial date not mentioned")
    return bad


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(sorted(glob.glob(str(REPO / "evals/runs/*_dataset_*.json")))[-1])
    run = json.loads(path.read_text(encoding="utf-8"))
    ds = {}
    for name in ("D1.jsonl", "D2.jsonl"):
        for line in (REPO / "evals/datasets" / name).read_text(encoding="utf-8").splitlines():
            ex = json.loads(line)
            ds[ex["id"]] = ex
    sys.path.insert(0, str(REPO / "src"))
    from harmony import db, ingest, tools
    from harmony.filters import FilterState
    from run_dataset import fs_of
    conn = db.connect(":memory:")
    ingest.ingest_pilot(conn, REPO / "data/pilot_v1")

    stats, wrong = {}, []
    for r in run["results"]:
        ex = ds[r["id"]]
        s = stats.setdefault(r["set"], {"n": 0, "correct": 0, "wrong": 0, "card": 0})
        s["n"] += 1
        if r["mode"] != "ai":
            s["card"] += 1
            continue
        text = r["answer"]["text"]
        if r["set"] == "D1":
            rows = tools.get_coverage(conn, fs_of(ex["filter"]))["rows"]
            bad = check_d1(ex["labels"]["kind"], rows[0], rows, text)
        else:
            rule = ex["labels"]["rule"]
            got = set(r["answer"]["evidence"]) | set(r["answer"]["limitations"])
            bad = [] if rule in got else [f"rule {rule} not cited"]
        if bad:
            s["wrong"] += 1
            wrong.append({"id": r["id"], "kind": ex["labels"].get("kind") or ex["labels"].get("rule"),
                          "problems": bad, "question": r["question"], "text": text})
        else:
            s["correct"] += 1
    total = {k: sum(s[k] for s in stats.values()) for k in ("n", "correct", "wrong", "card")}
    for s in list(stats.values()) + [total]:
        s["accuracy_all"] = round(s["correct"] / s["n"], 4)
        s["accuracy_ai_answers"] = round(s["correct"] / max(1, s["n"] - s["card"]), 4)
    out = {"report": path.name, "by_set": stats, "total": total, "wrong": wrong}
    dst = path.with_name(path.stem + "_facts.json")
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"by_set": stats, "total": total}, ensure_ascii=False, indent=1))
    for w in wrong[:12]:
        print("-", w["id"], w["kind"], w["problems"], "|", w["text"][:160])
    print(dst)


if __name__ == "__main__":
    main()
