"""Event report (PDF) for the current filter: map, calendar, numbers, limitations, sources and a title block
(strategy: "Составитель справки"; "Справка как чертёж"). Numbers and pictures come from code only; the text of
conclusions is the rule card (no model), so every number is the DB's.

Layout is functional; the visual design pass (fonts, title-block styling) belongs to the design stage.
"""
import json
import re
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen

from . import analyst, db, fonts, tools

PAPER, INK, MUTED = "#F3F1EC", "#1A1D21", "#5B636C"
PRODUCT_RU = {"standard": "архив NASA", "nrt": "оперативные данные NRT"}    # same words as the window
TABLE_ROWS = 30
REGION_RU = {"east": "Восток", "north": "Север"}              # display words; stored codes never change
DN_RU = {"D": "день", "N": "ночь"}
ROW_ID = re.compile(r"[\w.-]+\|(east|north)\|(\d{4}-\d{2}-\d{2})\|([DN])\|(aqua|snpp|noaa20)")


REGION_CODE = re.compile(r"(?<![\w|])(east|north)(?![\w|])")      # a bare code, as in an AI answer "для east"


def humanize(text):
    """Calendar row ids inside a text -> "2023-06-10 день, Восток, Aqua", a bare region code -> its name
    (display only; links keep the id)."""
    text = ROW_ID.sub(lambda m: f"{m[2]} {DN_RU[m[3]]}, {REGION_RU[m[1]]}, {db.PLATFORM_NAME[m[4]]}", text)
    return REGION_CODE.sub(lambda m: REGION_RU[m[1]], text)


def content(conn, fs, ml_on=False):
    """Everything the sheet prints, as data (tested without Qt painting)."""
    rows = tools.get_coverage(conn, fs)["rows"]            # table: capped at MAX_ROWS, only TABLE_ROWS printed
    # totals straight from the DB, never from the capped list
    d0, d1, plats, regs = tools._clamp(fs)
    where, params = tools._where(fs, d0, d1, plats, regs, "obs_date", "region_id")
    n_rows, n_empty, n_det = conn.execute(
        f"SELECT COUNT(*), SUM(n_detections IS NULL), COALESCE(SUM(n_detections), 0) FROM observation_row "
        f"WHERE {where}" + ("" if fs.show_empty_rows else " AND n_detections IS NOT NULL"), params).fetchone()
    card = analyst.rule_card(conn, fs, "справка")
    knowledge = json.loads(tools.knowledge_path().read_text(encoding="utf-8"))
    titles = {r["id"]: r["title"] for r in knowledge["rules"]}
    ml = tools.anomaly_rows(conn, fs) if ml_on else []
    return {
        "dates": (fs.date_from.isoformat(), (fs.date_to - timedelta(days=1)).isoformat()),
        "filter": fs.to_json(), "digest": fs.digest(),
        "data": ("архив NASA + NRT" if set(fs.products) == set(PRODUCT_RU)
                 else ", ".join(PRODUCT_RU.get(k, k) for k in sorted(fs.products)) or "не выбраны"),
        "rows": rows, "n_rows": n_rows, "n_empty": n_empty or 0, "n_detections": n_det,
        "conclusion": card.answer["text"],
        "limitations": [titles.get(x, "правило без описания в базе знаний") for x in card.answer["limitations"]],
        "sources": sorted({s for r in rows for s in r["source_refs"]}),
        "snapshot": db.meta(conn, "pilot_contract_sha256") or "",
        "ml": {"on": ml_on, "cells": len({(r["cell_i"], r["cell_j"]) for r in ml}),
               "above_norm": sum(r["above_norm"] for r in ml),
               "models": sorted({r["model_version"] for r in ml})},
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }


def _text(p, rect, text, size=8, bold=False, color=INK, flags=Qt.TextWordWrap, family="Segoe UI"):
    """Draw text; returns the height actually used (so blocks below never overlap)."""
    f = QFont(family, size)
    f.setBold(bold)
    p.setFont(f)
    p.setPen(QColor(color))
    used = p.boundingRect(QRectF(rect.x(), rect.y(), rect.width(), 10000), flags | Qt.AlignLeft | Qt.AlignTop, text)
    p.drawText(QRectF(rect.x(), rect.y(), rect.width(), max(rect.height(), used.height())),
               flags | Qt.AlignLeft | Qt.AlignTop, text)
    return used.height()


