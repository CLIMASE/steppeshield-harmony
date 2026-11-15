"""Build the RGZhK package: charts from the program and reports, the paper (md -> html -> pdf) and the stand poster.

  .venv\\Scripts\\python -X utf8 docs\\rgzhk\\build.py          # charts + rgzhk_work_ru.html/.pdf + rgzhk_stand_ru.pdf

Chart numbers are read at build time, never typed in:
  daily counts       harmony.tools.get_coverage on the bundled pilot (east, 08-14.06.2023, day and night together)
  interval coverage  ml/results/report_2025.json (metrics s0/s1/s2 coverage_5_95; target 88-92 % from ml/PREREG.md §5)
  greenness forecast ml/veg2/results/report_veg2.json (test_mae pooled)
PDF: Microsoft Edge headless --print-to-pdf. Markdown: only the subset used in rgzhk_work_ru.md (headings, paragraphs,
lists, tables, figures written as ![Рис. N. caption](path), ::: boxes).
"""
import html
import json
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
from harmony import app, tools                     # noqa: E402
from harmony.filters import FilterState            # noqa: E402

EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
AQUA, SNPP, N20, GREY, INK, MUTED, LINE = "#E07B1F", "#2F6FD6", "#1A9E97", "#8A939C", "#1B1F23", "#5B636B", "#D5D9DE"
E = html.escape


def fmt(n):
    return f"{n:,}".replace(",", "\u202f")


def comma(x, nd=1):
    return f"{x:.{nd}f}".replace(".", ",")


def svg(w, h, body, label):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-label="{E(label)}" '
            f'font-family="Segoe UI, Arial, sans-serif" fill="{INK}">'
            f'<rect width="{w}" height="{h}" fill="#fff"/>'
            f'<defs><pattern id="hatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            f'<line x1="0" y1="0" x2="0" y2="7" stroke="{GREY}" stroke-width="1.4"/></pattern></defs>{body}</svg>')


def t(x, y, s, size=14, fill=INK, anchor="start", weight=400):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{E(str(s))}</text>')


# ---- charts -----------------------------------------------------------------------------------------------------
def chart_daily():
    conn = app.open_db(":memory:")
    d0, d1 = date(2023, 6, 8), date(2023, 6, 15)
    rows = tools.get_coverage(conn, FilterState(d0, d1, region_ids=frozenset({"east"})))["rows"]
    days = [(d0 + timedelta(days=k)).isoformat() for k in range(7)]
    data = {}
    for plat in ("Aqua", "S-NPP"):
        vals = []
        for d in days:
            got = [r["positive_count"] for r in rows if r["date_utc"] == d and r["platform"] == plat]
            vals.append(None if all(v is None for v in got) else sum(v or 0 for v in got))
        data[plat] = vals
    assert data["Aqua"][0] == 65 and data["S-NPP"][0] == 1968 and data["Aqua"][2] is None, data
    W, ph, top, left = 860, 150, 40, 70
    bw = (W - left - 20) / 7
    body = ""
    for p, (plat, col, title) in enumerate((("Aqua", AQUA, "Aqua, прибор MODIS (квадрат 1 км)"),
                                            ("S-NPP", SNPP, "S-NPP, прибор VIIRS (квадрат 375 м)"))):
        y0 = top + p * (ph + 64)
        vals = data[plat]
        vmax = max(v for v in vals if v is not None)
        body += t(left, y0 - 12, title + " — у каждого своя шкала", 15, col, weight=600)
        body += f'<line x1="{left}" y1="{y0 + ph}" x2="{W - 20}" y2="{y0 + ph}" stroke="{LINE}"/>'
        for k, v in enumerate(vals):
            x = left + k * bw + bw * 0.18
            if v is None:
                body += (f'<rect x="{x}" y="{y0 + 10}" width="{bw * 0.64}" height="{ph - 10}" fill="url(#hatch)" '
                         f'stroke="{GREY}" stroke-dasharray="3 3"/>')
                body += f'<rect x="{x + 4}" y="{y0 + ph / 2 - 22}" width="{bw * 0.64 - 8}" height="40" fill="#fff"/>'
                body += t(x + bw * 0.32, y0 + ph / 2 - 5, "нет", 13, INK, "middle")
                body += t(x + bw * 0.32, y0 + ph / 2 + 11, "записей", 13, INK, "middle")
                continue
            h = max(1.5, (ph - 24) * v / vmax)
            body += f'<rect x="{x}" y="{y0 + ph - h}" width="{bw * 0.64}" height="{h}" fill="{col}"/>'
            body += t(x + bw * 0.32, y0 + ph - h - 6, fmt(v), 13, INK, "middle")
        if p == 1:
            for k, d in enumerate(days):
                body += t(left + k * bw + bw / 2, y0 + ph + 20, f"{d[8:]}.{d[5:7]}", 13, MUTED, "middle")
    H = top + 2 * ph + 64 + 30
    return svg(W, H, body, "Число точек по дням, Aqua и S-NPP"), data


def report():
    return json.loads((ROOT / "ml/results/report_2025.json").read_text(encoding="utf-8"))


