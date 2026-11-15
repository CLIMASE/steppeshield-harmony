"""Map context layers (data/basemap, scripts/build_basemap.py): settlements, rivers and lakes, forest, MODIS imagery.

Display only: never counted, never sent to the analyst. All three sit under the fire layers (z below the cell strips
at -0.6 and the points at 0) and above the pilot relief (-8.5). Colours are read from the window theme at paint time,
so a theme switch only needs the usual re-render. The MODIS summer image (on by default since the window redesign) is
the lowest layer (-9), at IMAGERY_OPACITY; the relief multiplies over it as grey hill shade, and the dark theme mutes
the picture (grey copy plus the colour at 45 %). Settlement labels are drawn in screen pixels with a halo, by tier
(capitals always, towns of 50k+ from ~1.2 km per px, the rest from ~0.5 km per px) and never over another label.
"""
import json
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGraphicsItem

from . import fonts
from .paths import data_dir

LAYERS = {"towns": "Населённые пункты", "water": "Реки и озёра", "forest": "Лес (доля деревьев)",
          "imagery": "Снимок MODIS (лето)"}
DEFAULT = {"towns": True, "water": False, "forest": False, "imagery": True}   # imagery on: window redesign look
SOURCE = {"towns": "города © Natural Earth", "water": "реки, озёра © Natural Earth",
          "forest": "лес © ESA WorldCover",   # full CC BY credit: «О программе»
          "imagery": "снимок NASA MODIS MCD43A4, лето 2024"}
IMAGERY_OPACITY = 0.7
TIER_KM_PER_PX = (math.inf, 1.2, 0.5)                # tier shown when the map is at most this many km per px
FOREST_RGB = (46, 139, 72)                           # scripts/build_basemap.py


def water_color(bg):
    return QColor("#4A7FA8") if QColor(bg).lightness() < 128 else QColor("#5B8DB8")


def load_vector():
    path = data_dir() / "basemap/vector_v1.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def load_forest():
    meta_path = data_dir() / "basemap/forest_v1.json"
    if not meta_path.exists():
        return None
    pm = QPixmap(str(data_dir() / "basemap/forest_v1.png"))
    return None if pm.isNull() else (json.loads(meta_path.read_text(encoding="utf-8")), pm)


def load_imagery():
    meta_path = data_dir() / "basemap/imagery_v1.json"
    if not meta_path.exists():
        return None
    pm = QPixmap(str(data_dir() / "basemap/imagery_v1.jpg"))
    return None if pm.isNull() else (json.loads(meta_path.read_text(encoding="utf-8")), pm)


def _path(lines, project, close=False):
    path = QPainterPath()
    for ln in lines:
        path.addPolygon(QPolygonF([QPointF(*project(lon, lat)) for lon, lat in ln]))
        if close:
            path.closeSubpath()
    return path


