"""Run the AI analyst on the test split of D1/D2 and report acceptance metrics (strategy "Метрики приёмки").

  python -X utf8 evals/run_dataset.py [--effort low] [--workers 6] [--limit N]

Needs the OpenAI key in Windows Credential Manager. Each worker has its own
SQLite connection. Writes evals/runs/<UTC>_dataset_<model>_<effort>.json.
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import analyst, db, ingest  # noqa: E402
from harmony.ai_provider import OpenAIProvider, cost_usd  # noqa: E402
from harmony.filters import FilterState  # noqa: E402

DS = REPO / "evals" / "datasets"
SETS = ["D1.jsonl", "D2.jsonl", "D3.jsonl", "D4.jsonl", "D5.jsonl"]


def fs_of(f):
    return FilterState(date.fromisoformat(f["date_from"]), date.fromisoformat(f["date_to"]),
                       platforms=frozenset(f["platforms"]), products=frozenset(f["products"]),
                       daynight=frozenset(f["daynight"]),
                       region_ids=None if f["region_ids"] is None else frozenset(f["region_ids"]),
                       show_empty_rows=f["show_empty_rows"])


def load_test():
    out = []
    for name in SETS:
        for line in (DS / name).read_text(encoding="utf-8").splitlines():
            ex = json.loads(line)
            if ex["split"] == "test":
                out.append(ex)
    return out


def worker_factory(model, effort):
    import threading
    local = threading.local()
    system_text = analyst.instruction()

    def run(ex):
        if not hasattr(local, "svc"):
            conn = db.connect(":memory:")
            ingest.ingest_pilot(conn, REPO / "data/pilot_v1")
            local.svc = analyst.ExplainService(conn, OpenAIProvider(model, effort), system_text)
        ref = json.loads(ex["messages"][-1]["content"])
        local.svc.tool_faults = {ex["labels"]["fail_tool"]} if ex["labels"].get("fail_tool") else set()
        res = local.svc.answer(ex["messages"][1]["content"], fs_of(ex["filter"]))
        ans = res.answer if res.mode == "ai" else {"evidence": [], "limitations": []}
        ref_rows = [e for e in ref["evidence"] if "|" in e or e.startswith("snpp_")]
        got = set(ans["evidence"]) | set(ans["limitations"])
        return {"id": ex["id"], "set": ex["id"][:2], "kind": ex["labels"].get("kind") or ex["labels"].get("rule"),
                "mode": res.mode, "problems": res.problems, "reason": res.reason,
                "cites_reference_rows": all(r in ans["evidence"] for r in ref_rows),
                "has_reference_rules": all(r in got for r in ex["labels"]["rules"]),
                "seconds": round(res.seconds, 2), "usage": res.usage,
                "cost_usd": round(cost_usd(model, res.usage), 5),
                "question": ex["messages"][1]["content"],
                "answer": res.answer, "rejected": res.rejected, "tools": [c["name"] for c in res.calls]}
    return run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gpt-6.1-sol")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sets", nargs="*", help="e.g. D3 D4 D5 (default: all)")
    a = ap.parse_args()
    manifest_at_start = json.loads((DS / "manifest.json").read_text(encoding="utf-8"))["files"]  # what we ran on
    test = [e for e in load_test() if not a.sets or e["id"][:2] in a.sets][:a.limit]
    run = worker_factory(a.model, a.effort)
    t0 = time.monotonic()
    with ThreadPoolExecutor(a.workers) as pool:
        results = list(pool.map(run, test))
    n = len(results)
    ai = [r for r in results if r["mode"] == "ai"]
    usage = {}
    for r in results:
        for k, v in r["usage"].items():
            usage[k] = usage.get(k, 0) + v
    secs = sorted(r["seconds"] for r in results)

    def rate(xs):
        return round(sum(xs) / max(1, len(xs)), 4)

    by_set = {s: {"n": sum(r["set"] == s for r in results),
                  "ai_answer_rate": rate([r["mode"] == "ai" for r in results if r["set"] == s]),
                  "cites_reference_rows": rate([r["cites_reference_rows"] for r in ai if r["set"] == s]),
                  "has_reference_rules": rate([r["has_reference_rules"] for r in ai if r["set"] == s])}
              for s in sorted({r["set"] for r in results})}
    problems = {}
    for r in results:
        for p in r["problems"]:
            key = p.split(":")[0]
            problems[key] = problems.get(key, 0) + 1
    report = {
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model": a.model, "reasoning_effort": a.effort,
        "instruction_sha256": analyst.instruction_sha256(analyst.instruction()),
        "datasets_manifest": manifest_at_start,
        "n": n, "ai_answers": len(ai), "ai_answer_rate": rate([r["mode"] == "ai" for r in results]),
        "note": "Answers that fail the validator are replaced by the rule card, so forbidden statements, "
                "unreturned evidence and foreign numbers reach the user 0 times by construction; "
                "ai_answer_rate measures how often the model passes the validator (incl. one retry).",
        "by_set": by_set, "rejection_reasons": dict(sorted(problems.items(), key=lambda kv: -kv[1])),
        "seconds_p50": secs[n // 2] if n else 0, "seconds_p95": secs[int(n * 0.95)] if n else 0,
        "seconds_max": secs[-1] if n else 0,
        "usage": usage, "cost_usd": round(cost_usd(a.model, usage), 4),
        "max_cost_usd": max((r["cost_usd"] for r in results), default=0),
        "wall_seconds": round(time.monotonic() - t0, 1),
        "references": {e["id"]: json.loads(e["messages"][-1]["content"])["text"] for e in test},
        "results": results,
    }
    out = REPO / "evals/runs" / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_dataset_{a.model}_{a.effort}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    summary = {k: report[k] for k in ("n", "ai_answer_rate", "by_set", "rejection_reasons", "seconds_p50",
                                       "seconds_p95", "seconds_max", "cost_usd", "max_cost_usd", "wall_seconds")}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(out)


if __name__ == "__main__":
    main()