def chart_coverage():
    rep = report()
    series = [r for r in rep["results"] if r["series"] in ("snpp", "noaa20")]
    names = {("snpp", "D"): "S-NPP, день", ("snpp", "N"): "S-NPP, ночь", ("noaa20", "D"): "NOAA-20, день",
             ("noaa20", "N"): "NOAA-20, ночь"}
    W, H, left, top, bot = 860, 360, 60, 50, 270
    lo, hi = 0.75, 0.97

    def y(v):
        return bot - (v - lo) / (hi - lo) * (bot - top)
    body = (f'<rect x="{left}" y="{y(0.92)}" width="{W - left - 10}" height="{y(0.88) - y(0.92)}" fill="#F2C200" '
            f'opacity=".22"/>' + t(W - 12, y(0.962), "жёлтая полоса — цель 88–92 из 100", 13, "#8A6D00", "end"))
    for v in (0.80, 0.85, 0.90, 0.95):
        body += f'<line x1="{left}" y1="{y(v)}" x2="{W - 10}" y2="{y(v)}" stroke="{LINE}"/>'
        body += t(left - 8, y(v) + 4, f"{round(v * 100)}", 12, MUTED, "end")
    cols = (("s0", GREY, "простая сезонная норма"), ("s1", SNPP, "статистическая формула (выбрана)"),
            ("s2", N20, "LightGBM (сложная)"))
    for i, r in enumerate(series):
        x0 = left + 22 + i * 196
        for j, (key, col, _) in enumerate(cols):
            v = r["metrics"][key]["coverage_5_95"]
            x = x0 + j * 50
            stroke = f' stroke="{INK}" stroke-width="2"' if key == r["kept"] else ""
            body += f'<rect x="{x}" y="{y(v)}" width="44" height="{bot - y(v)}" fill="{col}"{stroke}/>'
            body += t(x + 22, y(v) - 6, round(v * 100), 13, INK, "middle")
        body += t(x0 + 72, bot + 22, names[(r["series"], r["dn"])], 14, MUTED, "middle")
    for j, (key, col, label) in enumerate(cols):
        x = left + j * 270
        body += f'<rect x="{x}" y="{H - 30}" width="14" height="14" fill="{col}"/>' + t(x + 20, H - 18, label, 13, MUTED)
    body += t(left, 24, "Сколько настоящих значений из 100 попало в обещанный «коридор 90 из 100», проверка на 2025 годе",
              14, INK, weight=600)
    return svg(W, H, body, "Попадание в коридор 90 из 100, 2025 год"), series


def chart_veg2():
    r = json.loads((ROOT / "ml/veg2/results/report_veg2.json").read_text(encoding="utf-8"))
    mae = r["test_mae"]["pooled"]
    items = [("B0_R_equals_1", "«ничего не меняется»", GREY), ("B1_train_mean", "среднее по прошлым гарям", GREY),
             ("B2_ridge", "простая линейная модель", GREY), ("LGBM_F", "LightGBM", N20)]
    W, H, left, base = 860, 300, 260, 0
    vmax = max(mae[k] for k, _, _ in items)
    body = t(20, 26, "Средняя ошибка прогноза зелени на гарях 2022–2023 (меньше — лучше)", 14, INK, weight=600)
    for i, (k, label, col) in enumerate(items):
        y0 = 50 + i * 52
        w = (W - left - 120) * mae[k] / vmax
        body += t(left - 12, y0 + 22, label, 14, INK, "end")
        body += f'<rect x="{left}" y="{y0}" width="{w}" height="32" fill="{col}"/>'
        body += t(left + w + 8, y0 + 22, comma(mae[k], 4), 14, INK)
    ci = r["F_minus_best_baseline"]["ci90"]
    body += t(20, H - 22, f"Разница LightGBM и среднего: {comma(r['F_minus_best_baseline']['mae_diff'], 4)}; "
              f"90 % интервал [{comma(ci[0], 4)}; {comma(ci[1], 4)}] включает ноль — выигрыша нет.", 13, MUTED)
    return svg(W, H, body, "Ошибка прогноза зелени"), r


# ---- markdown subset -> html ------------------------------------------------------------------------------------
def inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*([^*]+)\*(?!\w)", r"<em>\1</em>", s)
    return re.sub(r"(?<=\d) (?=\d{3}\b)", "\u00a0", s)


def figure(cap, src):
    if src.endswith(".svg") and (HERE / src).is_file():
        body = (HERE / src).read_text(encoding="utf-8")
        body = re.sub(r"<\?xml[^>]*>", "", body)
    else:
        body = f'<img src="{E(src)}" alt="{E(cap)}">'
    return f'<figure>{body}<figcaption>{inline(cap)}</figcaption></figure>'


