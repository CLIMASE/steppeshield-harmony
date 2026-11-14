"""SteppeShield HARMONY desktop window — vertical slice.

Map (QGraphicsView), filters, calendar and inspector all read the same
FilterState from SQLite. Works offline; the AI analyst shows rule-based cards
when there is no key or network.

  python -m harmony.app                 # run
  python -m harmony.app --smoke out.png # build the window offscreen, save a screenshot, print counts, exit
"""
import csv
import functools
import json
import math
import queue
import re
import threading
from html import escape as esc
from urllib.parse import unquote
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF, QShortcut)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDockWidget, QGraphicsEllipseItem,
                               QListWidget, QToolTip,
                               QGraphicsItem, QGraphicsPolygonItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsSimpleTextItem, QGraphicsView, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget, QHeaderView, QMessageBox, QFileDialog, QMenu)

from . import about, analyst, db, export, fire_objects, fonts, ingest, passes, report, static_mask, tools
from .filters import FilterState
from .paths import data_dir, user_db_path

# Design tokens (strategy, "Дизайн-язык").
# Light = "paper" (#F3F1EC, text #1A1D21) for projector and print; signal yellow darkened to keep 3:1 on paper.
THEMES = {"dark": {"BG": "#121417", "PANEL": "#1A1D21", "LINE": "#2B3036", "TEXT": "#E4E7EB", "TEXT2": "#9AA3AD",
                   "FOCUS": "#F2C200"},
          "light": {"BG": "#F3F1EC", "PANEL": "#E8E5DE", "LINE": "#C8C3B8", "TEXT": "#1A1D21", "TEXT2": "#5B636C",
                    "FOCUS": "#9E7E00"}}
BG, PANEL, LINE, TEXT, TEXT2, FOCUS = (THEMES["dark"][k] for k in ("BG", "PANEL", "LINE", "TEXT", "TEXT2", "FOCUS"))
STOP = "#D93A2B"


def set_theme(name):
    """Swap the colour tokens. Painters read them at paint time; built widgets/items are rebuilt by the caller."""
    globals().update(THEMES[name])
PLATFORM_STYLE = {"Aqua": ("square", "#F28C28"), "S-NPP": ("circle", "#3D8BFD"), "NOAA-20": ("ring", "#22B8B0")}
# orbit: inclination (°) and period (min); all three are afternoon sun-synchronous satellites: a day pass
# ascends (moves north), a night pass descends. Checked on the pilot: 6 of 6 day passes whose detections span
# >= 0.5° of latitude move north. NASA's files carry no direction, so the footprint turns by this geometry.
ORBIT = {"Aqua": (98.2, 98.8), "S-NPP": (98.7, 101.4), "NOAA-20": (98.7, 101.4)}


def track_heading(platform, daynight, lat):
    """Ground-track heading at lat, degrees clockwise from north, or None for an unknown satellite or D/N.
    Clairaut: inertial sin(azimuth) = cos i / cos lat; the Earth's rotation (period / sidereal day · cos lat)
    is taken off the eastward part. At 50°N: day ≈ −15° (north-north-west), night ≈ 195° (south-south-west)."""
    if platform not in ORBIT or daynight not in ("D", "N"):
        return None
    inc, period = ORBIT[platform]
    c, ci = math.cos(math.radians(lat)), math.cos(math.radians(inc))
    if c < 1e-9 or abs(ci / c) > 1:          # beyond the orbit's highest latitude (~81°): no track there
        return None
    east = ci / c - period / 1436.07 * c
    north = math.sqrt(max(0.0, 1 - (ci / c) ** 2)) * (1 if daynight == "D" else -1)
    return math.degrees(math.atan2(east, north))


PIXEL_KM = {"Aqua": 1.0, "S-NPP": 0.375, "NOAA-20": 0.375}    # nominal pixel at nadir: MODIS 1 km, VIIRS I-band
MAP_MODES = [("auto", "Авто (по масштабу)"), ("points", "Точки"), ("cells", "Ячейки 10 км"),
             ("coarse", "Крупная сетка (50 км)")]
# auto mode: screen px per 10 km cell at which the map switches (zooming out: points, then 10 km cells, then 50 km);
# points are 4–12 px, so below 20 px per cell one fire's points pile up; below 4 px a 10 km cell is a speck
AUTO_CELL_PX = (20, 4)
WINDOWS = {"Семей, 08–14.06.2023": (date(2023, 6, 8), date(2023, 6, 15)),
           "S-NPP, 02–09.11.2026": (date(2026, 11, 2), date(2026, 11, 10))}
FILTER_RU = {"east": "Восток", "north": "Север", "Aqua": "Aqua (MODIS)", "S-NPP": "S-NPP (VIIRS)",
             "NOAA-20": "NOAA-20 (VIIRS)", "D": "День", "N": "Ночь", "standard": "Архив NASA",
             "nrt": "Оперативные (NRT)"}
# Labels for stored codes; the stored values themselves never change.
PRODUCT_RU = {"standard": "архив NASA", "nrt": "оперативные данные NRT"}
CONF_RU = {"l": "низкая", "n": "номинальная", "h": "высокая", "low": "низкая", "nominal": "номинальная",
           "high": "высокая"}
TYPE_RU = {"0": "предположительно пожар растительности", "1": "вулкан", "2": "другой постоянный источник тепла",
           "3": "в море (шельф, платформы)"}    # FIRMS "type" codes
STATIC_TYPES, STATIC_NOTE = {"2", "3"}, "статичный источник, не растительный пожар"   # label only; counts unchanged
MASK_NOTE = "вероятно постоянный источник тепла (маска повторяемости)"   # static_mask; label only, counts unchanged


def static_note(kind, lat, lon):
    """One tooltip label for a static source: FIRMS type 2/3 (plus "по маске тоже"), else the repeatability mask."""
    on_mask = static_mask.is_static(lat, lon)
    if kind in STATIC_TYPES:
        return STATIC_NOTE + (" (маска повторяемости тоже)" if on_mask else "")
    return MASK_NOTE if on_mask else ""
humanize = report.humanize                   # row ids -> words; one copy, shared with the PDF


def utc_text(acq_utc):
    """Stored "2023-06-09T08:15:00Z" -> "2023-06-09 08:15 UTC" (UTC stays the main time)."""
    return acq_utc.replace("T", " ").replace(":00Z", " UTC")


def kz_time(acq_utc):
    """Kazakhstan local time, UTC+5: "13:15", with the date when it differs from the UTC date."""
    t = datetime.fromisoformat(acq_utc.replace("Z", "+00:00"))
    loc = t + timedelta(hours=5)
    return loc.strftime("%H:%M" if loc.date() == t.date() else "%Y-%m-%d %H:%M")


@functools.lru_cache(maxsize=1)
def _rules():
    return {r["id"]: r for r in json.loads(tools.knowledge_path().read_text(encoding="utf-8"))["rules"]}


def rule_title(rule_id):
    """Knowledge-base rule id -> its Russian title (the id itself if the rule is unknown)."""
    r = _rules().get(rule_id)
    return r["title"] if r else rule_id
R_KM, C50 = 6371.0088, math.cos(math.radians(50))   # same sphere CEA as the 10 km grid
def qss(pt=9):
    return f"""
QWidget {{ background: {PANEL}; color: {TEXT}; font-family: "Segoe UI Variable", "Segoe UI"; font-size: {pt}pt; }}
QMainWindow, QGraphicsView {{ background: {BG}; border: none; }}
QTableWidget {{ background: {BG}; gridline-color: {LINE}; border: none; font-family: "IBM Plex Mono", Consolas; }}
QHeaderView::section {{ background: {PANEL}; color: {TEXT2}; border: none; border-bottom: 1px solid {LINE};
  padding: 2px 6px; font-size: 8pt; text-transform: uppercase; }}
QListWidget {{ background: {BG}; border: 1px solid {LINE}; }}
QListWidget::item:selected {{ background: {LINE}; color: {TEXT}; border-left: 2px solid {FOCUS}; }}
QLineEdit {{ background: {BG}; border: 1px solid {LINE}; padding: 3px 6px; }}
QTableWidget::item:selected {{ background: {LINE}; color: {TEXT}; border: 1px solid {FOCUS}; }}
QDockWidget::title {{ background: {PANEL}; color: {TEXT2}; padding: 4px 8px; border-bottom: 1px solid {LINE}; }}
QComboBox, QTextBrowser {{ background: {BG}; border: 1px solid {LINE}; border-radius: 2px; padding: 2px 4px; }}
QTabBar::tab {{ background: {PANEL}; color: {TEXT2}; padding: 4px 10px; border-bottom: 1px solid {LINE}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 1px solid {FOCUS}; }}
QStatusBar {{ background: {PANEL}; color: {TEXT2}; border-top: 1px solid {LINE}; font-family: "IBM Plex Mono", Consolas; }}
QCheckBox::indicator {{ width: {round(pt * 1.45)}px; height: {round(pt * 1.45)}px; }}
QCheckBox::indicator:checked {{ background: {TEXT}; border: 1px solid {TEXT}; }}
QCheckBox::indicator:unchecked {{ background: {BG}; border: 1px solid {TEXT2}; }}
"""


def project(lon, lat):
    """lon/lat -> scene km (y down)."""
    return R_KM * C50 * math.radians(lon), -R_KM * math.sin(math.radians(lat)) / C50


def unproject(x, y):
    return math.degrees(x / (R_KM * C50)), math.degrees(math.asin(max(-1, min(1, -y * C50 / R_KM))))


class FilterBus(QObject):
    """Single source of truth (T3): every view listens to `changed`."""
    changed = Signal(object)

    def __init__(self, fs):
        super().__init__()
        self.fs = fs

    def set(self, fs):
        if fs != self.fs:
            self.fs = fs
            self.changed.emit(fs)


class _NoWheelCombo(QComboBox):
    """The wheel over the mode switch zooms the map (the parent) instead of changing the mode."""
    def wheelEvent(self, e):
        e.ignore()


