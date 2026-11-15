"""Map layer «Восстановление гарей»: MEASURED recovery of the 463 vegetation-study-v2 burns (never a forecast).

Data: data/ml/burns_veg2_v1.json (scripts/build_burn_layer.py from ml/veg2/results/rows.csv). R_k = season median of
burn/control NDVI in fire year + k over its pre-fire mean; R = 1 is "as green next to unburned neighbours as before".
"""
import functools
import json
import math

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
# MODIS sinusoidal grid of MOD13Q1 (ml/veg/fetch_veg_pc.py): a burn value is the median of the 3 x 3 block of 250 m
# pixels centred on the pixel that holds the burn point (ml/veg2/PREREG_VEG2.md), drawn as that block when zoomed in
R_M, TILE_M, PIX_M = 6371007.181, 1111950.5197665, 231.65635826395825
X_MIN, Y_MAX = -20015109.355798, 10007554.677899
FOOTPRINT_PX = 8                 # block side on screen (px) from which the block replaces the triangle


@functools.lru_cache(maxsize=1)
def load():
    return json.loads((data_dir() / "ml/burns_veg2_v1.json").read_text(encoding="utf-8"))["burns"]


def latest(b):
    """(k, R) of the latest measured season, or None."""
    return next(((k, b[f"R_{k}"]) for k in (3, 2, 1) if b[f"R_{k}"] is not None), None)


def band(r):
    """Colour and label for a measured R."""
    return next((c, t) for lo, c, t in BANDS if r >= lo)


def block_lonlat(lat, lon):
    """Corners (lon, lat) NW, NE, SE, SW of the 3 x 3 MOD13Q1 block a burn value was measured on: the sinusoidal
    square of pixels row - 1 .. row + 1, col - 1 .. col + 1 around the pixel of the point (750 m a side)."""
    x = R_M * math.radians(lon) * math.cos(math.radians(lat))
    y = R_M * math.radians(lat)
    h, v = (x - X_MIN) // TILE_M, (Y_MAX - y) // TILE_M
    x0, y0 = X_MIN + h * TILE_M, Y_MAX - v * TILE_M                  # tile corner (NW)
    col, row = (x - x0) // PIX_M, (y0 - y) // PIX_M
    left, right = x0 + (col - 1) * PIX_M, x0 + (col + 2) * PIX_M
    top, bottom = y0 - (row - 1) * PIX_M, y0 - (row + 2) * PIX_M

    def ll(xs, ys):
        la = ys / R_M
        return math.degrees(xs / (R_M * math.cos(la))), math.degrees(la)
    return [ll(left, top), ll(right, top), ll(right, bottom), ll(left, bottom)]


class _Mark(QGraphicsPolygonItem):
    """Triangle in screen px; not painted once its block is FOOTPRINT_PX or more on screen (the tooltip stays)."""

    def paint(self, p, option, widget=None):
        views = self.scene().views() if self.scene() else []
        if views and 0.75 * views[0].transform().m11() >= FOOTPRINT_PX:     # scene units are km: block 0.75 km
            return
        super().paint(p, option, widget)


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
    """Scene items per burn with a measured R: a triangle (screen px, low zoom) and the 3 x 3 block it was measured
    on (scene km, seen when zoomed in), same band colour; outline = a theme grey (TEXT2), seen on both themes."""
    out = []
    tri = QPolygonF([QPointF(0, -5.5), QPointF(5, 3.5), QPointF(-5, 3.5)])
    for b in load():
        last = latest(b)
        if last is None:
            continue
        colour = QColor(band(last[1])[0])
        fp = QGraphicsPolygonItem(QPolygonF([QPointF(*project(lo, la)) for lo, la in block_lonlat(b["lat"], b["lon"])]))
        fill = QColor(colour)
        fill.setAlpha(150)
        fp.setBrush(fill)
        pen = QPen(colour.darker(150), 2)
        pen.setCosmetic(True)
        fp.setPen(pen)
        fp.setAcceptedMouseButtons(Qt.NoButton)   # hover tooltip only: a press still pans the map
        fp.setZValue(-0.3)                   # under the detections, over the ML frames and cell strips
        fp.setToolTip(tooltip(b))
        it = _Mark(tri, fp)                  # child: drawn over its block, one scene item per burn
        it.setBrush(colour)
        it.setPen(QPen(QColor(outline), 0.8))
        it.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        it.setAcceptedMouseButtons(Qt.NoButton)
        it.setPos(*project(b["lon"], b["lat"]))
        it.setToolTip(fp.toolTip())
        out.append(fp)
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
