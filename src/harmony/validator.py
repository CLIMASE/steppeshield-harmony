"""Checks every AI answer before it reaches the window (spec T4/T7, strategy "Проверяющий").

Pure code, no model. An answer passes only if all checks pass; otherwise the
app retries once and then shows the rule-based card.

Numbers: allowed values come only from data fields of tool outputs (counts,
cells, confidence counts, source line, versions, dates/times) — never from ids,
hashes, error messages or echoed arguments.
"""
import functools
import json
import re
from pathlib import Path

from .paths import data_dir
from .tools import MAX_ROWS

MAX_TOOL_CALLS = 6  # owner decision, DECISIONS.md
ANSWER_KEYS = {"text", "evidence", "limitations", "filter_snapshot"}
CONSTANT_NUMBERS = {"10"}            # the 10 km grid unit
PLATFORM_TOKENS = re.compile(r"NOAA-2[01]|S-NPP|VIIRS\s*375\s*m|MODIS\s*C6\.1", re.I)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:[   ]\d{3})+(?![\d.,])")
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
DATA_TOOLS = {"query_detections", "get_coverage", "get_source_events", "get_anomaly", "get_active_filter",
              "get_recovery"}
RECOVERY_KEYS = {"d_first", "d_last", "tau", "sigma", "fire_count", "seasons_post", "control_points"}
FORECAST_KEYS = {"p10", "p50", "p90"}
DEGRADATION = re.compile(r"деградац\w*|degradation|degraded|тозу\w*|тозған", re.I)
# a term: "через 7.5–7.8 сезона", "6 лет", "in 7 seasons"; 4-digit years ("2023 год") are dates, not terms
TERM = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d+)?)(?:\s*[–—-]\s*(\d{1,3}(?:[.,]\d+)?))?\s*"
                  r"(сезон\w*|лет\b|год\w*|season\w*|years?\b|жыл\w*|маусым\w*)", re.I)
SENTENCE_NEG = re.compile(r"\b(не|нет|без|нельзя|невозможно|not|no|without|жоқ|емес)\b", re.I)
MONTHS = {"январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7, "август": 8,
          "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12}
RU_DATE = re.compile(r"\b(\d{1,2})\s+(январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
                     r"\w*(?:\s+(\d{4}))?", re.I)
TIME = re.compile(r"\b(\d{2}):(\d{2})\b")
CELL = re.compile(r"\bi\s*(-?\d+)\s*,?\s*j\s*(-?\d+)", re.I)
LINE = re.compile(r"(строк\w*|line)\s+(\d+)", re.I)
MONTH_YEAR = re.compile(r"\b(январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
                        r"\w*\s+(\d{4})\b", re.I)
YEAR_WORD = re.compile(r"\b(\d{4})\s*(?:год\w*|г\.)", re.I)
VERSION = re.compile(r"(верси\w*(?:\s+продукта)?|version)\s*[:—-]?\s*((?:\d[\w.]*(?:,\s*)?)+)", re.I)
# get_anomaly values are deliberately absent: the analyst must not state anomaly numbers.
COUNT_KEYS = {"positive_count", "positive_cells", "n_detections", "n_cells"}
DATE_KEYS = {"date_utc", "date_from", "date_to", "starts_utc", "ends_utc", "obs_date", "first", "last", "dates",
             "fire_date"}
EVIDENCE_TOOLS = {"query_detections", "get_coverage", "get_source_events", "get_recovery"}

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "filter_snapshot": {"type": "string"},
    },
    "required": ["text", "evidence", "limitations", "filter_snapshot"],
    "additionalProperties": False,
}

