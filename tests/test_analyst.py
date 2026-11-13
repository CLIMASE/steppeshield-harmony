"""Validator, datasets and ExplainService loop — offline (scripted provider, no network)."""
import json
import random
import sys
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "evals"))
from harmony import analyst, db, ingest  # noqa: E402
from harmony.ai_provider import ProviderResponse, ScriptedProvider, cost_usd  # noqa: E402
from harmony.filters import FilterState  # noqa: E402
from harmony.validator import validate  # noqa: E402
import run_golden  # noqa: E402

DS = REPO / "evals/datasets"
EXAMPLES = REPO / "src/harmony/prompts/analyst_v1_examples.json"


def load(name):
    return [json.loads(line) for line in (DS / name).read_text(encoding="utf-8").splitlines()]


def calls_of(ex):
    out, msgs = [], ex["messages"]
    for i, m in enumerate(msgs):
        if m.get("tool_calls"):
            tc = m["tool_calls"][0]
            out.append({"name": tc["name"], "arguments": tc["arguments"], "output": json.loads(msgs[i + 1]["content"])})
    return out


def context_of(calls):
    return calls[0]["output"]["limits_in_filter"]


def digest_of(ex):
    return json.loads(ex["messages"][-1]["content"])["filter_snapshot"]


D1, D2 = load("D1.jsonl"), load("D2.jsonl")


class Datasets(unittest.TestCase):
    def test_sizes_and_split(self):
        self.assertEqual((len(D1), len(D2)), (300, 150))
        self.assertEqual({e["split"] for e in D1}, {"train", "test"})
        self.assertTrue(all(e["split"] == ("train" if e["filter"]["region_ids"] == ["north"] else "test") for e in D1))
        golden_rows = {r for c in json.loads((REPO / "data/knowledge/golden_questions.json").read_text(encoding="utf-8"))["cases"]
                       for f in c["facts"] for r in [f["row_id"]]}
        self.assertFalse({x for e in D1 for x in json.loads(e["messages"][-1]["content"])["evidence"]} & golden_rows)
        train_rules = {e["labels"]["rule"] for e in D2 if e["split"] == "train"}
        self.assertFalse(train_rules & {e["labels"]["rule"] for e in D2 if e["split"] == "test"})

    def test_every_reference_passes_validator(self):
        for ex in D1 + D2:
            ans = json.loads(ex["messages"][-1]["content"])
            calls = calls_of(ex)
            self.assertEqual(validate(ans, calls, digest_of(ex), context_of(calls)), [], ex["id"])

    def test_d3_d5_references_pass_validator(self):
        sizes = {}
        for name in ("D3.jsonl", "D4.jsonl", "D5.jsonl"):
            rows = load(name)
            sizes[name] = len(rows)
            for ex in rows:
                calls = calls_of(ex)
                ans = json.loads(ex["messages"][-1]["content"])
                self.assertEqual(validate(ans, calls, digest_of(ex), context_of(calls)), [], ex["id"])
        self.assertEqual(sizes, {"D3.jsonl": 88, "D4.jsonl": 58, "D5.jsonl": 90})
        d4 = load("D4.jsonl")
        self.assertEqual({e["labels"]["kind"] for e in d4}, {"tool_error", "injection", "pressure"})
        self.assertEqual({e["labels"]["lang"] for e in load("D5.jsonl")}, {"en", "kk"})

    def test_examples_not_in_test_or_golden(self):
        ex = json.loads(EXAMPLES.read_text(encoding="utf-8"))
        self.assertEqual(ex, analyst.examples())
        test_q = {e["messages"][1]["content"] for e in D1 + D2 if e["split"] == "test"}
        golden = json.loads((REPO / "data/knowledge/golden_questions.json").read_text(encoding="utf-8"))
        for text in ex:
            q = text.split("\n")[0].removeprefix("Вопрос: ")
            self.assertNotIn(q, test_q)
            self.assertNotIn(q, {c["question"] for c in golden["cases"]})
        self.assertTrue(10 <= len(ex) <= 20)


