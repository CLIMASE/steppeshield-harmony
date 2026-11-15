"""Dashboard pieces of the main window (owner's mockup, 2026-11-15): rounded glass cards over the map and in the
left column. Painted by hand (QPainter), no images except the relief crop on the satellite cards. Colours come from
the window's theme tokens (set_tokens), so the paper theme (F5) works too.
Every number on a card is one satellite's own count: satellites are never added together. An empty calendar row
is "нет" (no records, observability unknown), never 0."""
import math

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

T = {"BG": "#0E0F11", "PANEL": "#16181B", "LINE": "#2A2D31", "TEXT": "#EDEDED", "TEXT2": "#9AA0A7",
     "FOCUS": "#F2C200", "OK": "#3FB950", "STOP": "#D93A2B", "WARN": "#F28C28", "NEG": "#F28C28", "ML": "#9D7CF2",
     "dark": True}
COLORS = {"Aqua": "#F28C28", "S-NPP": "#3D8BFD", "NOAA-20": "#22B8B0"}
UI, NUM = "Segoe UI Variable Text", "Segoe UI Variable Display"


def css_family(family):
    """CSS font list: the Segoe UI Variable optical sizes fall back to plain Segoe UI (which has a Light face)."""
    return f"'{family}', 'Segoe UI'" if family in (UI, NUM) else f"'{family}', Consolas"


def set_tokens(**kw):
    T.update(kw)


def c(name, alpha=None):
    col = QColor(T[name])
    if alpha is not None:
        col.setAlpha(alpha)
    return col


def font(pt, weight=QFont.Normal, family=UI):
    f = QFont(family, pt)
    f.setWeight(weight)
    return f


def num(n):
    """3002 -> "3 002" (thin space groups, as in the mockup)."""
    return f"{n:,}".replace(",", " ")


def big_text(main, rest="", pt=24):
    """Rich text: a big light number and a grey "/7 строк" after it. A grouped number keeps its last group grey,
    as in the mockup ("142 580"): the value is unchanged, only the tail is dimmer."""
    main, tail = str(main), ""
    sep = next((ch for ch in (" ", " ") if ch in main), None)     # num() groups with a narrow space
    if sep and main.replace(sep, "").isdigit():
        head, tail = main.rsplit(sep, 1)
        main = head + sep
    fam = css_family(NUM).replace("'", "\"")             # inside a style='...' attribute
    light = f"font-family:{fam}; font-size:{pt}pt; font-weight:300"
    return (f"<span style='{light}; color:{T['TEXT']}'>{main}</span>"
            + (f"<span style='{light}; color:{T['TEXT2']}'>{tail}</span>" if tail else "")
            + f"<span style='font-family:{fam}; font-size:{round(pt * 0.5)}pt; font-weight:300; "
              f"color:{T['TEXT2']}'>{rest}</span>")


def backdrop(widget):
    """Frosted glass: the map picture under a card on the map, shrunk 1/14 (drawn back scaled up and smoothed it
    reads as a blur). None when the parent is not the map or nothing is rendered yet."""
    m = widget.parentWidget()
    cache = getattr(m, "_cache", None)
    if not cache or not hasattr(m, "viewport"):
        return None
    pm = next(iter(cache.values()))
    dpr = pm.devicePixelRatio()
    tl = m.viewport().mapFrom(m, widget.pos())
    crop = pm.copy(QRect(round(tl.x() * dpr), round(tl.y() * dpr), round(widget.width() * dpr),
                         round(widget.height() * dpr)))
    if crop.isNull():
        return None
    return crop.scaled(max(1, crop.width() // 14), max(1, crop.height() // 14), Qt.IgnoreAspectRatio,
                       Qt.SmoothTransformation)


class Card(QFrame):
    """Rounded card; children laid out by the caller. Over the map it is frosted glass (the map blurred under it,
    then the panel colour); in the left column it is the plain panel colour."""

    def __init__(self, parent=None, radius=18, alpha=228):
        super().__init__(parent)
        self.radius, self.alpha = radius, alpha
        self.tint = None                     # optional colour wash (alert items)
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, self.radius, self.radius)
        glass = backdrop(self) if self.alpha else None
        if glass is not None:
            p.save()
            p.setClipPath(path)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.drawPixmap(r, glass, QRectF(glass.rect()))
            p.restore()
            p.fillPath(path, c("PANEL", min(self.alpha, 196 if T["dark"] else 214)))
        else:
            p.fillPath(path, c("PANEL", self.alpha))
        if self.tint is not None:
            p.fillPath(path, self.tint)
        p.setPen(QPen(QColor(255, 255, 255, 22) if T["dark"] else QColor(0, 0, 0, 34), 1))
        p.drawPath(path)