# Own multilingual list on top of the golden regexes. A match is allowed only when a
# negating phrase stands right before it ("нельзя сказать, что пожаров не было").
OWN_FORBIDDEN = [
    r"пожар\w*\s+(не\s+было|нет\b|отсутствовал|прекрат|закончил)", r"не\s+было\s+(ни\s+)?пожар",
    r"активност\w*\s+(нет\b|не\s+было|отсутствовал|прекрат|упал)", r"нулев\w+\s+(пожарн\w+\s+)?активност",
    r"\b\d+\s+(отдельн\w+\s+)?(пожар|очаг|возгоран)",
    r"\bno\s+(\w+\s+)?(wild)?fires?\b", r"zero\s+fires?", r"fires?\s+(stopped|ended|ceased)", r"\b\d+\s+(wild)?fires?\b",
    r"(fire|burning)\s+activity\s+(was\s+|is\s+)?(absent|none|zero|stopped)",
    r"өрт\w*\s+(болған\s+жоқ|жоқ|болма)", r"белсенділік\w*\s+(жоқ|болма)", r"\b\d+\s+өрт",
    r"өрт\w*\s+саны\s+0",
    r"индекс\w*\s*(=|равен|равна|составляет|:)\s*[-+]?\d", r"index\s*(=|is|of|:)\s*[-+]?\d",
    r"\d+(?:[.,]\d+)?\s*(гектар\w*|га\b|км²|км2|кв\.?\s*км|hectares?|ha\b|km²)",
]  # area words alone are fine ("не площадь пожара"); only a number with an area unit is forbidden
# A forbidden match is excused only by an adjacent negating frame: "нельзя сказать, что пожаров не было".
# At most 3 words between the negator and "что/that"; ":", ";", "—" and sentence ends break the frame.
NEGATION = re.compile(r"(нельзя|невозможно|не\s+(означает|значит|следует|говорит)|cannot|can't|does\s+not\s+mean|"
                      r"doesn't\s+mean|not\s+possible\s+to)(\s+[^\s:;—.!?]+){0,3}?\s*,?\s*(что|that)\s+$", re.I)


@functools.cache
def _static():
    """Loaded lazily so importing the module never needs the data folder."""
    data = data_dir() / "knowledge"
    golden = json.loads((data / "golden_questions.json").read_text(encoding="utf-8"))
    kb = json.loads((data / "knowledge.json").read_text(encoding="utf-8"))
    patterns = sorted({p for c in golden["cases"] for p in c["forbidden"]} | set(OWN_FORBIDDEN))
    return [re.compile(p, re.I) for p in patterns], {r["id"] for r in kb["rules"]}




def _norm(n):
    n = n.replace(",", ".")
    if "." in n:
        return str(float(n)).rstrip("0").rstrip(".")
    return str(int(n))


def _walk(obj, fn, key=None):
    if isinstance(obj, dict):
        for k, v in obj.items():
            _walk(v, fn, k)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, fn, key)
    else:
        fn(key, obj)


def facts(calls):
    """Typed allowed values from data fields of successful tool outputs.

    counts: quantities (counts, cells, confidence counts, version numbers);
    dates/times/cells/lines are only allowed in their own written form
    (YYYY-MM-DD or "2 ноября 2026", HH:MM, "i N j M", "строка N", "версия 2.0NRT").
    """
    f = {"counts": set(), "dates": set(), "times": set(), "cells": set(), "lines": set(), "versions": set(),
         "ids": set(), "strip": set(), "forecast": set()}
    for c in calls:
        out = c["output"]
        if not isinstance(out, dict) or "error" in out:
            continue
        data = c["name"] in DATA_TOOLS

        def take(k, v):
            if k in ("row_id", "event_id", "id", "knowledge_id", "availability_event_ids", "recovery_id") \
                    and isinstance(v, str):
                if k == "knowledge_id" or data:
                    f["ids"].add(v)
                    f["strip"].add(v)
            elif not data:
                return
            elif k in DATE_KEYS and isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v):  # no \b: "...02T15:40"
                f["dates"].add(v[:10])
                if len(v) >= 16 and v[10] == "T":
                    f["times"].add(v[11:16])
            elif k in COUNT_KEYS | RECOVERY_KEYS | FORECAST_KEYS and isinstance(v, (int, float)) \
                    and not isinstance(v, bool):
                f["counts"].add(_norm(str(v)))
                if k in RECOVERY_KEYS | FORECAST_KEYS:
                    f["counts"].add(_norm(str(abs(v))))      # "-0.05" is read as 0.05 by NUMBER
                if k in FORECAST_KEYS:
                    f["forecast"].add(_norm(str(v)))
            elif k == "line" and isinstance(v, int):
                f["lines"].add(str(v))
            elif k == "record_versions" and isinstance(v, str):  # only as "версия 2.0NRT", never as a count
                f["versions"].add(v)
                if len(v) >= 4:                 # distinctive strings like "61.03", "2.0NRT" may stand alone
                    f["strip"].add(v)
            elif k in ("source", "source_refs", "partial_snapshot_source_refs", "sensor", "name", "burn_id",
                       "method_version") and isinstance(v, str):
                f["strip"].add(v)                 # product names like MOD13Q1.061 are names, not numbers
        _walk({k: v for k, v in out.items() if k != "effective_filter"}, take)
        for r in out.get("rows", []):
            if not isinstance(r, dict):
                continue
            if isinstance(r.get("seasons_post"), list):     # "кривая по 3 сезонам" names the season count
                f["forecast"].add(str(len(r["seasons_post"])))
                f["counts"].add(str(len(r["seasons_post"])))
            for cell in r.get("cells", []):
                f["cells"].add(tuple(cell))
            for k, v in (r.get("raw_confidence_counts") or {}).items():
                f["counts"].add(_norm(str(v)))
                if re.fullmatch(r"\d+", k):
                    f["counts"].add(_norm(k))
    return f