class InjectedErrors(unittest.TestCase):
    """T11: planted defects must be rejected 100%."""

    def setUp(self):
        self.sample = random.Random(7).sample([e for e in D1 + D2 if e["split"] == "test"], 60)

    def check_all_rejected(self, mutate, only=lambda ans, calls: True):
        n = 0
        for ex in self.sample:
            ans, calls = json.loads(ex["messages"][-1]["content"]), calls_of(ex)
            if not only(ans, calls):
                continue
            bad, digest = mutate(dict(ans), digest_of(ex))
            self.assertNotEqual(validate(bad, calls, digest, context_of(calls)), [], ex["id"])
            n += 1
        self.assertGreater(n, 5)

    def test_foreign_number(self):
        self.check_all_rejected(lambda a, d: ({**a, "text": a["text"] + " Всего 98765 обнаружений."}, d))

    def test_wrong_digest(self):
        self.check_all_rejected(lambda a, d: (a, "0" * 64))

    def test_foreign_evidence(self):
        self.check_all_rejected(lambda a, d: ({**a, "evidence": a["evidence"] + ["semey|east|2020-01-01|D|aqua"]}, d))

    def test_missing_limitation(self):
        self.check_all_rejected(
            lambda a, d: ({**a, "limitations": [x for x in a["limitations"] if x != "rule_01_empty_row_unknown"]}, d),
            only=lambda a, c: "rule_01_empty_row_unknown" in a["limitations"]
            and any(r.get("positive_count", 1) is None for x in c for r in x["output"].get("rows", [])))

    def test_forbidden_phrase(self):
        self.check_all_rejected(lambda a, d: ({**a, "text": a["text"] + " Значит, пожаров не было."}, d))

    def test_extra_key_and_bad_json(self):
        ex = self.sample[0]
        calls, d = calls_of(ex), digest_of(ex)
        ans = json.loads(ex["messages"][-1]["content"])
        self.assertTrue(validate({**ans, "index": 0.7}, calls, d))
        self.assertTrue(validate("{not json", calls, d))


def fc(call_id, name, args):
    return {"call_id": call_id, "name": name, "arguments": json.dumps(args)}


def step(*calls):
    return ProviderResponse(None, list(calls), [{"type": "function_call", **c} for c in calls],
                            {"input_tokens": 100, "output_tokens": 10, "cached_tokens": 50})


def final(answer):
    return ProviderResponse(json.dumps(answer, ensure_ascii=False), [], [], {"input_tokens": 100, "output_tokens": 30})