class MapView(QGraphicsView):
    detection_clicked = Signal(str)
    cursor_moved = Signal(str)
    ask_cell = Signal(int, int)

    def __init__(self, conn):
        super().__init__()
        self.conn = conn
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setMouseTracking(True)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.points = []
        self.cells = []
        self.overlay_pt = 8                  # legend, graticule, scale, crosshair, region names; F5 sets 11
        self.out_of_view = 0                 # shown points outside the view, counted by paintEvent for the legend
        self.footprint, self._fp = [], None
        self.mouse = None                    # viewport position of the cursor for the crosshair readout
        # The rendered map is cached as a pixmap; a mouse move only blits it and draws the crosshair (20k points:
        # 85 ms per full render, ~1 ms per crosshair frame). The cache is rebuilt on pan/zoom/resize or scene change.
        # ponytail: pan and zoom still re-render everything (~85 ms at 20k); tile the cache if that must hit 55 fps.
        # Memory: one viewport-sized pixmap (4 B per device pixel: ~33 MB at 4K, ~133 MB at 4K with 200 % scaling).
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        # every content change (points, ML cells, frame, curtain) drops the cache directly; scene.changed is not
        # used, so the curtain's own show/hide while rendering its halves cannot trigger a re-render loop
        self._cache, self._cache_key, self._caching = None, None, False
        self.curtain = None                      # divider position as a share of the width, None = off
        self._dragging_curtain = self._split_cursor = False
        self.frame = []
        self.mode, self.grid, self.grid_counts = "points", [], None
        self.auto = True                         # the mode follows the scale until the user picks one by hand
        # display mode, top-left corner of the map (strategy, "Углы карты"); styled by the app stylesheet
        self.mode_box = _NoWheelCombo(self)
        for key, label in MAP_MODES:
            self.mode_box.addItem(label, key)
        # the auto item's text names the mode; width fits its longest form, so zooming never makes the box jump
        self.mode_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.mode_box.setMinimumContentsLength(max(len(f"Авто: {label}") for _, label in MAP_MODES))
        self.mode_box.setToolTip("Режим карты: каждая точка, ячейки сетки 10 км или крупные клетки 50 км (5 × 5 "
                                 "ячеек). В ячейке — полоса на каждый спутник; жирная рамка — ячейку видел только один.\n"
                                 "Авто — режим по масштабу: при отдалении точки → ячейки 10 км → 50 км. "
                                 "Выбор вручную закрепляет режим")
        self.mode_box.setFocusPolicy(Qt.NoFocus)
        self.mode_box.move(48, 22)
        self.mode_box.currentIndexChanged.connect(lambda _: self.set_mode(self.mode_box.currentData()))
        self._apply_mode("points")               # names the mode in the auto item
        self._draw_frame()

    def _draw_frame(self):
        """Graticule and pilot areas in the current theme colours; called again after a theme switch."""
        self._cache = None
        for it in self.frame:
            self.scene().removeItem(it)
        pen = QPen(QColor(LINE), 0)
        lines = [(project(lon, 46), project(lon, 56)) for lon in range(60, 90, 2)]     # graticule, 2° steps
        lines += [(project(60, lat), project(88, lat)) for lat in range(46, 57, 2)]
        self.frame = [self.scene().addLine(a[0], a[1], b[0], b[1], pen) for a, b in lines]
        # oblast borders (OSM, display only: the pilot regions stay the contract rectangles below)
        borders = json.loads((data_dir() / "boundaries/kz_oblasts.json").read_text(encoding="utf-8"))
        path = QPainterPath()
        for ln in borders["lines"]:
            path.moveTo(*project(*ln[0]))
            for lon, lat in ln[1:]:
                path.lineTo(*project(lon, lat))
        item = self.scene().addPath(path, QPen(QColor(TEXT2), 0))
        item.setOpacity(0.5)
        self.frame.append(item)
        for o in borders["oblasts"]:
            label = QGraphicsSimpleTextItem(o["name"].replace(" область", ""))
            label.setBrush(QColor(TEXT2))
            label.setOpacity(0.7)
            label.setFont(QFont("Segoe UI Variable", self.overlay_pt - 1))
            label.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            label.setPos(*project(*o["label"]))
            self.scene().addItem(label)
            self.frame.append(label)
        contract = json.loads((data_dir() / "pilot_v1/completion/pilot_contract.json").read_text(encoding="utf-8"))
        for name, (w, s, e, n) in contract["geography"]["areas"].items():
            poly = QPolygonF([QPointF(*project(lon, lat)) for lon, lat in ((w, s), (e, s), (e, n), (w, n))])
            item = self.scene().addPolygon(poly, QPen(QColor(TEXT2), 0, Qt.DashLine))
            label = QGraphicsSimpleTextItem(FILTER_RU.get(name, name).upper(), item)
            label.setBrush(QColor(TEXT2))
            label.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            label.setPos(*project(w, n))
            self.frame.append(item)

    def show_detections(self, fs, highlight=None, keep_footprint=False):
        self._cache = None
        for it in self.points + self.footprint:
            self.scene().removeItem(it)
        self.points, self.footprint = [], []
        if not keep_footprint:                   # a theme or mode switch keeps the selected point's footprint
            self._fp = None
        self.fs, self.highlight = fs, highlight  # kept so a theme or mode switch can repaint without losing the selection
        where, params = tools._where(fs, *tools._clamp(fs), "acq_date", "region_id")
        rows = self.conn.execute(f"SELECT det_id, platform, lon, lat, frp, acq_date, acq_utc, daynight, region_id, "
                                 f"cell_i, cell_j, type "
                                 f"FROM detection WHERE {where} ORDER BY frp", params).fetchall()
        for r in rows:
            shape, color = PLATFORM_STYLE[r["platform"]]
            size = max(4.0, min(12.0, 3 + math.sqrt(r["frp"] or 0)))   # FRP by size, not colour
            rect = QRectF(-size / 2, -size / 2, size, size)
            item = QGraphicsRectItem(rect) if shape == "square" else QGraphicsEllipseItem(rect)
            on = highlight is None or self._lit(r)
            if shape == "ring":
                item.setPen(QPen(QColor(color), 1.6))
                item.setBrush(Qt.NoBrush)
            else:
                item.setPen(QPen(QColor(BG), 0.6))
                item.setBrush(QColor(color))
            item.setOpacity(1.0 if on else 0.18)
            item.setZValue(0 if r["platform"] == "Aqua" else 0.1)   # VIIRS over Aqua: big Aqua squares hid 375 m points
            item.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            item.setPos(*project(r["lon"], r["lat"]))
            item.setData(0, r["det_id"])
            item.setData(1, r["platform"])
            frp = "—" if r["frp"] is None else f"{r['frp']} МВт"
            then = ", тогда было UTC+6" if r["acq_date"] < "2024-03-01" else ""   # Kazakhstan: UTC+5 since 01.03.2024
            item.setToolTip(f"{r['platform']} · {utc_text(r['acq_utc'])} ({kz_time(r['acq_utc'])} по UTC+5{then}), "
                            f"{FILTER_RU[r['daynight']].lower()} · "
                            f"мощность (FRP) {frp}"
                            + (f" · {note}" if (note := static_note(r["type"], r["lat"], r["lon"])) else "")
                            + " · клик — подробно")
            self.scene().addItem(item)
            self.points.append(item)
        self._show_grid(rows)
        if self._fp:
            self.show_footprint(*self._fp)
        return len(rows)

    def show_footprint(self, lon, lat, scan_km, track_km, platform, heading=None):
        """Pixel footprint ("паспорт пикселя") of the selected point at ground size: track km along the ground
        track (heading, degrees clockwise from north), scan km across it; heading None = scan east-west. Scene km
        per ground km at this latitude: x × C50/cos(lat), y × cos(lat)/C50 (sphere CEA, scene y points south).
        Selection colour; cleared with the next point set."""
        for it in self.footprint:
            self.scene().removeItem(it)
        self._fp = (lon, lat, scan_km, track_km, platform, heading)
        x, y = project(lon, lat)
        k = math.cos(math.radians(lat)) / C50
        a = math.radians(heading or 0.0)
        along, across = (math.sin(a), math.cos(a)), (math.cos(a), -math.sin(a))     # (east, north) unit vectors
        corners = [(sa * track_km / 2 * along[0] + sc * scan_km / 2 * across[0],
                    sa * track_km / 2 * along[1] + sc * scan_km / 2 * across[1])
                   for sa, sc in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
        item = QGraphicsPolygonItem(QPolygonF([QPointF(x + e / k, y - n * k) for e, n in corners]))
        pen = QPen(QColor(FOCUS), 1.5)
        pen.setCosmetic(True)
        item.setPen(pen)
        item.setData(1, platform)                # the curtain shows it on its satellite's side only
        item.setZValue(1)
        self.scene().addItem(item)
        self.footprint = [item]
        self._cache = None
        self.viewport().update()

    def _lit(self, r):
        """Is a detection part of the highlight: a calendar row key (date, D/N, region, platform) or
        ("pass", platform, first UTC, last UTC) of an observed pass (times as stored, to the minute)."""
        h = self.highlight
        if h[0] == "pass":
            return r["platform"] == h[1] and h[2] <= r["acq_utc"] <= h[3]
        return (r["acq_date"], r["daynight"], r["region_id"], r["platform"]) == h

    def set_mode(self, mode):
        """Points, 10 km cells or 50 km cells, pinned until "auto" is picked again; "auto" follows the scale.
        The points, the filter and the counts stay the same."""
        if mode not in dict(MAP_MODES):
            raise ValueError(mode)
        if self.mode_box.currentData() != mode:
            self.mode_box.setCurrentIndex(self.mode_box.findData(mode))     # its signal calls back with the mode
            return
        self.auto = mode == "auto"
        self._apply_mode(self.auto_mode() if self.auto else mode)

    def auto_mode(self):
        """Mode for the current scale: px per 10 km cell (scene units are km; no latitude term, so a pan never
        flips the mode)."""
        px = 10 * self.transform().m11()
        return "points" if px >= AUTO_CELL_PX[0] else "cells" if px >= AUTO_CELL_PX[1] else "coarse"

    def _apply_mode(self, mode):
        self.mode_box.setItemText(self.mode_box.findData("auto"),
                                  f"Авто: {dict(MAP_MODES)[mode].lower()}" if self.auto else dict(MAP_MODES)["auto"])
        self.mode = mode
        if hasattr(self, "fs"):
            self.show_detections(self.fs, self.highlight, keep_footprint=True)
        self.viewport().update()

    def _scale_changed(self):
        if self.auto and self.auto_mode() != self.mode:
            self._apply_mode(self.auto_mode())

    def _show_grid(self, rows):
        """Cell modes: every cell with detections, one strip per satellite with detections in the filter (legend
        colours, order Aqua | S-NPP | NOAA-20); a bold frame marks a cell seen by only one satellite. Uses the
        stored cell_i / cell_j; scene km of cell (i, j): x 10·i … 10·(i+1), y −10·(j+1) … −10·j. Points stay
        in the scene, hidden. Satellites are never added together: each strip is one satellite's own cells."""
        for it in self.grid:
            self.scene().removeItem(it)
        self.grid, self.grid_counts = [], None
        for it in self.points:
            it.setVisible(self.mode == "points")
        if self.mode == "points":
            return
        n = 5 if self.mode == "coarse" else 1
        seen, keys, picked = {}, {}, set()
        for r in rows:
            c = (r["cell_i"] // n, r["cell_j"] // n)
            by = seen.setdefault(c, {})
            by[r["platform"]] = by.get(r["platform"], 0) + 1
            keys.setdefault(c, set()).add((r["acq_date"], r["daynight"], r["region_id"]))
            if self.highlight is not None and self._lit(r):
                picked.add(c)                    # cells of the selected calendar row or pass
        # "not seen by the other satellite" only where its calendar row has records: an empty row is unknown
        where, params = tools._where(self.fs, *tools._clamp(self.fs), "obs_date", "region_id")
        has_records = {tuple(r) for r in self.conn.execute(
            f"SELECT obs_date, daynight, region_id, platform FROM observation_row "
            f"WHERE {where} AND n_detections IS NOT NULL", params)}
        plats = [p for p in PLATFORM_STYLE if any(p in by for by in seen.values())]

        def unknown(c, by):                      # satellites with no records at some date / time of this cell
            return [q for q in plats if q not in by and any((*k, q) not in has_records for k in keys[c])]
        size = 10 * n
        w = size / max(1, len(plats))
        only_n = dict.fromkeys(plats, 0)
        for (i, j), by in seen.items():
            x, y = i * size, -(j + 1) * size
            for k, p in enumerate(plats):
                if p in by:
                    strip = QGraphicsRectItem(x + k * w, y, w, size)
                    strip.setPen(Qt.NoPen)
                    strip.setBrush(QColor(PLATFORM_STYLE[p][1]))
                    strip.setData(1, p)              # the curtain hides it on the other satellite's side
                    strip.setZValue(-0.6)
                    self.scene().addItem(strip)
                    self.grid.append(strip)
            unk = unknown((i, j), by)
            only = len(by) == 1 and len(plats) > 1 and not unk
            if only:
                only_n[next(iter(by))] += 1
            frame = QGraphicsRectItem(x, y, size, size)
            sel = (i, j) in picked                   # selection: signal yellow
            pen = QPen(QColor(FOCUS if sel else TEXT if only else TEXT2), 2 if sel or only else 1)
            pen.setCosmetic(True)
            frame.setPen(pen)
            frame.setZValue(-0.4 if sel else -0.5)
            frame.setData(2, "only" if only else None)
            where = (f"ячейка 10 км i {i} j {j}" if n == 1 else
                     f"клетка 50 км: ячейки i {i * n}–{i * n + n - 1}, j {j * n}–{j * n + n - 1}")
            frame.setToolTip(where + "".join(f"\n{p}: обнаружений {by[p]}" for p in plats if p in by)
                             + "".join(f"\n{q}: в эти даты записей нет — наблюдаемость неизвестна" for q in unk)
                             + (f"\nтолько у {next(iter(by))}" if only else ""))
            self.scene().addItem(frame)
            self.grid.append(frame)
        self.grid_counts = {"size_km": size, "cells": {p: sum(p in by for by in seen.values()) for p in plats},
                            "only": only_n}

    def show_ml(self, rows):
        """Experimental ML layer: 10 km cells with a model estimate. Yellow = above the norm (coverage unknown),
        dashed = source_sensitive. Drawn under the points; never a fill, so empty cells stay empty."""
        self._cache = None
        for it in self.cells:
            self.scene().removeItem(it)
        self.cells = []
        by_cell = {}
        for r in rows:
            by_cell.setdefault((r["cell_i"], r["cell_j"]), []).append(r)
        k = 10 / R_KM
        for (i, j), rs in by_cell.items():
            lon0, lon1 = (math.degrees(x * k / C50) for x in (i, i + 1))
            lat0, lat1 = (math.degrees(math.asin(max(-1.0, min(1.0, y * k * C50)))) for y in (j, j + 1))
            poly = QPolygonF([QPointF(*project(lo, la)) for lo, la in
                              ((lon0, lat0), (lon1, lat0), (lon1, lat1), (lon0, lat1))])
            above = any(r["above_norm"] for r in rs)
            pen = QPen(QColor(FOCUS if above else TEXT2), 2 if above else 1)
            pen.setCosmetic(True)
            if any(r["source_sensitive"] for r in rs):
                pen.setStyle(Qt.DashLine)
            item = QGraphicsPolygonItem(poly)
            item.setPen(pen)
            item.setZValue(-0.45)                # no fill: under the points, over the cell-mode strips and frames
            item.setToolTip("Эксперимент ML, ячейка 10 км i {} j {}\n".format(i, j) + "\n".join(
                f"неделя {r['iso_week']} · {r['platform']} · {FILTER_RU[r['daynight']].lower()}: наблюдено {r['observed']}, "
                f"ожидаемо {r['expected']:g} (5–95%: {r['p_lower']:g}–{r['p_upper']:g})"
                + (" · выше нормы" if r["above_norm"] else "") for r in rs))
            self.scene().addItem(item)
            self.cells.append(item)
        return len(self.cells)

    def fit(self):
        """Fit to the current points (they ignore transformations, so use their positions)."""
        if not self.points:
            self.fitInView(self.scene().itemsBoundingRect(), Qt.KeepAspectRatio)
            self._scale_changed()
            return
        xs, ys = sorted(p.pos().x() for p in self.points), sorted(p.pos().y() for p in self.points)
        cut = len(xs) // 100 if len(xs) >= 200 else 0     # 1 % each side: strays out, the fire fills the view
        x0, x1, y0, y1 = xs[cut], xs[-1 - cut], ys[cut], ys[-1 - cut]
        pad = max(5.0, 0.12 * max(x1 - x0, y1 - y0))      # scene units are km: a 12 % frame, at least 5 km
        r = QRectF(x0, y0, x1 - x0, y1 - y0).adjusted(-pad, -pad, pad, pad)
        self.fitInView(r, Qt.KeepAspectRatio)
        self._scale_changed()

    def wheelEvent(self, e):
        f = 1.25 if e.angleDelta().y() > 0 else 0.8
        self.scale(f, f)
        self._scale_changed()
        if self.mouse is not None:           # keep the 1:N readout in the status bar current after zooming
            self.cursor_moved.emit(self.readout_text(self.mouse))

    def readout_text(self, pos):
        lat, lon, i, j = self.readout(pos)
        return (f"курсор {lat:.4f} N {lon:.4f} E · ячейка сетки 10 км: i {i} j {j} · "
                f"масштаб 1:{self.scale_denominator():,}".replace(",", " "))

    def readout(self, pos):
        p = self.mapToScene(pos)
        lon, lat = unproject(p.x(), p.y())
        i = math.floor(R_KM * C50 * math.radians(lon) / 10)
        j = math.floor(R_KM * math.sin(math.radians(lat)) / C50 / 10)
        return lat, lon, i, j

    def set_curtain(self, on):
        """Satellite curtain: Aqua (MODIS) left of the divider, VIIRS (S-NPP, NOAA-20) right, same scale and centre."""
        self.curtain = None
        if on:                                   # the divider starts through the middle of the points (the fire),
            xs = sorted(self.mapFromScene(p.pos()).x() for p in self.points)   # not an empty half of the map
            mid = xs[len(xs) // 2] / max(1, self.viewport().width()) if xs else 0.5
            self.curtain = max(0.1, min(0.9, mid))
        self._cache = None
        if self._split_cursor:
            self.viewport().setCursor(Qt.OpenHandCursor)
            self._split_cursor = False
        self.viewport().update()

    def viewportEvent(self, e):
        """With the curtain on, a tooltip describes only a point drawn on the hovered side."""
        if e.type() == QEvent.ToolTip and self.curtain is not None:
            x = e.pos().x()
            item = next((i for i in self.items(e.pos()) if i.toolTip() and self._shown_here(i, x)), None)
            if item is not None:
                QToolTip.showText(e.globalPos(), item.toolTip(), self.viewport())
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(e)

    def _render_pixmap(self, hide=()):
        vp = self.viewport()
        dpr = vp.devicePixelRatioF()
        pm = QPixmap(round(vp.width() * dpr), round(vp.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(BG))
        # only items shown now: points hidden by a cell mode must stay hidden after this render
        hidden = [it for it in self.points + self.grid + self.footprint if it.data(1) in hide and it.isVisible()]
        for it in hidden:
            it.setVisible(False)
        p = QPainter(pm)
        p.setRenderHints(self.renderHints())
        self._caching = True                     # drawForeground leaves the crosshair out of the cache
        try:
            self.render(p, QRectF(vp.rect()), vp.rect())
        finally:
            self._caching = False
            p.end()
            for it in hidden:
                it.setVisible(True)
        return pm

    def paintEvent(self, e):
        vp = self.viewport()
        if vp.width() <= 0 or vp.height() <= 0:     # collapsed or minimised: nothing to draw
            return
        key = (self.transform(), self.mapToScene(0, 0), vp.size(), vp.devicePixelRatioF(),
               BG, PANEL, LINE, TEXT, TEXT2, FOCUS, self.curtain is not None, self.overlay_pt)
        if self._cache is None or key != self._cache_key:
            self._cache = None                   # free the old pixmaps before building new ones
            # counted once, before a curtain render hides one side's points: both halves of the legend agree
            view = self.mapToScene(vp.rect()).boundingRect()
            self.out_of_view = sum(1 for p in self.points if p.isVisible() and not view.contains(p.pos()))
            if self.curtain is None:
                self._cache = {"all": self._render_pixmap()}
            else:
                self._cache = {"aqua": self._render_pixmap(hide=("S-NPP", "NOAA-20")),
                               "viirs": self._render_pixmap(hide=("Aqua",))}
            self._cache_key = key
        p = QPainter(vp)
        p.setRenderHints(self.renderHints())
        if self.curtain is None:
            p.drawPixmap(0, 0, self._cache["all"])
        else:
            dpr = vp.devicePixelRatioF()
            full = self._cache["aqua"].width()
            cxd = round(full * self.curtain)     # split on a whole device pixel: no seam at 125 / 150 %
            cx = cxd / dpr
            for name, x0, x1 in (("aqua", 0, cxd), ("viirs", cxd, full)):
                p.drawPixmap(QRectF(x0 / dpr, 0, (x1 - x0) / dpr, vp.height()), self._cache[name],
                             QRectF(x0, 0, x1 - x0, self._cache[name].height()))
            p.setPen(QPen(QColor(TEXT), 2))
            p.drawLine(QPointF(cx, 0), QPointF(cx, vp.height()))
            k = self.overlay_pt / 8
            p.setFont(QFont("Segoe UI Variable", self.overlay_pt))
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(cx - 158 * k, 20, 150 * k, 16 * k), Qt.AlignRight | Qt.AlignVCenter, "Aqua (MODIS) ◀")
            p.drawText(QRectF(cx + 8, 20, 170 * k, 16 * k), Qt.AlignLeft | Qt.AlignVCenter, "▶ VIIRS (S-NPP, NOAA-20)")
        if self.mouse is not None:
            self._draw_cross(p)
        p.end()

    def _near_divider(self, e):
        return self.curtain is not None and abs(e.position().x() - self.viewport().width() * self.curtain) <= 6

    def mouseReleaseEvent(self, e):
        if self._dragging_curtain:
            self._dragging_curtain = False
            return
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        self.mouse = e.position().toPoint()
        self.cursor_moved.emit(self.readout_text(self.mouse))
        if self._dragging_curtain and not (e.buttons() & Qt.LeftButton):
            self._dragging_curtain = False       # the release was lost (focus change): stop following the mouse
        if self._dragging_curtain:
            self.curtain = max(0.02, min(0.98, e.position().x() / max(1, self.viewport().width())))
            self.viewport().update()
            return
        near = self._near_divider(e) and not (e.buttons() & Qt.LeftButton)
        if near != self._split_cursor:           # touch the cursor only on change: panning keeps its closed hand
            self.viewport().setCursor(Qt.SplitHCursor if near else Qt.OpenHandCursor)
            self._split_cursor = near
        self.viewport().update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self.mouse = None
        self.viewport().update()
        super().leaveEvent(e)

    def km_per_px(self):
        """Ground km per screen pixel at the latitude of the view centre: scene x is R·cos50·λ, so east-west
        ground distance is scene distance × cos(lat)/cos50 (−13 % at 56°N, +8 % at 46°N without this)."""
        c = self.mapToScene(self.viewport().rect().center())
        lat = unproject(c.x(), c.y())[1]
        return math.cos(math.radians(lat)) / C50 / max(self.transform().m11(), 1e-9)

    def scale_denominator(self):
        """Map scale at 96 dpi: 1 px = 0.2646 mm."""
        return int(round(self.km_per_px() * 1e6 / 0.2646, -3)) or 1

    def drawForeground(self, painter, rect):
        """Instrument overlays in screen space: graticule labels, scale bar, crosshair with readout."""
        painter.save()
        painter.resetTransform()
        vw, vh = self.viewport().width(), self.viewport().height()
        k = self.overlay_pt / 8                  # F5: every overlay grows with its font
        mono = QFont(fonts.load(), self.overlay_pt)
        ui = QFont("Segoe UI Variable", self.overlay_pt)
        painter.setFont(mono)
        painter.setPen(QColor(TEXT2))
        for lon in range(60, 90, 2):
            x = self.mapFromScene(QPointF(*project(lon, 50))).x()
            if 30 < x < vw - 30:
                painter.drawText(QRectF(x - 20 * k, 2, 40 * k, 14 * k), Qt.AlignCenter, f"{lon}°E")
        for lat in range(46, 57, 2):
            y = self.mapFromScene(QPointF(*project(70, lat))).y()
            if 20 * k < y < vh - 56 * k:         # keep clear of the legend row
                painter.drawText(QRectF(2, y - 7 * k, 40 * k, 14 * k), Qt.AlignLeft | Qt.AlignVCenter, f"{lat}°N")
        kpp = self.km_per_px()
        steps = (1000, 500, 200, 100, 50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1)
        km = next((s for s in steps if s / kpp <= 140 * k), steps[-1])
        bar = km / kpp
        note = "точка = срабатывание спутника · размер = мощность"
        g = self.grid_counts
        if g and not g["cells"]:
            note = "обнаружений в фильтре нет"
        elif g:                                  # cell mode: each satellite's own cell count, never a sum
            only = [f"{p} {k}" for p, k in g["only"].items() if k]
            note = (f"ячеек {g['size_km']} км с обнаружениями: " + ", ".join(f"{p} {k}" for p, k in g["cells"].items())
                    + (" · только у одного спутника (жирная рамка): " + ", ".join(only) if only else ""))
        elif self.out_of_view:                   # fit() leaves strays out of view: say so, never hide them silently
            note += f" · вне вида: {self.out_of_view} (колесо мыши — отдалить)"
        if self.cells:                           # the ML layer is on: say what its frames mean
            note += " · ML: жёлтая рамка — выше нормы, пунктир — вывод зависит от спутника"
        painter.setFont(ui)
        fm = painter.fontMetrics()
        legend_w = (sum(fm.horizontalAdvance(FILTER_RU[p]) + 28 * k for p in PLATFORM_STYLE)
                    + fm.horizontalAdvance(note))
        backdrop = QColor(BG)                    # legend and scale stay readable over filled cells
        backdrop.setAlpha(224)
        painter.fillRect(QRectF(6, vh - 50 * k, max(legend_w, bar + 80 * k) + 20, 44 * k), backdrop)
        painter.setFont(mono)
        y = vh - 18 * k
        painter.setPen(QPen(QColor(TEXT), 2))
        painter.drawLine(QPointF(12, y), QPointF(12 + bar, y))
        for x in (12, 12 + bar / 2, 12 + bar):
            painter.drawLine(QPointF(x, y - 4 * k), QPointF(x, y))
        painter.setPen(QColor(TEXT))
        painter.drawText(QRectF(18 + bar, y - 9 * k, 90 * k, 14 * k), Qt.AlignLeft | Qt.AlignVCenter, f"{km:g} км")
        x, ly = 12.0, vh - 40.0 * k                  # legend: the same marks as on the map
        painter.setFont(ui)
        for plat, (shape, color) in PLATFORM_STYLE.items():
            mark = QRectF(x, ly - 4 * k, 8 * k, 8 * k)
            if g:
                shape = "square"                 # cell mode: the strips are filled squares
            if shape == "ring":
                painter.setPen(QPen(QColor(color), 1.6))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(mark)
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(color))
                painter.drawRect(mark) if shape == "square" else painter.drawEllipse(mark)
            painter.setPen(QColor(TEXT2))
            painter.setBrush(Qt.NoBrush)
            label = FILTER_RU[plat]
            tw = painter.fontMetrics().horizontalAdvance(label)
            painter.drawText(QRectF(x + 12 * k, ly - 8 * k, tw + 4, 16 * k), Qt.AlignLeft | Qt.AlignVCenter, label)
            x += tw + 28 * k
        painter.drawText(QRectF(x, ly - 8 * k, painter.fontMetrics().horizontalAdvance(note) + 8, 16 * k),
                         Qt.AlignLeft | Qt.AlignVCenter, note)
        painter.setFont(mono)
        painter.setPen(QColor(TEXT2))                # ODbL attribution for the oblast borders
        painter.drawText(QRectF(vw - 230 * k, vh - 18 * k, 222 * k, 14 * k), Qt.AlignRight | Qt.AlignVCenter,
                         "границы: © OpenStreetMap")
        if self.mouse is not None and not self._caching:
            self._draw_cross(painter)
        painter.restore()

    def _draw_cross(self, painter):
        """Crosshair with lat/lon and grid cell, in viewport pixels (drawn over the cached map)."""
        vw, vh = self.viewport().width(), self.viewport().height()
        painter.save()
        painter.resetTransform()
        k = self.overlay_pt / 8
        painter.setFont(QFont(fonts.load(), self.overlay_pt))
        mx, my = self.mouse.x(), self.mouse.y()
        pen = QPen(QColor(TEXT2), 0)
        pen.setStyle(Qt.DotLine)
        painter.setPen(pen)
        painter.drawLine(QPointF(0, my), QPointF(vw, my))
        painter.drawLine(QPointF(mx, 0), QPointF(mx, vh))
        lat, lon, i, j = self.readout(self.mouse)
        text = f"{lat:.4f} N  {lon:.4f} E\nячейка i {i}  j {j}"
        box = QRectF(mx + 12, my + 12, 150 * k, 30 * k)
        if box.right() > vw:
            box.moveRight(mx - 12)
        if box.bottom() > vh:
            box.moveBottom(my - 12)
        fill = QColor(BG)
        fill.setAlpha(224)
        painter.fillRect(box, fill)
        painter.setPen(QColor(TEXT))
        painter.drawText(box.adjusted(4, 1, -2, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.restore()

    def copy_coords(self, pos):
        """Ctrl+C over the map: decimal degrees and the 10 km cell under the cursor to the clipboard."""
        lat, lon, i, j = self.readout(pos)
        text = f"{lat:.5f}, {lon:.5f} (ячейка 10 км: i {i}, j {j})"
        QGuiApplication.clipboard().setText(text)
        return text

    def contextMenuEvent(self, e):
        lat, lon, i, j = self.readout(e.pos())
        menu = QMenu(self)
        menu.addAction("Копировать координаты", lambda: QGuiApplication.clipboard().setText(f"{lat:.5f}, {lon:.5f}"))
        menu.addAction(f"Копировать ячейку i {i} j {j}", lambda: QGuiApplication.clipboard().setText(f"{i},{j}"))
        menu.addAction("Спросить аналитика об этой ячейке", lambda: self.ask_cell.emit(i, j))
        menu.exec(e.globalPos())

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._near_divider(e):
            self._dragging_curtain = True        # the divider moves; the map does not pan
            return
        x = e.position().x()                     # topmost point drawn on this side (Aqua and VIIRS often overlap)
        item = next((i for i in self.items(e.position().toPoint()) if i.data(0) and self._shown_here(i, x)), None)
        if item is not None:
            self.detection_clicked.emit(item.data(0))
        super().mousePressEvent(e)

    def _shown_here(self, item, x):
        """With the curtain on, a point is clickable only on the side where its satellite is drawn."""
        if self.curtain is None or item.data(1) is None:     # cell frames and ML cells: both sides
            return True
        left = x < self.viewport().width() * self.curtain
        return (item.data(1) == "Aqua") == left


class Calendar(QTableWidget):
    COLUMNS = ["дата UTC", "день/ночь", "область", "спутник", "обнаружений", "ячеек 10 км", "состояние"]
    row_selected = Signal(object)

    def __init__(self, conn):
        super().__init__(0, len(self.COLUMNS))
        self.conn = conn
        self.setHorizontalHeaderLabels(self.COLUMNS)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(24)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)   # sized in _fit_columns
        self.horizontalHeader().setStretchLastSection(True)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.rows = []
        self.itemSelectionChanged.connect(self._selected)

    def show_rows(self, fs):
        self.blockSignals(True)
        self.clearSelection()
        self.blockSignals(False)
        out = tools.get_coverage(self.conn, fs) if fs.bbox is None else {"rows": [], "truncated": False}
        self.rows, self.truncated = out["rows"], out["truncated"]
        self.events = {e["event_id"]: e for e in self.conn.execute("SELECT * FROM source_event")}
        if not self.rows:   # explicit placeholder, never a silent empty table
            self.setRowCount(1)
            msg = ("в фильтре нет строк календаря: платформа, тип данных или комбинация не входит в окно пилота — "
                   "записей нет, наблюдаемость неизвестна")
            for c, v in enumerate(["—"] * 6 + [msg]):
                it = QTableWidgetItem(v)
                it.setBackground(QBrush(QColor(LINE), Qt.BDiagPattern))
                it.setForeground(QColor(TEXT2))
                self.setItem(0, c, it)
            self._fit_columns()
            return 0
        self.setRowCount(len(self.rows))
        for n, r in enumerate(self.rows):
            empty = r["positive_count"] is None
            stop = bool(r["availability_event_ids"])
            if empty:
                state = "нет записей — наблюдаемость неизвестна"
            else:
                state = "есть записи"
            for when in self.stop_times(r):
                state += f" · доставка остановлена {when}"
            if r["partial_snapshot_source_refs"]:
                state += " · день в снимке неполный"
            values = [r["date_utc"], FILTER_RU[r["daynight"]].lower(), FILTER_RU.get(r["region_id"], r["region_id"]),
                      r["platform"],
                      "нет записей" if empty else str(r["positive_count"]),
                      "—" if empty else str(r["positive_cells"]), state]
            for c, v in enumerate(values):
                it = QTableWidgetItem(v)
                if c in (4, 5):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if empty or stop:  # signature hatching: grey = no records, red = delivery stopped
                    it.setBackground(QBrush(QColor(STOP if stop else LINE), Qt.BDiagPattern))
                if empty:
                    it.setForeground(QColor(TEXT2))
                    it.setToolTip("Пустая строка: в снимке нет записей. Это не ноль и не «пожаров не было».")
                self.setItem(n, c, it)
        self._fit_columns()
        return len(self.rows)

    def stop_times(self, row):
        """Delivery-stop start times of a row's availability events, as shown to people."""
        out = []
        for ev_id in row["availability_event_ids"]:
            ev = self.events.get(ev_id)
            out.append(ev["starts_utc"].replace("T", " ").replace(":00Z", " UTC") if ev else ev_id)
        return out

    def _fit_columns(self):
        """Content width plus room for the selection frame: a selected date is never cut to "2023-06-…"."""
        self.resizeColumnsToContents()
        for c in range(self.columnCount() - 1):
            self.setColumnWidth(c, self.columnWidth(c) + 10)

    def _selected(self):
        sel = self.selectionModel().selectedRows()
        if sel and self.rows:
            self.row_selected.emit(self.rows[sel[0].row()])

    ask_row = Signal(str)

    def contextMenuEvent(self, e):
        n = self.rowAt(e.pos().y())
        if not self.rows or n < 0 or n >= len(self.rows):
            return
        rid = self.rows[n]["row_id"]
        menu = QMenu(self)
        menu.addAction("Копировать id строки", lambda: QGuiApplication.clipboard().setText(rid))
        menu.addAction("Спросить аналитика об этой строке", lambda: self.ask_row.emit(rid))
        menu.exec(e.globalPos())


def pass_in_regions(ps, regions):
    """Did the pass record detections in a chosen pilot area (None = all areas)? Only these are stepped to."""
    return any(getattr(ps, f"n_{r}", 0) for r in (regions or ("east", "north")))


def pass_text(ps, sep=" · "):
    """One observed pass in words, stored values only."""
    return sep.join(filter(None, (
        "наблюдённый пролёт: спутник что-то зафиксировал",
        f"{ps.platform} {ps.start:%Y-%m-%d %H:%M}–{ps.end:%H:%M} UTC "
        f"({ps.start + timedelta(hours=5):%H:%M}–{ps.end + timedelta(hours=5):%H:%M} по UTC+5"
        + (", тогда было UTC+6" if f"{ps.start:%Y-%m-%d}" < "2024-03-01" else "") + f"), обнаружений {ps.n}"
        + (" (прямоугольник вокруг Казахстана, с соседними районами)" if ps.geo == "kz_box" else "")
        + (f"; из них в области Восток {ps.n_east}, Север {ps.n_north}" if ps.n_east or ps.n_north else
           "; в областях пилота обнаружений нет — прошёл ли он над ними, неизвестно"),
        "у края файла: пролёт может быть обрезан" if ps.partial else "")))


class DayStrip(QWidget):
    """Recorder-style day strip over the calendar: detections per UTC day as one bar per satellite (its colour,
    one common log scale, named on the strip; satellites are never added together), a satellite's empty row hatched in its
    slot, days whose rows are all empty hatched grey (no records = unknown, never zero), red hatch on days with a
    delivery stop.
    Always shows the whole window; click = select that day's row, drag = date range filter, double click = reset."""
    day_clicked = Signal(str)
    range_selected = Signal(object)          # (first, last) inclusive iso dates, or None = whole window

    LANE = 27                                # pass ticks: one 3 px row per satellite under the bars
    SCALE = "шкала: логарифм"

    def __init__(self):
        super().__init__()
        self.k = 1.0                         # F5: the strip and its labels drawn 1.4 x, layout in 50 px units
        self.setFixedHeight(50)
        self.days = []                       # [(iso date, {platform: count, None = empty row}, stopped)]
        self.partial = set()
        self.passes, self.pass_sel = [], None    # observed passes of the shown dates; the stepped-to pass
        self.regions = None
        self.scale_rect = None               # where the scale is named, set by paintEvent; None = not drawn
        self.selected = None                # (k0, k1) day indexes of the active range filter
        self._press = None
        self._click = QTimer(self)           # a single click waits out the double-click interval, so a double
        self._click.setSingleShot(True)      # click (reset) never first selects a day and opens the inspector
        self._click.timeout.connect(lambda: self.day_clicked.emit(self._click_day))
        self.setToolTip("Клик — строка дня; протянуть мышью — фильтр по датам; двойной клик — весь период")

    def show_days(self, fs, rows, selected=None, passes=()):
        self.selected, self.passes, self.pass_sel = selected, list(passes), None
        self.regions = fs.region_ids             # passes without detections there are drawn pale
        by, self.partial = {}, set()         # partial: (date, platform) with an empty row next to a counted one
        for r in rows:                       # one satellite's day and night rows add up; satellites stay apart
            counts, stop = by.setdefault(r["date_utc"], ({}, [False]))
            plat, n = r["platform"], r["positive_count"]
            if n is None:
                self.partial.add((r["date_utc"], plat))
            counts[plat] = (counts.get(plat) or 0) + n if n is not None else counts.get(plat)
            stop[0] = stop[0] or bool(r["availability_event_ids"])
        d, self.days = fs.date_from, []
        while d < fs.date_to:
            counts, stop = by.get(d.isoformat(), ({}, [False]))
            self.days.append((d.isoformat(), counts, stop[0]))
            d += timedelta(days=1)
        self.update()

    def set_k(self, k):
        self.k = k
        self.setFixedHeight(round(50 * k))
        self.update()

    def lw(self):
        """Strip width in layout units (the painter is scaled by k)."""
        return self.width() / self.k

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(BG))
        if not self.days:
            return
        p.scale(self.k, self.k)
        w = self.lw() / len(self.days)
        top = max([n for _, c, _ in self.days for n in c.values() if n] + [1])
        mono = QFont(fonts.load(), 7)
        p.setFont(mono)
        for k, (day, counts, stop) in enumerate(self.days):
            x = k * w
            if not any(n is not None for n in counts.values()):
                p.fillRect(QRectF(x + 1, 2, w - 2, 24), QBrush(QColor(LINE), Qt.BDiagPattern))
            else:
                for bar, plat, n in self._bars(x, w, counts):
                    if n is None:                # this satellite's row is empty: unknown, hatched in its slot
                        p.fillRect(bar, QBrush(QColor(LINE), Qt.BDiagPattern))
                    elif n:                      # observed zero: no bar (an empty row is hatched instead)
                        h = self.bar_h(n, top)
                        p.fillRect(QRectF(bar.left(), 26 - h, bar.width(), h), QColor(PLATFORM_STYLE[plat][1]))
            if stop:
                p.fillRect(QRectF(x + 1, 2, w - 2, 5), QBrush(QColor(STOP), Qt.BDiagPattern))
            p.setPen(QColor(LINE))
            p.drawLine(QPointF(x, 0), QPointF(x, 50))
            p.setPen(QColor(TEXT2))
            p.drawText(QRectF(x, 39, w, 11), Qt.AlignCenter, day[8:10] + "." + day[5:7])
        # the scale is named in the date row left of the first date, never over a bar; when the days are too
        # narrow for it, only the tooltip names it
        fm = p.fontMetrics()
        lw = fm.horizontalAdvance(self.SCALE)
        free = (w - fm.horizontalAdvance("00.00")) / 2 - 6
        self.scale_rect = QRectF(3, 39, lw, 11) if lw <= free else None
        if self.scale_rect:
            p.drawText(self.scale_rect, Qt.AlignLeft | Qt.AlignVCenter, self.SCALE)
        for ps in self.passes:                   # observed passes: a tick in the satellite's colour, pale when it
            color = QColor(FOCUS if ps == self.pass_sel else PLATFORM_STYLE[ps.platform][1])   # recorded nothing in
            if not pass_in_regions(ps, self.regions):                                          # the chosen areas
                color.setAlpha(80)
            p.fillRect(self._tick_rect(ps), color)
        sel = self._drag_range() or self.selected
        if sel:                              # days outside the range are veiled; the range gets a frame
            a, b = sel
            veil = QColor(BG)
            veil.setAlpha(170)
            p.fillRect(QRectF(0, 0, a * w, 50), veil)
            p.fillRect(QRectF((b + 1) * w, 0, self.lw() - (b + 1) * w, 50), veil)
            p.setPen(QPen(QColor(TEXT), 1))
            p.drawRect(QRectF(a * w + 0.5, 0.5, (b - a + 1) * w - 1, 49))

    @staticmethod
    def bar_h(n, top):
        """Bar height in px for n detections when the window's biggest day has top: log(1 + n), one scale for all
        satellites, so Aqua's tens stay visible next to S-NPP's thousands (sqrt left 38 of 1926 at ~3 px)."""
        return 2 + 20 * math.log1p(min(n, top)) / math.log1p(max(top, 1))

    @staticmethod
    def _bars(x, w, counts):
        """Slots of one day: one per satellite with a calendar row that day, legend order, side by side."""
        plats = [pl for pl in PLATFORM_STYLE if pl in counts]
        bw = w * 0.6 / max(1, len(plats))
        return [(QRectF(x + w * 0.2 + i * bw + 0.5, 2, bw - 1, 24), pl, counts[pl]) for i, pl in enumerate(plats)]

    def day_text(self, k):
        """Tooltip of one day: each satellite's own count; an empty row is "нет записей", never 0."""
        day, counts, stop = self.days[k]
        parts = [f"{pl} нет записей" if counts[pl] is None else
                 f"{pl} {counts[pl]}" + (" (часть строк пуста)" if (day, pl) in self.partial else "")
                 for pl in PLATFORM_STYLE if pl in counts]
        return (f"{day[8:10]}.{day[5:7]}: " + (" · ".join(parts) if parts else "строк календаря нет")
                + (" · доставка остановлена" if stop else "")
                + "\nвысота столбика — логарифм: log(1+n) / log(1+наибольший день окна); шкала общая для всех спутников, "
                + "разницу в разы она сжимает — точные числа выше\n" + self.toolTip())

    def _tick_rect(self, ps):
        """Pass start..end on the time axis (at least 3 px wide), in its satellite's row of the pass lane;
        layout units (widget px / k)."""
        w = self.lw() / len(self.days)
        day0 = datetime.fromisoformat(self.days[0][0]).replace(tzinfo=timezone.utc)
        x0 = (ps.start - day0).total_seconds() / 86400 * w
        x1 = (ps.end - day0).total_seconds() / 86400 * w
        row = list(PLATFORM_STYLE).index(ps.platform)
        big = ps == self.pass_sel
        return QRectF(x0 - (1 if big else 0), self.LANE + 4 * row, max(3.0, x1 - x0) + (2 if big else 0), 3)

    def event(self, e):
        """Tooltip over a pass tick describes that pass; elsewhere the strip's own hint."""
        if e.type() == QEvent.ToolTip and self.days:
            ps = next((ps for ps in self.passes if self._tick_rect(ps).adjusted(-3, 0, 3, 0).contains(QPointF(e.pos()) / self.k)),
                      None)
            k = max(0, min(int(e.pos().x() / (self.width() / len(self.days))), len(self.days) - 1))
            text = self.day_text(k) if ps is None else pass_text(ps, "\n") + (
                "" if pass_in_regions(ps, self.regions) else "\nв выбранных областях обнаружений нет: Alt+→ его пропускает")
            QToolTip.showText(e.globalPos(), text, self)
            return True
        return super().event(e)

    def _index(self, e):
        return max(0, min(int(e.position().x() / (self.width() / len(self.days))), len(self.days) - 1))

    def _drag_range(self):
        if self._press is None or self._press[1] == self._press[0]:
            return None
        return tuple(sorted(self._press))

    def mousePressEvent(self, e):
        if self.days:
            k = self._index(e)
            self._press = [k, k]

    def mouseMoveEvent(self, e):
        if self.days and self._press is not None:
            self._press[1] = self._index(e)
            self.update()

    def mouseReleaseEvent(self, e):
        if not self.days or self._press is None:
            return
        rng, self._press = self._drag_range(), None
        if rng:
            self.range_selected.emit((self.days[rng[0]][0], self.days[rng[1]][0]))
        else:
            self._click_day = self.days[self._index(e)][0]
            self._click.start(QApplication.doubleClickInterval())
        self.update()

    def mouseDoubleClickEvent(self, e):
        self._click.stop()
        self._press = None
        self.range_selected.emit(None)


def run_ask(db_path, provider_factory, question, fs, results):
    """One ExplainService answer off the UI thread, with its own SQLite connection (WAL, same file).

    The result goes into a queue that the window polls; no Qt object crosses threads."""
    conn, res = None, None
    try:
        conn = db.connect(db_path)
        res = analyst.ExplainService(conn, provider_factory()).answer(question, fs)
    except Exception as e:              # never leave the panel waiting
        reason = f"сбой аналитика: {type(e).__name__}"
        try:
            res = analyst.rule_card(conn, fs, reason) if conn else None
            with conn:
                conn.execute("INSERT INTO ai_log(ts_utc, filter_digest, question, answer_json, mode, validator_result) "
                             "VALUES(strftime('%Y-%m-%dT%H:%M:%SZ','now'), ?, ?, NULL, 'card', ?)",
                             (fs.digest(), question, json.dumps({"reason": reason}, ensure_ascii=False)))
        except Exception:
            pass
        if res is None:                 # no DB at all: a minimal card that needs nothing
            res = analyst.AiAnswer("card", {"text": "Аналитик сейчас недоступен. Данные смотрите в календаре.",
                                            "evidence": [], "limitations": [], "filter_snapshot": fs.digest()},
                                   fs.digest(), reason=reason)
    finally:
        if conn is not None:
            conn.close()
        results.put((res, question))


def default_provider():
    from .ai_provider import OpenAIProvider
    return OpenAIProvider()


def ai_status():
    """Status-bar text without touching the network: is there a key at all?"""
    try:
        from .ai_provider import get_key
        return "ИИ: ключ найден (GPT-6.1 Sol)" if get_key() else "ИИ: нет ключа — карточки по правилам"
    except Exception:
        return "ИИ: недоступен — карточки по правилам"


class MainWindow(QMainWindow):
    def __init__(self, conn, db_path=None, provider_factory=None, persist=False):
        super().__init__()
        fonts.load()                     # IBM Plex Mono for numbers (falls back to Consolas)
        self.persist = persist           # remember the panel layout between runs (the real app; not tests)
        self.conn = conn
        self.db_path = db_path            # None / ":memory:" -> the analyst runs offline cards only
        self.provider_factory = provider_factory or default_provider
        self.pending = 0
        self.ai_results = queue.Queue()
        self.ai_timer = QTimer(self)
        self.ai_timer.setInterval(100)
        self.ai_timer.timeout.connect(self._poll_answers)
        self.ai_timer.start()
        self.setWindowTitle("SteppeShield HARMONY")
        first = next(iter(WINDOWS.values()))
        self.bus = FilterBus(FilterState(*first, region_ids=frozenset({"east"})))
        self.map = MapView(conn)
        self.setCentralWidget(self.map)
        self.calendar = Calendar(conn)
        self.inspector = QTextBrowser()
        self.inspector.setOpenLinks(False)
        self.analyst_view = QTextBrowser()
        self.analyst_view.setOpenLinks(False)
        self.analyst_view.anchorClicked.connect(self._evidence_clicked)
        self.question = QLineEdit()
        self.question.setPlaceholderText("Ваш вопрос о данных на экране")
        self.question.setToolTip("Например: почему у VIIRS больше обнаружений, чем у Aqua? Enter — отправить")
        self.question.returnPressed.connect(self.ask)
        self.ask_btn = QPushButton("Спросить")
        self.ask_btn.clicked.connect(self.ask)
        ask_row = QHBoxLayout()
        ask_row.addWidget(self.question, 1)
        ask_row.addWidget(self.ask_btn)
        analyst_panel = QWidget()
        lay = QVBoxLayout(analyst_panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.analyst_view, 1)
        lay.addLayout(ask_row)
        self.tabs = tabs = QTabWidget()
        tabs.addTab(self.inspector, "Объект")
        tabs.addTab(analyst_panel, "Аналитик")
        self.limits_view = QTextBrowser()
        self.limits_tab = tabs.addTab(self.limits_view, "Ограничения")
        tabs.setTabToolTip(self.limits_tab, "Ограничения данных для текущего фильтра")
        self.recovery_view = QTextBrowser()
        tabs.addTab(self.recovery_view, "Гари")
        tabs.setTabToolTip(tabs.count() - 1, "После пожара: восстановление гарей")
        self.strip = DayStrip()
        timeline = QWidget()
        tl = QVBoxLayout(timeline)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        tl.addWidget(self.strip)
        tl.addWidget(self.calendar, 1)
        bottom = self._dock("ЛЕНТА ВРЕМЕНИ И КАЛЕНДАРЬ", timeline, Qt.BottomDockWidgetArea)
        right = self._dock("ИНСПЕКТОР", tabs, Qt.RightDockWidgetArea)
        left = self._dock("ФИЛЬТРЫ", self._filters(), Qt.LeftDockWidgetArea)
        # map keeps >= 75 % of the window area at 1920x1080 with the inspector closed (smoke test measures it)
        bottom.setTitleBarWidget(QWidget())     # the day strip is the timeline's own header; dock is pinned (no drag)
        self.resizeDocks([bottom], [130], Qt.Vertical)
        self.resizeDocks([left, right], [165, 300], Qt.Horizontal)     # 165: the period name fits uncut
        self.inspector_dock, self.filters_dock, self.timeline_dock = right, left, bottom
        self.setMenuWidget(self._header())
        right.hide()                     # opens on first selection (strategy: inspector after selection)
        self.cursor_label, self.state_label, self.ai_label = QLabel(), QLabel(), QLabel()
        self.statusBar().addWidget(self.cursor_label, 1)
        self.statusBar().addPermanentWidget(self.state_label)
        self.statusBar().addPermanentWidget(self.ai_label)
        if not self.db_path or str(self.db_path) == ":memory:":
            self.ai_label.setText("ИИ: карточки по правилам")
        else:
            self.ai_label.setText("ИИ: тестовый провайдер" if provider_factory else ai_status())
        QShortcut(QKeySequence("Ctrl+I"), self, activated=self.ask_about_selection)
        for keys, slot in (("F4", lambda: self._toggle(self.inspector_dock)),
                           ("Ctrl+B", lambda: self._toggle(self.filters_dock)),
                           ("Ctrl+J", lambda: self._toggle(self.timeline_dock)),
                           ("Alt+Right", lambda: self.step_pass(1)), ("Alt+Left", lambda: self.step_pass(-1)),
                           ("F11", self.focus_mode), ("F5", self.presentation), ("Ctrl+K", self.palette), ("F1", self.show_help), ("Ctrl+E", self.export_dialog), ("Ctrl+P", self.report_dialog)):
            QShortcut(QKeySequence(keys), self, activated=slot)
        self.map.ask_cell.connect(lambda i, j: self._prefill(f"Объясни ячейку i {i} j {j} в текущем фильтре"))
        self.calendar.ask_row.connect(lambda rid: self._prefill(f"Объясни строку {rid}"))
        self.strip.day_clicked.connect(self.select_day)
        self.strip.range_selected.connect(self.set_day_range)
        self.day_range = None
        self.map.cursor_moved.connect(self.cursor_label.setText)
        self.map.detection_clicked.connect(self.show_detection)
        self.calendar.row_selected.connect(self.select_row)
        self.bus.changed.connect(self.refresh)
        self.resize(1920, 1080)
        self.refresh(self.bus.fs)
        self.map.fit()
        # Ctrl+C with the cursor over the map copies its coordinates, whichever widget has the keyboard focus;
        # elsewhere Ctrl+C keeps its usual meaning. An app-wide filter: key events go to the focus widget.
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj, e):
        if (e.type() == QEvent.KeyPress and e.matches(QKeySequence.Copy) and self.map.mouse is not None
                and self.isActiveWindow() and QApplication.activeModalWidget() is None
                and QApplication.activePopupWidget() is None and not self._text_selected()):
            self.statusBar().showMessage(f"Скопировано: {self.map.copy_coords(self.map.mouse)}", 4000)
            return True
        return False

    @staticmethod
    def _text_selected():
        """Selected text in the focused field or card: Ctrl+C copies that text, not the map coordinates."""
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit):
            return fw.hasSelectedText()
        return isinstance(fw, QTextBrowser) and fw.textCursor().hasSelection()

    def _header(self):
        """Instrument plate (28 px): product, the active filter in one line, source indicators, snapshot, UTC clock."""
        self.plate = bar = QWidget()
        bar.setMinimumHeight(28)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(14)
        self.plate_name = QLabel("HARMONY")
        self.filter_label = QLabel()
        self.filter_label.setMinimumWidth(1)     # may be cut on a narrow plate; the full text is in its tooltip
        lay.addWidget(self.plate_name)
        lay.addWidget(self.filter_label, 1)
        self.plate_buttons = []
        for text, tip, slot in (("Спросить ИИ", "ИИ-аналитик GPT-6.1 Sol: вопрос о данных на экране. Нужен интернет; "
                                                "без него ответ по правилам из базы", lambda: self._prefill("")),
                                ("Справка F1", "Что на экране и что можно сделать", self.show_help),
                                ("Команды Ctrl+K", "Список всех действий: начните печатать", self.palette),
                                ("Презентация F5", "Светлая тема и крупный шрифт для проектора", self.presentation)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setFlat(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, slot=slot: slot())
            lay.addWidget(b)
            self.plate_buttons.append(b)
        self.source_labels = {}
        for plat in PLATFORM_STYLE:
            lab = QLabel()
            lay.addWidget(lab)
            self.source_labels[plat] = lab
        snap = (db.meta(self.conn, "pilot_contract_sha256") or "")[:12]
        self.snap_label = QLabel(f"снимок {snap}")
        self.snap_label.setToolTip("Версия данных пилота: начало хеша файла-контракта. По ней справку и экспорт "
                                   "можно сверить с исходными файлами NASA")
        self.clock = QLabel()
        lay.addWidget(self.snap_label)
        lay.addWidget(self.clock)
        self._style_plate()
        self._tick()
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._tick)
        self.clock_timer.start(1000)
        return bar

    def _style_plate(self):
        self.plate.setStyleSheet(f"background: {PANEL}; border-bottom: 1px solid {LINE};")
        self.plate_name.setStyleSheet(f"color: {TEXT}; font-weight: 600; letter-spacing: 2px; border: none;")
        self.filter_label.setStyleSheet(f"color: {TEXT2}; border: none;")
        for lab in self.source_labels.values():  # fixed size like the buttons: the plate fits 1920 px in F5 too
            lab.setStyleSheet(f"color: {TEXT2}; border: none; font-size: 9pt;")
        for b in self.plate_buttons:
            b.setStyleSheet(f"QPushButton {{ color: {TEXT}; border: 1px solid {LINE}; padding: 1px 8px; "
                            f"font-size: 9pt; }}"            # fixed: the plate must not grow in presentation mode
                            f"QPushButton:hover {{ border-color: {TEXT2}; }}")
        self.snap_label.setStyleSheet(f"color: {TEXT2}; font-family: 'IBM Plex Mono', Consolas; border: none;")
        self.clock.setStyleSheet(f"color: {TEXT}; font-family: 'IBM Plex Mono', Consolas; border: none;")

    def presentation(self):
        """F5: paper theme, large font, table and inspector hidden; F5 again restores theme, font and panels."""
        app = QApplication.instance()
        if not getattr(self, "_present_on", False):
            # isHidden, not isVisible: a calendar inside a hidden timeline (Ctrl+J, F11) is not "hidden" itself
            self._present_saved = (not self.inspector_dock.isHidden(), not self.calendar.isHidden(),
                                   self.filters_dock.width(), self.timeline_dock.height(),
                                   self.inspector_dock.width() if not self.inspector_dock.isHidden() else 300)
            self.inspector_dock.hide()
            self.calendar.hide()                 # the day strip stays: it is the time axis of the story
            set_theme("light")
            app.setStyleSheet(qss(13))
            self.map.overlay_pt = 11
            self.strip.set_k(1.4)
            self.resizeDocks([self.timeline_dock], [self.strip.height()], Qt.Vertical)    # no empty band
            self.resizeDocks([self.filters_dock], [220], Qt.Horizontal)                   # 13 pt labels fit
            self.inspector_dock.setMinimumWidth(470)     # 13 pt: all four tabs and the question box stay readable
            self._present_on = True
        else:
            set_theme("dark")
            app.setStyleSheet(qss())
            self.map.overlay_pt = 8
            self.strip.set_k(1.0)
            inspector, calendar, filters_w, timeline_h, inspector_w = self._present_saved
            self.inspector_dock.setMinimumWidth(0)
            if self.inspector_dock.isVisible():  # opened during F5: shrink it now, a hidden dock cannot be resized
                self.resizeDocks([self.inspector_dock], [inspector_w], Qt.Horizontal)
            self.calendar.setVisible(calendar)
            if getattr(self, "_focus_on", False):
                self._focus_saved[2] = inspector     # F11 still on: the inspector comes back when F11 ends
            else:
                self.inspector_dock.setVisible(inspector)
            self.resizeDocks([self.timeline_dock], [timeline_h], Qt.Vertical)
            self.resizeDocks([self.filters_dock], [filters_w], Qt.Horizontal)
            if self.inspector_dock.isVisible():
                self.resizeDocks([self.inspector_dock], [inspector_w], Qt.Horizontal)
            self._present_on = False
        self._repaint_theme()

    def _repaint_theme(self):
        """Rebuild only what carries theme colours; the selection, inspector card and analyst answer stay."""
        fs = self.bus.fs
        self._style_plate()
        self.map.mode_box.adjustSize()           # the new font size (13 pt in F5) must fit the longest mode name
        self.map._draw_frame()
        self.map.show_detections(fs, self.map.highlight, keep_footprint=True)
        self.map.show_ml(tools.anomaly_rows(self.conn, fs) if self.ml_box.isChecked() else [])
        sel = [i.row() for i in self.calendar.selectionModel().selectedRows()]
        self.calendar.show_rows(fs)              # unblocks its own signals: block for the re-selection only
        self.calendar.blockSignals(True)
        for r in sel:
            self.calendar.selectRow(r)
        self.calendar.blockSignals(False)
        self.recovery_view.setHtml(recovery_html(tools.get_recovery(self.conn, fs), self.conn))
        self._sources(fs)
        self._limits(fs)
        if self._last_render:
            self._render(*self._last_render)
        self.map.viewport().update()
        self.strip.update()

    def _sources(self, fs):
        """Indicators follow the filter: ⊘ only when a delivery stop of that platform overlaps the filter dates."""
        stops = {e["platform"]: e["starts_utc"] for e in tools.get_source_events(self.conn, fs)["rows"]}
        where, params = tools._where(fs, *tools._clamp(fs), "acq_date", "region_id")     # the map's own filter
        n_by = dict(self.conn.execute(f"SELECT platform, count(*) FROM detection WHERE {where} GROUP BY platform",
                                      params).fetchall())
        self.source_counts = {}
        for plat, (_, color) in PLATFORM_STYLE.items():
            stop, on = stops.get(plat), plat in fs.platforms
            mark = "⊘" if stop else "■"
            # each satellite's own count, never a sum; no records in the filter = "—" (unknown), never 0
            count = (str(n_by[plat]) if plat in n_by else "—") if on else ""
            self.source_counts[plat] = count
            self.source_labels[plat].setText(
                f"<span style='color:{STOP if stop else (color if on else TEXT2)}'>{mark}</span> {plat}"
                + (f" <span style='color:{TEXT}'>{count}</span>" if count else ""))
            what = (f"обнаружений в фильтре: {n_by[plat]}" if plat in n_by else
                    "в фильтре нет записей — наблюдаемость неизвестна") if on else "не выбрана"
            self.source_labels[plat].setToolTip(
                f"{plat}: {what}; " + (f"доставка остановлена {stop.replace('T', ' ').replace(':00Z', ' UTC')}"
                                       if stop else "событий доставки в датах фильтра нет"))

    def _tick(self):
        now = datetime.now(timezone.utc)
        self.clock.setText(f"{now:%H:%M:%S} UTC · {now + timedelta(hours=5):%H:%M} UTC+5")

    def _toggle(self, dock):
        dock.setVisible(not dock.isVisible())

    def focus_mode(self):
        """F11: only the map and the status line; F11 again restores the panels as they were on entry, even if a
        panel was opened meanwhile (F4, "ask the analyst")."""
        docks = (self.filters_dock, self.timeline_dock, self.inspector_dock)
        if not getattr(self, "_focus_on", False):
            self._focus_saved = [d.isVisible() for d in docks]
            for d in docks:
                d.hide()
            self._focus_on = True
        else:
            for d, vis in zip(docks, self._focus_saved):
                d.setVisible(vis)
            self._focus_on = False

    def show_help(self, modal=True):
        """F1: what is on the screen, what can be done, what data is inside. Returns the dialog."""
        dlg = QDialog(self)
        dlg.setWindowTitle("HARMONY: что здесь есть")
        dlg.resize(780, 760)
        lay = QVBoxLayout(dlg)
        view = QTextBrowser()
        view.setHtml(help_html())
        lay.addWidget(view)
        row = QHBoxLayout()
        about_btn = QPushButton("О программе")
        about_btn.clicked.connect(lambda: self.show_about(parent=dlg))
        close = QPushButton("Понятно")
        close.clicked.connect(dlg.accept)
        row.addWidget(about_btn)
        row.addWidget(close, 1)
        lay.addLayout(row)
        if modal:
            dlg.exec()
            dlg.deleteLater()
        return dlg

    def show_about(self, modal=True, parent=None):
        """«О программе»: version, what it does and does not do, data and licences (harmony.about). Returns it.
        The text is built once per window: about_html() may call git (up to 5 s) in a source checkout."""
        if getattr(self, "_about_html", None) is None:
            self._about_html = about.about_html()
        dlg = QDialog(parent or self)
        dlg.setWindowTitle("О программе SteppeShield HARMONY")
        dlg.resize(780, 760)
        lay = QVBoxLayout(dlg)
        view = QTextBrowser()
        view.setOpenExternalLinks(False)
        view.setHtml(self._about_html)
        lay.addWidget(view)
        close = QPushButton("Закрыть")
        close.clicked.connect(dlg.accept)
        lay.addWidget(close)
        if modal:
            dlg.exec()
            dlg.deleteLater()
        return dlg

    def commands(self):
        """Ctrl+K entries: (title, action). Days of the current window, windows, region and platform boxes, modes."""
        cmds = [(f"перейти к {d}", lambda d=d: self.select_day(d)) for d, _, _ in self.strip.days]
        cmds += [(f"период {name}", lambda name=name: self.window_box.setCurrentText(name)) for name in WINDOWS]
        cmds += [(f"{'снять' if cb.isChecked() else 'включить'} {FILTER_RU[k]}", lambda cb=cb: cb.setChecked(not cb.isChecked()))
                 for k, cb in self.checks.items()]
        cmds += [("весь период окна", lambda: self.set_day_range(None)),
                 ("экспорт CSV/JSON (Ctrl+E)", self.export_dialog), ("справка PDF (Ctrl+P)", self.report_dialog),
                 ("презентация (F5)", self.presentation), ("фокус: только карта (F11)", self.focus_mode),
                 ("слой «Эксперимент ML»", lambda: self.ml_box.setChecked(not self.ml_box.isChecked())),
                 ("шторка спутников (Aqua | VIIRS)", lambda: self.curtain_box.setChecked(not self.curtain_box.isChecked())),
                 *((f"карта: {label.lower()}", lambda key=key: self.map.set_mode(key)) for key, label in MAP_MODES),
                 ("следующий пролёт (Alt+→)", lambda: self.step_pass(1)),
                 ("предыдущий пролёт (Alt+←)", lambda: self.step_pass(-1)),
                 ("инспектор (F4)", lambda: self._toggle(self.inspector_dock)),
                 ("о программе: версия, данные, лицензии", self.show_about),
                 ("спросить аналитика", lambda: self._prefill(""))]
        return cmds

    def palette(self, query=None):
        """Ctrl+K: type a few letters ("9 июн" works as "06-09"), Enter runs the first match. query= runs headless."""
        cmds = self.commands()

        def match(text):
            text = re.sub(r"июн\w*", "06", re.sub(r"ноя\w*", "11", text.lower()))
            words = text.split()
            def ok(w, title):                    # a number is a whole number: "20" is NOAA-20, never the year 2023
                if w.isdigit():
                    return re.search(rf"(?<!\d)0*{int(w)}(?!\d)", title) is not None
                return w in title
            return [c for c in cmds if all(ok(w, c[0].lower()) for w in words)]
        if query is not None:
            hits = match(query) if query.strip() else []     # empty query runs nothing
            if hits:
                hits[0][1]()
            return [t for t, _ in hits]
        dlg = QDialog(self, Qt.Popup)
        dlg.setFixedWidth(480)
        lay = QVBoxLayout(dlg)
        edit, lst = QLineEdit(), QListWidget()
        edit.setPlaceholderText("Команда: «9 июня», «север», «экспорт», «презентация»…")
        lay.addWidget(edit)
        lay.addWidget(lst)

        def fill(text):
            lst.clear()
            lst.addItems([t for t, _ in match(text)])
            lst.setCurrentRow(0)

        def run():
            row = lst.currentRow()
            hits = match(edit.text())
            dlg.accept()
            if 0 <= row < len(hits):
                hits[row][1]()
        edit.textChanged.connect(fill)
        edit.returnPressed.connect(run)
        lst.itemActivated.connect(lambda _: run())
        fill("")
        dlg.adjustSize()                         # real size before placing: top third of the window, on screen
        top = self.mapToGlobal(self.rect().topLeft())
        x = top.x() + (self.width() - dlg.width()) // 2
        y = top.y() + max(40, self.height() // 6)
        screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        dlg.move(max(screen.left(), min(x, screen.right() - dlg.width())),
                 max(screen.top(), min(y, screen.bottom() - dlg.height())))
        dlg.exec()
        dlg.deleteLater()

    def _prefill(self, text):
        self.inspector_dock.show()
        self.tabs.setCurrentIndex(1)
        if text:                                 # empty = just open the box, keep a draft
            self.question.setText(text)
        self.question.setFocus()

    def select_day(self, day):
        for i, r in enumerate(self.calendar.rows):
            if r["date_utc"] == day:
                self.calendar.selectRow(i)
                self.calendar.scrollToItem(self.calendar.item(i, 0))
                return
        self.statusBar().showMessage(f"{day}: строк календаря в фильтре нет", 4000)

    def restore_layout(self):
        s = QSettings("SteppeShield", "HARMONY")
        if s.value("geometry"):
            self.restoreGeometry(s.value("geometry"))
        if s.value("state"):
            self.restoreState(s.value("state"))
        # never start with the filters or the timeline hidden (e.g. saved in focus mode); cap the inspector width
        self.filters_dock.show()
        self.timeline_dock.show()
        self.resizeDocks([self.filters_dock, self.inspector_dock],
                         [min(self.filters_dock.width(), 260), min(self.inspector_dock.width(), 480)], Qt.Horizontal)
        if not QGuiApplication.screenAt(self.geometry().center()):     # saved on a monitor that is gone
            self.resize(1920, 1080)
            self.move(0, 0)

    def closeEvent(self, e):
        QApplication.instance().removeEventFilter(self)
        if getattr(self, "_present_on", False):
            self.presentation()                  # never save the presentation layout as the working one
        if self.persist:
            s = QSettings("SteppeShield", "HARMONY")
            s.setValue("geometry", self.saveGeometry())
            s.setValue("state", self.saveState())
        super().closeEvent(e)

    def _dock(self, title, widget, area):
        d = QDockWidget(title, self)
        d.setObjectName(title)
        d.setWidget(widget)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.addDockWidget(area, d)
        return d

    def _filters(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)       # with the 165 px dock the full period name fits in the box
        self.window_box = QComboBox()
        self.window_box.addItems(list(WINDOWS))
        lay.addWidget(QLabel("ПЕРИОД"))
        lay.addWidget(self.window_box)
        self.checks = {}
        for title, keys in (("ОБЛАСТЬ ПИЛОТА", ["east", "north"]), ("СПУТНИК", list(PLATFORM_STYLE)),
                            ("ДЕНЬ / НОЧЬ", ["D", "N"]), ("ДАННЫЕ", ["standard", "nrt"])):
            lay.addWidget(QLabel(title))
            for k in keys:
                cb = QCheckBox(FILTER_RU[k])         # the key stays the data value; the label is for people
                cb.setChecked(k != "north")
                cb.toggled.connect(lambda on, cb=cb, keys=keys: self._toggled(cb, keys, on))
                lay.addWidget(cb)
                self.checks[k] = cb
        self.checks["standard"].setToolTip("Архив NASA (standard): окончательные данные, выходят с задержкой")
        self.checks["nrt"].setToolTip("Оперативные данные NRT: приходят за часы, обычно позже их заменяет архив")
        self.window_box.currentTextChanged.connect(self._window_changed)
        lay.addWidget(QLabel("СЛОИ"))
        self.ml_box = QCheckBox("Эксперимент ML")
        self.ml_box.setToolTip("Ожидаемое число обнаружений по замороженной норме (5–95%). Жёлтая рамка — выше нормы, "
                               "покрытие неизвестно; пунктир — вывод зависит от спутника. Не аномалия и не замена "
                               "данных; пустые ячейки не заполняются.")
        self.ml_box.toggled.connect(lambda _: self.refresh(self.bus.fs))
        lay.addWidget(self.ml_box)
        self.curtain_box = QCheckBox("Шторка")
        self.curtain_box.setToolTip("Слева от линии — только Aqua (MODIS), справа — только VIIRS (S-NPP, NOAA-20); "
                                    "общий масштаб и центр. Линию можно тянуть мышью.")
        self.curtain_box.toggled.connect(self._curtain)
        lay.addWidget(self.curtain_box)
        lay.addStretch(1)
        self.export_btn = QPushButton("Экспорт…")
        self.export_btn.setToolTip("CSV + metadata.json + trace.json текущего фильтра (Ctrl+E)")
        self.export_btn.clicked.connect(self.export_dialog)
        lay.addWidget(self.export_btn)
        self.report_btn = QPushButton("Справка PDF…")
        self.report_btn.setToolTip("Справка по событию: карта, календарь, ограничения, штамп (Ctrl+P)")
        self.report_btn.clicked.connect(self.report_dialog)
        lay.addWidget(self.report_btn)
        w.setMinimumWidth(165)
        return w

    def _curtain(self, on):
        """A calendar row highlight dims every other point; the satellite comparison needs all of them bright."""
        if on and self.map.highlight is not None:
            self.calendar.clearSelection()
            self._pass_select(None)
            self.map.show_detections(self.bus.fs)
            self.inspector.setHtml(EMPTY_CARD)   # the row card would describe a selection that is gone
        self.map.set_curtain(on)

    def _pass_select(self, ps):
        self.strip.pass_sel = ps
        self.strip.update()

    def step_pass(self, direction):
        """Alt+→ / Alt+←: next / previous observed pass of the shown satellites and dates with detections in the
        chosen pilot areas (any satellite, in time order); its points are lit on the map, the others dimmed, like a
        calendar row. Passes that recorded nothing there stay on the strip, pale, and are skipped."""
        fs = self.bus.fs
        cand = [ps for ps in passes.passes_for(fs) if pass_in_regions(ps, fs.region_ids)]   # sorted (start, platform)
        if not cand:
            self.statusBar().showMessage("В датах фильтра нет пролётов с обнаружениями в выбранных областях", 6000)
            return None
        cur = self.strip.pass_sel
        if cur in cand:
            k = cand.index(cur) + direction
        else:
            k = 0 if direction > 0 else len(cand) - 1
        if not 0 <= k < len(cand):
            self.statusBar().showMessage("Дальше пролётов в датах фильтра нет", 4000)
            return None
        ps = cand[k]
        self.calendar.blockSignals(True)             # the map now shows a pass, not a calendar row
        self.calendar.clearSelection()
        self.calendar.blockSignals(False)
        self.map.show_detections(fs, highlight=("pass", ps.platform, f"{ps.start:%Y-%m-%dT%H:%M}:00Z",
                                                f"{ps.end:%Y-%m-%dT%H:%M}:00Z"))
        self._pass_select(ps)
        self.inspector.setHtml(EMPTY_CARD)           # a point or row card would describe a selection that is gone
        lit = sum(p.opacity() == 1.0 for p in self.map.points)
        self.statusBar().showMessage(f"Пролёт {k + 1} из {len(cand)}: {pass_text(ps)} · его точек на карте: {lit}",
                                     15000)
        return ps

    def _toggled(self, cb, keys, on):
        """The last box of a group cannot be unchecked: the views must always show what the boxes show."""
        if not on and not any(self.checks[k].isChecked() for k in keys if k in self.checks):
            cb.blockSignals(True)
            cb.setChecked(True)
            cb.blockSignals(False)
            self.statusBar().showMessage("В группе должен остаться хотя бы один выбранный вариант", 4000)
            return
        self._emit()

    def _window_changed(self):
        self.day_range = None                # a range belongs to one window
        self._emit()

    def set_day_range(self, rng):
        """Day strip drag: (first, last) inclusive iso dates inside the window, or None for the whole window."""
        self.day_range = rng
        self._emit()

    def _window_fs(self, fs):
        return replace(fs, date_from=WINDOWS[self.window_box.currentText()][0],
                       date_to=WINDOWS[self.window_box.currentText()][1])

    def _emit(self):
        regions = frozenset(k for k in ("east", "north") if self.checks[k].isChecked())
        plats = frozenset(k for k in PLATFORM_STYLE if self.checks[k].isChecked())
        dn = frozenset(k for k in ("D", "N") if self.checks[k].isChecked())
        products = frozenset(k for k in ("standard", "nrt") if self.checks[k].isChecked())
        if regions and plats and dn and products:
            start, end = WINDOWS[self.window_box.currentText()]
            if getattr(self, "day_range", None):
                start = date.fromisoformat(self.day_range[0])
                end = date.fromisoformat(self.day_range[1]) + timedelta(days=1)    # FilterState: date_to exclusive
            self.bus.set(FilterState(start, end, platforms=plats, daynight=dn, products=products,
                                     region_ids=regions))

    def refresh(self, fs):
        n_points = self.map.show_detections(fs)
        n_rows = self.calendar.show_rows(fs)
        n_ml = self.map.show_ml(tools.anomaly_rows(self.conn, fs) if self.ml_box.isChecked() else [])
        self.inspector.setHtml(EMPTY_CARD)                # never keep a card from the previous filter
        self.recovery_view.setHtml(recovery_html(tools.get_recovery(self.conn, fs), self.conn))
        wfs = self._window_fs(fs)
        if wfs == fs:
            self.strip.show_days(fs, self.calendar.rows, passes=passes.passes_for(fs))
        else:                                # the strip keeps the whole window; the range is shown as a frame
            sel = ((fs.date_from - wfs.date_from).days, (fs.date_to - wfs.date_from).days - 1)
            out = tools.get_coverage(self.conn, wfs) if wfs.bbox is None else {"rows": [], "truncated": False}
            if out["truncated"]:             # cap of 200 rows: later days would look empty
                self.statusBar().showMessage("Лента дней: показаны первые 200 строк окна", 8000)
            self.strip.show_days(wfs, out["rows"], sel, passes=passes.passes_for(wfs))
        self._sources(fs)
        self._limits(fs)
        last = (fs.date_to - timedelta(days=1)).isoformat()
        regions = ", ".join(FILTER_RU.get(r, r) for r in sorted(fs.region_ids or [])) or "все области"
        dn = " и ".join(FILTER_RU[k].lower() for k in sorted(fs.daynight))
        prod = "" if len(fs.products) > 1 else " · " + ", ".join(PRODUCT_RU[k] for k in sorted(fs.products))
        self.filter_label.setText(f"{regions} · {fs.date_from.isoformat()} … {last} UTC · "
                                  f"{', '.join(sorted(fs.platforms))} · {dn}{prod}")
        self.filter_label.setToolTip("Активный фильтр: " + self.filter_label.text())
        card = analyst.rule_card(self.conn, fs, "ИИ: нет ключа или сети")
        self._last_render = None                 # plain text card: styled by the stylesheet, nothing to re-render
        self.analyst_view.setPlainText(ANALYST_HINT + "\n\n" + humanize(card.answer["text"]) + "\n\nОграничения: " +
                                       "; ".join(rule_title(x) for x in card.answer["limitations"]))
        more = " (показаны первые 200)" if self.calendar.truncated else ""
        self.state_label.setText(f"точек на карте: {n_points} · строк календаря: {n_rows}{more}")
        self.counts = {"detections_on_map": n_points, "calendar_rows": n_rows, "ml_cells": n_ml,
                       "empty_rows_labelled": sum(self.calendar.item(i, 4).text() == "нет записей"
                                                  for i in range(n_rows))}

    def export_to(self, folder):
        """Write calendar.csv, metadata.json, trace.json for the current filter (same filter as the views)."""
        files = export.write(self.bus.fs, folder)
        self.statusBar().showMessage(f"Экспорт: {len(files)} файла в {folder}", 8000)
        return files

    def export_dialog(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка для экспорта")
        if folder:
            try:
                self.export_to(folder)
            except Exception as e:   # a Qt slot must not die silently; show the reason
                QMessageBox.warning(self, "Экспорт", f"Не удалось сохранить: {e}")

    def report_to(self, path):
        present = getattr(self, "_present_on", False)
        if present:                              # the PDF map is always drawn in the working (dark) tokens
            self.presentation()
        for it in self.map.footprint:            # the PDF map has no legend entry for the selected pixel
            it.setVisible(False)
        try:
            c = report.write_pdf(path, self.conn, self.bus.fs, self.map, self.ml_box.isChecked())
        finally:
            for it in self.map.footprint:
                it.setVisible(True)
            if present:
                self.presentation()
        self.statusBar().showMessage(f"Справка сохранена: {path}", 8000)
        return c

    def report_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "Справка по событию", "harmony_report.pdf", "PDF (*.pdf)")
        if path:
            try:
                self.report_to(path)
            except Exception as e:   # a Qt slot must not die silently; show the reason
                QMessageBox.warning(self, "Справка", f"Не удалось сохранить: {e}")

    def _limits(self, fs):
        """Inspector tab "Ограничения N": rules the active filter requires (same source as the analyst card)."""
        try:
            ids = tools.filter_limits(self.conn, fs)
        except tools.ToolError:
            ids = []
        rules = _rules()
        items = [f"<b>{esc(rules[i]['title'])}</b><br><span style='color:{TEXT2}'>{esc(rules[i]['body'])}</span>"
                 if i in rules else esc(i) for i in ids]
        self.limits_view.setHtml("<br><br>".join(items) or "Для этого фильтра особых ограничений нет.")
        self.tabs.setTabText(self.limits_tab, f"Ограничения {len(ids)}" if ids else "Ограничения")
        self.counts_limits = len(ids)

    # ---- analyst -----------------------------------------------------------
    def ask_about_selection(self):
        sel = self.calendar.selectionModel().selectedRows()
        if sel and self.calendar.rows:
            self.question.setText(f"Объясни строку {self.calendar.rows[sel[0].row()]['row_id']}")
        self.ask()

    def ask(self):
        q = self.question.text().strip()
        if self.pending:
            self.statusBar().showMessage("Аналитик ещё отвечает на предыдущий вопрос", 4000)
            return
        if not q:
            return
        fs = self.bus.fs
        self.inspector_dock.show()
        self.tabs.setCurrentIndex(1)
        card = analyst.rule_card(self.conn, fs, "")
        self._render(card, q, note="Аналитик отвечает… Пока — карточка по правилам из базы.")
        self._log_card(fs, q, card, "показана до ответа ИИ")
        if not self.db_path or str(self.db_path) == ":memory:":
            self._render(card, q, note="ИИ отключён в этом режиме: показана карточка по правилам.")
            return
        self.pending += 1
        self.ask_btn.setEnabled(False)
        self.ai_label.setText("ИИ: отвечает…")
        threading.Thread(target=run_ask, args=(self.db_path, self.provider_factory, q, fs, self.ai_results),
                         daemon=True).start()

    def _log_card(self, fs, question, card, reason):
        try:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO ai_log(ts_utc, filter_digest, question, answer_json, mode, validator_result) "
                    "VALUES(strftime('%Y-%m-%dT%H:%M:%SZ','now'), ?, ?, ?, 'card', ?)",
                    (fs.digest(), question, json.dumps(card.answer, ensure_ascii=False),
                     json.dumps({"reason": reason}, ensure_ascii=False)))
        except Exception:               # logging must never break the window
            pass

    def _poll_answers(self):
        while not self.ai_results.empty():
            self._answered(*self.ai_results.get_nowait())

    def _answered(self, res, question):
        self.pending -= 1
        self.ask_btn.setEnabled(True)
        self.ai_label.setText("ИИ: GPT-6.1 Sol" if res.mode == "ai" else "ИИ: карточка по правилам")
        if res.filter_snapshot != self.bus.fs.digest():      # scenario S01: never shown as current
            self._render(res, question, stale=True)
        else:
            self._render(res, question)

    def _render(self, res, question, note="", stale=False):
        self._last_render = (res, question, note, stale)   # re-rendered on a theme switch (colours are inline)
        a = res.answer
        if stale:
            head = ("<p style='color:%s'><b>Ответ относится к прежнему фильтру</b> — фильтр изменился, пока "
                    "аналитик отвечал. Задайте вопрос заново.</p>" % FOCUS)
        elif res.mode == "ai":
            head = "<p style='color:%s'>Аналитик · GPT-6.1 Sol · ответ прошёл проверку</p>" % TEXT2
        elif note and not res.reason:            # the note already says it is a rule card
            head = ""
        else:
            head = "<p style='color:%s'>Карточка по правилам%s</p>" % (TEXT2, f": {esc(res.reason)}" if res.reason else "")
        said = not stale and (head or note)     # the panel already names it a rule card above the text
        text = a["text"] if res.mode == "ai" or not said else a["text"].removeprefix("Карточка по правилам. ")
        body = f"<p style='color:{TEXT2 if stale else TEXT}'>{esc(humanize(text))}</p>"
        ev = "".join(f"<li><a href='row:{esc(e)}' style='color:{TEXT}'>{esc(humanize(e))}</a></li>"
                     if "|" in e and not stale else f"<li>{esc(humanize(e))}</li>"
                     for e in a["evidence"])   # stale: no links into the new filter
        lim = "; ".join(esc(rule_title(x)) for x in a["limitations"])
        html = (f"<p style='color:{TEXT2}'>Вопрос: {esc(humanize(question))}</p>"
                + (f"<p style='color:{TEXT2}'>{esc(note)}</p>" if note else "") + head + body
                + (f"<p style='color:{TEXT2}'>Основание{'' if stale else ' (клик — строка в календаре)'}:</p>"
                   f"<ul>{ev}</ul>" if ev else "")
                + (f"<p style='color:{TEXT2}'>Ограничения: {lim}</p>" if lim else ""))
        self.analyst_view.setHtml(html)

    def _evidence_clicked(self, url):
        target = unquote(url.toString())          # "|" in row ids arrives percent-encoded
        if target.startswith("row:"):
            rid = target[4:]
            for i, r in enumerate(self.calendar.rows):
                if r["row_id"] == rid:
                    self.calendar.selectRow(i)
                    self.calendar.scrollToItem(self.calendar.item(i, 0))
                    return
            self.statusBar().showMessage("Строка вне текущего фильтра или за пределами показанных строк", 4000)

    def select_row(self, row):
        self.inspector_dock.show()
        if self.tabs.currentIndex() != 1:        # the card is on «Объект»; the analyst answer stays in view when
            self.tabs.setCurrentIndex(0)         # its evidence link selects the row
        key = (row["date_utc"], row["daynight"], row["region_id"], row["platform"])
        self._pass_select(None)
        self.map.show_detections(self.bus.fs, highlight=key)
        lines = [f"<b>{row['date_utc']} UTC · {FILTER_RU[row['daynight']].lower()} · "
                 f"{esc(FILTER_RU.get(row['region_id'], row['region_id']))} · {esc(row['platform'])}</b>"]
        if row["positive_count"] is None:
            lines.append("Нет записей в снимке. Наблюдаемость неизвестна — это не ноль.")
        else:
            lines.append(f"обнаружений: {row['positive_count']}, ячеек 10 км: {row['positive_cells']}")
        lines += [f"доставка данных остановлена {esc(t)}" for t in self.calendar.stop_times(row)]
        if row["partial_snapshot_source_refs"]:
            lines.append("день в снимке неполный")
        lines += [f"файл NASA: {esc(', '.join(row['source_refs']))}",
                  f"версия: {esc(', '.join(row['record_versions']))} "
                  f"({esc(PRODUCT_RU.get(row['product'], row['product']))})",
                  f"id строки: {esc(row['row_id'])}"]     # no inline colour: the card is not repainted on F5
        self.inspector.setHtml("<br>".join(lines))

    def show_detection(self, det_id):
        self.inspector_dock.show()
        self.tabs.setCurrentIndex(0)
        self._pass_select(None)
        self.map.show_detections(self.bus.fs)
        d = self.conn.execute("SELECT * FROM detection WHERE det_id=?", (det_id,)).fetchone()
        key = (d["acq_date"], d["daynight"], d["region_id"], d["platform"])
        self.calendar.blockSignals(True)          # select the point's own row without re-running select_row
        self.calendar.clearSelection()
        for i, r in enumerate(self.calendar.rows):
            if (r["date_utc"], r["daynight"], r["region_id"], r["platform"]) == key:
                self.calendar.selectRow(i)
                self.calendar.scrollToItem(self.calendar.item(i, 0))
                break
        self.calendar.blockSignals(False)
        src = self.conn.execute("SELECT source, line FROM detection_source WHERE det_id=? ORDER BY 1, 2",
                                (det_id,)).fetchall()
        raw, record = [], None
        for s in src:
            # ponytail: linear read of the CSV per click (13 MB, fine); index line offsets when data grows.
            path = data_dir() / "pilot_v1" / s["source"]
            found = None
            try:
                with open(path, encoding="utf-8") as f:
                    header = f.readline().strip()
                    for n, line in enumerate(f, start=2):
                        if n == s["line"]:
                            found = f"{esc(header)}<br>{esc(line.strip())}"
                            record = record or dict(zip(next(csv.reader([header])), next(csv.reader([line]))))
                            break
            except OSError:
                pass
            raw.append(f"файл NASA {esc(s['source'])}, строка {s['line']}:<br>" +
                       (f"<code>{found}</code>" if found else "строка не найдена в файле"))
        frp = "—" if d["frp"] is None else f"{d['frp']} МВт"
        when = (f"{utc_text(d['acq_utc'])} · {kz_time(d['acq_utc'])} по UTC+5 (время Казахстана"
                + ("; до 01.03.2024 в районах пилота было UTC+6, на час больше)" if d["acq_date"] < "2024-03-01"
                   else ")"))
        conf = str(d["confidence"])
        conf += f" ({CONF_RU[conf]})" if conf in CONF_RU else ""
        kind = "—" if d["type"] is None else str(d["type"])
        kind += f" ({TYPE_RU[kind]})" if kind in TYPE_RU else ""
        self.inspector.setHtml(
            f"<b>{d['platform']}</b> · {when} · {FILTER_RU[d['daynight']].lower()}<br>"
            f"{d['lat']:.4f} N {d['lon']:.4f} E · ячейка 10 км i {d['cell_i']} j {d['cell_j']}<br>"
            f"мощность (FRP) {frp} · достоверность {esc(conf)} — класс продукта, не вероятность<br>"
            f"тип {esc(kind)}<br>"
            + (f"<b>{static_note(d['type'], d['lat'], d['lon'])}</b> (в подсчётах точка остаётся)<br>"
               if static_note(d["type"], d["lat"], d["lon"]) else "")
            + (f"маска повторяемости: {esc(static_mask.LABEL)}<br>" if static_mask.is_static(d["lat"], d["lon"]) else "")
            + f"id точки {det_id[:16]}…<br><br>"
            + self._pixel_passport(d, record) + "<br><br>"
            + self._fire_note(det_id) + "<br><br>"
            + "<br>".join(raw)
            + "<br><br>" + self._ml_note(d))

    def _fire_note(self, det_id):
        """The point's fire object (harmony.fire_objects): first and last detection, which satellites saw it, each
        with its own count. No number of fires anywhere: objects are a grouping, not fires."""
        fs = self.bus.fs
        # ponytail: grouped on the UI thread, ~0.2 s per pilot filter; move to a worker for a year of data (O(n²) per
        # dense bucket in fire_objects.group)
        if getattr(self, "_objects", (None,))[0] != fs:
            self._objects = (fs, {k: o for o in fire_objects.fire_objects(self.conn, fs) for k in o.det_ids})
        o = self._objects[1].get(det_id)
        if o is None:
            d = self.conn.execute("SELECT lat, lon FROM detection WHERE det_id=?", (det_id,)).fetchone()
            return ("<b>Очаг</b>: " + ("точка на постоянном источнике тепла, в очаги не входит"
                                       if d and static_mask.is_static(d["lat"], d["lon"]) else
                                       "точка вне очагов текущего фильтра"))
        seen = ", ".join(f"{p} (детекций {o.n_by_platform[p]})" for p in o.platforms)
        hours = fire_objects.LINK_TIME.total_seconds() / 3600
        return (f"<b>Очаг</b> — детекции рядом по месту (до {fire_objects.LINK_KM:g} км) и времени (до {hours:g} ч), "
                f"все показанные спутники вместе; это группировка, а не число пожаров<br>первая детекция "
                f"{o.first_utc:%Y-%m-%d %H:%M} UTC, последняя {o.last_utc:%Y-%m-%d %H:%M} UTC · видели: {seen} "
                f"(пиксели разные — числа детекций приборов не сравнимы)"
                + ("<br>очаг может продолжаться за датами фильтра" if o.may_be_cut else ""))

    def _pixel_passport(self, d, record):
        """Draw the point's ground footprint on the map and say in the card why one fire gives different counts.
        Size from the NASA file's scan/track (km) when stored there, otherwise the nominal pixel."""
        nominal = PIXEL_KM[d["platform"]]
        try:
            scan, track = float(record["scan"]), float(record["track"])
            if not all(math.isfinite(v) and v > 0 for v in (scan, track)):
                raise ValueError(record["scan"], record["track"])
            size = f"≈ {scan:g} × {track:g} км (вдоль скана × вдоль орбиты, из файла NASA)"
        except (TypeError, KeyError, ValueError):
            scan = track = nominal
            size = f"≈ {nominal:g} × {nominal:g} км — номинальный размер"
        heading = track_heading(d["platform"], d["daynight"], d["lat"])
        self.map.show_footprint(d["lon"], d["lat"], scan, track, d["platform"], heading)
        turn = ("" if heading is None else
                f", повёрнута по витку: {'днём спутник идёт на север' if d['daynight'] == 'D' else 'ночью спутник идёт на юг'}, "
                f"{'к западу' if heading < 0 else 'к востоку'} от меридиана на ≈ "
                f"{round(min(abs(heading), 180 - abs(heading)))}° "
                "(из наклонения орбиты; в файле NASA направления нет)")
        return (f"<b>Паспорт пикселя</b>: след на земле {size}; на карте — рамка, приблизительно{turn}<br>"
                "Почему один пожар даёт разное число точек: пиксель VIIRS около 375 м, MODIS (Aqua) около 1 км — "
                "по площади в 7 раз больше. Один пожар VIIRS часто отмечает несколькими точками, MODIS — одной или "
                "ни одной; "
                "к краю скана пиксель растягивается.")

    def _ml_note(self, d):
        y, w, _ = date.fromisoformat(d["acq_date"]).isocalendar()
        week = f"{y}-W{w:02d}"
        rows = [r for r in tools.anomaly_rows(self.conn, self.bus.fs, cell=(d["cell_i"], d["cell_j"]), iso_week=week)
                if r["platform"] == d["platform"] and r["daynight"] == d["daynight"]]
        head = (f"<b>Эксперимент ML</b> · неделя {week} · {d['platform']}, {FILTER_RU[d['daynight']].lower()} — "
                f"не замена данных, не аномалия<br>")
        if not rows:
            return head + "Оценки нет (мало истории ячейки или платформа вне модели). Неизвестно — не ноль."
        r = rows[0]
        sens = {None: "не сравнимо", True: "да — выводы S-NPP и NOAA-20 расходятся", False: "нет"}[r["source_sensitive"]]
        return head + (
            f"наблюдено в ячейке за неделю: {r['observed']}; ожидаемо по норме: {r['expected']:g} "
            f"(5–95%: {r['p_lower']:g}–{r['p_upper']:g}), если записи есть<br>"
            f"{'выше нормы, покрытие неизвестно' if r['above_norm'] else 'в пределах нормы'} · "
            f"вывод зависит от спутника: {sens}<br>модель {esc(r['model_version'])}"
            + (" · этот год входил в обучение: описание подгонки, не проверка" if r["in_training"] else ""))