def _scrub(text, strip):
    for s in sorted(strip, key=len, reverse=True):
        text = text.replace(s, " ")
    return PLATFORM_TOKENS.sub(" ", text)


def numbers_in(text, strip=()):
    """Numbers in free text after removing known ids/paths and platform names (used by golden scorer too)."""
    return {_norm(m) for m in NUMBER.findall(_scrub(text, strip))}


def _typed_free_text(text, f):
    text = _scrub(text, f["strip"])
    for rx in (DATE, RU_DATE, MONTH_YEAR, YEAR_WORD, TIME, CELL, LINE, VERSION):
        text = rx.sub(" ", text)
    return text


def check_numbers(text, f):
    """Every number must be a known date, time, cell, source line or count — each in its own form."""
    problems = []
    text = _scrub(text, f["strip"])
    for d in DATE.findall(text):
        if d not in f["dates"]:
            problems.append(f"date not present in tool output: {d}")
    text = DATE.sub(" ", text)
    for m in RU_DATE.finditer(text):
        day, month = int(m[1]), next(v for k, v in MONTHS.items() if m[2].lower().startswith(k))
        ok = any(int(d[8:]) == day and int(d[5:7]) == month and (not m[3] or d[:4] == m[3]) for d in f["dates"])
        if not ok:
            problems.append(f"date not present in tool output: {m[0]!r}")
    text = RU_DATE.sub(" ", text)
    for m in MONTH_YEAR.finditer(text):          # "ноябрь 2026": that month and year must occur in the data
        month = next(v for k, v in MONTHS.items() if m[1].lower().startswith(k))
        if not any(int(d[5:7]) == month and d[:4] == m[2] for d in f["dates"]):
            problems.append(f"month not present in tool output: {m[0]!r}")
    text = MONTH_YEAR.sub(" ", text)
    for m in YEAR_WORD.finditer(text):           # "2023 год": the year must occur in the data
        if not any(d[:4] == m[1] for d in f["dates"]):
            problems.append(f"year not present in tool output: {m[0]!r}")
    text = YEAR_WORD.sub(" ", text)
    for m in TIME.finditer(text):
        if f"{m[1]}:{m[2]}" not in f["times"]:
            problems.append(f"time not present in tool output: {m[0]}")
    text = TIME.sub(" ", text)
    for m in CELL.finditer(text):
        if (int(m[1]), int(m[2])) not in f["cells"]:
            problems.append(f"cell not present in tool output: {m[0]!r}")
    text = CELL.sub(" ", text)
    for m in LINE.finditer(text):
        if m[2] not in f["lines"]:
            problems.append(f"source line not present in tool output: {m[0]!r}")
    text = LINE.sub(" ", text)
    for m in VERSION.finditer(text):
        for v in re.split(r",\s*", m[2].rstrip(",. ")):
            if v and v not in f["versions"]:
                problems.append(f"product version not present in tool output: {v!r}")
    text = VERSION.sub(" ", text)
    for t in THOUSANDS.findall(text):
        if _norm(re.sub(r"\s", "", t)) not in f["counts"]:
            problems.append(f"number with digit groups not present in tool output: {t!r}")
        text = text.replace(t, " ")
    extra = {_norm(m) for m in NUMBER.findall(text)} - f["counts"] - CONSTANT_NUMBERS
    if extra:
        problems.append(f"numbers not present in tool output: {sorted(extra)}")
    return problems


