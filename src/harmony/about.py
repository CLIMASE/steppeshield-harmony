"""Text of the «О программе» window: version, what the program does and does not do, data and licences.

Plain Russian, no promises: every claim here matches the code or an owner document. Licences of the bundled
packages were read from the installed package metadata (see THIRD_PARTY_LICENSES.md for the full list).
"""
import html
import subprocess
from functools import lru_cache
from pathlib import Path

from . import __version__
from .ai_provider import DEFAULT_MODEL
from .db import SCHEMA_VERSION

DOES = [
    "Показывает обнаружения огня NASA FIRMS по Казахстану отдельно по спутникам: Aqua (MODIS), S-NPP и NOAA-20 "
    "(VIIRS). Спутники не складываются в общий индекс.",
    "Ведёт календарь наблюдений: пустая строка значит «наблюдаемость неизвестна», а не «пожаров не было».",
    "По клику на точку показывает исходный файл NASA и номер строки.",
    "ИИ-аналитик (нужны интернет и свой ключ OpenAI) отвечает по данным на экране. Каждое число в ответе код "
    "сверяет с выводом инструментов; ответ, не прошедший проверку, заменяется карточкой по правилам.",
    "Без сети и без ключа работает всё, кроме ИИ: вместо ответа — карточка по правилам.",
    "Выгружает CSV и JSON текущего фильтра и справку по событию в PDF.",
]

DOES_NOT = [
    "Не система оповещения о чрезвычайных ситуациях и не официальные данные государственных служб. "
    "Это исследовательский инструмент.",
    "Не видит огонь под облаками и между пролётами спутников. Отсутствие точек не доказывает, что пожара не было.",
    "Не обновляет данные сама: внутри снимок пилота (июнь 2023 и ноябрь 2026, два участка) и готовые слои, "
    "посчитанные заранее по архиву NASA FIRMS.",
    "Не считает площадь пожара и ущерб.",
    "Не отправляет данные никуда, пока вы не задали вопрос ИИ.",
]

CAVEATS = [
    "Слой «Эксперимент ML» и сроки восстановления гарей — экспериментальные оценки с диапазоном, не прогноз "
    "для решений.",
    "ИИ может ошибаться. Код проверяет числа и обязательные оговорки, но не каждую связку «число — спутник — дата». "
    "Сверяйте ответ по ссылкам-основаниям.",
    "В OpenAI уходят только вопрос, итоги инструментов (не больше 200 строк на вызов, до 6 вызовов) и фрагменты "
    "правил с именами файлов данных NASA. Пути на вашем компьютере, имя пользователя и ключи не уходят. Ключ "
    "хранится в диспетчере учётных данных Windows.",
]

# (name, what it is used for, licence). Data: owner strategy p. 33 «Лицензии»; packages: installed metadata.
DATA = [
    ("NASA FIRMS (MODIS C6.1, VIIRS 375 м; архив и NRT)", "точки на карте, календарь",
     "открытые данные NASA, с указанием источника"),
    ("NASA AppEEARS: MODIS MOD13Q1, MCD64A1, MCD12Q1; VIIRS VNP13A1", "восстановление гарей (скачивается скриптом, "
     "в поставке нет)", "открытые данные NASA, с указанием источника"),
    ("NASA POWER", "погода для исследования растительности (скрипт, в поставке нет)",
     "открытые данные NASA, с указанием источника"),
    ("OpenStreetMap, границы областей", "контуры областей на карте", "ODbL 1.0, © участники OpenStreetMap"),
    ("Copernicus DEM GLO-90 (ESA)", "рельеф карты (отмывка, высоты преувеличены в 10 раз — картинка, не измерение)",
     "свободная лицензия Copernicus DEM: © DLR e.V. 2010-2014 и © Airbus Defence and Space GmbH 2014-2018, "
     "предоставлено в рамках COPERNICUS Европейским союзом и ЕКА"),
    ("Natural Earth 5.1.2", "слои «Населённые пункты», «Реки и озёра»", "общественное достояние (public domain)"),
    ("ESA WorldCover 10 м, 2021", "слой «Лес» (доля деревьев в ячейке 2 км)",
     "CC BY 4.0: © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by "
     "ESA WorldCover consortium"),
    ("NASA MODIS MCD43A4 v061 (NBAR, 500 м), лето 2024", "слой «Снимок MODIS (лето)», медиана 4 дат, 1 км",
     "без ограничений (NASA EOSDIS); Schaaf, Wang 2021, NASA LP DAAC, doi:10.5067/MODIS/MCD43A4.061"),
]
SOFTWARE = [
    ("Python 3.12", "PSF License 2.0"),
    ("PySide6 6.12 / Qt 6", "LGPL-3.0 (модуль Qt Virtual Keyboard под GPL-3.0 из сборки убран)"),
    ("openai 3.50", "Apache-2.0"),
    ("keyring 25", "MIT"),
    ("шрифт IBM Plex Mono", "SIL Open Font License 1.1"),
    ("SQLite", "общественное достояние"),
]

# Qt rich text ignores most CSS on tables; cellpadding/cellspacing keep the columns apart.
TABLE = '<table cellpadding="4" cellspacing="0">'


@lru_cache(maxsize=1)
def commit():
    """Short git commit of a source checkout; None in the built exe or without git."""
    root = Path(__file__).resolve().parents[2]
    if not (root / ".git").exists():
        return None
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True,
                             timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _ul(items):
    return "<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in items) + "</ul>"


def about_html(commit_id=None):
    """HTML for the «О программе» window (QTextBrowser / QLabel rich text). commit_id defaults to commit()."""
    c = commit_id if commit_id is not None else commit()
    rows = "".join(f"<tr><td>{html.escape(a)}</td><td>{html.escape(b)}</td><td>{html.escape(l)}</td></tr>"
                   for a, b, l in DATA)
    soft = "".join(f"<tr><td>{html.escape(a)}</td><td>{html.escape(l)}</td></tr>" for a, l in SOFTWARE)
    return (
        "<h2>SteppeShield HARMONY</h2>"
        f"<p>Версия {html.escape(__version__)} · коммит {html.escape(c or 'неизвестен')} · схема базы "
        f"{html.escape(SCHEMA_VERSION)} · модель ИИ {html.escape(DEFAULT_MODEL)}</p>"
        "<h3>Что делает</h3>" + _ul(DOES) +
        "<h3>Чего не делает</h3>" + _ul(DOES_NOT) +
        "<h3>Оговорки</h3>" + _ul(CAVEATS) +
        "<h3>Данные</h3>" + TABLE + "<tr><th>Источник</th><th>Для чего</th><th>Условия</th></tr>" + rows + "</table>"
        "<h3>Программы и шрифты</h3>" + TABLE + "<tr><th>Компонент</th><th>Лицензия</th></tr>" + soft + "</table>"
        "<p>Полный список — в файле THIRD_PARTY_LICENSES.md проекта. Лицензия кода HARMONY ещё не выбрана "
        "владельцем.</p>"
    )