STATUS_RU = {"recovered": "Восстановилась", "recovering": "Восстанавливается", "not_recovering": "Не восстанавливается",
             "cover_change": "Смена покрова", "insufficient": "Мало данных", "cropland": "Сельхозпал"}
FLAG_RU = {"reburned": "повторный пожар", "possible_logging": "возможна вырубка",
           "source_sensitive": "вывод зависит от спутника"}


def deficit_chart(deficit, tau, w=250, h=96):
    """PNG data URI: green deficit d per post-fire season as bars, the threshold tau dashed, zero line.
    Shows stored rule values only; draws nothing it would have to compute. Cached per values and theme."""
    items = tuple(sorted((int(y), v) for y, v in deficit.items()))
    return _deficit_chart(items, tau, w, h, (BG, LINE, TEXT, TEXT2))


@functools.lru_cache(maxsize=256)
def _deficit_chart(items, tau, w, h, theme):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    years, vals = [y for y, _ in items], [v for _, v in items]
    top = max([abs(v) for v in vals] + [abs(tau or 0), 1e-6]) * 1.15
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor(BG))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setFont(QFont(fonts.load(), 7))
    zero = (h - 16) / 2 + 2                             # deficits can be negative (greener than the neighbours)
    scale = (h - 20) / 2 / top
    bw = (w - 40) / max(1, len(years))
    for k, (y, v) in enumerate(zip(years, vals)):
        x = 36 + k * bw
        p.fillRect(QRectF(x + bw * 0.2, min(zero, zero - v * scale), bw * 0.6, abs(v) * scale), QColor(TEXT2))
        p.setPen(QColor(TEXT2))
        p.drawText(QRectF(x, h - 14, bw, 12), Qt.AlignCenter, str(y))
    p.setPen(QPen(QColor(LINE), 1))
    p.drawLine(QPointF(34, zero), QPointF(w - 2, zero))
    if tau is not None:
        pen = QPen(QColor(TEXT), 1, Qt.DashLine)
        p.setPen(pen)
        p.drawLine(QPointF(34, zero - tau * scale), QPointF(w - 2, zero - tau * scale))
        p.setFont(QFont("Segoe UI Variable", 8))       # Greek τ: the UI font has it, IBM Plex Mono does not
        p.drawText(QRectF(0, zero - tau * scale - 7, 32, 14), Qt.AlignRight | Qt.AlignVCenter, "τ")
    p.end()
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return "data:image/png;base64," + bytes(ba.toBase64()).decode()


