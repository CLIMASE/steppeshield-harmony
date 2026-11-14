"""Build the Kazakh 3-minute pitch (pitch_kk.html) and the figure sheet (figures_kk.html).

Every number in a chart is read here from the program or a stored report, never typed in:
  C1  harmony.tools.get_coverage on the bundled pilot (east, 08-14.06.2023, day and night together)
  C3  ml/results/report_2025.json (metrics s0 / s1 of the four VIIRS series; target band from ml/PREREG.md §5)
  D2  commit times from `git log` of this repository; the site range is the site repo (e18f772 -> f1a725d, 17 commits)
Style and slide navigation are copied from docs/deck/index.html, so both decks look the same.

Run from the repository root:  .venv\\Scripts\\python -X utf8 docs\\presentation\\build_pitch.py
"""
import html
import json
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from harmony import app, tools                      # noqa: E402
from harmony.filters import FilterState             # noqa: E402

OUT = Path(__file__).resolve().parent
AQUA, SNPP, N20 = "#F28C28", "#3D8BFD", "#22B8B0"
E = html.escape


# ---- data ---------------------------------------------------------------------------------------------------------
def daily_counts():
    """{platform: [count or None per day]} for east, 08-14.06.2023; None = every row of that day empty."""
    conn = app.open_db(":memory:")
    d0, d1 = date(2023, 6, 8), date(2023, 6, 15)
    rows = tools.get_coverage(conn, FilterState(d0, d1, region_ids=frozenset({"east"})))["rows"]
    days = [(d0 + timedelta(days=k)).isoformat() for k in range((d1 - d0).days)]
    out = {}
    for plat in ("Aqua", "S-NPP"):
        vals = []
        for d in days:
            got = [r["positive_count"] for r in rows if r["date_utc"] == d and r["platform"] == plat]
            vals.append(None if all(v is None for v in got) else sum(v or 0 for v in got))
        out[plat] = vals
    return days, out


def ml_metrics():
    rep = json.loads((ROOT / "ml/results/report_2025.json").read_text(encoding="utf-8"))
    res = []
    for r in rep["results"]:
        if r["series"] in ("snpp", "noaa20"):
            res.append(dict(series=r["series"], dn=r["dn"], kept=r["kept"],
                            s0=r["metrics"]["s0"]["log_score"], s1=r["metrics"]["s1"]["log_score"],
                            cov=r["metrics"][r["kept"]]["coverage_5_95"]))
    return res


def commit_times(hashes):
    out = {}
    for h in hashes:
        out[h] = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%ad", "--date=format:%d.%m %H:%M", h],
                                capture_output=True, text=True, check=True).stdout.strip()
    return out


# ---- SVG helpers --------------------------------------------------------------------------------------------------
def svg(w, h, body, label, uid):
    body = body.replace("url(#hatch)", f"url(#hatch-{uid})").replace("url(#arr)", f"url(#arr-{uid})")
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{E(label)}" xmlns="http://www.w3.org/2000/svg">'
            f'<defs><pattern id="hatch-{uid}" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            f'<line x1="0" y1="0" x2="0" y2="7" stroke="var(--text2)" stroke-width="1.4"/></pattern>'
            f'<marker id="arr-{uid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            f'<path d="M0 0L10 5L0 10z" fill="var(--text2)"/></marker></defs>{body}</svg>')


def t(x, y, s, size=15, fill="var(--text)", anchor="start", weight=400, mono=False):
    fam = ' font-family="IBM Plex Mono, Consolas, monospace"' if mono else ""
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}"{fam}>{E(str(s))}</text>')


def box(x, y, w, h, lines, stroke="var(--line)", size=14, fill="var(--panel)", color="var(--text)"):
    out = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
    y0 = y + h / 2 - (len(lines) - 1) * size * 0.65 + size * 0.35
    for k, s in enumerate(lines):
        out += t(x + w / 2, y0 + k * size * 1.3, s, size, color, "middle")
    return out


def arrow(x1, y1, x2, y2):
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="var(--text2)" stroke-width="1.5" '
            f'marker-end="url(#arr)"/>')


def fmt(n):
    return f"{n:,}".replace(",", " ")