class TownsItem(QGraphicsItem):
    def __init__(self, towns, project, style):
        super().__init__()
        self.towns = [(t["name"], t["tier"], QPointF(*project(t["lon"], t["lat"]))) for t in towns]
        self.style = style
        self._rect = QRectF()
        for _, _, p in self.towns:
            self._rect = self._rect.united(QRectF(p, p).adjusted(-300, -60, 300, 60))   # labels reach past the dot
        self.setZValue(-1)

    def boundingRect(self):
        return self._rect

    def shown(self, km_per_px):
        """Towns (name, tier, scene point) of the tiers on at this scale; label collisions are decided in paint."""
        return [t for t in self.towns if km_per_px <= TIER_KM_PER_PX[t[1]]]

    def paint(self, p, option, widget=None):
        bg, text, text2, pt = self.style()
        t = p.worldTransform()
        sx = math.hypot(t.m11(), t.m12())                  # device px per scene km
        p.save()
        p.resetTransform()
        p.setRenderHint(QPainter.Antialiasing, True)
        taken = []
        for name, tier, sp in self.shown(1 / max(sx, 1e-9)):
            font = QFont("Segoe UI Variable", pt + (1 if tier == 0 else 0))
            font.setWeight(QFont.DemiBold if tier == 0 else QFont.Normal)
            fm = QFontMetricsF(font)
            d = t.map(sp)
            r = 2.5 if tier == 0 else 1.8
            box = QRectF(d.x() + r + 3, d.y() - fm.height() / 2, fm.horizontalAdvance(name), fm.height())
            if any(box.intersects(o) for o in taken):
                continue                                   # a bigger town already holds the place: no overlap
            taken.append(box.adjusted(-3, -1, 3, 1))
            p.setPen(QPen(QColor(bg), 1))
            p.setBrush(QColor(text if tier == 0 else text2))
            p.drawEllipse(d, r, r)
            path = QPainterPath()
            path.addText(box.left(), box.top() + fm.ascent(), font, name)
            halo = QColor(bg)
            halo.setAlpha(210)
            p.strokePath(path, QPen(halo, 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(path, QColor(text if tier == 0 else text2))
        p.restore()


class WaterItem(QGraphicsItem):
    def __init__(self, rivers, lakes, project, style):
        super().__init__()
        self.rivers = QPainterPath()
        for ln in rivers:
            self.rivers.addPath(_path([ln], project))
        self.lakes = _path([r for lk in lakes for r in lk["rings"]], project, close=True)
        self.lakes.setFillRule(Qt.OddEvenFill)               # islands stay land
        self.style = style
        self._rect = self.rivers.boundingRect().united(self.lakes.boundingRect())
        self.setZValue(-2)

    def boundingRect(self):
        return self._rect

    def paint(self, p, option, widget=None):
        c = water_color(self.style()[0])
        pen = QPen(c, 1.2)
        pen.setCosmetic(True)
        fill = QColor(c)
        fill.setAlpha(110)
        p.setPen(pen)
        p.setBrush(fill)
        p.drawPath(self.lakes)
        p.setBrush(Qt.NoBrush)
        p.drawPath(self.rivers)


class ForestItem(QGraphicsItem):
    def __init__(self, meta, pixmap):
        super().__init__()
        self.meta, self.pm = meta, pixmap
        self._rect = QRectF(*meta["scene_rect_km"])
        self.setZValue(-3)

    def boundingRect(self):
        return self._rect

    def paint(self, p, option, widget=None):
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(self._rect, self.pm, QRectF(self.pm.rect()))


class ImageryItem(QGraphicsItem):
    """True-colour MODIS image, already in scene km. Like the relief, keeps full, half and quarter copies and draws
    the smallest one with a pixel per screen pixel, so a zoomed-out pan does not resample the full image."""

    def __init__(self, meta, pixmap):
        super().__init__()
        self.meta = meta
        self.levels = [pixmap]
        for _ in range(2):
            p = self.levels[-1]
            self.levels.append(p.scaled(max(1, p.width() // 2), max(1, p.height() // 2),
                                        Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        self.grey = [QPixmap.fromImage(lv.toImage().convertToFormat(QImage.Format_Grayscale8)) for lv in self.levels]
        self.style = None                    # Basemap: () -> (BG, ...); a dark BG mutes the picture
        self._rect = QRectF(*meta["scene_rect_km"])
        self.setZValue(-9)
        self.setOpacity(IMAGERY_OPACITY)

    def boundingRect(self):
        return self._rect

    def paint(self, p, option, widget=None):
        want = self._rect.width() * math.hypot(p.worldTransform().m11(), p.worldTransform().m12())
        k = next((i for i in range(len(self.levels) - 1, -1, -1) if self.levels[i].width() >= want), 0)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if self.style is not None and QColor(self.style()[0]).lightness() < 100:
            # dark theme: desaturated and dimmed (grey copy, then the colour at 45 %), as the reference's muted map
            p.setOpacity(0.85)                   # absolute: the layer opacity is for the paper theme
            p.drawPixmap(self._rect, self.grey[k], QRectF(self.grey[k].rect()))
            p.setOpacity(0.45)
        p.drawPixmap(self._rect, self.levels[k], QRectF(self.levels[k].rect()))


class Basemap:
    """The context layers in one scene; a missing data file leaves its layer out (never an error at start)."""

    def __init__(self, scene, project, style):
        """style() -> (BG, TEXT, TEXT2, label pt) of the current theme."""
        self.style = style
        self.items = {}
        vec = load_vector()
        if vec:
            self.items["towns"] = TownsItem(vec["towns"], project, style)
            self.items["water"] = WaterItem(vec["rivers"], vec["lakes"], project, style)
        forest = load_forest()
        if forest:
            self.items["forest"] = ForestItem(*forest)
        imagery = load_imagery()
        if imagery:
            self.items["imagery"] = ImageryItem(*imagery)
            self.items["imagery"].style = style
        for key, it in self.items.items():
            it.setVisible(DEFAULT[key])
            scene.addItem(it)

    def visible(self, key):
        return key in self.items and self.items[key].isVisible()

    def set_visible(self, view, key, on):
        """Toggle a layer and drop the map's cached picture (MapView renders from a cache)."""
        if key in self.items:
            self.items[key].setVisible(bool(on))
            view._cache = None
            view.viewport().update()

    def sources(self):
        """Attribution of the layers on, for the sources line of the map (Natural Earth named once)."""
        ne = [w for k, w in (("towns", "города"), ("water", "реки")) if self.visible(k)]
        return ((f" · {', '.join(ne)} © Natural Earth" if ne else "")
                + (f" · {SOURCE['forest']}" if self.visible("forest") else "")
                + (f" · {SOURCE['imagery']}" if self.visible("imagery") else ""))

    def draw_legend(self, p, view):
        """Marks of the layers on, one row in viewport px: right-aligned over the sources line of the map view
        (between the bottom cards when it has them); returns the height used."""
        on = [k for k in LAYERS if k != "imagery" and self.visible(k)]   # a picture needs no mark
        if not on:
            return 0
        bg, text, text2, pt = self.style()
        font = QFont("Segoe UI Variable", pt)
        fm = QFontMetricsF(font)
        h = fm.height() + 6
        labels = {"towns": "населённый пункт", "water": "река, озеро", "forest": "лес (ярче — гуще)"}
        w = sum(fm.horizontalAdvance(labels[k]) + 26 for k in on) + 6
        vw, vh = view.viewport().width(), view.viewport().height()
        lh = QFontMetricsF(QFont(fonts.load(), pt)).height()          # the sources line font (MapView._overlays)
        if view.dashboard is not None:
            x, y = view.dashboard[1] - w, view.dashboard[2] - 14 - 3 * lh - h
        else:
            x, y = vw - 8 - w, vh - 22 * pt / 8 - h
        p.save()
        back = QColor(bg)
        back.setAlpha(200)
        p.fillRect(QRectF(x, y, w, h), back)
        p.setFont(font)
        cx, cy = x + 6, y + h / 2
        for k in on:
            if k == "towns":
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(text))
                p.drawEllipse(QPointF(cx + 6, cy), 2.5, 2.5)
            elif k == "water":
                p.setPen(QPen(water_color(bg), 2))
                p.drawLine(QPointF(cx, cy + 3), QPointF(cx + 12, cy - 3))
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(*FOREST_RGB, 170))
                p.drawRect(QRectF(cx, cy - 5, 12, 10))
            p.setPen(QColor(text2))
            p.drawText(QRectF(cx + 16, y, fm.horizontalAdvance(labels[k]) + 4, h), Qt.AlignLeft | Qt.AlignVCenter,
                       labels[k])
            cx += fm.horizontalAdvance(labels[k]) + 26
        p.restore()
        return h