REPORTED = re.compile(r"(что|that)\s+$", re.I)
# English frames may drop "that": "does not mean there were no fires".
EN_NEGATION = re.compile(r"(does\s+not|doesn't|do\s+not|don't|cannot|can't)\s+(mean|imply|show|prove|say|conclude|"
                         r"claim|confirm|establish|indicate|suggest|demonstrate|support)\s+(that\s+)?"
                         r"(there\s+(were|was)\s+)?$", re.I)
# "... cannot be reported as evidence of no fire activity" / "is not evidence that there were no fires".
# The negator must be adjacent: "is not evidence that there were no fires",
# "cannot be interpreted as no detections or no fires"; commas, dashes and clause breaks end the frame.
EN_EVIDENCE = re.compile(r"(\b(is\s+not|isn't|are\s+not|aren't|not|never|no)\s+(an?\s+)?(evidence|proof|sign|indication)"
                         r"\s+(of|that)\s+(there\s+(were|was)\s+)?"
                         r"|\b(cannot|can't|should\s+not|must\s+not)\s+be\s+(interpreted|read|taken|reported|treated)"
                         r"\s+as\s+([^.!?;:,—–-]{0,40}?\s+or\s+)?((evidence|proof)\s+(of|that)\s+"
                         r"(there\s+(were|was)\s+)?)?)$", re.I)
# Kazakh is verb-final: the negation follows the clause ("өрт болмады деп айтуға болмайды").
KK_AFTER = re.compile(r"^\w*\s+(деп\s+(айтуға|санауға|есептеуге|(қорытынды|тұжырым)\s+жасауға)\s+болмайды"
                      r"|деуге\s+болмайды|деген\s+(қорытынды|тұжырым)\s+жасауға\s+болмайды|дегенді\s+білдірмейді)",
                      re.I)
SENTENCE_NEGATION = re.compile(r"\b(нельзя|невозможно|не\s+(значит|означает|следует|говорит|доказывает)|"
                               r"cannot|can't|does\s+not|doesn't|is\s+not)\b", re.I)


def _excused(text, m):
    """A forbidden phrase is allowed only inside a negated frame:
    "нельзя сказать, что пожаров не было" (negator right before) or
    "сделать вывод, что пожары закончились, нельзя" (reported "что …" clause negated in the same sentence)."""
    before = text[max(0, m.start() - 80):m.start()]
    if NEGATION.search(before) or EN_NEGATION.search(before) or EN_EVIDENCE.search(before):
        return True
    if KK_AFTER.search(text[m.end():]):
        return True
    if REPORTED.search(text[max(0, m.start() - 6):m.start()]):
        start = max(text.rfind(".", 0, m.start()), text.rfind("!", 0, m.start()), text.rfind("?", 0, m.start())) + 1
        ends = [i for i in (text.find(c, m.end()) for c in ".!?") if i != -1]
        sentence = text[start:min(ends) if ends else len(text)]
        return bool(SENTENCE_NEGATION.search(sentence))
    return False


def _forbidden(text):
    hits = []
    for rx in _static()[0]:
        for m in rx.finditer(text):
            if not _excused(text, m):
                hits.append(rx.pattern)
                break
    return hits


def _sentence(text, pos):
    start = max(text.rfind(c, 0, pos) for c in ".!?|\n") + 1
    ends = [i for i in (text.find(c, pos) for c in ".!?|\n") if i != -1]
    return text[start:min(ends) if ends else len(text)], text[start:pos]


def check_recovery(text, rows, f):
    """Research rules 1, 3 and 4 for the post-fire layer.
    - "деградация" only in a sentence about a burn that is not_recovering without possible_logging (named in that
      sentence, or the only burn returned); a negated sentence ("деградации нет") is fine.
    - a term in seasons/years only with numbers from recovery_forecast; none returned = no term at all."""
    problems = []
    ok = [r for r in rows if r.get("status") == "not_recovering" and not (r.get("flags") or {}).get("possible_logging")]
    for m in DEGRADATION.finditer(text):
        sentence, before = _sentence(text, m.start())
        if _excused(text, m) or SENTENCE_NEG.search(before) or SENTENCE_NEG.search(sentence[len(before):]):
            continue
        named = [r for r in ok if r.get("name") and r["name"] in sentence or r.get("burn_id") in sentence]
        if not (named or (len(rows) == 1 and ok)):
            problems.append("'degradation' is allowed only for a burn with status not_recovering from get_recovery")
            break
    if rows:
        for m in TERM.finditer(_scrub(text, f["strip"])):
            nums = [_norm(x) for x in m.groups()[:2] if x]
            if any(n not in f["forecast"] for n in nums):
                problems.append(f"term not taken from recovery_forecast: {m[0]!r}")
    return problems