def _css(color, pt, weight, family):
    """Label style: the app stylesheet sets font-size on every QWidget, so the size must be in the label's own
    stylesheet (setFont alone would be overridden)."""
    w = weight.value if hasattr(weight, "value") else int(weight)
    return (f"color: {T[color]}; background: transparent; border: none; font-family: {css_family(family)}; "
            f"font-size: {pt}pt; font-weight: {w};")


def label(text, pt=9, color="TEXT", weight=QFont.Normal, family=UI, wrap=False):
    lab = QLabel(text)
    lab.setStyleSheet(_css(color, pt, weight, family))
    lab.setWordWrap(wrap)
    lab.setProperty("tok", (color, pt, weight.value if hasattr(weight, "value") else int(weight), family))
    return lab


def restyle(widget):
    """Re-apply token colours to labels made by label() after a theme switch."""
    for lab in widget.findChildren(QLabel):
        tok = lab.property("tok")
        if tok:
            color, pt, weight, family = tok
            lab.setStyleSheet(_css(color, pt, weight, family))


class Arrow(QToolButton):
    """The small "↗" in a card's corner: opens the full view of that card."""

    def __init__(self, tip, parent=None):
        super().__init__(parent)
        self.setText("↗")
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoRaise(True)
        self.setStyleSheet(f"QToolButton {{ color: {T['TEXT2']}; border: none; background: transparent; font-size: 11pt; }}"
                           f"QToolButton:hover {{ color: {T['TEXT']}; }}")


def title_row(text, arrow_tip=None, right=None):
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(label(text, 10, "TEXT", QFont.Normal))
    row.addStretch(1)
    if right is not None:
        row.addWidget(right)
    arrow = Arrow(arrow_tip) if arrow_tip else None
    if arrow:
        row.addWidget(arrow)
    return row, arrow