EMPTY_CARD = ("<b>Ничего не выбрано</b><br>Кликните по точке на карте: откроются спутник, время и строка файла NASA. "
              "Кликните по строке календаря: её точки подсветятся на карте.")
ANALYST_HINT = ("Напишите вопрос в поле внизу и нажмите Enter. Например: «Почему у VIIRS больше обнаружений, чем "
                "у Aqua?» ИИ отвечает только по данным на экране; без сети — по правилам из базы.\n\n"
                "Пока вопроса нет, вот сводка по правилам для текущего фильтра:")
REASON_RU = {   # recovery forecast_reason (stored in English by the rules) -> label for people
    "cover changed: no recovery term": "покров сменился, срок восстановления не считается",
    "already recovered": "уже восстановилась",
    "deficit does not decrease": "дефицит не уменьшается",
    "deficit does not decrease (k <= 0)": "дефицит не уменьшается",
    "deficit reached zero": "дефицит дошёл до нуля",
    "fewer than 2 post-fire seasons or no positive first-season deficit":
        "меньше двух сезонов после пожара или в первый сезон дефицита нет",
    "decrease of the deficit is not distinguishable from zero (slope within its error)":
        "снижение дефицита в пределах погрешности"}


def rules_version_ru(v):
    m = re.fullmatch(r"recovery_rules_v(\d+)", v or "")
    return f"правила восстановления, версия {m[1]}" if m else v


