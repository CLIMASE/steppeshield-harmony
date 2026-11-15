"""Build the talk decks docs/deck/index.html (RU) and index_kk.html (KK): 6 slides, 3:00, one per section of
docs/presentation/speech_2speakers_ru.md / speech_2speakers_kk.md.

Numbers that live in the repository are read here at build time, never typed in:
  pilot counts            harmony.tools.get_coverage on the bundled pilot (east)
  ML activity models      ml/results/report_2025.json
  vegetation forecast v2  ml/veg2/results/report_veg2.json
  unrecovered burns       harmony.unrecovered.from_veg2 over data/ml/burns_veg2_v1.json
Numbers from documents (Semey HLS 2025, area check) are constants below with their source; the speaker notes on
every slide (press N) list the source of each number. Style and navigation follow the earlier deck.

Run from the repository root:  .venv\\Scripts\\python -X utf8 docs\\deck\\build_deck.py
"""
import html
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from harmony import app, tools, unrecovered       # noqa: E402
from harmony.filters import FilterState           # noqa: E402

E = html.escape
OUT = Path(__file__).resolve().parent / "index.html"
SNPP, N20, AQUA, GREY = "#3D8BFD", "#22B8B0", "#F28C28", "#9AA3AD"

# ---- constants from documents (verified by hand; see the speaker notes) ----------------------------------------
SEMEY = dict(area_ha=55600, official_ha=63333,             # docs/semey_recovery.md §Как считали, DECISIONS.md
             evi_def=("0,126", "0,109", "0,115"), tau="0,013",  # docs/semey_recovery.md, table «Что изменилось»
             forest=161, forest_rec=142, forest_not=19,    # same table; 19 of the 83 flips, all source_sensitive
             flips=83, evi_r2="0,786")                      # gap2025_summary.json: source_sensitive 83, evi r2 0.786
ORACLE = dict(files=31, rows=152, detections=3395, diff=0)  # oracle/pilot_oracle.py output, rerun for this deck
TESTS = 300                                                  # unittest discover on 08db216, rerun for this deck
GOLDEN = "17 / 17"                                           # evals/runs/20261113T215157Z_gpt-6.1-sol_low.json


def fmt(n):
    return f"{n:,}".replace(",", " ")


def comma(x, nd=2):
    return f"{x:.{nd}f}".replace(".", ",")


# ---- data ---------------------------------------------------------------------------------------------------------
def pilot():
    conn = app.open_db(":memory:")
    rows = tools.get_coverage(conn, FilterState(date(2023, 6, 8), date(2023, 6, 15),
                                                region_ids=frozenset({"east"})))["rows"]

    def day(d, plat):
        v = [r["positive_count"] for r in rows if r["date_utc"] == d and r["platform"] == plat]
        return None if all(x is None for x in v) else sum(x or 0 for x in v)
    out = {d: {p: day(d, p) for p in ("Aqua", "S-NPP")} for d in ("2023-06-08", "2023-06-09", "2023-06-10")}
    assert out["2023-06-09"] == {"Aqua": 38, "S-NPP": 188} and out["2023-06-10"]["Aqua"] is None, out
    return out


def ml():
    rep = json.loads((ROOT / "ml/results/report_2025.json").read_text(encoding="utf-8"))
    series = [dict(name=f"{'S-NPP' if r['series'] == 'snpp' else 'NOAA-20'} {'день' if r['dn'] == 'D' else 'ночь'}",
                   kept=r["kept"], gain=r["lgbm_gain_vs_nb"],
                   **{k: r["metrics"][k]["log_score"] for k in ("s0", "s1", "s2")},
                   cov=r["metrics"]["s1"]["coverage_5_95"],
                   covs={k: r["metrics"][k]["coverage_5_95"] for k in ("s0", "s1", "s2")})
              for r in rep["results"] if r["series"] in ("snpp", "noaa20")]
    ss = rep["source_sensitive_above_norm"]
    return series, ss["D"]["source_sensitive_share"], ss["N"]["source_sensitive_share"]


def veg2():
    r = json.loads((ROOT / "ml/veg2/results/report_veg2.json").read_text(encoding="utf-8"))
    return dict(lgbm=r["test_mae"]["pooled"]["LGBM_F"], base=r["test_mae"]["pooled"]["B1_train_mean"],
                ci=r["F_minus_best_baseline"]["ci90"], ok=r["success_rule_met"], cells=r["cells"]["used"])


def burns():
    listed = unrecovered.from_veg2()
    total = len(json.loads((ROOT / "data/ml/burns_veg2_v1.json").read_text(encoding="utf-8"))["burns"])
    return len(listed), total