def write_pdf(path, conn, fs, map_view=None, ml_on=False):
    c = content(conn, fs, ml_on)
    w = QPdfWriter(str(path))
    w.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Landscape, QMarginsF(0, 0, 0, 0)))
    w.setResolution(96)
    w.setTitle("SteppeShield HARMONY — справка по событию")
    p = QPainter(w)
    if not p.isActive():                     # unwritable path: QPainter does not raise by itself
        raise OSError(f"cannot write PDF to {path}")
    W, H = w.width(), w.height()
    p.fillRect(0, 0, W, H, QColor(PAPER))
    m = 24
    p.setPen(QPen(QColor(INK), 1.2))
    p.drawRect(QRectF(m, m, W - 2 * m, H - 2 * m))                        # sheet frame
    _text(p, QRectF(m + 10, m + 8, W - 2 * m - 20, 22), "SteppeShield HARMONY — справка по событию", 13, True)
    head_h = _text(p, QRectF(m + 10, m + 30, W - 2 * m - 20, 16),
          f"Даты UTC {c['dates'][0]} … {c['dates'][1]} (включительно) · платформы {', '.join(c['filter']['platforms'])}"
          f" · {', '.join(DN_RU.get(k, k) for k in c['filter']['daynight'])} · "
          f"{'области ' + ', '.join(REGION_RU.get(k, k) for k in regs) if (regs := c['filter']['region_ids']) else 'все области'}"
          f" · данные {c['data']} · фильтр {c['digest'][:12]}", 8,
          color=MUTED)

    # map (left) with scale bar and legend
    mx, my, mw, mh = m + 10, max(m + 52, m + 30 + head_h + 6), (W - 2 * m) * 0.55, H * 0.55   # under the header
    p.setPen(QPen(QColor(MUTED), 0.6))
    p.drawRect(QRectF(mx, my, mw, mh))
    if map_view is not None:
        pts = [it.pos() for it in map_view.points]
        if pts:   # frame the points of the filter, like the window's "fit"
            xs, ys = [q.x() for q in pts], [q.y() for q in pts]
            src = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)).adjusted(-60, -60, 60, 60)
        else:
            src = map_view.mapToScene(map_view.viewport().rect()).boundingRect()
        target = QRectF(mx + 1, my + 1, mw - 2, mh - 2)
        relief = getattr(map_view, "relief", None)
        if relief is not None:                     # the window's relief stays off the printed map
            relief.setVisible(False)
        try:
            map_view.scene().render(p, target, src, Qt.KeepAspectRatio)
        finally:
            if relief is not None:
                relief.setVisible(True)
        km_per_px = max(src.width() / target.width(), src.height() / target.height())
        km = next((k for k in (500, 200, 100, 50, 20, 10, 5) if k / km_per_px <= mw * 0.3), 5)
        bar = km / km_per_px
        y = my + mh + 12
        p.setPen(QPen(QColor(INK), 2))
        p.drawLine(QPointF(mx, y), QPointF(mx + bar, y))
        _text(p, QRectF(mx + bar + 6, y - 7, 120, 14), f"{km} км", 7)
    legend = ("Квадрат — Aqua (MODIS), круг — S-NPP, кольцо — NOAA-20 (VIIRS); размер — FRP. Пустая строка "
              "календаря — нет записей, наблюдаемость неизвестна (не ноль). Пунктир — области пилота; "
              "сплошные линии — границы областей © OpenStreetMap (ODbL).")
    if c["ml"]["on"]:
        legend += (f" Эксперимент ML: {c['ml']['cells']} ячеек 10 км с оценкой, рамка жёлтая — выше нормы "
                   f"({c['ml']['above_norm']} строк), покрытие неизвестно; не аномалия.")
    _text(p, QRectF(mx, my + mh + 24, mw, 40), legend, 7, color=MUTED)

    # numbers and calendar (right)
    rx, rw = mx + mw + 16, W - 2 * m - mw - 36
    _text(p, QRectF(rx, my, rw, 16), f"Строк календаря: {c['n_rows']} · обнаружений: {c['n_detections']} · "
                                    f"строк без записей: {c['n_empty']}", 9, True)
    ty = my + 22
    _text(p, QRectF(rx, ty, rw, 14), f"{'дата UTC':<11}{'сутки':<6}{'область':<8}{'платф.':<8}{'обнаруж.':>11}{'ячеек':>6}",
          7, True, MUTED, family=fonts.load())
    for r in c["rows"][:TABLE_ROWS]:
        ty += 12
        cnt = "нет записей" if r["positive_count"] is None else str(r["positive_count"])
        cells = "—" if r["positive_cells"] is None else str(r["positive_cells"])
        dn, reg = DN_RU.get(r["daynight"], r["daynight"]), REGION_RU.get(r["region_id"], r["region_id"])
        _text(p, QRectF(rx, ty, rw, 12), f"{r['date_utc']:<11}{dn:<6}{reg:<8}{r['platform']:<8}"
                                         f"{cnt:>11}{cells:>6}", 7, color=MUTED if r["positive_count"] is None else INK,
              family=fonts.load())
    if c["n_rows"] > TABLE_ROWS:
        _text(p, QRectF(rx, ty + 14, rw, 12), f"показаны первые {TABLE_ROWS} из {c['n_rows']} строк", 7, color=MUTED)

    # conclusions, limitations, sources (bottom left)
    by = my + mh + 70
    bw = W * 0.62
    by += 6 + _text(p, QRectF(mx, by, bw, 0), "Выводы (по правилам, без модели): " + humanize(c["conclusion"]), 8)
    by += 6 + _text(p, QRectF(mx, by, bw, 0), "Ограничения: " + ("; ".join(c["limitations"]) or "—"), 7)
    _text(p, QRectF(mx, by, bw, 0), "Источники: " + (", ".join(c["sources"]) or "—") +
          " — NASA FIRMS; файлы проверены по SHA-256 снимка.", 7, color=MUTED)

    # title block (bottom right)
    tw, th = 300, 92
    tx, ty0 = W - m - tw, H - m - th
    p.setPen(QPen(QColor(INK), 1))
    p.drawRect(QRectF(tx, ty0, tw, th))
    for k, (label, value) in enumerate((("Название", "Справка по событию, HARMONY"),
                                        ("Создано", c["generated_utc"]),
                                        ("Снимок", c["snapshot"][:16]),
                                        ("Модель ML", ", ".join(c["ml"]["models"]) or
                                         ("слой включён, оценок в фильтре нет" if c["ml"]["on"] else "слой выключен")),
                                        ("Исполнитель", ""))):
        yy = ty0 + k * th / 5
        if k:
            p.drawLine(QPointF(tx, yy), QPointF(tx + tw, yy))
        _text(p, QRectF(tx + 6, yy + 3, 80, 16), label, 7, color=MUTED)
        _text(p, QRectF(tx + 86, yy + 3, tw - 92, 16), value, 7, flags=Qt.TextSingleLine)
    p.end()
    return c