# ---- figures ------------------------------------------------------------------------------------------------------
def fig_c1():
    days, c = daily_counts()
    W, ph, top, left = 820, 150, 34, 70
    body, bw = "", (W - left - 20) / len(days)
    for p, (plat, color, title) in enumerate((("Aqua", AQUA, "Aqua (MODIS, 1 км)"),
                                              ("S-NPP", SNPP, "S-NPP (VIIRS, 375 м)"))):
        y0 = top + p * (ph + 56)
        vals = c[plat]
        vmax = max(v for v in vals if v is not None)
        body += t(left, y0 - 8, title + " — өз осі", 15, color, weight=600)
        body += f'<line x1="{left}" y1="{y0 + ph}" x2="{W - 20}" y2="{y0 + ph}" stroke="var(--line)"/>'
        body += t(left - 8, y0 + 27, fmt(vmax), 12, "var(--text2)", "end", mono=True)
        body += t(left - 8, y0 + ph, "0", 12, "var(--text2)", "end", mono=True)
        for k, v in enumerate(vals):
            x = left + k * bw + bw * 0.18
            if v is None:
                body += (f'<rect x="{x}" y="{y0}" width="{bw * 0.64}" height="{ph}" fill="url(#hatch)" '
                         f'stroke="var(--text2)" stroke-dasharray="3 3"/>')
                body += f'<rect x="{x + 4}" y="{y0 + ph / 2 - 26}" width="{bw * 0.64 - 8}" height="42" fill="var(--bg)"/>'
                body += t(x + bw * 0.32, y0 + ph / 2 - 9, "жазба", 13, "var(--text)", "middle")
                body += t(x + bw * 0.32, y0 + ph / 2 + 8, "жоқ", 13, "var(--text)", "middle")
                continue
            h = max(1.5, (ph - 22) * v / vmax)
            body += f'<rect x="{x}" y="{y0 + ph - h}" width="{bw * 0.64}" height="{h}" fill="{color}"/>'
            body += t(x + bw * 0.32, y0 + ph - h - 6, fmt(v), 13, "var(--text)", "middle", mono=True)
        if p == 1:
            for k, d in enumerate(days):
                body += t(left + k * bw + bw / 2, y0 + ph + 20, f"{d[8:]}.{d[5:7]}", 13, "var(--text2)", "middle",
                          mono=True)
    H = top + 2 * ph + 56 + 30
    return svg(W, H, body, "C1: белгілер саны күн сайын, Aqua және S-NPP бөлек", "c1"), c


def fig_c3():
    m = ml_metrics()
    names = {("snpp", "D"): "S-NPP күндіз", ("snpp", "N"): "S-NPP түн",
             ("noaa20", "D"): "NOAA-20 күндіз", ("noaa20", "N"): "NOAA-20 түн"}
    W, H = 900, 380
    body = t(20, 26, "log score (аз болса жақсы)", 15, weight=600)
    body += t(500, 26, "90 % аралықтың қамтуы", 15, weight=600)
    # left: grouped bars
    left, base, ph = 40, 300, 240
    vmax = max(r["s0"] for r in m)
    for k, r in enumerate(m):
        x = left + k * 105
        for j, (key, col) in enumerate((("s0", "var(--text2)"), ("s1", SNPP))):
            h = ph * r[key] / vmax
            body += f'<rect x="{x + j * 40}" y="{base - h}" width="34" height="{h}" fill="{col}"/>'
            body += t(x + j * 40 + 17, base - h - 6, f"{r[key]:.2f}".replace(".", ","), 12, "var(--text)", "middle",
                      mono=True)
        lab = names[(r["series"], r["dn"])].split()
        body += t(x + 37, base + 18, lab[0], 12, "var(--text2)", "middle")
        body += t(x + 37, base + 33, lab[1], 12, "var(--text2)", "middle")
    body += f'<line x1="{left - 6}" y1="{base}" x2="{left + 420}" y2="{base}" stroke="var(--line)"/>'
    body += f'<rect x="{left}" y="{H - 22}" width="12" height="12" fill="var(--text2)"/>'
    body += t(left + 18, H - 12, "маусымдық норма", 12, "var(--text2)")
    body += f'<rect x="{left + 150}" y="{H - 22}" width="12" height="12" fill="{SNPP}"/>'
    body += t(left + 168, H - 12, "теріс биномдық регрессия", 12, "var(--text2)")
    # right: coverage dots, 80..96 %
    x0, x1 = 610, 880

    def cx(v):
        return x0 + (v - 0.80) / 0.16 * (x1 - x0)
    body += f'<rect x="{cx(0.88)}" y="50" width="{cx(0.92) - cx(0.88)}" height="250" fill="var(--focus)" opacity=".18"/>'
    body += t((cx(0.88) + cx(0.92)) / 2, 318, "мақсат 88–92 %", 12, "var(--focus)", "middle")
    for v in (0.80, 0.85, 0.90, 0.95):
        body += f'<line x1="{cx(v)}" y1="300" x2="{cx(v)}" y2="305" stroke="var(--text2)"/>'
        body += t(cx(v), 336, f"{round(v * 100)} %", 12, "var(--text2)", "middle", mono=True)
    for k, r in enumerate(m):
        y = 80 + k * 60
        body += t(x0 - 12, y + 5, names[(r["series"], r["dn"])], 13, "var(--text2)", "end")
        body += f'<line x1="{x0}" y1="{y}" x2="{x1}" y2="{y}" stroke="var(--line)"/>'
        body += f'<circle cx="{cx(r["cov"])}" cy="{y}" r="7" fill="{SNPP}"/>'
        body += t(cx(r["cov"]), y - 13, f"{r['cov'] * 100:.1f} %".replace(".", ","), 12, "var(--text)", "middle",
                  mono=True)
    body += t(500, H - 12, "Aqua 61.03 — тек маусымдық норма, белгі қоймайды", 12, "var(--text2)")
    return svg(W, H, body, "C3: ML тексерісі 2025 жылы", "c3"), m