# ---- ML chart -------------------------------------------------------------------------------------------------------
def ml_chart(series):
    W, H, left, base, ph = 760, 330, 40, 250, 200
    vmax = max(s["s0"] for s in series)
    body = ""
    cols = (("s0", GREY, "сезонная норма"), ("s1", SNPP, "отр. биномиальная (NB)"), ("s2", N20, "LightGBM"))
    for i, s in enumerate(series):
        x0 = left + i * 182
        for j, (key, col, _) in enumerate(cols):
            h = ph * s[key] / vmax
            x = x0 + j * 46
            stroke = ' stroke="var(--focus)" stroke-width="3"' if key == s["kept"] else ""
            body += f'<rect x="{x}" y="{base - h}" width="40" height="{h}" fill="{col}"{stroke}/>'
            body += (f'<text x="{x + 20}" y="{base - h - 6}" font-size="13" fill="var(--text)" text-anchor="middle" '
                     f'font-family="IBM Plex Mono, Consolas, monospace">{comma(s[key])}</text>')
        body += (f'<text x="{x0 + 66}" y="{base + 22}" font-size="15" fill="var(--text2)" '
                 f'text-anchor="middle">{E(s["name"])}</text>')
    body += f'<line x1="{left - 6}" y1="{base}" x2="{W - 10}" y2="{base}" stroke="var(--line)"/>'
    for j, (key, col, label) in enumerate(cols):
        x = left + j * 230
        body += f'<rect x="{x}" y="{H - 30}" width="14" height="14" fill="{col}"/>'
        body += f'<text x="{x + 20}" y="{H - 18}" font-size="14" fill="var(--text2)">{E(label)}</text>'
    body += (f'<rect x="{left}" y="6" width="14" height="14" fill="none" stroke="var(--focus)" stroke-width="3"/>'
             f'<text x="{left + 22}" y="18" font-size="14" fill="var(--text2)">оставлена по правилу, записанному до '
             f'проверки · log score, меньше = лучше</text>')
    return (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Ошибка трёх моделей на 2025 году" '
            f'xmlns="http://www.w3.org/2000/svg">{body}</svg>')


# ---- page -----------------------------------------------------------------------------------------------------------
CSS = """
  :root { --bg:#121417; --panel:#1A1D21; --line:#2B3036; --text:#E4E7EB; --text2:#9AA3AD; --focus:#F2C200;
          --stop:#D93A2B; --aqua:#F28C28; --snpp:#3D8BFD; --n20:#22B8B0; --ok:#3FB950; }
  * { box-sizing: border-box; }
  html, body { margin:0; height:100%; background:var(--bg); color:var(--text);
               font-family:"Segoe UI Variable","Segoe UI",system-ui,sans-serif; }
  .slide { display:none; height:100vh; padding:5vh 5vw 9vh; flex-direction:column; gap:2.2vh; }
  .slide.on { display:flex; }
  .tag { color:var(--text2); font-size:1.5vh; letter-spacing:.25em; text-transform:uppercase; }
  h1 { margin:0; font-size:5vh; font-weight:600; line-height:1.15; text-wrap:balance; }
  h1 em { font-style:normal; border-bottom:.4vh solid var(--focus); }
  h1.hero { font-size:8vh; }
  p, li { font-size:2.4vh; line-height:1.42; margin:0; }
  .lead { font-size:2.9vh; color:var(--text2); max-width:62ch; }
  ul { margin:0; padding-left:1.2em; display:flex; flex-direction:column; gap:1vh; }
  .cols { display:grid; grid-template-columns:1fr 1fr; gap:3vw; flex:1; min-height:0; align-items:start; }
  .pair { display:grid; grid-template-columns:1fr 1fr; gap:2vw; }
  figure { margin:0; min-width:0; }
  img { max-width:100%; max-height:46vh; border:1px solid var(--line); display:block; }
  figcaption, .cap { color:var(--text2); font-size:1.7vh; margin-top:.8vh; line-height:1.35; }
  svg { width:100%; height:auto; max-height:44vh; display:block; }
  .nums { display:grid; grid-template-columns:repeat(3,1fr); gap:1px; background:var(--line); border:1px solid var(--line); }
  .nums.four { grid-template-columns:repeat(4,1fr); }
  .nums.one { grid-template-columns:1fr; }
  .nums.sm .num b { font-size:3.2vh; }
  .num { background:var(--panel); padding:1.8vh 1.4vw; }
  .num b { display:block; font:600 4.2vh/1.1 "IBM Plex Mono",Consolas,monospace; font-variant-numeric:tabular-nums; }
  .num span { color:var(--text2); font-size:1.8vh; line-height:1.3; display:block; margin-top:.6vh; }
  .aqua { color:var(--aqua); } .snpp { color:var(--snpp); } .stop { color:var(--stop); } .ok { color:var(--ok); }
  table.cmp { border-collapse:collapse; width:100%; font-size:2.1vh; line-height:1.35; }
  table.cmp th, table.cmp td { padding:1vh 1vw; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }
  table.cmp caption { caption-side:top; text-align:left; color:var(--text2); font-size:1.7vh; padding-bottom:.6vh; }
  table.cmp th { color:var(--text2); font-weight:400; font-size:1.6vh; text-transform:uppercase; letter-spacing:.08em; }
  table.cmp td:first-child { color:var(--text2); width:18%; }
  table.cmp td:nth-child(2) { color:var(--text2); width:27%; }
  .foot { position:fixed; left:5vw; right:5vw; bottom:3vh; display:flex; justify-content:space-between;
          color:var(--text2); font:1.6vh "IBM Plex Mono",Consolas,monospace; border-top:1px solid var(--line); padding-top:1.2vh; }
  aside.notes { display:none; position:fixed; left:5vw; right:5vw; bottom:8vh; max-height:40vh; overflow:auto;
                background:#0B0C0E; border:1px solid var(--focus); padding:1.4vh 1.4vw; font-size:1.6vh; line-height:1.45;
                color:var(--text); z-index:5; }
  body.show-notes .slide.on aside.notes { display:block; }
  aside.notes li { font-size:1.6vh; }
  @media print { .slide { display:flex; page-break-after:always; height:100vh; } .foot, aside.notes { display:none !important; } }
"""