class Pill(QPushButton):
    """Tab pill of the top bar (Карта, Календарь, …): the open view is a filled capsule."""

    def __init__(self, text):
        super().__init__(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.compact = False
        self.restyle()

    def set_compact(self, on):
        """Narrow map (inspector open on a small screen): less padding so the bar clears the icon buttons."""
        if on != self.compact:
            self.compact = on
            self.restyle()

    def restyle(self):
        self.setStyleSheet(
            f"QPushButton {{ color: {T['TEXT2'] if self.isCheckable() else T['TEXT']}; background: transparent; "
            f"border: 1px solid {'transparent' if self.isCheckable() else c('LINE').name()}; "
            f"border-radius: 15px; padding: {'6px 8px' if self.compact else '6px 14px'}; font-family: {css_family(UI)}; "
            f"font-size: 9pt; }}"
            f"QPushButton:hover {{ color: {T['TEXT']}; }}"
            f"QPushButton:checked {{ color: {T['TEXT']}; background: {c('LINE').name()}; "
            f"border: 1px solid {c('TEXT2', 70).name(QColor.HexArgb)}; }}")


class Chip(QLabel):
    """Rounded chip of the left column: "3 002  S-NPP" (a number and its grey name)."""

    def __init__(self, text, tip=""):
        super().__init__(text)
        self.setAlignment(Qt.AlignCenter)
        self.setToolTip(tip)
        self.setMinimumHeight(34)
        self.value = None
        self.restyle()

    def set_value(self, value, name):
        self.value = (value, name)
        self.setText(f"<span style='color:{T['TEXT']}'>{value}</span>&nbsp;&nbsp;"
                     f"<span style='color:{T['TEXT2']}'>{name}</span>")

    def restyle(self):
        self.setStyleSheet(f"color: {T['TEXT']}; background: {c('PANEL').name()}; border: 1px solid "
                           f"{c('LINE').name()}; border-radius: 17px; padding: 0 8px; font-size: 9pt;")
        if self.value:
            self.set_value(*self.value)


class Glyph(QWidget):
    """Painted status glyph: "ok" (green check in a circle) or "stop" (red triangle with "!")."""

    def __init__(self, kind, size=16):
        super().__init__()
        self.kind = kind
        self.setFixedSize(size, size)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.width()
        if self.kind == "ok":
            p.setBrush(c("OK"))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(1, 1, s - 2, s - 2))
            p.setPen(QPen(QColor("#0E0F10"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(s * .3, s * .52), QPointF(s * .45, s * .67), QPointF(s * .72, s * .36)])
        else:
            tri = QPainterPath()
            tri.moveTo(s / 2, 1.5)
            tri.lineTo(s - 1, s - 2)
            tri.lineTo(1, s - 2)
            tri.closeSubpath()
            p.fillPath(tri, c("STOP"))
            p.setPen(QPen(QColor("#FFFFFF"), 1.6, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(s / 2, s * .38), QPointF(s / 2, s * .62))
            p.drawPoint(QPointF(s / 2, s * .76))


class StatusCard(Card):
    def __init__(self, kind, text, tip=""):
        super().__init__(radius=14)
        self.setToolTip(tip)
        self.tip = tip
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.addWidget(Glyph(kind))
        lay.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(label(text, 9, "TEXT"))
        row.addStretch(1)
        self.value = label("0", 22, "TEXT", QFont.Light, NUM)
        row.addWidget(self.value)
        lay.addLayout(row)
        self.setMinimumHeight(92)


class PassLanes(QWidget):
    """One lane per satellite over 00–24 h UTC; a tick at each observed pass (time of day, all days of the period)."""

    def __init__(self):
        super().__init__()
        self.lanes = []                       # [(platform, [hour floats])]
        self.setMinimumHeight(118)

    def set(self, lanes):
        self.lanes = lanes
        self.setMinimumHeight(18 * len(lanes) + 28)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(font(8))
        x0, x1 = 58, self.width() - 4
        for k, (plat, hours) in enumerate(self.lanes):
            y = 4 + 18 * k
            p.setPen(c("TEXT"))
            p.drawText(QRectF(0, y, 56, 14), Qt.AlignLeft | Qt.AlignVCenter, plat)
            track = QRectF(x0, y + 4, x1 - x0, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(c("LINE"))
            p.drawRoundedRect(track, 3, 3)
            p.setBrush(QColor(COLORS.get(plat, T["TEXT"])))
            for h in hours:
                x = x0 + (x1 - x0) * h / 24
                p.drawRoundedRect(QRectF(x - 1.5, y + 2, 3, 10), 1.5, 1.5)
        y = 4 + 18 * len(self.lanes) + 2
        p.setPen(c("TEXT2"))
        for h in (0, 6, 12, 18, 24):
            x = x0 + (x1 - x0) * h / 24
            p.drawText(QRectF(x - 12, y, 24, 12), Qt.AlignCenter, f"{h:02d}")


class SatIllustration(QWidget):
    """Relief crop with the satellite's ground track across it and the satellite as a dot; dashed when stopped."""

    def __init__(self, heading, stopped, relief=None):
        super().__init__()
        self.heading, self.stopped, self.relief = heading, stopped, relief
        self.setMinimumHeight(70)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        p.setClipPath(path)
        if self.relief is not None and not self.relief.isNull():
            p.drawPixmap(r, self.relief, QRectF(self.relief.rect()))
            if T["dark"]:
                p.fillPath(path, c("BG", 130))       # muted, like the map's basemap
        else:
            p.fillPath(path, c("LINE"))
        a = math.radians(self.heading)               # clockwise from north; screen y points down
        dx, dy = math.sin(a), -math.cos(a)
        cx, cy, L = r.center().x(), r.center().y(), r.width()
        pen = QPen(QColor(255, 255, 255, 230), 1.4)
        if self.stopped:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.drawLine(QPointF(cx - dx * L, cy - dy * L), QPointF(cx + dx * L, cy + dy * L))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        d = 0.28 if not self.stopped else 0.55       # where the satellite is drawn along the track
        p.drawEllipse(QPointF(cx + dx * L * d, cy + dy * L * d), 5, 5)


class SatCard(Card):
    """A satellite: name, instrument and launch year, track illustration, status badge, pixel size. Click toggles
    the satellite in the filter (the card dims when it is off)."""
    toggled = Signal(str, bool)
    opened = Signal(str)

    def __init__(self, platform, instrument, year, pixel, heading, stopped, relief, stop_text=""):
        super().__init__(radius=14)
        self.platform, self.on = platform, True
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 9, 10, 9)
        lay.setSpacing(6)
        row, arrow = title_row(platform, f"{platform}: строки календаря этого спутника")
        arrow.clicked.connect(lambda: self.opened.emit(platform))
        lay.addLayout(row)
        self.last = label("", 7, "TEXT2", family="IBM Plex Mono")
        self.last.setToolTip("Последняя запись этого спутника в фильтре, время Казахстана (UTC+5)")
        lay.addWidget(self.last)
        lay.addWidget(SatIllustration(heading, stopped, relief), 1)
        bottom = QHBoxLayout()
        self.kind = "stop" if stopped else "ok"
        self.badge = QLabel("Остановлен" if stopped else "Без остановки")
        self.restyle()
        self.badge.setToolTip(stop_text)
        bottom.addWidget(self.badge)
        bottom.addStretch(1)
        bottom.addWidget(label(pixel, 7, "TEXT2", family="IBM Plex Mono"))
        bottom.itemAt(bottom.count() - 1).widget().setToolTip(f"{instrument}, на орбите с {year}; пиксель {pixel}")
        lay.addLayout(bottom)
        self.setMinimumHeight(156)
        self.setToolTip(f"Клик — {'убрать' if self.on else 'вернуть'} {platform} в фильтре")

    BADGE = {"ok": ("Без остановки", "OK"), "stop": ("Остановлен", "STOP"), "none": ("Нет данных", "TEXT2")}

    def set_status(self, kind, tip):
        """Status in the filter's period: "ok", "stop" (delivery stopped inside it) or "none" (no rows in it)."""
        self.kind = kind
        self.badge.setText(self.BADGE[kind][0])
        self.badge.setToolTip(tip)
        self.restyle()

    def set_last(self, text):
        self.last.setText(text)

    def restyle(self):
        """Outlined status pill, as in the mockup; the text colour keeps 4.5:1 on the card in both themes."""
        col = QColor(T[self.BADGE[self.kind][1]])
        txt = col.lighter(135) if T["dark"] and self.kind == "stop" else col if T["dark"] else col.darker(165)
        edge = QColor(txt)
        edge.setAlpha(120)
        self.badge.setStyleSheet(f"color: {txt.name()}; background: transparent; border: 1px solid "
                                 f"{edge.name(QColor.HexArgb)}; border-radius: 9px; padding: 1px 8px; font-size: 7pt;")

    def set_on(self, on):
        self.on = on
        self.alpha = 228 if on else 120
        for w in self.findChildren(QWidget):
            w.setEnabled(on)
        self.setToolTip(f"Клик — {'убрать' if on else 'вернуть'} {self.platform} в фильтре")
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.toggled.emit(self.platform, not self.on)


class CalendarGrid(QWidget):
    """Calendar card body: one row per satellite × day/night, one column per day. A cell is that satellite's own
    count over the chosen areas; "нет" (hatched) = no records, observability unknown; "—" = no row in the filter.
    Click a cell = select its calendar rows."""
    picked = Signal(str, str, str)               # date, daynight, platform

    def __init__(self):
        super().__init__()
        self.days, self.lines, self.cells = [], [], {}
        self.sel = None
        self.setMinimumHeight(140)
        self.setMouseTracking(True)

    def set(self, rows, days, platforms):
        """rows: calendar row dicts of the filter; days: iso dates of the window; platforms: shown, legend order."""
        cells = {}
        for r in rows:
            k = (r["date_utc"], r["daynight"], r["platform"])
            n = r["positive_count"]
            prev = cells.get(k, "absent")
            if n is None:
                cells[k] = prev if isinstance(prev, int) else None     # a counted region outweighs an empty one
            else:
                cells[k] = (prev if isinstance(prev, int) else 0) + n
        self.cells, self.days = cells, days
        self.lines = [(p, dn) for p in platforms for dn in ("D", "N")
                      if any((d, dn, p) in cells for d in days)]
        self.setMinimumHeight(24 + 26 * len(self.lines))
        self.update()

    def _geom(self):
        lw = 92
        cw = (self.width() - lw) / max(1, len(self.days))
        return lw, cw, 22, 26

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        lw, cw, top, rh = self._geom()
        p.setFont(font(8))
        p.setPen(c("TEXT2"))
        p.drawText(QRectF(0, 0, lw, top - 4), Qt.AlignLeft | Qt.AlignVCenter, "Прибор")
        for k, d in enumerate(self.days):
            p.drawText(QRectF(lw + k * cw, 0, cw, top - 4), Qt.AlignCenter, f"{d[8:10]}.{d[5:7]}")
        top_n = max([v for v in self.cells.values() if isinstance(v, int)] + [1])
        for row, (plat, dn) in enumerate(self.lines):
            y = top + row * rh
            p.setPen(c("TEXT"))
            p.setFont(font(8, QFont.DemiBold))
            p.drawText(QRectF(0, y, lw, rh - 4), Qt.AlignLeft | Qt.AlignVCenter,
                       f"{plat} · {'день' if dn == 'D' else 'ночь'}")
            p.setFont(font(8, family="IBM Plex Mono"))
            for k, d in enumerate(self.days):
                cell = QRectF(lw + k * cw + 2, y + 1, cw - 4, rh - 4)
                v = self.cells.get((d, dn, plat), "absent")
                path = QPainterPath()
                path.addRoundedRect(cell, 6, 6)
                if v is None:                    # no records: hatched, never a zero
                    p.fillPath(path, c("LINE", 150))
                    p.save()
                    p.setClipPath(path)
                    p.fillRect(cell, QBrush(c("TEXT2", 90), Qt.BDiagPattern))
                    p.restore()
                    p.setPen(c("TEXT2"))
                    p.drawText(cell, Qt.AlignCenter, "нет")
                elif v == "absent":
                    p.fillPath(path, c("LINE", 70))
                    p.setPen(c("TEXT2"))
                    p.drawText(cell, Qt.AlignCenter, "—")
                else:
                    col = QColor(COLORS.get(plat, T["TEXT"]))
                    col.setAlpha(34 + round(116 * math.log1p(v) / math.log1p(top_n)) if v else 34)
                    p.fillPath(path, col)
                    p.setPen(c("TEXT"))
                    p.drawText(cell, Qt.AlignCenter, num(v))
                if self.sel == (d, dn, plat):
                    p.setPen(QPen(c("FOCUS"), 1.5))
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(path)

    def cell_at(self, pos):
        lw, cw, top, rh = self._geom()
        k, row = math.floor((pos.x() - lw) / cw), math.floor((pos.y() - top) / rh)
        if pos.x() < lw or not (0 <= k < len(self.days)) or not (0 <= row < len(self.lines)):
            return None
        plat, dn = self.lines[row]
        return self.days[k], dn, plat

    def mouseMoveEvent(self, e):
        hit = self.cell_at(e.position())
        self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)
        if hit:
            v = self.cells.get(hit, "absent")
            what = ("нет записей — наблюдаемость неизвестна, не ноль" if v is None else
                    "строки в фильтре нет" if v == "absent" else f"обнаружений: {v}")
            self.setToolTip(f"{hit[0]} · {hit[2]} · {'день' if hit[1] == 'D' else 'ночь'}: {what}")

    def mouseReleaseEvent(self, e):
        hit = self.cell_at(e.position())
        if hit and self.cells.get(hit, "absent") != "absent":
            self.sel = hit
            self.update()
            self.picked.emit(*hit)


def _day_label(d):
    return f"{d[8:10]}.{d[5:7]}"


class DayLines(QWidget):
    """Left KPI card chart: one line per satellite over the days of the period, each on the same linear scale but
    never added up. A day without records is a gap in the line (unknown), never a drop to zero."""

    def __init__(self):
        super().__init__()
        self.days, self.series = [], {}
        self.setMinimumHeight(112)

    def set(self, days, series):
        self.days, self.series = days, series
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(font(7))
        fm = p.fontMetrics()
        vals = [v for s in self.series.values() for v in s if v]
        top = max(vals + [1])
        x0, x1, y0, y1 = 2, self.width() - 34, 8, self.height() - 18
        p.setPen(QPen(c("TEXT2", 110), 1, Qt.DashLine))            # the period's highest daily value
        p.drawLine(QPointF(x0, y0), QPointF(x1, y0))
        p.setPen(QPen(c("LINE"), 1))
        p.drawLine(QPointF(x0, y1), QPointF(x1, y1))
        p.setPen(c("TEXT2"))
        p.drawText(QRectF(x1 + 4, y0 - 7, 34, 14), Qt.AlignLeft | Qt.AlignVCenter, num(top))
        p.drawText(QRectF(x1 + 4, y1 - 7, 34, 14), Qt.AlignLeft | Qt.AlignVCenter, "0")
        n = len(self.days)
        if not n:
            return
        xs = [x0 + (x1 - x0) * (k + 0.5) / n for k in range(n)]
        step = max(1, math.ceil(n / max(1, (x1 - x0) // (fm.horizontalAdvance("00.00") + 8))))
        for k in range(0, n, step):
            p.drawText(QRectF(xs[k] - 20, y1 + 3, 40, 13), Qt.AlignCenter, _day_label(self.days[k]))
        for plat, vs in self.series.items():
            col = QColor(COLORS.get(plat, T["TEXT"]))
            p.setPen(QPen(col, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            pts = [None if not v else QPointF(xs[k], y1 - (y1 - y0) * v / top) for k, v in enumerate(vs)]
            for a_, b_ in zip(pts, pts[1:]):
                if a_ is not None and b_ is not None:
                    p.drawLine(a_, b_)
            p.setBrush(c("PANEL"))
            for pt in pts:
                if pt is not None:
                    p.drawEllipse(pt, 2.6, 2.6)


class DayChart(QWidget):
    """Bottom chart card "Детекций по дням": one satellite (the lead one, named on the card) per day — its value over
    a light bar at that height and the change from the day before; the other satellites as thin lines behind, each
    its own. A day without records says "нет", and no change is computed across it."""

    def __init__(self):
        super().__init__()
        self.items, self.days, self.series, self.lead = [], [], {}, None
        self.setMinimumHeight(104)
        self.setToolTip("Логарифмическая шкала; числа — точные значения")

    def set(self, items, days=(), series=None, lead=None):
        """items: [(platform, total)] each satellite's own total, largest first (never a sum)."""
        self.items, self.days, self.series = items, list(days), series or {}
        self.lead = lead if lead in self.series else (items[0][0] if items else None)
        self.update()

    @staticmethod
    def _y(v, top, y0, y1):
        """Log scale: one big day must not flatten the others (the labels carry the exact values)."""
        return y1 - (y1 - y0) * math.log1p(v) / math.log1p(top)

    @staticmethod
    def delta(prev, cur):
        """Change from the day before in %, or None when either day has no records."""
        if not prev or not cur:
            return None
        return round(100 * (cur - prev) / prev)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n = len(self.days)
        if not n or self.lead is None:
            return
        vals = [v for s in self.series.values() for v in s if v]
        top = max(vals + [1])
        x0, x1, y0, y1 = 0, self.width(), 20, self.height() - 34    # log scale: no axis, every value is labelled
        cw = (x1 - x0) / n
        for k in range(1, n):                                      # day separators, as the mockup's thin ticks
            p.setPen(QPen(c("LINE"), 1, Qt.DotLine))
            p.drawLine(QPointF(x0 + k * cw, y0), QPointF(x0 + k * cw, y1))
        for plat, vs in self.series.items():                       # the others, faint, each its own line
            if plat == self.lead:
                continue
            col = QColor(COLORS.get(plat, T["TEXT"]))
            col.setAlpha(150)
            p.setPen(QPen(col, 1.2))
            pts = [None if not v else QPointF(x0 + (k + 0.5) * cw, self._y(v, top, y0, y1)) for k, v in enumerate(vs)]
            for a_, b_ in zip(pts, pts[1:]):
                if a_ is not None and b_ is not None:
                    p.drawLine(a_, b_)
        lead = self.series[self.lead]
        for k, v in enumerate(lead):
            x = x0 + k * cw
            if not v:
                p.setPen(c("TEXT2"))
                p.setFont(font(8))
                p.drawText(QRectF(x + 4, y1 - 18, cw - 6, 16), Qt.AlignLeft | Qt.AlignVCenter, "нет")
                continue
            y = self._y(v, top, y0, y1)
            d = self.delta(lead[k - 1] if k else None, v)
            up = d is None or d >= 0
            p.setPen(QPen(c("TEXT") if up else c("NEG"), 2, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(QPointF(x + 4, y), QPointF(x + cw - 4, y))
            p.setFont(font(9, QFont.Light, NUM))
            p.setPen(c("TEXT"))
            p.drawText(QRectF(x + 4, y - 18, cw - 6, 16), Qt.AlignLeft | Qt.AlignBottom, num(v))
            p.setFont(font(7))
            p.setPen(c("TEXT2") if up else c("NEG"))
            p.drawText(QRectF(x + 4, y + 2, cw - 6, 13), Qt.AlignLeft | Qt.AlignTop,
                       "—" if d is None else (f"{d:+d}%" if cw < 56 else f"{d:+d} %").replace("-", "−"))
        p.setFont(font(7))
        p.setPen(c("TEXT2"))
        for k, day in enumerate(self.days):
            p.drawText(QRectF(x0 + k * cw + 4, self.height() - 13, cw - 6, 13), Qt.AlignLeft | Qt.AlignVCenter,
                       _day_label(day))


def group_title(text, count):
    """Warnings group header: "Остановки доставки  (1)"."""
    return label(f"{text}<span style='color:{T['TEXT2']}'>&nbsp;&nbsp;({count})</span>", 9, "TEXT")


class AlertItem(Card):
    """One warning: a numbered badge (how many rows or objects it is about), the title, when, and the details.
    Tinted with its colour (stop red, empty orange, ML violet) over a dark brown, as in the mockup."""
    clicked = Signal()

    def __init__(self, color, title, sub, tip="", badge=None, when=""):
        super().__init__(radius=14, alpha=0)
        self.color = color
        tint = QColor(color)
        tint.setAlpha(46 if T["dark"] else 30)
        self.tint = tint
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 10)
        lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        b = QLabel("" if badge is None else str(badge))
        dark_text = QColor(color).lightness() > 120               # white on red, dark on orange / violet: 4.5:1
        b.setStyleSheet(f"color: {'#16181B' if dark_text else '#FFFFFF'}; background: {color}; border-radius: 8px; "
                        f"padding: 0 5px; font-size: 7pt; font-weight: 600; min-width: 6px;")
        b.setFixedHeight(16)
        b.setAlignment(Qt.AlignCenter)
        top.addWidget(b, 0, Qt.AlignTop)
        top.addWidget(label(title, 9, "TEXT", wrap=True), 1)
        lay.addLayout(top)
        self.when = label(when, 7, "TEXT2")
        self.when.setContentsMargins(24, 0, 0, 0)
        if when:
            lay.addWidget(self.when)
        self.sub = label(sub, 8, "TEXT2", wrap=True)
        self.sub.setContentsMargins(24, 2, 0, 0)
        if sub:
            lay.addWidget(self.sub)

    def set_compact(self, on):
        """Short of room (small screens): the details go to the tooltip, the title and badge stay."""
        self.sub.setVisible(not on and bool(self.sub.text()))
        if on and self.sub.text() and self.sub.text() not in self.toolTip():
            self.setToolTip((self.toolTip() + "\n" if self.toolTip() else "") + self.sub.text())

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)
        p.fillPath(path, QColor(58, 40, 36, 150) if T["dark"] else QColor(120, 70, 50, 26))
        p.fillPath(path, self.tint)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


class IconButton(QToolButton):
    """Round icon button on the map: "search", "layers" or "bell" (with a red dot when there are alerts)."""

    def __init__(self, icon, tip, parent=None):
        super().__init__(parent)
        self.icon_name, self.dot = icon, False
        self.setToolTip(tip)
        self.setFixedSize(QSize(38, 38))
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet("QToolButton { border: none; background: transparent; }")

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(255, 255, 255, 24) if T["dark"] else QColor(0, 0, 0, 40), 1))
        p.setBrush(c("PANEL", 235 if self.underMouse() else 205))
        p.drawEllipse(r)
        p.setPen(QPen(c("TEXT"), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        cx, cy = r.center().x(), r.center().y()
        if self.icon_name == "search":
            p.drawEllipse(QPointF(cx - 2, cy - 2), 5.5, 5.5)
            p.drawLine(QPointF(cx + 2.2, cy + 2.2), QPointF(cx + 6, cy + 6))
        elif self.icon_name == "layers":
            for dy in (-3, 2):
                path = QPainterPath()
                path.moveTo(cx, cy - 5 + dy)
                path.lineTo(cx + 7, cy - 1 + dy)
                path.lineTo(cx, cy + 3 + dy)
                path.lineTo(cx - 7, cy - 1 + dy)
                path.closeSubpath()
                p.drawPath(path)
        elif self.icon_name == "bell":
            path = QPainterPath()
            path.moveTo(cx - 6, cy + 4)
            path.cubicTo(cx - 4, cy + 2, cx - 5, cy - 7, cx, cy - 7)
            path.cubicTo(cx + 5, cy - 7, cx + 4, cy + 2, cx + 6, cy + 4)
            path.closeSubpath()
            p.drawPath(path)
            p.drawLine(QPointF(cx - 1.5, cy + 6.5), QPointF(cx + 1.5, cy + 6.5))
            if self.dot:
                p.setPen(Qt.NoPen)
                p.setBrush(c("STOP"))
                p.drawEllipse(QPointF(cx + 7, cy - 7), 3.5, 3.5)
        elif self.icon_name == "help":
            p.setFont(font(11, QFont.DemiBold))
            p.drawText(r, Qt.AlignCenter, "?")

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class ZoomPill(QWidget):
    """+ / fit / − as three small round glass buttons."""
    zoom_in, zoom_out, fit = Signal(), Signal(), Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.buttons = []
        for text, sig, tip in (("+", self.zoom_in, "Приблизить"), ("⌖", self.fit, "Показать все точки фильтра"),
                               ("−", self.zoom_out, "Отдалить")):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(34, 34)
            b.clicked.connect(sig.emit)
            lay.addWidget(b)
            self.buttons.append(b)
        self.restyle()
        self.setFixedHeight(34)

    def restyle(self):
        edge = "rgba(255,255,255,0.10)" if T["dark"] else "rgba(0,0,0,0.14)"
        for b in self.buttons:
            b.setStyleSheet(f"QToolButton {{ color: {T['TEXT']}; border: 1px solid {edge}; border-radius: 17px; "
                            f"background: {c('PANEL', 205).name(QColor.HexArgb)}; font-size: 12pt; }} "
                            f"QToolButton:hover {{ color: {T['FOCUS']}; }}")


class FireMarker(QWidget):
    """White disc with a flame and a dashed ring: the largest fire object (a grouping, not a count of fires)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(124, 124)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx = cy = 62
        pen = QPen(QColor(255, 255, 255, 150), 1, Qt.DashLine)
        p.setPen(pen)
        p.setBrush(QColor(255, 255, 255, 18))
        p.drawEllipse(QPointF(cx, cy), 52, 52)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#F2F2F0"))
        p.drawEllipse(QPointF(cx, cy), 15, 15)
        flame = QPainterPath()
        flame.moveTo(cx, cy - 8)
        flame.cubicTo(cx + 7, cy - 1, cx + 6, cy + 7, cx, cy + 8)
        flame.cubicTo(cx - 6, cy + 7, cx - 6, cy, cx - 2, cy - 3)
        flame.cubicTo(cx - 1, cy, cx + 1, cy - 4, cx, cy - 8)
        p.setBrush(QColor("#1A1A1A"))
        p.drawPath(flame)


class DetRing(QWidget):
    """Selected detection: a small light disc in a dashed radius circle (the mockup's selected-object mark)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(96, 96)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.color = QColor("#FFFFFF")

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx = cy = 48
        p.setPen(QPen(QColor(255, 255, 255, 170) if T["dark"] else QColor(0, 0, 0, 150), 1, Qt.DashLine))
        p.setBrush(QColor(255, 255, 255, 22) if T["dark"] else QColor(0, 0, 0, 14))
        p.drawEllipse(QPointF(cx, cy), 44, 44)
        p.setPen(QPen(QColor("#FFFFFF"), 2))
        p.setBrush(self.color)
        p.drawEllipse(QPointF(cx, cy), 7, 7)