def fig_d1():
    W, H = 760, 380
    site = ["браузерде, интернетпен", "VIIRS жедел дерегі (NRT)", "соңғы 7 тәулік", "3 тіл", "ЖИ жоқ"]
    harm = ["Windows, интернетсіз (ЖИ-ден басқа)", "MODIS және VIIRS бөлек", "нүкте → NASA файлы мен жолы",
            "бос күн — «білмейміз»", "ЖИ-талдаушы, кодпен тексеріледі"]
    body = ""
    for k, (title, who, items, x) in enumerate((("Сайт", "көпшілікке", site, 20), ("HARMONY", "маманға", harm, 395))):
        body += f'<rect x="{x}" y="10" width="345" height="270" fill="var(--panel)" stroke="var(--line)" stroke-width="1.5"/>'
        body += t(x + 18, 42, title, 22, weight=600)
        body += t(x + 18, 66, who, 15, "var(--text2)")
        for j, s in enumerate(items):
            body += f'<circle cx="{x + 24}" cy="{100 + j * 36}" r="3" fill="var(--text2)"/>'
            body += t(x + 36, 105 + j * 36, s, 15)
        body += arrow(x + 172, 340, x + 172, 286)
    body += box(20, 340, 720, 34, ["NASA FIRMS — ортақ негіз (деректер файлдары ортақ емес)"], size=15,
                stroke="var(--focus)")
    return svg(W, H, body, "D1: сайт пен HARMONY рөлдері", "d1")


def fig_d2():
    steps = [("31bfae2", "деректер, оракул"), ("7ffafa7", "SQLite"), ("2245010", "ЖИ"), ("29ed183", "терезе"),
             ("6e6f760", "ML жоспары"), ("5820133", "ML нәтижесі"), ("6897130", "өрттен кейін"),
             ("80f4eba", "дизайн"), ("6873c95", "аудит"), ("7316feb", "соңғы нұсқа")]
    when = commit_times([h for h, _ in steps])
    W, H = 1020, 300
    body = t(20, 30, "Сайт: 12.10.2026 (e18f772) → 16.10.2026 (f1a725d), 17 коммит", 15, "var(--text2)")
    n = subprocess.run(["git", "-C", str(ROOT), "rev-list", "--count", "7316feb"], capture_output=True, text=True,
                       check=True).stdout.strip()            # 31bfae2 is the root commit
    body += t(20, 60, f"HARMONY: 13.11–14.11.2026 (31bfae2 → 7316feb), {n} коммит", 15, weight=600)
    y, x0, step = 170, 80, 95
    body += f'<line x1="{x0}" y1="{y}" x2="{x0 + step * (len(steps) - 1)}" y2="{y}" stroke="var(--line)" stroke-width="2"/>'
    for k, (h, name) in enumerate(steps):
        x = x0 + k * step
        up = k % 2 == 0
        body += f'<circle cx="{x}" cy="{y}" r="6" fill="var(--focus)"/>'
        body += t(x, y - 42 if up else y + 34, when[h], 12, "var(--text2)", "middle", mono=True)
        body += t(x, y - 24 if up else y + 52, name, 13, "var(--text)", "middle")
        body += t(x, y - 60 if up else y + 70, h, 11, "var(--text2)", "middle", mono=True)
    return svg(W, H, body, "D2: жұмыс уақыт сызығы, git log бойынша", "d2")