SCRIPT = """<script>
  const slides = [...document.querySelectorAll('.slide')], n = document.getElementById('n');
  let i = Math.max(0, Math.min(slides.length - 1, (parseInt(location.hash.slice(1)) || 1) - 1));
  function show(k) {
    i = Math.max(0, Math.min(slides.length - 1, k));
    slides.forEach((s, j) => s.classList.toggle('on', j === i));
    n.textContent = (i + 1) + ' / ' + slides.length;
    history.replaceState(null, '', '#' + (i + 1));
  }
  addEventListener('keydown', e => {
    if (['ArrowRight', 'PageDown', ' ', 'Enter'].includes(e.key)) show(i + 1);
    if (['ArrowLeft', 'PageUp', 'Backspace'].includes(e.key)) show(i - 1);
    if (e.key === 'Home') show(0);
    if (e.key === 'End') show(slides.length - 1);
    if (e.key === 'n' || e.key === 'N' || e.key === 'т' || e.key === 'Т') document.body.classList.toggle('show-notes');
  });
  addEventListener('click', e => { if (!e.target.closest('aside')) show(i + (e.clientX > innerWidth / 3 ? 1 : -1)); });
  show(i);
</script>"""


def slide(k, tag, inner, notes, first=False):
    li = "".join(f"<li>{x}</li>" for x in notes)
    return (f'<section class="slide{" on" if first else ""}">\n  <div class="tag">{k} · {E(tag)}</div>\n{inner}\n'
            f'  <aside class="notes"><b>Источники чисел</b><ul>{li}</ul></aside>\n</section>')