def to_html(md):
    out, para, lines, i = [], [], md.splitlines(), 0

    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para.clear()
    while i < len(lines):
        s = lines[i].rstrip()
        m_fig = re.match(r"!\[(.+)\]\((.+)\)\s*$", s)
        if not s.strip():
            flush(); i += 1; continue
        if s.startswith("#"):
            flush()
            n = len(s) - len(s.lstrip("#"))
            text = s[n:].strip()
            cls = ' class="page"' if n == 1 and out else ""
            out.append(f"<h{n}{cls}>{inline(text)}</h{n}>"); i += 1; continue
        if m_fig:
            flush(); out.append(figure(m_fig.group(1), m_fig.group(2))); i += 1; continue
        if s.startswith(":::"):
            flush()
            kind = s[3:].strip() or "box"
            body = []
            i += 1
            while lines[i].strip() != ":::":
                body.append(lines[i]); i += 1
            out.append(f'<div class="box {kind}">' + to_html("\n".join(body)) + "</div>"); i += 1; continue
        if s.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")]); i += 1
            cap = ""
            if out and out[-1].startswith("<p><strong>Таблица"):
                cap = out.pop()[3:-4]
            head, body = rows[0], [r for r in rows[2:]]
            tbl = (f"<table>{f'<caption>{cap}</caption>' if cap else ''}<thead><tr>" +
                   "".join(f"<th>{inline(c)}</th>" for c in head) + "</tr></thead><tbody>" +
                   "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body) +
                   "</tbody></table>")
            out.append(tbl); continue
        if re.match(r"(\d+\.|-) ", s.lstrip()):
            flush()
            ordered = bool(re.match(r"\d+\.", s.lstrip()))
            items = []
            while i < len(lines) and re.match(r"\s*(\d+\.|-) ", lines[i]):
                items.append(re.sub(r"^\s*(\d+\.|-) ", "", lines[i])); i += 1
                while i < len(lines) and lines[i].startswith("   ") and not re.match(r"\s*(\d+\.|-) ", lines[i]):
                    items[-1] += " " + lines[i].strip(); i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{tag}>"); continue
        para.append(s.strip()); i += 1
    flush()
    return "\n".join(out)


PAPER_CSS = """
@page { size: A4; margin: 18mm 17mm 18mm 20mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 11pt; line-height: 1.45; color: #1b1f23; }
h1 { font-size: 20pt; margin: 0 0 10pt; } h1.page { page-break-before: always; }
h2 { font-size: 14pt; margin: 18pt 0 6pt; page-break-after: avoid; }
h3 { font-size: 12pt; margin: 12pt 0 4pt; page-break-after: avoid; }
p { margin: 0 0 7pt; text-align: justify; } li { margin: 0 0 3pt; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 12pt; font-size: 9.6pt; page-break-inside: auto; }
caption { caption-side: top; text-align: left; font-weight: 600; padding: 0 0 4pt; font-size: 10pt; }
th, td { border: 1px solid #c9ced4; padding: 3pt 5pt; vertical-align: top; text-align: left; }
th { background: #eef1f4; } tr { page-break-inside: avoid; }
figure { margin: 8pt 0 12pt; page-break-inside: avoid; text-align: center; }
figure img, figure svg { max-width: 100%; max-height: 120mm; border: 1px solid #d5d9de; }
figcaption { font-size: 9.6pt; color: #3b4148; margin-top: 4pt; text-align: center; }
code { font-family: Consolas, monospace; font-size: 9pt; background: #f2f4f6; padding: 0 2pt; }
.box { border-left: 4px solid #2F6FD6; background: #f3f7fd; padding: 6pt 10pt; margin: 8pt 0 12pt; page-break-inside: avoid; }
.box.warn { border-color: #D93A2B; background: #fdf3f2; } .box.todo { border-color: #F2C200; background: #fffbea; }
.box.cover { border: 0; background: none; text-align: center; padding-top: 70mm; } .box.cover h1 { font-size: 26pt; } .box.cover p { text-align: center; font-size: 13pt; }
"""


def edge_pdf(html_path, pdf_path):
    subprocess.run([str(EDGE), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf_path}", html_path.as_uri()], check=True, timeout=180)


def build():
    img = HERE / "img"
    img.mkdir(exist_ok=True)
    daily, data = chart_daily()
    cov, series = chart_coverage()
    veg, vr = chart_veg2()
    for name, s in (("chart_daily.svg", daily), ("chart_coverage.svg", cov), ("chart_veg2.svg", veg)):
        (img / name).write_text(s, encoding="utf-8")

    md = (HERE / "rgzhk_work_ru.md").read_text(encoding="utf-8")
    body = to_html(md)
    page = (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>SteppeShield HARMONY — работа РҒЖК</title>'
            f'<style>{PAPER_CSS}</style></head><body>{body}</body></html>')
    out = HERE / "rgzhk_work_ru.html"
    out.write_text(page, encoding="utf-8")
    edge_pdf(out, HERE / "rgzhk_work_ru.pdf")
    edge_pdf(HERE / "rgzhk_stand_ru.html", HERE / "rgzhk_stand_ru.pdf")
    print(json.dumps({"daily": data, "coverage": {f"{r['series']}_{r['dn']}": {k: round(r['metrics'][k]['coverage_5_95'], 3)
                      for k in ('s0', 's1', 's2')} for r in series}, "veg2": vr["test_mae"]["pooled"]}, ensure_ascii=False))


if __name__ == "__main__":
    build()