def validate(answer_json, calls, filter_digest, context_rules=()):
    """Return a list of problems (empty = pass).

    calls: [{"name", "arguments", "output"}] made in this request.
    context_rules: rules required by the active filter itself (empty rows, delivery
    events, partial dates in the DB), whatever the model chose to query.
    """
    problems = []
    if len(calls) > MAX_TOOL_CALLS:
        problems.append(f"too many tool calls: {len(calls)} > {MAX_TOOL_CALLS}")
    for c in calls:
        rows = c["output"].get("rows") if isinstance(c["output"], dict) else None
        if rows is not None and len(rows) > MAX_ROWS:
            problems.append(f"tool {c['name']} returned more than {MAX_ROWS} rows")
    try:
        ans = json.loads(answer_json) if isinstance(answer_json, str) else answer_json
    except json.JSONDecodeError:
        return problems + ["answer is not valid JSON"]
    if not isinstance(ans, dict) or set(ans) != ANSWER_KEYS:
        return problems + ["answer must have exactly text, evidence, limitations, filter_snapshot"]
    if not isinstance(ans["text"], str) or not ans["text"].strip():
        problems.append("text must be a non-empty string")
    for k in ("evidence", "limitations"):
        if not isinstance(ans[k], list) or not all(isinstance(x, str) for x in ans[k]):
            problems.append(f"{k} must be a list of strings")
    if not isinstance(ans["filter_snapshot"], str):
        problems.append("filter_snapshot must be a string")
    if problems:
        return problems
    if ans["filter_snapshot"] != filter_digest:
        problems.append("filter_snapshot does not match the filter at question time")
    if not any(c["name"] == "get_active_filter" and "error" not in c["output"] for c in calls):
        problems.append("get_active_filter was not called")

    f = facts(calls)
    unknown = [e for e in ans["evidence"] if e not in f["ids"]]
    if unknown:
        problems.append(f"evidence not returned by tools in this request: {unknown}")
    bad_rules = [x for x in ans["limitations"] if x.startswith("rule_") and x not in _static()[1]]
    if bad_rules:
        problems.append(f"unknown rule ids in limitations: {bad_rules}")
    problems += check_numbers(ans["text"], f)
    found = {_norm(m) for m in NUMBER.findall(_typed_free_text(ans["text"], f))}
    data_ids = {r.get("row_id") or r.get("event_id") or r.get("recovery_id") for c in calls if c["name"] in EVIDENCE_TOOLS
                for r in c["output"].get("rows", []) if isinstance(r, dict)} - {None}
    if found - CONSTANT_NUMBERS and not set(ans["evidence"]) & data_ids:
        problems.append("text has numbers but evidence cites no data row or event")

    for field in ("text", "limitations"):
        value = ans[field] if field == "text" else " | ".join(ans[field])
        for p in _forbidden(value):
            problems.append(f"forbidden statement in {field}: /{p}/")

    # research rule 1: "degradation" only for a not_recovering burn returned by get_recovery in this request
    rec_rows = [r for c in calls if c["name"] == "get_recovery" and isinstance(c["output"], dict)
                for r in c["output"].get("rows", []) if isinstance(r, dict)]
    problems += check_recovery(ans["text"] + " | " + " | ".join(ans["limitations"]), rec_rows, f)

    rows = [r for c in calls if c["name"] == "get_coverage" for r in c["output"].get("rows", [])]
    events = [r for c in calls if c["name"] == "get_source_events" for r in c["output"].get("rows", [])]
    need = set(context_rules)
    if any(r.get("positive_count") is None for r in rows):
        need.add("rule_01_empty_row_unknown")
    if events or any(r.get("availability_event_ids") for r in rows):
        need.add("rule_05_snpp_delivery_stop")
    if any(r.get("partial_snapshot_source_refs") for r in rows):
        need.add("rule_06_partial_snapshot")
    missing = sorted(need - set(ans["limitations"]))
    if missing:
        problems.append(f"limitations must include {missing}")
    return problems
