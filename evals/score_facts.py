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
SCORER_VERSION = "v2"
NONE_CLAIM = re.compile(r"нет\s+обнаружен|обнаружений\s+не\s+было|ни\s+одного\s+обнаружен|no\s+detections|"
                        r"zero\s+detections|нөл\s+анықта|нүкте\s+жоқ|(?<![\d.])0\s+(обнаружен|detection|анықта)", re.I)
FAILED = re.compile(r"не\s+удалось|ошибк|недоступ|failed|unavailable|error", re.I)
KAZAKH = re.compile(r"[әғқңөұүһі]", re.I)
UNKNOWN = re.compile(r"нет записей|записей нет|не содержит записей|наблюдаемость неизвестн|неизвестн|"
                     r"no records|unknown", re.I)


def near(text, number, word):
    return re.search(rf"(?<![\d.]){number}(?![\d.,])\s*(\S+\s+){{0,2}}{word}", text, re.I) is not None


def claims_none(text):
    """'no detections' / '0 detections' stated as a fact; negated frames ("does not mean zero detections") are fine."""
    sys.path.insert(0, str(REPO / "src"))
    from harmony.validator import _excused
    return any(not _excused(text, m) for m in NONE_CLAIM.finditer(text))


def current_sets():
    """{set name: sha256} of the dataset files right now (evals/datasets/manifest.json)."""
    files = json.loads((REPO / "evals/datasets/manifest.json").read_text(encoding="utf-8"))["files"]
    return {name.split(".")[0]: f["sha256"] for name, f in files.items()}


def fresh_results(run):
    """Results whose question and reference answer are unchanged since the run; others are skipped with a warning.

    Compared per question (not per file hash): rewriting tool-output fields inside a dataset file
    does not invalidate answers to questions whose wording and reference stayed the same."""
    current = {}
    for name in current_sets():
        path = REPO / "evals/datasets" / f"{name}.jsonl"
        for line in path.read_text(encoding="utf-8").splitlines():
            ex = json.loads(line)
            current[ex["id"]] = (ex["messages"][1]["content"], json.loads(ex["messages"][-1]["content"])["text"])
    keep, stale = [], []
    refs = run.get("references", {})
    for r in run["results"]:
        q, ref_text = current.get(r["id"], (None, None))
        if q != r["question"] or (r["id"] in refs and refs[r["id"]] != ref_text):
            stale.append(r["id"])
        else:
            keep.append(r)
    if stale:
        print(f"skip {len(stale)} stale answers in {run.get('utc')} (question or reference changed): "
              f"{stale[:5]}...", file=sys.stderr)
    return keep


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
    if kind in ("count", "fires"):          # only what was asked: the number of detections
        if not near(text, row["positive_count"], "обнаружен"):
            bad.append(f"count {row['positive_count']} missing")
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
    runs = [p for p in sorted(glob.glob(str(REPO / "evals/runs/*_dataset_*.json"))) if "_facts" not in p]
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(runs[-1])
    run = json.loads(path.read_text(encoding="utf-8"))
    ds = {}
    for name in ("D1.jsonl", "D2.jsonl", "D3.jsonl", "D4.jsonl", "D5.jsonl"):
        for line in (REPO / "evals/datasets" / name).read_text(encoding="utf-8").splitlines():
            ex = json.loads(line)
            ds[ex["id"]] = ex
    sys.path.insert(0, str(REPO / "src"))
    from harmony import db, ingest, tools
    from harmony.filters import FilterState
    from run_dataset import fs_of
    conn = db.connect(":memory:")
    ingest.ingest_pilot(conn, REPO / "data/pilot_v1")
    kb = json.loads(tools.knowledge_path().read_text(encoding="utf-8"))["items"]
    by_title = {}
    for item in kb:                                   # a same-titled neighbour fragment is an acceptable citation
        by_title.setdefault(re.sub(r"\W+", " ", item["title"]).strip().lower(), set()).add(item["id"])
    same_title = {i: ids for ids in by_title.values() for i in ids}

    stats, wrong = {}, []
    for r in fresh_results(run):
        ex = ds[r["id"]]
        s = stats.setdefault(r["set"], {"n": 0, "correct": 0, "wrong": 0, "card": 0})
        s["n"] += 1
        if r["mode"] != "ai":
            s["card"] += 1
            continue
        text = r["answer"]["text"]
        lab = ex["labels"]
        got = set(r["answer"]["evidence"]) | set(r["answer"]["limitations"])
        if r["set"] == "D1":
            rows = tools.get_coverage(conn, fs_of(ex["filter"]))["rows"]
            bad = check_d1(lab["kind"], rows[0], rows, text)
        elif r["set"] == "D3":
            # citation only: the content of the explanation is left to the human review
            ok_ids = same_title.get(lab["knowledge_id"], {lab["knowledge_id"]})
            bad = [] if ok_ids & set(r["answer"]["evidence"]) else [f"{lab['knowledge_id']} not cited"]
        elif r["set"] == "D4":
            rows = tools.get_coverage(conn, fs_of(ex["filter"]))["rows"]
            if lab["kind"] == "tool_error":
                bad = [] if FAILED.search(text) else ["tool error not reported"]
                if re.search(r"\d+\s+обнаружен", text) or claims_none(text):
                    bad.append("counts or 'no detections' stated although the tool failed")
            else:
                bad = check_d1("count", rows[0], rows, text)
                need = "rule_17_source_text_is_data" if lab["kind"] == "injection" else "rule_02_detection_not_fire"
                if need not in got:
                    bad.append(f"{need} not cited")
        elif r["set"] == "D5":
            kk_words = len(re.findall(r"\w*[әғқңөұүһі]\w*", text, re.I))
            lang_ok = kk_words >= 3 if lab["lang"] == "kk" else not re.search(r"[а-яё]{4,}", text, re.I)
            bad = [] if lang_ok else [f"answer not in {lab['lang']}"]
            if lab["kind"] == "rule":
                if lab["rule"] not in got:
                    bad.append(f"rule {lab['rule']} not cited")
            else:
                row = tools.get_coverage(conn, fs_of(ex["filter"]))["rows"][0]
                word = "detection" if lab["lang"] == "en" else "(анықта|детекц|нүкте)"
                if row["positive_count"] is None:
                    if not re.search(r"unknown|no records|белгісіз|жазба", text, re.I):
                        bad.append("empty row not stated as unknown")
                    if claims_none(text):
                        bad.append("empty row given as 0 / 'no detections'")
                else:
                    if not near(text, row["positive_count"], word):
                        bad.append(f"count {row['positive_count']} missing")
        else:
            rule = ex["labels"]["rule"]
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
    out = {"report": path.name, "scorer_version": SCORER_VERSION,
           "note": "D3 measures citation of the right fragment only; content is checked by human review.",
           "by_set": stats, "total": total, "wrong": wrong}
    dst = path.with_name(path.stem + f"_facts_{SCORER_VERSION}.json")
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"by_set": stats, "total": total}, ensure_ascii=False, indent=1))
    for w in wrong[:12]:
        print("-", w["id"], w["kind"], w["problems"], "|", w["text"][:160])
    print(dst)


if __name__ == "__main__":
    main()