def help_html():
    """F1 text. Plain words, no promises: only what the window really does."""
    rows = [("Узнать, откуда точка", "клик по точке на карте: спутник, время, файл и строка NASA"),
            ("Посмотреть один день", "клик по дню на ленте над таблицей"),
            ("Пролёты спутников", "цветные риски под лентой дней (наведите — подробности); Alt+→ и Alt+← — "
                                  "следующий и предыдущий пролёт, его точки подсвечиваются на карте"),
            ("Оставить несколько дней", "протянуть мышью по ленте дней; двойной клик возвращает весь период"),
            ("Сравнить спутники", "галочка «Шторка»: слева Aqua, справа VIIRS; линию можно тянуть"),
            ("Сравнить ячейки спутников", "переключатель вверху слева на карте: «Ячейки 10 км» или «Крупная сетка»; "
                                          "жирная рамка — ячейку видел только один спутник, а у другого в те же "
                                          "даты записи есть"),
            ("Скопировать координаты", "навести курсор на карту и нажать Ctrl+C: градусы и ячейка 10 км"),
            ("Спросить ИИ-аналитика", "кнопка «Спросить ИИ» вверху: напишите вопрос и нажмите Enter; нужен интернет, "
                                      "без него ответ по правилам"),
            ("Спросить ИИ про строку таблицы", "выделить строку календаря и нажать Ctrl+I"),
            ("Почему данным можно или нельзя верить", "вкладка «Ограничения»"),
            ("Восстановление после пожара", "вкладка «Гари»; пусто, пока данные по гари не загружены"),
            ("Ожидаемое число обнаружений (эксперимент)", "галочка «Эксперимент ML»"),
            ("Сохранить таблицу и метаданные", "кнопка «Экспорт…» или Ctrl+E"),
            ("Справка по событию в PDF", "кнопка «Справка PDF…» или Ctrl+P"),
            ("Найти любое действие", "Ctrl+K и начать печатать: «9 июня», «север», «экспорт»"),
            ("О программе", "версия, источники данных и лицензии: кнопка «О программе» внизу этого окна или Ctrl+K "
                            "«о программе»"),
            ("Показ на проекторе", "F5: светлая тема и крупный шрифт; F11: только карта"),
            ("Скрыть или показать панели", "F4 инспектор, Ctrl+B фильтры, Ctrl+J таблица")]
    table = "".join(f"<tr><td style='padding:3px 14px 3px 0'><b>{esc(a)}</b></td><td>{esc(b)}</td></tr>" for a, b in rows)
    periods = "; ".join(WINDOWS)
    return (
        "<h3>Что на экране</h3>"
        "<p><b>Карта.</b> Каждая точка — одно срабатывание спутника, а не пожар. Квадрат — Aqua, круг — S-NPP, "
        "кольцо — NOAA-20. Чем крупнее знак, тем больше мощность (FRP).</p>"
        "<p><b>Слева — фильтры.</b> Период, область пилота, спутник, день или ночь, данные (архив или оперативные), слои. Карта, таблица и ИИ "
        "всегда показывают одно и то же: то, что выбрано в фильтрах.</p>"
        "<p><b>Внизу — лента дней и календарь.</b> Строка календаря: дата, день или ночь, область, спутник. "
        "Заштрихованная строка — записей нет. Это не ноль и не «пожаров не было»: что там было, неизвестно.</p>"
        "<p><b>Справа — инспектор.</b> Открывается по клику или по F4. Вкладки: «Объект», «Аналитик», "
        "«Ограничения», «Гари».</p>"
        "<p><b>Самая нижняя строка.</b> Слева — координаты под курсором, ячейка сетки 10 км (номера i и j) и "
        "масштаб. Справа — сколько точек на карте и строк в календаре и в каком режиме работает ИИ.</p>"
        f"<h3>Что можно сделать</h3><table>{table}</table>"
        "<h3>Какие данные внутри</h3>"
        f"<p>Пилот: две области (Восток и Север) и два периода: {esc(periods)}. Источник — NASA FIRMS, файлы "
        "сверены по хешу. Границы областей — © OpenStreetMap. Программа работает без интернета; сеть нужна только "
        "ИИ-аналитику.</p>")


