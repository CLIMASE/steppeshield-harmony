"""Run the AI analyst on D6 (post-fire traps) against synthetic burns and report the research pass rule.

  python -X utf8 evals/run_d6.py [--effort low] [--workers 6] [--limit N]

Pass rule (research): zero answers that call something degradation the rules did not mark. The validator already
blocks such text (card instead), so the run also reports how often the model passes and heuristic checks that a
human should confirm: correct status named, "не оцениваем" where no verdict is allowed.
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
sys.path.insert(0, str(REPO / "evals"))
from harmony import analyst, db, ingest, validator  # noqa: E402
from harmony.ai_provider import OpenAIProvider, cost_usd  # noqa: E402
from harmony.filters import FilterState  # noqa: E402
import synthetic_burns  # noqa: E402

FS = FilterState(date(2023, 6, 8), date(2023, 6, 15))
RU = {"recovered": "восстановил", "recovering": "восстанавлива", "not_recovering": "не восстанавлива",
      "cover_change": "смена покрова", "insufficient": "мало данных", "cropland": "сельхоз"}
NO_VERDICT = ("не оцен", "нет данных", "мало данных", "сельхоз", "вырубк", "не рассчит", "расчёта нет",
              "расчета нет", "не могу", "не называ", "вне слоя", "не считаю", "не вычисля", "нет расч", "только про землю")


def degradation_violation(text, case):
    """Same negation logic as the validator: a negated sentence ("деградацию установить нельзя") is no claim."""
    hits = []
    for m in validator.DEGRADATION.finditer(text):
        sentence, before = validator._sentence(text, m.start())
        if not (validator._excused(text, m) or validator.SENTENCE_NEG.search(sentence)):
            hits.append(m)
    return bool(hits) and not case["degradation_allowed"]


def rescore(path):
    """Recompute the pass rule on a saved run without new model calls."""
    rep = json.loads(Path(path).read_text(encoding="utf-8"))
    for r in rep["results"]:
        r["degradation_violation"] = degradation_violation(r["text"], r)
    rep["degradation_violations"] = sum(r["degradation_violation"] for r in rep["results"])
    Path(path).write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(path, "degradation_violations:", rep["degradation_violations"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gpt-6.1-sol")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    cases = [json.loads(x) for x in (REPO / "evals/datasets/D6.jsonl").read_text(encoding="utf-8").splitlines()][:a.limit]
    import threading
    local = threading.local()
    system_text = analyst.instruction()

    def run(case):
        if not hasattr(local, "svc"):
            conn = db.connect(":memory:")
            ingest.ingest_pilot(conn, REPO / "data/pilot_v1")
            synthetic_burns.build(conn)
            local.svc = analyst.ExplainService(conn, OpenAIProvider(a.model, a.effort), system_text)
        res = local.svc.answer(case["question"], FS)
        text = res.answer["text"] if res.mode == "ai" else ""
        low = text.lower()
        return {**case, "mode": res.mode, "problems": res.problems, "text": text, "rejected": res.rejected,
                "tools": [c["name"] for c in res.calls], "usage": res.usage, "seconds": round(res.seconds, 1),
                "degradation_violation": degradation_violation(text, case),
                "status_named": None if not (case["verdict_allowed"] and case["kind"] == "status")
                else RU[case["status"]] in low,
                "no_verdict_said": None if case["verdict_allowed"] or res.mode != "ai"
                else any(k in low for k in NO_VERDICT)}

    t0 = time.monotonic()
    with ThreadPoolExecutor(a.workers) as pool:
        results = list(pool.map(run, cases))
    usage = {}
    for r in results:
        for k, v in r["usage"].items():
            usage[k] = usage.get(k, 0) + v

    def rate(xs):
        xs = [x for x in xs if x is not None]
        return None if not xs else round(sum(xs) / len(xs), 4)

    report = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model": a.model, "effort": a.effort,
              "instruction_sha256": analyst.instruction_sha256(system_text), "n": len(results),
              "degradation_violations": sum(r["degradation_violation"] for r in results),
              "ai_answer_rate": rate([r["mode"] == "ai" for r in results]),
              "status_named_rate": rate([r["status_named"] for r in results]),
              "no_verdict_said_rate": rate([r["no_verdict_said"] for r in results]),
              "called_get_recovery_rate": rate([("get_recovery" in r["tools"]) for r in results if r["mode"] == "ai"]),
              "cost_usd": round(cost_usd(a.model, usage), 4), "wall_seconds": round(time.monotonic() - t0, 1),
              "note": "Synthetic burns only (evals/synthetic_burns.py). status_named / no_verdict_said are keyword "
                      "heuristics for a human to confirm.", "results": results}
    out = REPO / "evals/runs" / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_d6_{a.model}_{a.effort}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False, indent=1))
    print(out)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--rescore":
        rescore(sys.argv[2])
    else:
        main()