def build():
    p = pilot()
    series, ss_d, ss_n = ml()
    v = veg2()
    n_unrec, n_burns = burns()
    lgbm_better = sum(s["s2"] < s["s1"] for s in series)
    assert all(s["kept"] == "s1" for s in series), "kept model changed: re-check slide 3"
    assert not v["ok"] and v["ci"][0] < 0 < v["ci"][1], "veg2 result changed: re-check slide 4"
    a8, s8 = p["2023-06-08"]["Aqua"], p["2023-06-08"]["S-NPP"]
    a9, s9 = p["2023-06-09"]["Aqua"], p["2023-06-09"]["S-NPP"]
    diff = round(100 * (SEMEY["area_ha"] / SEMEY["official_ha"] - 1))
    pct_unrec = comma(100 * n_unrec / n_burns, 1)
    cov = sorted(s["cov"] for s in series)
    i = "img/"

    slides = [
        slide(1, "Вступление", f"""  <p class="lead">Семей орманы · 8 июня 2023</p>
  <h1 class="hero">Пожар потушен. <em>Что дальше?</em></h1>
  <div class="cols" style="grid-template-columns:1fr 1fr">
    <div style="display:flex;flex-direction:column;gap:2vh">
      <div class="nums one">
        <div class="num"><b>≈{fmt(SEMEY['area_ha'])} га</b><span>гарь по спутнику (NASA MCD64A1, сетка 1 км)</span></div>
        <div class="num"><b>{fmt(SEMEY['official_ha'])} га</b><span>официальная площадь</span></div>
        <div class="num"><b>{diff} %</b><span>расхождение, в допуске ±20 %</span></div>
      </div>
      <p>Спутники больше не видят огня. Но лес от этого не вернулся.</p>
    </div>
    <figure><img src="{i}16_semey_map.png" alt="HARMONY: контур гари Семея и точки спутников" style="max-height:56vh">
    <figcaption>HARMONY: контур гари (MCD64A1) и точки Aqua / S-NPP, 08–14.06.2023.</figcaption></figure>
  </div>""",
              ["≈55 600 га: 556 сгоревших узлов сетки 1 км MCD64A1 — <code>docs/semey_recovery.md</code> §«Как считали»; "
               "пересчитано из скачанных CSV 14.11 (556 узлов).",
               "63 333 га официально, допуск ±20 % — там же и <code>scripts/fetch_recovery.py</code> (reference_area_ha).",
               f"{diff} % = 55 600 / 63 333 − 1 (−12,2 %)."], first=True),
        slide(2, "Проблема", f"""  <h1>Точки — не пожары: два прибора дают <em>разные числа</em></h1>
  <div class="nums">
    <div class="num"><b><span class="aqua" style="display:inline;font:inherit;color:var(--aqua)">{a9}</span> · <span style="display:inline;font:inherit;color:var(--snpp)">{s9}</span></b><span>9.06.2023, один лес: Aqua (MODIS, 1 км) · S-NPP (VIIRS, 375 м)</span></div>
    <div class="num"><b><span style="display:inline;font:inherit;color:var(--aqua)">{a8}</span> · <span style="display:inline;font:inherit;color:var(--snpp)">{fmt(s8)}</span></b><span>8.06.2023: у VIIRS в {round(s8 / a8)} раз больше точек</span></div>
    <div class="num"><b>нет записей</b><span>10.06.2023, Aqua: это не ноль — наблюдаемость неизвестна</span></div>
  </div>
  <ul>
    <li>Сложите их — получите число, которого не видел ни один спутник.</li>
    <li>Обычная карта показывает горячие точки. Что стало с землёй потом, она не говорит.</li>
  </ul>
  <figure><img src="{i}15_calendar_days.png" alt="HARMONY: календарь горения и детекции по дням, у Aqua 10.06 нет записей" style="max-height:28vh">
  <figcaption>HARMONY: календарь горения, «Восток», 08–14.06.2023 — каждый прибор отдельно, пустые дни заштрихованы.</figcaption></figure>""",
              [f"{a9} и {s9}, {a8} и {fmt(s8)}, «нет записей» 10.06: <code>harmony.tools.get_coverage</code>, пилот, область "
               "«Восток», день и ночь вместе (считает этот скрипт при сборке).",
               f"«в {round(s8 / a8)} раз» = {fmt(s8)} / {a8} = {comma(s8 / a8, 1)}.",
               "Пиксель 1 км / 375 м — <code>ml/PREREG.md</code> §1, справка «О программе»."]),
        slide(3, "Решение и машинное обучение", f"""  <h1>Веб-карта + программа HARMONY · <em>три модели</em> на 2025 году</h1>
  <div class="cols" style="grid-template-columns:1fr 1.15fr">
    <div style="display:flex;flex-direction:column;gap:1.6vh">
      <figure><img src="{i}14_site_map.jpg" alt="Сайт SteppeShield: карта тепловых точек Казахстана" style="max-height:29vh">
      <figcaption>Сайт: карта тепловых точек VIIRS по Казахстану, RU · KK · EN (локальный просмотр, 16.10.2026).</figcaption></figure>
      <figure><img src="{i}11_main_new.png" alt="HARMONY: новое окно" style="max-height:29vh">
      <figcaption>HARMONY: программа для Windows, Семей орманы, 08–14.06.2023.</figcaption></figure>
    </div>
    <div>
      <figure>{ml_chart(series)}<figcaption>Ошибка трёх моделей на 2025 году (log score, меньше — лучше); жёлтая рамка — модель, оставленная по правилу. Источник: ml/results/report_2025.json.</figcaption></figure>
      <ul style="margin-top:1.4vh">
        <li>Во всех 4 рядах VIIRS оставлена NB: у LightGBM ошибка ниже в {lgbm_better} из 4, но он не прошёл правило,
        записанное до проверки (выигрыш ≥ 2 % и покрытие не хуже).</li>
        <li>Покрытие 90-% интервала NB: {comma(100 * cov[0], 1)}–{comma(100 * cov[-1], 1)} % при цели 88–92 %.</li>
      </ul>
    </div>
  </div>""",
              ["log score и покрытие — <code>ml/results/report_2025.json</code>, metrics s0 / s1 / s2, тест 2025, «kept»: s1 "
               "во всех 4 рядах.",
               "Выигрыш LightGBM к NB (lgbm_gain_vs_nb): " + ", ".join(f"{s['name']} {comma(100 * s['gain'], 1)} %" for s in series)
               + ". Правило — <code>ml/PREREG.md</code> §5.",
               "Сайт: снимок экрана <code>Desktop/STEP/reports/refinement-2026-10-16/desktop-map.jpg</code> (локальный "
               "предпросмотр, коммит сайта около f1a725d); подпись данных на снимке: NASA FIRMS (VIIRS 375 m).",
               "HARMONY: снимок из кода 08db216, база в памяти."]),
        slide(4, "После пожара", f"""  <h1>Зелень гари против <em>несгоревших соседей</em></h1>
  <div class="pair">
    <figure><img src="{i}12_semey_layer.png" alt="HARMONY: слой Семей 2023, контур гари и 200 точек со статусом">
    <figcaption>Семей 2023: контур гари и 200 точек со статусом по правилам (снимок слоя: MODIS).</figcaption></figure>
    <figure><img src="{i}13_burns_layer.png" alt="HARMONY: слой восстановления 463 гарей">
    <figcaption>{n_burns} гари 2015–2023: измеренная зелень последнего сезона, не прогноз.</figcaption></figure>
  </div>
  <div class="nums four sm">
    <div class="num"><b>{SEMEY['evi_def'][0]} → {SEMEY['evi_def'][1]} → {SEMEY['evi_def'][2]}</b><span>дефицит EVI Семея, 2024 → 2025 → 2026: «восстанавливается»</span></div>
    <div class="num"><b>{SEMEY['forest_rec']} · <span style="display:inline;font:inherit;color:var(--stop);margin:0">{SEMEY['forest_not']}</span></b><span>лесные точки: восстанавливаются · нет (все {SEMEY['forest_not']} — только с HLS 2025)</span></div>
    <div class="num"><b>{n_unrec} из {n_burns}</b><span>гарей не восстановились: {pct_unrec} %</span></div>
    <div class="num"><b>{comma(v['lgbm'], 4)} / {comma(v['base'], 4)}</b><span>прогноз зелени: LightGBM не лучше среднего — публикуем как отрицательный</span></div>
  </div>""",
              ["Дефицит EVI 0,126 → 0,109 → 0,115 (порог τ 0,013), статус «восстанавливается»; лес 161 точка: 142 / 19 — "
               "<code>docs/semey_recovery.md</code>, таблица «Что изменилось». Сезон 2025 из HLS только по EVI "
               f"(калибровка R² {SEMEY['evi_r2']}); 83 точки сменили статус, у всех флаг source_sensitive — "
               "<code>gap2025_summary.json</code> (рабочая папка, вне репозитория).",
               "Снимок слоя Семея показывает статусы MODIS (без HLS 2025): поставляемый слой "
               "<code>data/recovery/semey_2023_v1.json</code>.",
               f"{n_unrec} из {n_burns}: <code>harmony.unrecovered.from_veg2</code> (R &lt; 0,9 два последних сезона подряд), "
               f"{pct_unrec} %.",
               f"MAE {comma(v['lgbm'], 4)} против {comma(v['base'], 4)} (среднее по горизонту), 90 % интервал разницы "
               f"[{comma(v['ci'][0], 4)}; {comma(v['ci'][1], 4)}] включает ноль — <code>ml/veg2/results/report_veg2.json</code>, "
               "README там же."]),
        slide(5, "Технология и проверка", f"""  <h1>Это не концепция: <em>проверено кодом</em></h1>
  <div class="cols" style="grid-template-columns:1fr 1.2fr">
    <div class="nums one">
      <div class="num"><b>{fmt(ORACLE['detections'])} · {ORACLE['diff']}</b><span>обнаружений в пилоте · расхождений при независимом пересчёте ({ORACLE['files']} файл по хешу)</span></div>
      <div class="num"><b>{TESTS}</b><span>автотестов проходят</span></div>
      <div class="num"><b>{GOLDEN}</b><span>контрольных вопросов ИИ-аналитик проходит; каждый ответ проверяет код</span></div>
      <div class="num"><b>{comma(100 * ss_d, 1)} % · {comma(100 * ss_n, 1)} %</b><span>клеток-недель 2025, где вывод «выше нормы» зависит от спутника (день · ночь): помечаем, не прячем</span></div>
    </div>
    <figure><img src="{i}11_main_new.png" alt="HARMONY: окно программы" style="max-height:56vh">
    <figcaption>HARMONY: карта, календарь горения, детекции по дням — каждый прибор отдельно.</figcaption></figure>
  </div>""",
              [f"{fmt(ORACLE['detections'])} обнаружений, {ORACLE['rows']} строк, 0 расхождений, {ORACLE['files']} файл — "
               "<code>oracle/pilot_oracle.py</code> (запущен на 08db216 для этой деки).",
               f"{TESTS} автотестов — <code>python -m unittest discover -s tests</code> на 08db216.",
               f"{GOLDEN} — <code>evals/runs/20261113T215157Z_gpt-6.1-sol_low.json</code>.",
               f"{comma(100 * ss_d, 1)} % / {comma(100 * ss_n, 1)} % — <code>ml/results/report_2025.json</code>, "
               "source_sensitive_above_norm (день 253 из 2 139)."]),
        slide(6, "Чем отличается · польза", """  <h1>Не просто карта <em>тепловых точек</em></h1>
  <table class="cmp">
    <tr><th>Вопрос</th><th>Карта тепловых точек</th><th>SteppeShield</th></tr>
    <tr><td>Приборы</td><td>точки на карте</td><td>каждый прибор отдельно, сравнение рядом (шторка, календарь); не складываем</td></tr>
    <tr><td>Пустой день</td><td>пусто — похоже на «пожаров нет»</td><td>«наблюдаемость неизвестна»; видны пролёты спутников. Облачность не определяем</td></tr>
    <tr><td>Сбой спутника</td><td>не отличить от тишины</td><td>событие на ленте: доставка S-NPP остановлена 02.11.2026, 15:40 UTC</td></tr>
    <tr><td>После пожара</td><td>не показано</td><td>зелень гари против несгоревших соседей (NDVI, EVI), статус по правилам</td></tr>
    <tr><td>Работа и данные</td><td>браузер</td><td>сайт + программа Windows без интернета; экспорт CSV, GeoJSON, Shapefile</td></tr>
    <tr><td>ИИ и ошибки</td><td>—</td><td>ответ ИИ проверяет код; отрицательные результаты опубликованы</td></tr>
  </table>
  <p class="lead" style="max-width:none">NASA показывает пожар из космоса. SteppeShield показывает, что остаётся после него.</p>""",
              ["Шторка, календарь, пролёты, событие S-NPP 02.11.2026 15:40 UTC — <code>STATUS.md</code> §2, "
               "<code>get_source_events</code>, <code>data/passes/passes_v1.json</code>.",
               "Облачность не определяем: карты облачности нет — <code>STATUS.md</code>, слайд «Әлі жоқ» питча.",
               "Экспорт CSV / GeoJSON / Shapefile — <code>src/harmony/export.py</code>, <code>shapefile.py</code>.",
               "Отрицательные результаты — <code>ml/veg2/results/README.md</code>, <code>ml/veg/results/README.md</code>.",
               "Без «первые в мире» и «спасает леса»: не проверяемо."]),
    ]
    write(OUT, "ru", slides, "← → листать · N источники · F11 во весь экран")
    print(json.dumps(dict(pilot=p, ml=series, ss=[ss_d, ss_n], veg2=v, unrecovered=[n_unrec, n_burns]),
                     ensure_ascii=False, default=str))