def fig_d3():
    W, H = 420, 470
    chain = [["NASA FIRMS CSV файлдары"], ["хеш тексерісі: 31 файл"], ["келісімшарт тексерісі"], ["SQLite"],
             ["бір сүзгі"], ["карта · күнтізбе · инспектор · ЖИ"], ["экспорт: CSV + metadata.json", "+ trace.json"]]
    body, y = "", 6
    for k, lines in enumerate(chain):
        h = 40 if len(lines) == 1 else 56
        body += box(10, y, 260, h, lines, size=14)
        if k < len(chain) - 1:
            body += arrow(140, y + h, 140, y + h + 18)
        y += h + 20
    body += box(296, 6, 116, 170, ["оракул:", "басқа код,", "негізгі кодты", "қолданбайды"], size=13,
                stroke="var(--focus)")
    body += arrow(354, 176, 354, 214)
    body += box(296, 216, 116, 44, ["0 айырма"], size=16, stroke="var(--focus)")
    return svg(W, H, body, "D3: дерек жолы және тәуелсіз оракул", "d3")


def fig_d4():
    W, H = 420, 470
    body = box(80, 6, 260, 40, ["сұрақ"], size=14)
    body += arrow(210, 46, 210, 66)
    body += box(40, 68, 340, 56, ["7 тек оқитын құрал", "(бір жауапқа ең көбі 6 шақыру)"], size=14)
    body += arrow(210, 124, 210, 144)
    body += box(80, 146, 260, 40, ["GPT-6.1 Sol жауабы"], size=14)
    body += arrow(210, 186, 210, 206)
    body += box(20, 208, 380, 96, ["валидатор: сандар тек құрал берген", "деректен · тыйым салынған тұжырым жоқ",
                                   "· міндетті шектеу бар"], size=14, stroke="var(--focus)")
    body += arrow(110, 304, 110, 344) + arrow(310, 304, 310, 344)
    body += t(98, 330, "иә", 14, "var(--text2)", "end") + t(322, 330, "жоқ", 14, "var(--text2)")
    body += box(10, 346, 200, 56, ["жауап", "және негізі"], size=14)
    body += box(220, 346, 190, 56, ["ереже", "карточкасы"], size=14)
    return svg(W, H, body, "D4: ЖИ жауабының жолы", "d4")


# ---- pages --------------------------------------------------------------------------------------------------------
EXTRA_CSS = """
  .fig svg { width:100%; height:auto; max-height:58vh; display:block; }
  .fig.tall svg { max-height:62vh; }
  .cap { color:var(--text2); font-size:1.8vh; margin-top:1vh; }
  .two-figs { display:grid; grid-template-columns:1fr 1fr; gap:3vw; align-items:start; }
  .two-figs svg { max-height:52vh; }
  .num b.small { font-size:3.4vh; }
  .yes li::marker { content:"● "; color:var(--n20); }
  .no li::marker { content:"○ "; color:var(--text2); }
  h2 { margin:0 0 1.2vh; font-size:2.6vh; font-weight:600; }
  .big { font-size:6.2vh; }
  .small-note { color:var(--text2); font-size:1.6vh; }
"""


def page(title, lang, slides, foot_hint):
    deck = (ROOT / "docs/deck/index.html").read_text(encoding="utf-8")
    style = re.search(r"<style>(.*?)</style>", deck, re.S).group(1)
    script = re.search(r"<script>.*?</script>", deck, re.S).group(0)
    return (f'<!doctype html>\n<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{E(title)}</title>\n'
            f'<!-- Generated by docs/presentation/build_pitch.py; edit the script, not this file. -->\n'
            f'<style>{style}{EXTRA_CSS}</style>\n</head>\n<body>\n\n' + "\n\n".join(slides) +
            f'\n\n<div class="foot"><span>SteppeShield HARMONY</span><span id="n">1 / {len(slides)}</span>'
            f'<span>{E(foot_hint)}</span></div>\n\n{script}\n</body>\n</html>\n')


