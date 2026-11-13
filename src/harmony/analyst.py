"""ExplainService (spec T3/T7): question + FilterState -> checked AI answer or rule-based card.

The model only sees tool outputs. Every answer goes through validator.validate;
on failure there is one retry, then the rule-based card. Map, calendar and
export never wait for this code. Every attempt is written to ai_log.
"""
import dataclasses
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import tools
from .validator import ANSWER_SCHEMA, MAX_TOOL_CALLS, validate

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
PROMPT_VERSION = "v1"


class ProviderError(Exception):
    """Network, key, quota or API failure: the app falls back to the rule-based card."""


def examples(version=PROMPT_VERSION):
    path = PROMPT_DIR / f"analyst_{version}_examples.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def instruction(version=PROMPT_VERSION, examples_list=None):
    text = (PROMPT_DIR / f"analyst_{version}.md").read_text(encoding="utf-8")
    ex = examples(version) if examples_list is None else examples_list
    if ex:
        text += "\n\nПРИМЕРЫ (вопрос → вызовы → ответ)\n" + "\n\n".join(ex)
    return text


def instruction_sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class AiAnswer:
    mode: str                      # "ai" | "card"
    answer: dict
    filter_snapshot: str
    problems: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    seconds: float = 0.0
    reason: str = ""
    rejected: list = field(default_factory=list)   # model texts the validator refused


def rule_card(conn, fs, reason):
    """Offline card: facts straight from the DB, no model. Never raises."""
    digest = fs.digest()
    try:
        lim = tools.filter_limits(conn, fs)      # ignores bbox: rules of the whole region still apply
    except tools.ToolError:
        lim = []
    try:
        if fs.bbox is not None:
            raise tools.ToolError("bbox")
        rows = tools.get_coverage(conn, dataclasses.replace(fs, show_empty_rows=True))["rows"]
    except tools.ToolError:
        return AiAnswer("card", {"text": "Карточка по правилам недоступна для этого фильтра (область на карте "
                                         "или фильтр confidence). Данные смотрите в календаре.",
                                 "evidence": [], "limitations": lim, "filter_snapshot": digest}, digest, reason=reason)
    present = [r for r in rows if r["positive_count"] is not None]
    lines = [f"{r['row_id']}: {r['positive_count']} обнаружений, {r['positive_cells']} ячеек" for r in present[:5]]
    empty = len(rows) - len(present)
    text = "Карточка по правилам (ИИ недоступен). "
    if not rows:
        text += ("В выбранном фильтре нет строк календаря: эта платформа или комбинация не входит в окно пилота. "
                 "Записей нет, наблюдаемость неизвестна.")
        return AiAnswer("card", {"text": text, "evidence": [], "limitations": ["rule_16_platform_window_scope"],
                                 "filter_snapshot": digest}, digest, reason=reason)
    text += ("; ".join(lines) + ". ") if lines else "Положительных записей в снимке нет — это не ноль. "
    if empty:
        text += f"Строк без записей: {empty} — наблюдаемость неизвестна."
    return AiAnswer("card", {"text": text, "evidence": [r["row_id"] for r in present[:5]],
                             "limitations": lim, "filter_snapshot": digest}, digest, reason=reason)


class ExplainService:
    def __init__(self, conn, provider, system_text=None):
        self.conn, self.provider = conn, provider
        self.system_text = system_text or instruction()
        self.tool_faults = set()   # evaluation only (D4): these tools answer with an error

    def _respond(self, items):
        try:
            return self.provider.respond(self.system_text, items, tools.TOOL_SCHEMAS, ANSWER_SCHEMA)
        except ProviderError:
            raise
        except Exception as e:  # SDK/network errors are re-typed; our own bugs still surface below
            if type(e).__module__.split(".")[0] in ("openai", "httpx", "httpcore") or \
                    isinstance(e, (OSError, TimeoutError, ConnectionError)):
                raise ProviderError(type(e).__name__) from e
            raise

    def _run_once(self, question, fs, calls):
        usage = {}
        items = [{"role": "user", "content": question}]
        for _ in range(MAX_TOOL_CALLS + 1):
            resp = self._respond(items)
            for k, v in resp.usage.items():
                usage[k] = usage.get(k, 0) + v
            if not resp.function_calls:
                return resp.text, usage
            items += resp.output_items          # reasoning + function_call items, in order
            for fc in resp.function_calls:
                if len(calls) >= MAX_TOOL_CALLS:
                    out = {"error": f"tool call limit {MAX_TOOL_CALLS} reached; answer with what you have"}
                else:
                    try:
                        if fc["name"] in self.tool_faults:
                            raise tools.ToolError("data source unavailable")
                        out = tools.call_tool(self.conn, fs, fc["name"], fc["arguments"])
                    except tools.ToolError as e:
                        out = {"error": str(e)}
                    calls.append({"name": fc["name"], "arguments": fc["arguments"], "output": out})
                items.append({"type": "function_call_output", "call_id": fc["call_id"],
                              "output": json.dumps(out, ensure_ascii=False)})
        return None, usage

    def _log(self, digest, question, answer, mode, detail):
        with self.conn:
            self.conn.execute(
                "INSERT INTO ai_log(ts_utc, filter_digest, question, answer_json, mode, validator_result) "
                "VALUES(strftime('%Y-%m-%dT%H:%M:%SZ','now'), ?, ?, ?, ?, ?)",
                (digest, question, json.dumps(answer, ensure_ascii=False) if answer is not None else None,
                 mode, json.dumps(detail, ensure_ascii=False)))

    def answer(self, question, fs):
        digest = fs.digest()                  # snapshot at question time (scenario S01)
        t0, problems, total, calls, rejected = time.monotonic(), [], {}, [], []
        try:
            context = tools.filter_limits(self.conn, fs)
        except tools.ToolError:
            context = []
        for attempt in range(1, 3):           # one retry, then the card
            calls, text = [], None
            try:
                text, usage = self._run_once(question, fs, calls)
            except ProviderError as e:
                card = rule_card(self.conn, fs, f"ИИ недоступен: {e}")
                card.problems, card.calls, card.usage = problems, calls, total
                card.seconds = time.monotonic() - t0
                self._log(digest, question, card.answer, "card", {"attempt": attempt, "reason": card.reason})
                return card
            for k, v in usage.items():
                total[k] = total.get(k, 0) + v
            problems = ["model did not finish within the tool call limit"] if text is None \
                else validate(text, calls, digest, context)
            self._log(digest, question, text, "ai" if not problems else "ai_rejected",
                      {"attempt": attempt, "problems": problems, "usage": usage,
                       "tools": [c["name"] for c in calls]})
            if not problems:
                return AiAnswer("ai", json.loads(text), digest, [], calls, total, time.monotonic() - t0,
                                rejected=rejected)
            rejected.append({"text": text, "problems": problems})
        card = rule_card(self.conn, fs, "ответ ИИ не прошёл проверку")
        card.problems, card.calls, card.usage, card.seconds = problems, calls, total, time.monotonic() - t0
        card.rejected = rejected
        self._log(digest, question, card.answer, "card", {"reason": card.reason})
        return card
