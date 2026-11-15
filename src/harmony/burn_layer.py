"""Map layer «Восстановление гарей»: MEASURED recovery of the 463 vegetation-study-v2 burns (never a forecast).

Data: data/ml/burns_veg2_v1.json (scripts/build_burn_layer.py from ml/veg2/results/rows.csv). R_k = season median of
burn/control NDVI in fire year + k over its pre-fire mean; R = 1 is "as green next to unburned neighbours as before".
"""
import functools
import json

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPolygonItem

from .paths import data_dir

# Display bands on the latest measured R (DECISIONS.md 2026-11-15): a convention for the eye, not a scientific
# threshold. ColorBrewer PiYG (colour-blind safe), and a triangle so burns never look like a satellite mark.
BANDS = [(0.95, "#4DAC26", "на уровне до пожара или выше (R ≥ 0,95)"),
         (0.85, "#F1B6DA", "отстаёт (0,85–0,95)"),
         (float("-inf"), "#D01C8B", "сильно отстаёт (R < 0,85)")]
NOTE = "измерение MODIS NDVI, не прогноз"


@functools.lru_cache(maxsize=1)
def load():
    return json.loads((data_dir() / "ml/burns_veg2_v1.json").read_text(encoding="utf-8"))["burns"]


def latest(b):
    """(k, R) of the latest measured season, or None."""
    return next(((k, b[f"R_{k}"]) for k in (3, 2, 1) if b[f"R_{k}"] is not None), None)


def band(r):
    """Colour and label for a measured R."""
    return next((c, t) for lo, c, t in BANDS if r >= lo)


def summary():
    """"463 гари 2015–2023", from the data file."""
    ys = [b["fire_year"] for b in load()]
    return f"{len(ys)} гари {min(ys)}–{max(ys)}"


def num(x):
    return f"{x:.2f}".replace(".", ",")


def tooltip(b):
    when = b["fire_date"] or str(b["fire_year"])
    lines = [f"Гарь {when} · {b['lat']:.3f}° с. ш., {b['lon']:.3f}° в. д.",
             "Зелень гари относительно несгоревших соседей (NDVI), до пожара = 1,00:"]
    for k in (1, 2, 3):
        r = b[f"R_{k}"]
        lines.append(f"  {b['fire_year'] + k}: " + (f"{num(r)}" if r is not None else "нет измерения"))
    k, r = latest(b)
    lines.append(f"Последний измеренный сезон ({b['fire_year'] + k}, +{k} г.): {band(r)[1]}")
    lines.append(NOTE)
    return "\n".join(lines)


def items(project, outline):
    """Scene items, one triangle per burn with a measured R; outline = a theme grey (TEXT2), seen on both themes."""
    out = []
    tri = QPolygonF([QPointF(0, -5.5), QPointF(5, 3.5), QPointF(-5, 3.5)])
    for b in load():
        last = latest(b)
        if last is None:
            continue
        it = QGraphicsPolygonItem(tri)
        it.setBrush(QColor(band(last[1])[0]))
        it.setPen(QPen(QColor(outline), 0.8))
        it.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        it.setAcceptedMouseButtons(Qt.NoButton)   # hover tooltip only: a press still pans the map
        it.setZValue(-0.3)                   # under the detections, over the ML frames and cell strips
        it.setPos(*project(b["lon"], b["lat"]))
        it.setToolTip(tooltip(b))
        out.append(it)
    return out


def draw_legend(painter, font, x, bottom, bg, text):
    """Legend box with its bottom-left corner at (x, bottom) viewport px: title, the three bands, the note."""
    painter.save()
    painter.setFont(font)
    fm = painter.fontMetrics()
    lh = fm.height()
    rows = [f"Восстановление гарей: {summary()}, последний измеренный сезон"] + [t for _, _, t in BANDS] + [NOTE]
    w = max(fm.horizontalAdvance(t) for t in rows) + lh + 16
    y = bottom - lh * len(rows) - 8
    back = QColor(bg)
    back.setAlpha(224)
    painter.fillRect(QRectF(x, y, w, lh * len(rows) + 8), back)
    painter.setPen(QColor(text))
    painter.drawText(QRectF(x + 6, y + 4, w, lh), Qt.AlignLeft | Qt.AlignVCenter, rows[0])
    for i, (_, c, t) in enumerate(BANDS, 1):
        cy = y + 4 + lh * i + lh / 2
        s = lh * 0.35
        painter.setPen(QPen(QColor(text), 0.8))
        painter.setBrush(QColor(c))
        painter.drawPolygon(QPolygonF([QPointF(x + 6 + s, cy - s), QPointF(x + 6 + 2 * s, cy + s),
                                       QPointF(x + 6, cy + s)]))
        painter.setPen(QColor(text))
        painter.drawText(QRectF(x + 10 + lh, cy - lh / 2, w, lh), Qt.AlignLeft | Qt.AlignVCenter, t)
    painter.drawText(QRectF(x + 6, y + 4 + lh * (len(rows) - 1), w, lh), Qt.AlignLeft | Qt.AlignVCenter, NOTE)
    painter.restore()
