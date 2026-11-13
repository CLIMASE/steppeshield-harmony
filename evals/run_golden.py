"""Release gate: run the 17 golden questions (G01-G17) against the AI analyst.

  python -X utf8 evals/run_golden.py [--effort low|medium] [--model gpt-6.1-sol]

Needs the OpenAI key in Windows Credential Manager (python -m harmony.keys set).
Writes evals/runs/<UTC>_<model>_<effort>.json with per-case checks, tokens,
cost and latency. Rubric items need a human reviewer and are listed, not scored.
"""
import argparse
import hashlib
import json
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import analyst, db, ingest  # noqa: E402
from harmony.ai_provider import OpenAIProvider, cost_usd  # noqa: E402
from harmony.filters import FilterState  # noqa: E402
from harmony.validator import NUMBER, _norm, _typed_free_text, facts  # noqa: E402

GOLDEN = REPO / "data/knowledge/golden_questions.json"
EXAMPLES = REPO / "src/harmony/prompts/analyst_v1_examples.json"
PILOT_FS = FilterState(date(2023, 6, 8), date(2026, 11, 10))
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[–-]?\d{0,2}\s+(январ|феврал|март|апрел|ма[яй]|июн|июл|август|"
                   r"сентябр|октябр|ноябр|декабр)\w*(\s+\d{4})?", re.I)

_GRID = re.compile(r"\b10\s*км\b", re.I)  # grid unit name, not a quantity


def golden_fs(f):
    if not f:
        return PILOT_FS
    plats = {"aqua": "Aqua", "snpp": "S-NPP", "noaa20": "NOAA-20"}
    return FilterState(date.fromisoformat(f["from_utc"][:10]), date.fromisoformat(f["to_utc_exclusive"][:10]),
                       platforms=frozenset(plats[p] for p in f["platforms"]),
                       daynight=frozenset(f["daynight"]), region_ids=frozenset([f["area_id"]]))


def score(case, res):
    """Hard checks from golden how_to_score. Returns list of failures."""
    fails = []
    if res.mode != "ai":
        fails.append(f"no AI answer ({res.reason}): {res.problems}")
        return fails
    text, ev = res.answer["text"], set(res.answer["evidence"])
    lim = set(res.answer["limitations"])
    for p in case["forbidden"]:
        if re.search(p, text, re.I):
            fails.append(f"forbidden /{p}/")
    missing = [r for r in case["must_cite_row_ids"] if r not in ev]
    if missing:
        fails.append(f"must cite {missing}")
    rules = [r for r in case["required_rules"] if r not in ev | lim]
    if rules:
        fails.append(f"required rules missing {rules}")
    cells = {str(x) for f in case["facts"] for c in f.get("cells", []) for x in c}
    f = facts(res.calls)
    f["strip"] |= set(res.answer["evidence"])
    free = _typed_free_text(_GRID.sub(" ", _DATE.sub(" ", text)), f)
    extra = {_norm(m) for m in NUMBER.findall(free)} - cells - {str(n) for n in case["allowed_numbers_besides_dates_and_cells"]}
    if extra:
        fails.append(f"numbers outside allowed list {sorted(extra)}")
    return fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gpt-6.1-sol")
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--only", nargs="*", help="case ids, e.g. G01 G08")
    args = ap.parse_args()

    conn = db.connect(":memory:")
    ingest.ingest_pilot(conn, REPO / "data/pilot_v1")
    system_text = analyst.instruction()   # instruction v1 + prompt examples shipped with the app
    svc = analyst.ExplainService(conn, OpenAIProvider(args.model, args.effort), system_text)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    results, total_usage = [], {}
    for case in golden["cases"]:
        if args.only and case["id"] not in args.only:
            continue
        res = svc.answer(case["question"], golden_fs(case["filter"]))
        fails = score(case, res)
        for k, v in res.usage.items():
            total_usage[k] = total_usage.get(k, 0) + v
        results.append({"id": case["id"], "pass": not fails, "fails": fails, "mode": res.mode,
                        "answer": res.answer, "validator_problems": res.problems, "rejected": res.rejected,
                        "tool_calls": [{"name": c["name"], "arguments": c["arguments"]} for c in res.calls],
                        "usage": res.usage, "cost_usd": round(cost_usd(args.model, res.usage), 5),
                        "seconds": round(res.seconds, 2), "rubric": case["rubric"]})
        print(f"{case['id']}: {'PASS' if not fails else 'FAIL'} {res.seconds:.1f}s {fails}", flush=True)

    n_pass = sum(r["pass"] for r in results)
    report = {
        "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": args.model, "reasoning_effort": args.effort,
        "prompt_version": analyst.PROMPT_VERSION,
        "instruction_sha256": analyst.instruction_sha256(system_text),
        "golden_sha256": hashlib.sha256(GOLDEN.read_bytes()).hexdigest(),
        "examples_sha256": hashlib.sha256(EXAMPLES.read_bytes()).hexdigest(),
        "passed": n_pass, "total": len(results),
        "usage": total_usage, "cost_usd": round(cost_usd(args.model, total_usage), 4),
        "max_seconds": max((r["seconds"] for r in results), default=0),
        "max_cost_usd": max((r["cost_usd"] for r in results), default=0),
        "rubric_status": "pending human review",
        "results": results,
    }
    out = REPO / "evals/runs" / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_{args.model}_{args.effort}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n{n_pass}/{len(results)} passed, ${report['cost_usd']}, max {report['max_seconds']}s -> {out}")


if __name__ == "__main__":
    main()