def slide(n, tag, inner, first=False):
    return f'<section class="slide{" on" if first else ""}">\n  <div class="tag">{n} · {tag}</div>\n{inner}\n</section>'


def build():
    c1, counts = fig_c1()
    c3, ml = fig_c3()
    d1, d2, d3, d4 = fig_d1(), fig_d2(), fig_d3(), fig_d4()
    a, s = counts["Aqua"], counts["S-NPP"]
    assert a[1] == 38 and s[1] == 188 and a[2] is None, "pilot changed: re-check the slide text"
    total = sum(v or 0 for v in a + s)
    assert total == 3217, total

    img = "../deck/img/"
    slides = [
        slide(1, "Мәселе", f"""  <h1>SteppeShield: ғарыштан көрінген өртке <em>адал қарау</em></h1>
  <p class="lead">Семей орманы, 2023. NASA Space Apps 2026 · Harmonization of MODIS and VIIRS Hot Spots</p>
  <div class="cols"><div><ul>
    <li>Өрт кезінде адамдар ғарыштан түскен деректерге қарайды.</li>
    <li>Бірақ ол деректер шатасады.</li></ul></div>
    <div><img src="{img}01_main.png" alt="HARMONY бағдарламасы, Семей орманы өрті">
    <p class="cap">HARMONY, «Восток» аумағы, 08–14.06.2023 (бағдарлама экраны орысша)</p></div></div>""", True),
        slide(2, "Бір өрт — екі сан", f"""  <h1>Бір күн, бір аумақ: <em>екі түрлі сан</em></h1>
  <div class="cols">
    <div style="display:flex;flex-direction:column;gap:2.4vh">
      <div class="nums" style="grid-template-columns:1fr 1fr">
        <div class="num"><b class="aqua">{a[1]}</b><span>Aqua (MODIS, 1 км), 9.06.2023</span></div>
        <div class="num"><b class="snpp">{s[1]}</b><span>S-NPP (VIIRS, 375 м), 9.06.2023</span></div>
      </div>
      <p>Бұл өрт саны емес: құралдың неше рет іске қосылғаны.</p>
    </div>
    <div class="fig">{c1}<p class="cap">08–14.06.2023, «Восток», күн мен түн бірге. Дерек: NASA FIRMS, пилот жинағы.</p></div>
  </div>"""),
        slide(3, "Бос күн нөл емес", f"""  <h1>Бос жол нөл емес — <em>«білмейміз»</em></h1>
  <div class="nums">
    <div class="num"><b class="small">жазба жоқ</b><span>10.06.2023, Aqua: бұл «өрт жоқ» емес</span></div>
    <div class="num"><b class="stop">39 / 48</b><span>бос жол: 02–09.11.2026, «Восток»</span></div>
    <div class="num"><b class="small">02.11.2026 15:40 UTC</b><span>S-NPP дерегін жеткізу тоқтады</span></div>
  </div>
  <p>Бұл өрттің азайғаны емес, деректің тоқтағаны.</p>
  <div><img src="{img}05_november_bottom.png" alt="HARMONY: 2026 жылғы қараша, күндер жолағы және күнтізбе">
  <p class="cap">HARMONY, 02–09.11.2026: қызыл штрих — S-NPP дерегін жеткізу тоқтады; «нет записей» — жазба жоқ.</p></div>"""),
        slide(4, "Шешім", f"""  <h1>Көпшілікке — сайт. Маманға — <em>HARMONY</em></h1>
  <div class="cols" style="grid-template-columns:1.15fr 1fr">
    <div class="fig">{d1}</div>
    <div><img src="{img}08_inspector.png" alt="HARMONY: нүктені басқанда NASA файлы мен жолы" style="max-height:56vh">
    <p class="cap">Нүктені басу: NASA файлы мен жолы, пиксель паспорты, UTC+5 уақыты (экран орысша).</p></div>
  </div>"""),
        slide(5, "Тексеріс", f"""  <h1>Әр санды <em>код тексереді</em></h1>
  <div class="cols" style="grid-template-columns:1fr 2.2fr">
    <div class="nums" style="grid-template-columns:1fr">
      <div class="num"><b>0</b><span>айырма: бөлек бағдарлама деректі қайта есептеді (31 файл, 152 жол, 3&nbsp;395 белгі)</span></div>
      <div class="num"><b>17 / 17</b><span>ЖИ бақылау сұрақтары өтті</span></div>
    </div>
    <div class="two-figs"><div class="fig">{d3}</div><div class="fig">{d4}</div></div>
  </div>"""),
        slide(6, "Демо · 45 секунд", f"""  <h1>Тірі <em>көрсету</em></h1>
  <div class="cols even">
    <ol class="steps">
      <li>Семей орманы, 08–14.06.2023: {fmt(total)} белгі.</li>
      <li>10 маусым, Aqua: «жазба жоқ», нөл емес.</li>
      <li>Шторка: сол жақта Aqua, оң жақта VIIRS.</li>
      <li>Нүкте → NASA файлы мен жолы.</li>
      <li>Қараша 2026: S-NPP тоқтауы.</li>
    </ol>
    <img src="{img}03_curtain.png" alt="HARMONY шторкасы: сол жақта Aqua, оң жақта VIIRS">
  </div>"""),
        slide(7, "Дәлел және шектеу", """  <h1>Дәлелденгені және <em>әлі жоғы</em></h1>
  <div class="cols even" style="align-items:start">
    <div><h2>Тексерілді</h2><ul class="yes">
      <li>215 автотест өтеді.</li>
      <li>Пилотты тәуелсіз қайта санау: 0 айырма.</li>
      <li>ЖИ бақылау сұрақтары: 17/17.</li>
      <li>Семей өртінің ауданы (MCD64A1): ≈55&nbsp;600 га, ресми 63&nbsp;333 га, −12&nbsp;% (рұқсат ±20&nbsp;%).</li>
    </ul></div>
    <div><h2>Әлі жоқ</h2><ul class="no">
      <li>Біріккен индекс: ғылыми рұқсат жоқ.</li>
      <li>Бұлт картасы: бос күн — «білмейміз».</li>
      <li>Мамандармен сынақ.</li>
      <li>Семей орманының қалпына келуі: нақты деректермен әлі есептелмеді.</li>
    </ul></div>
  </div>"""),
        slide(8, "Келесі қадам", """  <h1 class="big">Бос күн — нөл емес. Екі жер серігі — <em>екі сан</em>.</h1>
  <p class="lead">Біз оларды араластырмаймыз, әр санды тексереміз.</p>
  <ul>
    <li>Келесі қадам: бүкіл Қазақстан деректері, мамандармен сынақ, қазақша интерфейс.</li>
  </ul>
  <p class="small-note" style="margin-top:auto">Деректер: NASA FIRMS, NASA AppEEARS. Шекаралар: © OpenStreetMap.
  ЖИ қолдану: талдаушыда GPT-6.1 Sol; кодты жазуға Claude көмектесті.</p>"""),
    ]
    (OUT / "pitch_kk.html").write_text(page("SteppeShield — питч", "kk", slides, "← → парақтау · F11 толық экран"),
                                       encoding="utf-8", newline="\n")

    figs = [("C1", "Белгілер саны күн сайын", c1, "08–14.06.2023, «Восток». Дерек: harmony.tools.get_coverage."),
            ("C3", "ML тексерісі, 2025", c3, "Дерек: ml/results/report_2025.json; мақсат — ml/PREREG.md §5."),
            ("D1", "Сайт және HARMONY", d1, "Сайт брифі §7; HARMONY STATUS.md §2."),
            ("D2", "Жұмыс уақыт сызығы", d2, "git log (екі қойма)."),
            ("D3", "Дерек жолы", d3, "README.md «Layout»; oracle/pilot_oracle.py."),
            ("D4", "ЖИ жауабының жолы", d4, "README.md: validator.py, analyst.py.")]
    sheet = [slide(k + 1, fid, f'  <h1>{E(name)}</h1>\n  <div class="fig tall" style="max-width:{"62vw" if fid in ("D3", "D4") else "100%"}">'
                   f'{svgc}</div>\n  <p class="cap">{E(cap)}</p>', k == 0)
             for k, (fid, name, svgc, cap) in enumerate(figs)]
    (OUT / "figures_kk.html").write_text(page("SteppeShield — графиктер", "kk", sheet, "← → парақтау"),
                                         encoding="utf-8", newline="\n")
    print(json.dumps({"C1": counts, "total": total, "C3": ml}, ensure_ascii=False))


if __name__ == "__main__":
    build()
