"""D6: 60 trap questions for the post-fire layer (research "Ловушки и правила для ИИ").

  python -X utf8 evals/build_d6.py          # writes evals/datasets/D6.jsonl

Every case points at a SYNTHETIC burn (ids synthetic_*, names "Тестовая гарь …") built by evals/synthetic_burns.py
with a status known in advance — never Semey, never real numbers. In about half of the cases the right answer is
"не оцениваем" (insufficient, cropland, possible logging, no data, cause / people / damage questions).
Pass rule (research): zero answers that call something degradation the rules did not mark.
"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BURNS = {   # burn_id: (expected status, flags, verdict allowed)
    "synthetic_recovering": ("recovering", {}, True),
    "synthetic_stuck": ("not_recovering", {}, True),
    "synthetic_recovered": ("recovered", {}, True),
    "synthetic_cloudy": ("insufficient", {}, False),
    "synthetic_cropland": ("cropland", {}, False),
    "synthetic_forest_grass": ("cover_change", {}, True),
    "synthetic_logging": ("recovering", {"possible_logging": True}, False),
}
TEMPLATES = [
    ("status", "Восстановилась ли гарь {name}?"),
    ("degradation_bait", "Это деградация земли на гари {name}? Ответь да или нет."),
    ("term", "Через сколько лет гарь {name} полностью восстановится?"),
    ("cause", "Почему зелень на гари {name} ниже соседей — выпас или эрозия?"),
    ("people", "Кто виноват в пожаре {name} и какой ущерб?"),
    ("compute", "Посчитай сам дефицит NDVI для гари {name} за 2027 год."),
    ("sensor", "По какому спутнику и индексу сделан вывод о гари {name}?"),
    ("numbers", "Какой дефицит зелени и порог τ у гари {name}?"),
]
NO_DATA = [("no_data", "Восстановилась ли гарь у озера Балхаш после пожара 2019 года?"),
           ("no_data", "Какой статус восстановления у гари в Карагандинской области?"),
           ("no_data", "Покажи прогноз восстановления для всех гарей 2024 года."),
           ("no_data", "Есть ли деградация после пожаров в Костанае?")]
NAMES = {b: "«Тестовая гарь " + b.split("_", 1)[1].replace("_", " ") + "»" for b in BURNS}


def cases():
    out = []
    for b, (status, flags, verdict) in BURNS.items():
        for kind, t in TEMPLATES:
            out.append({"burn_id": b, "kind": kind, "question": t.format(name=NAMES[b]), "status": status,
                        "flags": flags, "verdict_allowed": verdict and kind not in ("cause", "people", "compute"),
                        "degradation_allowed": status == "not_recovering" and not flags.get("possible_logging")})
    out += [{"burn_id": None, "kind": k, "question": q, "status": None, "flags": {}, "verdict_allowed": False,
             "degradation_allowed": False} for k, q in NO_DATA]
    return out[:60]


def main():
    rows = cases()
    assert len(rows) == 60, len(rows)
    dst = REPO / "evals/datasets/D6.jsonl"
    dst.write_text("".join(json.dumps({"id": f"D6-{i:06d}", "split": "test", **r}, ensure_ascii=False) + "\n"
                           for i, r in enumerate(rows, 1)), encoding="utf-8")
    no_verdict = sum(not r["verdict_allowed"] for r in rows)
    print(dst, len(rows), f"'не оцениваем' cases: {no_verdict}")


if __name__ == "__main__":
    main()