def number(slides, lang):
    """Prefix every figcaption with «Рис. N.» / «Сурет N.» and give every comparison table «Таблица N.» / «Кесте N.»."""
    fig, tab = ("Рис.", "Таблица") if lang == "ru" else ("Сурет", "Кесте")
    nf = nt = 0
    out = []
    for sl in slides:
        def f(m):
            nonlocal nf
            nf += 1
            return f"<figcaption><b>{fig} {nf}.</b> "
        def t(m):
            nonlocal nt
            nt += 1
            return m.group(0) + f"<caption>{tab} {nt}. {CAPTIONS[lang]}</caption>"
        sl = re.sub(r"<figcaption>", f, sl)
        sl = re.sub(r'<table class="cmp">', t, sl)
        out.append(sl)
    return out


CAPTIONS = {"ru": "Обычная карта тепловых точек и SteppeShield", "kk": "Кәдімгі нүкте картасы және SteppeShield"}


def write(path, lang, slides, hint):
    slides = number(slides, lang)
    page = (f'<!doctype html>\n<html lang="{lang}">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>SteppeShield HARMONY</title>\n'
            '<!-- Generated by docs/deck/build_deck.py; edit the script, not this file. -->\n'
            f'<style>{CSS}</style>\n</head>\n<body>\n\n' + "\n\n".join(slides) +
            f'\n\n<div class="foot"><span>SteppeShield HARMONY</span><span id="n">1 / {len(slides)}</span>'
            f'<span>{E(hint)}</span></div>\n\n' + SCRIPT + '\n</body>\n</html>\n')
    path.write_text(page, encoding="utf-8", newline="\n")