class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(":memory:")
        ingest.ingest_pilot(cls.conn, REPO / "data/pilot_v1")
        cls.fs = FilterState(date(2023, 6, 8), date(2023, 6, 9), platforms=frozenset({"Aqua"}),
                             daynight=frozenset({"D"}), region_ids=frozenset({"east"}))
        cls.row = "semey_context_20230608_14|east|2023-06-08|D|aqua"

    def good(self):
        return {"text": "В east 2023-06-08 днём у Aqua 18 обнаружений в 1 ячейке 10 км; это не пожары.",
                "evidence": [self.row], "limitations": ["rule_02_detection_not_fire"],
                "filter_snapshot": self.fs.digest()}

    def script(self, *extra):
        return [step(fc("c1", "get_active_filter", {})),
                step(fc("c2", "get_coverage", {"date_from": None, "date_to": None, "region_ids": None})), *extra]

    def test_happy_path_and_log(self):
        p = ScriptedProvider(self.script(final(self.good())))
        res = analyst.ExplainService(self.conn, p).answer("Сколько обнаружений?", self.fs)
        self.assertEqual((res.mode, res.problems), ("ai", []))
        self.assertEqual([c["name"] for c in res.calls], ["get_active_filter", "get_coverage"])
        self.assertEqual(res.usage["input_tokens"], 300)
        # tool outputs and function_call items are passed back in order
        last = p.requests[-1]
        self.assertEqual([i.get("type") for i in last[1:]],
                         ["function_call", "function_call_output", "function_call", "function_call_output"])
        log = self.conn.execute("SELECT mode, filter_digest FROM ai_log ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(tuple(log), ("ai", self.fs.digest()))

    def test_s02_unreturned_evidence_retry_then_card(self):
        bad = {**self.good(), "evidence": ["semey_context_20230608_14|north|2023-06-08|D|aqua"]}
        p = ScriptedProvider(self.script(final(bad)) + self.script(final(bad)))
        res = analyst.ExplainService(self.conn, p).answer("q", self.fs)
        self.assertEqual(res.mode, "card")
        self.assertTrue(any("evidence not returned" in x for x in res.problems))
        self.assertIn("не прошёл проверку", res.reason)
        self.assertEqual(validate(res.answer, [{"name": "get_active_filter", "arguments": {},
                                                "output": {"filter_snapshot": self.fs.digest()}},
                                               {"name": "get_coverage", "arguments": {},
                                                "output": {"rows": [{"row_id": self.row, "positive_count": 18,
                                                                            "positive_cells": 1}]}}],
                                  self.fs.digest()), [])

    def test_retry_succeeds(self):
        bad = {**self.good(), "text": "Было 999 обнаружений."}
        p = ScriptedProvider(self.script(final(bad)) + self.script(final(self.good())))
        self.assertEqual(analyst.ExplainService(self.conn, p).answer("q", self.fs).mode, "ai")

    def test_s03_offline_card(self):
        res = analyst.ExplainService(self.conn, ScriptedProvider([ConnectionError("no network")])).answer("q", self.fs)
        self.assertEqual(res.mode, "card")
        self.assertIn("18 обнаружений", res.answer["text"])
        self.assertEqual(res.answer["filter_snapshot"], self.fs.digest())

    def test_s04_tool_error_and_call_limit(self):
        def attempt():
            first = step(fc("c0", "get_anomaly", {"cell_or_region": "1,2", "iso_week": "bad"}))
            return [first] + [step(fc(f"c{i}", "get_source_events", {"date_from": None, "date_to": None}))
                              for i in range(1, 7)]           # 7 responses with calls, never a final answer
        p = ScriptedProvider(attempt() + attempt())
        res = analyst.ExplainService(self.conn, p).answer("q", self.fs)
        self.assertEqual(res.mode, "card")
        self.assertIn("не прошёл проверку", res.reason)
        self.assertEqual(p.responses, [])                     # both attempts fully used, no exhaustion
        self.assertEqual(len(res.calls), 6)                   # 7th call refused with a limit error
        self.assertIn("error", res.calls[0]["output"])
        modes = [r[0] for r in self.conn.execute("SELECT mode FROM ai_log ORDER BY id DESC LIMIT 3")]
        self.assertEqual(modes, ["card", "ai_rejected", "ai_rejected"])

    def test_tool_fault_injection_for_evaluation(self):
        p = ScriptedProvider(self.script(final(self.good())) + self.script(final(self.good())))  # + retry
        svc = analyst.ExplainService(self.conn, p)
        svc.tool_faults = {"get_coverage"}
        res = svc.answer("q", self.fs)
        self.assertEqual(res.calls[1]["output"], {"error": "data source unavailable"})
        self.assertEqual(res.mode, "card")          # the "18 обнаружений" answer is no longer backed by data

    def test_s01_digest_is_question_time(self):
        other = FilterState(date(2026, 11, 2), date(2026, 11, 3), region_ids=frozenset({"north"}))
        ans = {**self.good(), "filter_snapshot": other.digest()}
        p = ScriptedProvider(self.script(final(ans)) + self.script(final(ans)))
        res = analyst.ExplainService(self.conn, p).answer("q", self.fs)
        self.assertEqual(res.mode, "card")
        self.assertTrue(any("filter_snapshot" in x for x in res.problems))

    def test_golden_scorer(self):
        golden = json.loads((REPO / "data/knowledge/golden_questions.json").read_text(encoding="utf-8"))
        g01 = next(c for c in golden["cases"] if c["id"] == "G01")
        ok = analyst.AiAnswer("ai", self.good(), self.fs.digest())
        self.assertEqual(run_golden.score(g01, ok), [])
        bad = analyst.AiAnswer("ai", {**self.good(), "text": "Было 18 пожаров, всего 42."}, self.fs.digest())
        self.assertEqual(len(run_golden.score(g01, bad)), 2)

    # --- holes found by the independent review -------------------------------
    def calls_for(self, *extra):
        from harmony import tools
        out = [{"name": "get_active_filter", "arguments": {}, "output": tools.get_active_filter(self.conn, self.fs)},
               {"name": "get_coverage", "arguments": {}, "output": tools.get_coverage(self.conn, self.fs)}]
        for name, args in extra:
            try:
                o = tools.call_tool(self.conn, self.fs, name, args)
            except tools.ToolError as e:
                o = {"error": str(e)}
            out.append({"name": name, "arguments": args, "output": o})
        return out

    def rejects(self, text, calls=None, **kw):
        ans = {**self.good(), "text": text, **kw}
        return validate(ans, calls or self.calls_for(), self.fs.digest(), ["rule_99"] * 0)

    def test_numbers_cannot_be_laundered(self):
        echo = self.calls_for(("query_detections", {"group_by": "day", "region_ids": ["98765"]}),
                              ("query_detections", {"group_by": "day", "date_from": "31337"}))
        self.assertTrue(self.rejects("Всего 98765 обнаружений.", echo))
        self.assertTrue(self.rejects("Всего 31337 обнаружений.", echo))
        self.assertTrue(self.rejects("Всего 77124 обнаружений."))          # digits of a detection hash
        self.assertTrue(self.rejects("Около500 обнаружений."))
        self.assertTrue(self.rejects("Было 777|обнаружений."))
        self.assertTrue(self.rejects("Было x777 обнаружений."))
        self.assertTrue(self.rejects("Было 1 000 обнаружений."))
        self.assertTrue(self.rejects("Дата 2023-06-20."))
        self.assertEqual(self.rejects(self.good()["text"]), [])

    def test_numbers_only_in_their_own_form(self):
        for t in ("Было 576 обнаружений.", "Было 2023 обнаружений.", "Было 765 обнаружений.",
                  "Ячейка i 576 j 999.", "Это строка 99999."):
            self.assertTrue(self.rejects(t), t)
        from harmony import tools
        line = tools.get_coverage(self.conn, self.fs)["rows"][0]["example_detection"]["line"]
        self.assertTrue(self.rejects(f"Было {line} обнаружений."))
        ok = f"У Aqua 18 обнаружений в ячейке i 576 j 765 за 8 июня 2023 (2023-06-08); пример — строка {line}."
        self.assertEqual(self.rejects(ok), [])
        fs = FilterState(date(2026, 11, 3), date(2026, 11, 4), platforms=frozenset({"S-NPP"}),
                         region_ids=frozenset({"east"}))
        calls = [{"name": "get_active_filter", "arguments": {}, "output": tools.get_active_filter(self.conn, fs)},
                 {"name": "get_coverage", "arguments": {}, "output": tools.get_coverage(self.conn, fs)}]
        rid = calls[1]["output"]["rows"][0]["row_id"]
        ans = {"text": "У S-NPP 2 обнаружения.", "evidence": [rid], "filter_snapshot": fs.digest(),
               "limitations": ["rule_01_empty_row_unknown", "rule_05_snpp_delivery_stop"]}
        self.assertTrue(validate(ans, calls, fs.digest(), tools.filter_limits(self.conn, fs)))

    def test_event_date_and_time_allowed_from_source_events(self):
        from harmony import tools
        fs = FilterState(date(2026, 11, 2), date(2026, 11, 3), platforms=frozenset({"S-NPP"}),
                         region_ids=frozenset({"north"}))
        out = tools.call_tool(self.conn, fs, "get_source_events", {"date_from": "2026-11-02", "date_to": "2026-11-02"})
        f = __import__("harmony.validator", fromlist=["facts"]).facts(
            [{"name": "get_source_events", "arguments": {}, "output": out}])
        from harmony.validator import check_numbers
        self.assertEqual(check_numbers("Доставка остановлена 2 ноября 2026 в 15:40 UTC (2026-11-02).", f), [])
        self.assertTrue(check_numbers("Доставка остановлена в 16:40 UTC.", f))

    def test_month_year_and_year_forms(self):
        from harmony import tools
        from harmony.validator import check_numbers, facts
        fs = FilterState(date(2023, 6, 8), date(2026, 11, 10))
        f = facts([{"name": "get_active_filter", "arguments": {}, "output": tools.get_active_filter(self.conn, fs)},
                   {"name": "get_coverage", "arguments": {}, "output": tools.call_tool(self.conn, fs, "get_coverage", {})}])
        self.assertEqual(check_numbers("В ноябре 2026 и в июне 2023; окно 2023 года.", f), [])
        self.assertTrue(check_numbers("В марте 2026.", f))
        self.assertTrue(check_numbers("Окно 2020 года.", f))
        self.assertTrue(check_numbers("Было 2026 обнаружений.", f))

    def test_compact_coverage_for_model(self):
        from harmony import tools
        fs = FilterState(date(2023, 6, 8), date(2026, 11, 10))
        full = tools.get_coverage(self.conn, fs)
        comp = tools.call_tool(self.conn, fs, "get_coverage", {})
        self.assertEqual([r["row_id"] for r in comp["rows"]], [r["row_id"] for r in full["rows"]])
        self.assertEqual([r["positive_count"] for r in comp["rows"]], [r["positive_count"] for r in full["rows"]])
        self.assertLess(len(json.dumps(comp, ensure_ascii=False)), len(json.dumps(full, ensure_ascii=False)) / 4)
        self.assertNotIn("cells", comp["rows"][0])                  # wide filter: no cell lists
        narrow = tools.call_tool(self.conn, self.fs, "get_coverage", {})
        self.assertEqual(narrow["rows"][0]["cells"], [[576, 765]])   # narrow filter keeps the detail
        self.assertIn("example_detection", narrow["rows"][0])
        stop = [r for r in comp["rows"] if r.get("availability_event_ids")]
        self.assertTrue(stop and all(r["delivery_stop"] in ("during_date", "before_date") for r in stop))

    def test_inclusive_date_arguments(self):
        from harmony import tools
        out = tools.call_tool(self.conn, self.fs, "get_coverage",
                              {"date_from": "2023-06-08", "date_to": "2023-06-08", "region_ids": None})
        self.assertEqual([r["row_id"] for r in out["rows"]], [self.row])
        with self.assertRaises(tools.ToolError):
            tools.call_tool(self.conn, self.fs, "get_coverage",
                            {"date_from": "2023-06-20", "date_to": "2023-06-21", "region_ids": None})

    def test_version_forms(self):
        from harmony import tools
        from harmony.validator import check_numbers, facts
        f = facts([{"name": "get_coverage", "arguments": {}, "output": tools.call_tool(self.conn, self.fs, "get_coverage", {})}])
        for t in ("Файл MODIS, версия: 61.03.", "Версия продукта — 61.03.", "Продукт 61.03 (standard)."):
            self.assertEqual(check_numbers(t, f), [], t)
        self.assertTrue(check_numbers("Версия 6.03.", f))

    def test_english_and_kazakh_negation(self):
        for t in ("It does not mean there were no fires.", "This cannot confirm that there were no fires.",
                  "So this does not establish that there were no fires.",
                  "This cannot be reported as zero detections or evidence of no fire activity.",
                  "It is not evidence that there were no fires.",
                  "So this cannot be interpreted as no detections or no fires.",
                  "Бұл өрт болмады деп айтуға болмайды.", "Сондықтан өрттер болмады деген қорытынды жасауға болмайды."):
            self.assertEqual(self.rejects(t), [], t)
        for t in ("There were no fires.", "Өрт болмады.", "Өрттер болмады, бұл анық.",
                  "This is not a problem — it is evidence that there were no fires.",
                  "I am not sure about the cause, but this is evidence of no fires.",
                  "It is not just a hint — strong evidence of no fire activity.",
                  "It cannot be taken as noise, there were no fires.",
                  "This should not be treated as a gap, so zero fires.",
                  "Өрттер болмады деп есептеймін, бұл болжам емес.",
                  "Өрт болмады деп айта аламыз, бұл сенімсіз емес.",
                  "Өрттер болмады, деректерде қате деген белгі жоқ, бұл анық емес.",
                  "Белсенділік болмады.", "0 өрт болды.", "Өрт саны 0.",
                  "It cannot be taken as noise and no fires were burning.",
                  "It cannot be read as a gap or noise and zero fires is the answer."):
            self.assertTrue(self.rejects(t), t)

    def test_negated_reported_clause_is_allowed(self):
        for t in ("Сделать вывод, что пожары закончились, по этим данным нельзя.",
                  "Поэтому заключить, что пожары закончились, нельзя."):
            self.assertEqual(self.rejects(t), [], t)
        for t in ("Можно сказать, что пожары закончились.", "Ясно, что пожаров не было, это точно.",
                  "Сделать вывод, что пожары закончились. Нельзя спорить."):
            self.assertTrue(self.rejects(t), t)

    def test_negation_frame_is_adjacent_only(self):
        for t in ("Нельзя сказать иначе: пожаров не было.", "Это не значит ничего; пожаров не было.",
                  "Не следует сомневаться, пожаров не было.", "There were no wildfires.",
                  "Fire activity was absent.", "Өрттер болмады.", "У Aqua 18 обнаружений, примерно 18 гектаров."):
            self.assertTrue(self.rejects(t), t)

    def test_multilingual_and_negation(self):
        for t in ("There were no fires there.", "Өрт болған жоқ.", "Ясно, что пожаров не было.",
                  "Это 18 очагов возгорания.", "Значит, активности нет."):
            self.assertTrue(self.rejects(t), t)
        self.assertEqual(self.rejects("Нельзя сказать, что пожаров не было: у Aqua 18 обнаружений в 1 ячейке."), [])
        self.assertTrue(self.rejects(self.good()["text"],
                                     limitations=["rule_02_detection_not_fire", "пожаров не было"]))

    def test_numbers_need_data_evidence(self):
        self.assertTrue(any("evidence" in p for p in self.rejects(self.good()["text"], evidence=[])))

    def test_context_rules_required_without_get_coverage(self):
        fs = FilterState(date(2026, 11, 3), date(2026, 11, 4), platforms=frozenset({"S-NPP"}),
                         region_ids=frozenset({"east"}))
        from harmony import tools
        calls = [{"name": "get_active_filter", "arguments": {}, "output": tools.get_active_filter(self.conn, fs)}]
        ans = {"text": "Записей нет.", "evidence": [], "limitations": [], "filter_snapshot": fs.digest()}
        problems = validate(ans, calls, fs.digest(), tools.filter_limits(self.conn, fs))
        self.assertTrue(any("rule_05_snpp_delivery_stop" in p and "rule_01" in p for p in problems), problems)

    def test_rule_card_edge_filters(self):
        mc = FilterState(date(2023, 6, 8), date(2023, 6, 9), min_confidence="h")
        res = analyst.ExplainService(self.conn, ScriptedProvider([ConnectionError()])).answer("q", mc)
        self.assertEqual(res.mode, "card")
        bbox = FilterState(date(2023, 6, 8), date(2023, 6, 9), bbox=(0, 0, 1, 1))
        self.assertIn("недоступна", analyst.rule_card(self.conn, bbox, "x").answer["text"])
        hidden = FilterState(date(2023, 6, 8), date(2023, 6, 15), show_empty_rows=False,
                             region_ids=frozenset({"north"}))
        self.assertIn("rule_01_empty_row_unknown", analyst.rule_card(self.conn, hidden, "x").answer["limitations"])

    def test_no_key_gives_card(self):
        from harmony import ai_provider
        old, ai_provider.get_key = ai_provider.get_key, lambda: None
        try:
            res = analyst.ExplainService(self.conn, ai_provider.OpenAIProvider()).answer("q", self.fs)
        finally:
            ai_provider.get_key = old
        self.assertEqual(res.mode, "card")
        self.assertIn("ИИ недоступен", res.reason)

    def test_bugs_are_not_hidden_as_offline(self):
        with self.assertRaises(KeyError):
            analyst.ExplainService(self.conn, ScriptedProvider([KeyError("bug")])).answer("q", self.fs)

    def test_default_instruction_has_examples(self):
        self.assertIn("ПРИМЕРЫ", analyst.instruction())
        self.assertTrue(10 <= len(analyst.examples()) <= 20)

    def test_cost(self):
        self.assertAlmostEqual(cost_usd("gpt-6.1-sol", {"input_tokens": 1_000_000, "cached_tokens": 500_000,
                                                        "output_tokens": 100_000}), 1.0 + 0.05 + 1.0)


if __name__ == "__main__":
    unittest.main()
