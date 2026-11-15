"""Map layer «Семей 2023: восстановление»: outline of the 08.06.2023 Semey ormany burn and the 200 burn points with
their recovery_rules_v1 status (docs/semey_recovery.md). Data: data/recovery/semey_2023_v1.json and
semey_2023_outline.geojson, built by scripts/build_semey_layer.py. Rule statuses only: no forecast, no date.
"""
import functools
import json

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QGraphicsPolygonItem

from .paths import data_dir

# Paul Tol "muted" green and sand (colour-blind safe); "insufficient" is a hollow mark: unknown is never a colour.
# Diamonds, so the points never look like a satellite mark (square / circle / ring) or a burns triangle.
STATUS = {"recovering": ("#117733", "восстанавливается: разрыв с соседями сокращается"),
          "insufficient": (None, "данных недостаточно: нужен 3-й сезон"),
          "cropland": ("#DDCC77", "пашня: сельхозпал, вывод не делается")}
LANDCOVER_RU = {"forest": "лес", "grassland": "степь", "cropland": "пашня"}
NOTE = "MODIS MOD13Q1, правила recovery_rules_v1 · не прогноз"


@functools.lru_cache(maxsize=1)
def load():
    return json.loads((data_dir() / "recovery/semey_2023_v1.json").read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def rings():
    """[[(lon, lat), ...], ...] closed rings of the burn outline."""
    g = json.loads((data_dir() / "recovery/semey_2023_outline.geojson").read_text(encoding="utf-8"))
    return [[tuple(p) for p in line] for line in g["features"][0]["geometry"]["coordinates"]]


def num(x):
    return f"{x:.3f}".replace(".", ",")


def _gap(d):
    """«нет 3-го сезона, 2025 выпал» from the data."""
    n = len(d["seasons_post"])
    return f"нет {n + 1}-го сезона" + "".join(f", {y} выпал" for y in d["seasons_dropped"])


def summary():
    """One line for the whole burn, both indices."""
    d = load()
    parts = []
    for vi in ("evi", "ndvi"):
        a = d["area"][vi]
        if a["status"] == "recovering":
            parts.append(f"{vi.upper()}: восстанавливается, дефицит {num(a['d2024'])} → {num(a['d2026'])} "
                         f"(порог {num(a['tau'])})")
        elif a["status"] == "insufficient":
            parts.append(f"{vi.upper()}: данных недостаточно — {_gap(d)}")
        else:                                   # not produced by this run; never re-worded into a claim
            parts.append(f"{vi.upper()}: {a['status']}")
    return "; ".join(parts)


def tooltip(p):
    d = load()
    y0, y1 = d["seasons_post"][0], d["seasons_post"][-1]
    lines = [f"Семей 2023 · точка гари {p['id']} · {p['lat']:.3f}° с. ш., {p['lon']:.3f}° в. д.",
             f"Покров до пожара: {LANDCOVER_RU.get(p['landcover'], p['landcover'])} · индекс {p['vi'].upper()}",
             f"Статус: {STATUS[p['status']][1]}"]
    if p["d2024"] is not None and p["d2026"] is not None:
        lines.append(f"Дефицит зелени (гарь минус соседи): {y0} — {num(p['d2024'])} → {y1} — {num(p['d2026'])} "
                     f"(порог {num(p['tau'])})")
    if p["status"] == "recovering":
        lines.append("Простыми словами: зелени всё ещё меньше, чем у несгоревших соседей, но разрыв сокращается.")
    elif p["status"] == "insufficient":
        lines.append(f"Простыми словами: после пожара есть только {len(d['seasons_post'])} сезона ({y0}, {y1}) — "
                     f"мало, чтобы сказать, идёт ли восстановление; {_gap(d)} (нет снимков).")
        if p["d2024"] is not None and p["d2026"] is not None and p["d2026"] > p["d2024"]:
            lines.append(f"Разрыв в {y1} больше, чем в {y0}; вывод «не восстанавливается» правила дают только с 3 сезонов.")
    elif p["status"] == "cropland":
        lines.append("Простыми словами: огонь на поле (сельхозпал); о восстановлении природы вывод не делается.")
    lines.append(NOTE)
    return "\n".join(lines)


def _diamond(s):
    return QPolygonF([QPointF(0, -s), QPointF(s, 0), QPointF(0, s), QPointF(-s, 0)])


def items(project, text):
    """Scene items: the burn outline (cosmetic line in the theme text colour) and one diamond per burn point."""
    path = QPainterPath()
    for ring in rings():
        path.moveTo(*project(*ring[0]))
        for lon, lat in ring[1:]:
            path.lineTo(*project(lon, lat))
    line = QGraphicsPathItem(path)
    pen = QPen(QColor(text), 1.6)
    pen.setCosmetic(True)
    line.setPen(pen)
    line.setAcceptedMouseButtons(Qt.NoButton)
    line.setZValue(-0.35)
    ha = f"{load()['area_ha_grid']:,.0f}".replace(",", " ")
    line.setToolTip(f"Контур гари 08.06.2023 (MCD64A1, ячейки 1 км, ≈ {ha} га)\n{summary()}")
    out = [line]
    for p in load()["points"]:
        color = STATUS[p["status"]][0]
        it = QGraphicsPolygonItem(_diamond(4.5))
        it.setBrush(QColor(color) if color else Qt.NoBrush)
        it.setPen(QPen(QColor(text), 1.2 if color is None else 0.6))
        it.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        it.setAcceptedMouseButtons(Qt.NoButton)   # hover tooltip only: a press still pans the map
        it.setZValue(-0.32)
        it.setPos(*project(p["lon"], p["lat"]))
        it.setToolTip(tooltip(p))
        out.append(it)
    return out


def draw_legend(painter, font, x, top, bg, text):
    """Legend box with its top-left corner at (x, top) viewport px: title + summary, outline, three statuses, note."""
    painter.save()
    painter.setFont(font)
    fm = painter.fontMetrics()
    lh = fm.height()
    head = ["Семей 2023: восстановление, вся гарь"] + summary().split("; ")      # one row per index
    rows = head + ["контур гари (MCD64A1, 1 км)"] + [t for _, t in STATUS.values()] + [NOTE]
    n = len(head)
    w = max(fm.horizontalAdvance(t) for t in rows) + lh + 16
    back = QColor(bg)
    back.setAlpha(224)
    painter.fillRect(QRectF(x, top, w, lh * len(rows) + 8), back)
    painter.setPen(QColor(text))
    for i, t in enumerate(rows):
        indent = lh + 4 if n <= i < len(rows) - 1 else 0
        painter.drawText(QRectF(x + 6 + indent, top + 4 + lh * i, w, lh), Qt.AlignLeft | Qt.AlignVCenter, t)
    cy = top + 4 + lh * (n + 0.5)
    painter.setPen(QPen(QColor(text), 1.6))
    painter.drawLine(QPointF(x + 6, cy), QPointF(x + 6 + lh, cy))
    for i, (color, _) in enumerate(STATUS.values(), n + 1):
        cy = top + 4 + lh * i + lh / 2
        painter.setPen(QPen(QColor(text), 1.2 if color is None else 0.6))
        painter.setBrush(QColor(color) if color else Qt.NoBrush)
        painter.drawPolygon(_diamond(lh * 0.32).translated(x + 6 + lh / 2, cy))
    painter.restore()