def recovery_html(out, conn=None):
    """Inspector tab «Гари»: rule statuses and recovery_forecast only, fixed Russian labels.
    With a DB connection each burn also gets its stored season-by-season deficit as a small bar chart."""
    if not out["rows"]:
        return ("<b>После пожара</b><br>Восстановление не рассчитано: снимки растительности для гарей в этом "
                "фильтре ещё не загружены в программу. Срок не оценён.<br><br>"
                f"<span style='color:{TEXT2}'>Когда данные будут загружены, здесь появится каждая гарь: статус "
                "по правилам, дефицит зелени по сезонам и ожидаемый срок восстановления.</span>")
    parts = []
    for r in out["rows"]:
        flags = [FLAG_RU[k] for k, v in r["flags"].items() if v]
        fc = r["recovery_forecast"]
        if fc and fc["p50"] is not None:
            rng = (f"{fc['p10']:g}–{fc['p90']:g}" if fc["p10"] is not None and fc["p90"] is not None
                   else f"около {fc['p50']:g}")
            term = (f"восстановление ожидается через {rng} сезона после пожара (P10–P90), "
                    f"{'грубая оценка по 2 сезонам' if fc['rough'] else 'кривая по ' + str(len(r['seasons_post'])) + ' сезонам'}")
        else:
            reason = r["forecast_reason"]
            term = f"срок не оценён ({esc(REASON_RU.get(reason, reason) or 'нет данных')})"
        d = "—" if r["d_last"] is None else (f"{r['d_first']:g} → {r['d_last']:g} (порог τ {r['tau']:g}, "
                                             f"разброс до пожара σ {r['sigma']:g})")
        chart = ""
        if conn is not None and r["d_last"] is not None:
            burn_id, product, vi = r["recovery_id"].rsplit("|", 2)      # a burn id may itself contain "|"
            row = conn.execute("SELECT result_json FROM recovery_result WHERE burn_id=? AND unit='area' AND product=? "
                               "AND vi=?", (burn_id, product, vi)).fetchone()
            res = json.loads(row["result_json"]) if row else {}
            if res.get("deficit"):
                chart = (f"<img src='{deficit_chart(res['deficit'], res.get('tau'))}'><br>"
                         f"<span style='color:{TEXT2}'>дефицит по сезонам после пожара; пунктир — порог τ</span><br>")
        parts.append(
            f"<b>{esc(r['name'])}</b> · пожар {r.get('first_fire_date', r['fire_date'])}"
            + (f" · повторный пожар {r['fire_date']}, расчёт от него" if r["flags"].get("reburned") else "")
            + f" · {r['sensor']}, {r['index']}<br>"
            f"Статус: <b>{STATUS_RU[r['status']]}</b>" + (f" · {', '.join(flags)}" if flags else "") + "<br>"
            f"Дефицит зелени к соседям: {d}<br>{chart}{term}<br>"
            f"контрольных точек: {r['control_points']} · {esc(rules_version_ru(r['method_version']))}<br>"
            f"<span style='color:{TEXT2}'>Причину не называем: «зелень ниже соседей», а не выпас или эрозия.</span>")
    return "<br><br>".join(parts)