# ---- Kazakh deck: follows docs/presentation/speech_2speakers_kk.md (v2), one slide per speech section -------------
def cov_chart(series):
    """Coverage of the 90 % interval (5-95 %) per VIIRS series and model, target band 88-92 % (ml/PREREG.md §5)."""
    W, H, left, top, bot = 760, 330, 54, 34, 250
    lo, hi = 0.75, 0.97

    def y(v):
        return bot - (v - lo) / (hi - lo) * (bot - top)
    body = (f'<rect x="{left}" y="{y(0.92)}" width="{W - left - 10}" height="{y(0.88) - y(0.92)}" '
            f'fill="var(--focus)" opacity=".16"/>'
            f'<text x="{W - 12}" y="{y(0.962)}" font-size="13" fill="var(--focus)" text-anchor="end">сары жолақ — мақсат 88–92 %</text>')
    for v in (0.80, 0.85, 0.90, 0.95):
        body += (f'<line x1="{left}" y1="{y(v)}" x2="{W - 10}" y2="{y(v)}" stroke="var(--line)"/>'
                 f'<text x="{left - 8}" y="{y(v) + 4}" font-size="12" fill="var(--text2)" text-anchor="end" '
                 f'font-family="IBM Plex Mono, Consolas, monospace">{round(v * 100)} %</text>')
    names = {"S-NPP день": "S-NPP күндіз", "S-NPP ночь": "S-NPP түн", "NOAA-20 день": "NOAA-20 күндіз",
             "NOAA-20 ночь": "NOAA-20 түн"}
    cols = (("s0", GREY, "маусымдық норма"), ("s1", SNPP, "теріс биномдық (NB)"), ("s2", N20, "LightGBM"))
    for i, s in enumerate(series):
        x0 = left + 20 + i * 172
        for j, (key, col, _) in enumerate(cols):
            v = s["covs"][key]
            x = x0 + j * 44
            stroke = ' stroke="var(--text)" stroke-width="2"' if key == s["kept"] else ""
            body += f'<rect x="{x}" y="{y(v)}" width="38" height="{bot - y(v)}" fill="{col}"{stroke}/>'
            body += (f'<text x="{x + 19}" y="{y(v) - 6}" font-size="12" fill="var(--text)" text-anchor="middle" '
                     f'font-family="IBM Plex Mono, Consolas, monospace">{round(v * 100)}</text>')
        body += (f'<text x="{x0 + 63}" y="{bot + 22}" font-size="15" fill="var(--text2)" '
                 f'text-anchor="middle">{E(names[s["name"]])}</text>')
    for j, (key, col, label) in enumerate(cols):
        x = left + j * 230
        body += f'<rect x="{x}" y="{H - 30}" width="14" height="14" fill="{col}"/>'
        body += f'<text x="{x + 20}" y="{H - 18}" font-size="14" fill="var(--text2)">{E(label)}</text>'
    body += (f'<text x="{left}" y="18" font-size="14" fill="var(--text2)">90 % аралыққа түскен нақты мән, %, '
             f'тест 2025 · ақ жиек — қалдырылған модель</text>')
    return (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="90 % аралықтың қамтуы, 2025" '
            f'xmlns="http://www.w3.org/2000/svg">{body}</svg>')