def open_db(path=None):
    """Open the user DB; import the bundled pilot once, re-import if the bundled snapshot changed."""
    path = path or user_db_path()
    bundled = ingest.file_sha256(data_dir() / "pilot_v1/completion/pilot_contract.json")
    conn = db.connect(path)
    stored = db.meta(conn, "pilot_contract_sha256")
    if stored and stored != bundled and str(path) != ":memory:":
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")          # fold -wal into the main file first
        conn.close()
        old = Path(str(path) + f".{stored[:8]}.old")
        for suffix in ("", "-wal", "-shm"):                       # keep the old snapshot, never delete
            if Path(str(path) + suffix).exists():
                Path(str(path) + suffix).replace(Path(str(old) + suffix))
        conn = db.connect(path)
        stored = None
    if not stored:
        ingest.ingest_pilot(conn, data_dir() / "pilot_v1")
    layer = data_dir() / "ml/layer_v1.json"
    if layer.is_file() and db.meta(conn, "ml_layer_sha256") != ingest.file_sha256(layer):
        try:
            ingest.ingest_ml_layer(conn, layer)
        except ingest.IngestError:   # an experimental layer must never block the data; the layer stays empty
            pass
    return conn


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    smoke = argv[argv.index("--smoke") + 1] if "--smoke" in argv else None
    if "--ask" in argv:
        # Headless check of the packaged AI (key, SDK, tools, validator) on the default filter (June 2023, east).
        # Windowed exe has no console: use --out and `Start-Process -Wait -PassThru` to read the exit code.
        # Exit codes: 0 AI answer, 2 rule card (no key / no network / rejected), 3 error.
        out = Path(argv[argv.index("--out") + 1]) if "--out" in argv and argv.index("--out") + 1 < len(argv) else None
        try:
            question = argv[argv.index("--ask") + 1]
            db_file = Path(argv[argv.index("--db") + 1]) if "--db" in argv else user_db_path()
            conn = open_db(db_file)
            first = next(iter(WINDOWS.values()))
            res = analyst.ExplainService(conn, default_provider()).answer(
                question, FilterState(*first, region_ids=frozenset({"east"})))
            report, code = {"mode": res.mode, "reason": res.reason, "answer": res.answer,
                            "problems": res.problems, "seconds": round(res.seconds, 1)}, 0 if res.mode == "ai" else 2
        except Exception as e:
            report, code = {"mode": "error", "error": f"{type(e).__name__}: {e}"}, 3
        text = json.dumps(report, ensure_ascii=False)
        if out:
            out.write_text(text, encoding="utf-8")
        if sys.stdout:
            print(text)
        return code
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyleSheet(qss())
    app.setFont(QFont("Segoe UI Variable", 9))
    try:
        path = ":memory:" if smoke else user_db_path()
        win = MainWindow(open_db(path), db_path=path, persist=not smoke)
        if not smoke:
            win.restore_layout()
            seen = QSettings("SteppeShield", "HARMONY")
            if not seen.value("help_shown"):         # first start: say what is on the screen
                seen.setValue("help_shown", "1")
                QTimer.singleShot(400, win.show_help)
    except Exception as e:  # windowed exe has no console: show the reason instead of a silent crash
        if smoke:
            raise
        reason = ("HARMONY уже запущен — закройте другое окно и повторите." if isinstance(e, PermissionError)
                  else f"Не удалось открыть данные:\n{e}")
        QMessageBox.critical(None, "SteppeShield HARMONY", reason)
        return 1
    if smoke:
        win.show()
        app.processEvents()
        win.map.fit()
        app.processEvents()
        c = win.map.size()
        win.counts["map_share"] = round(c.width() * c.height() / (win.width() * win.height()), 3)   # 0.745 must not pass as 0.75
        win.counts["window"] = [win.width(), win.height()]   # map share target applies at 1920x1080
        win.grab().save(smoke)
        report = json.dumps(win.counts, ensure_ascii=False)
        Path(smoke).with_suffix(".json").write_text(report, encoding="utf-8")
        if sys.stdout:
            print(report)
        return 0
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