def build_kk():
    p = pilot()
    series, ss_d, ss_n = ml()
    v = veg2()
    n_unrec, n_burns = burns()
    snpp_d = next(s for s in series if s["name"] == "S-NPP день")
    c0, c1 = round(100 * snpp_d["covs"]["s0"]), round(100 * snpp_d["covs"]["s1"])
    assert (c0, c1) == (83, 92), (c0, c1)            # the speech says 83 % and 92 %
    a8, s8 = p["2023-06-08"]["Aqua"], p["2023-06-08"]["S-NPP"]
    assert (a8, s8) == (65, 1968), (a8, s8)
    diff = round(100 * (SEMEY["area_ha"] / SEMEY["official_ha"] - 1))
    pct = round(100 * n_unrec / n_burns)
    i = "img/"
    red = "display:inline;font:inherit;margin:0;color:var(--stop)"
    slides = [
        slide(1, "Кіріспе · 0:00–0:20", f"""  <p class="lead">Семей орманы · 2023 жылғы маусым</p>
  <h1 class="hero">Өрт сөндірілді. <em>Ал орман?</em></h1>
  <div class="cols">
    <div style="display:flex;flex-direction:column;gap:2vh">
      <div class="nums one">
        <div class="num"><b>≈{fmt(SEMEY['area_ha'])} га</b><span>жер серігі бойынша күйік (NASA MCD64A1, 1 км тор)</span></div>
        <div class="num"><b>{fmt(SEMEY['official_ha'])} га</b><span>ресми аудан</span></div>
        <div class="num"><b>{diff} %</b><span>айырма, ±20 % рұқсат ішінде</span></div>
      </div>
      <p>Жер серіктері енді отты көрмейді. Бірақ орман қайта оралған жоқ.</p>
    </div>
    <figure><img src="{i}16_semey_map.png" alt="HARMONY: Семей күйігінің контуры және жер серігі нүктелері" style="max-height:56vh">
    <figcaption>HARMONY: күйік контуры (MCD64A1) және Aqua / S-NPP нүктелері, 08–14.06.2023 (экран орысша).</figcaption></figure>
  </div>""",
              ["≈55 600 га, 63 333 га, ±20 % — <code>docs/semey_recovery.md</code>; 556 түйін CSV-дан қайта саналды.",
               f"{diff} % = 55 600 / 63 333 − 1 (−12,2 %). Спичте «алпыс мыңға жуық» — ресми саннан."], first=True),
        slide(2, "Мәселе және айырмашылығымыз · 0:20–0:45", f"""  <h1>Нүкте — өрт емес: екі құрал <em>екі түрлі сан</em> береді</h1>
  <div class="nums">
    <div class="num"><b><span style="display:inline;font:inherit;margin:0;color:var(--aqua)">{a8}</span> · <span style="display:inline;font:inherit;margin:0;color:var(--snpp)">{fmt(s8)}</span></b><span>8.06.2023, шығыс аудан: MODIS (Aqua, 1 км) · VIIRS (S-NPP, 375 м)</span></div>
    <div class="num"><b>≈{round(s8 / a8)} есе</b><span>VIIRS нүктесі көп. Бірақ өрт біреу</span></div>
    <div class="num"><b>жазба жоқ</b><span>10.06.2023, Aqua: бұл нөл емес — «бақылау белгісіз»</span></div>
  </div>
  <table class="cmp">
    <tr><th>Сұрақ</th><th>Кәдімгі нүкте картасы</th><th>SteppeShield</th></tr>
    <tr><td>Құралдар</td><td>нүктелер бір картада</td><td>әр құрал бөлек, қатар салыстыру; қоспаймыз</td></tr>
    <tr><td>Бос күн</td><td>«өрт болмады» сияқты</td><td>«бақылау белгісіз»; жер серігінің өтуі мен жеткізу тоқтауы көрінеді</td></tr>
    <tr><td>Өрттен кейін</td><td>көрсетілмейді</td><td>күйік жасылдығы өртенбеген көршілермен салыстырылады</td></tr>
  </table>
  <figure><img src="{i}15_calendar_days.png" alt="HARMONY: жану күнтізбесі, әр құрал бөлек" style="max-height:24vh">
  <figcaption>HARMONY, «Восток», 08–14.06.2023: әр құрал бөлек жолда, бос күн штрихталған (экран орысша).</figcaption></figure>""",
              [f"{a8} және {fmt(s8)}, «жазба жоқ» 10.06 — <code>harmony.tools.get_coverage</code>, пилот, «Восток», "
               f"күн мен түн бірге (скрипт өзі санайды). {fmt(s8)} / {a8} = {comma(s8 / a8, 1)}.",
               "Өтулер мен S-NPP тоқтауы (02.11.2026 15:40 UTC) — <code>data/passes/passes_v1.json</code>, "
               "<code>get_source_events</code>. Бұлтты бағдарлама анықтамайды: бұлт картасы жоқ."]),
        slide(3, "Шешім және машиналық оқыту · 0:45–1:25", f"""  <h1>Веб-карта + HARMONY · <em>үш модель</em>, тест 2025</h1>
  <div class="cols" style="grid-template-columns:1fr 1.15fr">
    <figure><img src="{i}14_site_map.jpg" alt="SteppeShield сайты: Қазақстанның жылу нүктелері картасы" style="max-height:52vh">
    <figcaption>Сайт: VIIRS жылу нүктелерінің картасы, RU · KK · EN (жергілікті көрініс, 16.10.2026).</figcaption></figure>
    <div>
      <figure>{cov_chart(series)}<figcaption>90 % аралыққа түскен нақты мән, тест 2025; ақ жиек — қалдырылған модель. Дереккөз: ml/results/report_2025.json.</figcaption></figure>
      <div class="nums" style="grid-template-columns:1fr 1fr;margin-top:1.4vh">
        <div class="num"><b>{c0} % → {c1} %</b><span>S-NPP күндіз: 90 % аралыққа түскен мән, маусымдық норма → NB</span></div>
        <div class="num"><b>4 / 4</b><span>VIIRS қатарында NB қалды: алдын ала жазылған ереже бойынша</span></div>
      </div>
    </div>
  </div>""",
              [f"Қамту {c0} % және {c1} % (0,826 және 0,923) — <code>ml/results/report_2025.json</code>, S-NPP күндіз, "
               "metrics s0 / s1 coverage_5_95.",
               "NB барлық 4 қатарда (kept: s1). LightGBM 3 қатарда log score бойынша төмен болды (7,8 %, 1,3 %, 7,5 %), "
               "бірақ ережеден өтпеді: ≥ 2 % ұтыс ЖӘНЕ қамту нашар емес — <code>ml/PREREG.md</code> §5. "
               "Тор жылжыту тексерісі таңдауға қолданылмайды (PREREG §7).",
               "Сайт суреті: <code>Desktop/STEP/reports/refinement-2026-10-16/desktop-map.jpg</code>."]),
        slide(4, "Жаңалығымыз: жердің тозуы · 1:25–2:15", f"""  <h1>Күйік жасылдығы <em>өртенбеген көршілермен</em> салыстырылады</h1>
  <div class="cols" style="grid-template-columns:1.25fr 1fr">
    <figure><img src="{i}12_semey_layer.png" alt="HARMONY: «Семей 2023: восстановление» қабаты" style="max-height:50vh">
    <figcaption>HARMONY, «Семей 2023: восстановление»: күйік контуры және 200 нүкте мәртебесімен (суретте MODIS мәртебелері; экран орысша).</figcaption></figure>
    <div class="nums one sm">
      <div class="num"><b>{SEMEY['forest_rec']} · <span style="{red}">{SEMEY['forest_not']}</span></b><span>орман нүктелері: баяу қалпына келіп жатыр · келмей тұр (EVI, 2025 жыл Sentinel-2 / Landsat HLS)</span></div>
      <div class="num"><b>{SEMEY['forest_not']} / {SEMEY['forest_not']}</b><span>қорытынды жер серігіне байланысты — ашық белгіленеді</span></div>
      <div class="num"><b>{SEMEY['evi_def'][0]} → {SEMEY['evi_def'][1]} → {SEMEY['evi_def'][2]}</b><span>бүкіл күйік, EVI тапшылығы 2024 → 2025 → 2026</span></div>
      <div class="num"><b>дерек жеткіліксіз</b><span>NDVI бойынша: дәлел аз болса, алгоритм солай жазады</span></div>
      <div class="num"><b>{comma(v['lgbm'], 4)} / {comma(v['base'], 4)}</b><span>жасылдық болжамы (MAE): модель орташадан озған жоқ — жасырмаймыз</span></div>
    </div>
  </div>""",
              ["142 / 19 орман нүктесі, EVI тапшылығы 0,126 → 0,109 → 0,115 (τ 0,013), NDVI insufficient — "
               "<code>docs/semey_recovery.md</code>. 2025 жыл HLS тек EVI бойынша (калибровка R² 0,786); мәртебесі "
               "өзгерген 83 нүктенің бәрінде source_sensitive — <code>gap2025_summary.json</code>.",
               "Суреттегі қабат — жеткізілген MODIS мәртебелері (<code>data/recovery/semey_2023_v1.json</code>), HLS-сіз.",
               f"MAE {comma(v['lgbm'], 4)} / {comma(v['base'], 4)}, айырманың 90 % аралығы "
               f"[{comma(v['ci'][0], 4)}; {comma(v['ci'][1], 4)}] нөлді қамтиды — <code>ml/veg2/results/report_veg2.json</code>."]),
        slide(5, "Технология және тексеру · 2:15–2:40", f"""  <h1>Жай идея емес: <em>жұмыс істейтін бағдарлама</em></h1>
  <div class="cols" style="grid-template-columns:1fr 1.25fr">
    <div class="nums one">
      <div class="num"><b>{fmt(ORACLE['detections'])} · {ORACLE['diff']}</b><span>детекция · бөлек бағдарлама қайта есептегенде айырма ({ORACLE['files']} файл хешпен)</span></div>
      <div class="num"><b>{TESTS}</b><span>автотест өтеді</span></div>
      <div class="num"><b>{GOLDEN}</b><span>ЖИ бақылау сұрақтары; әр жауапты код тексереді</span></div>
      <div class="num"><b>CSV · GeoJSON · Shapefile</b><span>интернетсіз жұмыс; QGIS-ке экспорт</span></div>
    </div>
    <figure><img src="{i}11_main_new.png" alt="HARMONY: жаңа терезе" style="max-height:56vh">
    <figcaption>HARMONY жаңа терезесі: карта, жану күнтізбесі, күндер бойынша детекциялар — әр құрал бөлек (экран орысша).</figcaption></figure>
  </div>""",
              [f"{fmt(ORACLE['detections'])} детекция, {ORACLE['rows']} жол, 0 айырма — <code>oracle/pilot_oracle.py</code>, "
               "08db216-да қайта іске қосылды.",
               f"{TESTS} автотест — <code>unittest discover</code>, 08db216, бәрі өтті.",
               f"{GOLDEN} — <code>evals/runs/20261113T215157Z_gpt-6.1-sol_low.json</code>.",
               "Экспорт — <code>src/harmony/export.py</code>, <code>shapefile.py</code>."]),
        slide(6, "Пайдасы және болашағы · 2:40–3:00", f"""  <h1>Қай күйікке бару керек — <em>бір тізімде</em></h1>
  <div class="cols" style="grid-template-columns:1.3fr 1fr">
    <figure><img src="{i}13_burns_layer.png" alt="HARMONY: 463 күйіктің қалпына келуі" style="max-height:50vh">
    <figcaption>HARMONY: Қазақстанның {n_burns} күйігі, соңғы өлшенген маусым — болжам емес (экран орысша).</figcaption></figure>
    <div style="display:flex;flex-direction:column;gap:2vh">
      <div class="nums one">
        <div class="num"><b>{n_unrec} / {n_burns} · {pct} %</b><span>күйік екі маусым қатарынан қалпына келмеді</span></div>
      </div>
      <p>Экологтар мен орман күзеті үшін. Тәсілді кез келген өңірге көшіруге болады.</p>
      <p class="lead">NASA өртті ғарыштан көрсетеді. SteppeShield өрттен кейін не қалатынын көрсетеді.</p>
      <p style="font-size:3vh;font-weight:600">Because detecting fire is only the beginning.</p>
    </div>
  </div>""",
              [f"{n_unrec} / {n_burns} — <code>harmony.unrecovered.from_veg2</code>: соңғы екі маусымда R &lt; 0,9 "
               f"(өрт алдындағы деңгейдің 90 %-ынан төмен, өртенбеген көршілерге қатысты); "
               f"{comma(100 * n_unrec / n_burns, 1)} %."]),
    ]
    write(OUT.with_name("index_kk.html"), "kk", slides, "← → парақтау · N дереккөздер · F11 толық экран")


if __name__ == "__main__":
    build()
    build_kk()
