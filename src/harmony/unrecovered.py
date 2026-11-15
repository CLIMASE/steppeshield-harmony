"""Ecologist panel "Гари, которые не восстановились": burns that lag behind their unburned neighbours, measured only.

Sources (both optional; an absent source adds no rows):
- vegetation study v2, `data/ml/burns_veg2_v1.json` (built from `ml/veg2/results/rows.csv`): R_k = greenness of the
  burn relative to unburned controls in fire year + k over its pre-fire level (`ml/veg2/PREREG_VEG2.md`). R = 1: as
  green as before the fire.
- recovery rules (`recovery.py`) stored in the DB: area status `not_recovering`. `insufficient` is never listed.

Rule (DECISIONS.md, 2026-11-15): a v2 burn is listed when R < 0.9 in each of its last two measured seasons. No
forecast is used.
"""
import csv
import io
import json
import statistics
from pathlib import Path

from .paths import data_dir
from .recovery import PRIMARY_PRODUCTS

R_LOW = 0.9
RULE_RU = (f"Правило: два последних измеренных сезона подряд зелень гари ниже {R_LOW:.0%} от её уровня до пожара "
           "(относительно несгоревших соседей) или статус «не восстанавливается». Только измерения, без прогноза; "
           "«мало данных» сюда не попадает.")
VEG2_CSV = Path(__file__).resolve().parents[2] / "ml/veg2/results/rows.csv"   # full precision, checkout only
VEG2_JSON = "ml/burns_veg2_v1.json"          # under data_dir(): shipped, R_k rounded to 3 decimals
COLUMNS = ("id", "name", "lat", "lon", "fire_year", "last_year", "r_last", "r_prev", "ndvi_deficit_last", "source")
SRC_RU = {"veg2": "исследование зелени v2", "recovery": "правила восстановления"}


def lagging(series):
    """series: {k: R_k}. True when the last two measured seasons are consecutive and both have R < R_LOW."""
    ks = sorted(series)
    return len(ks) >= 2 and ks[-1] - ks[-2] == 1 and series[ks[-1]] < R_LOW and series[ks[-2]] < R_LOW


def _veg2_series(path):
    """{point_id: (meta, {k: R_k})}. JSON = the shipped data/ml/burns_veg2_v1.json (same file as the burns layer and
    the GeoJSON export, present in the exe); CSV = ml/veg2/results/rows.csv (source checkout only)."""
    burns = {}
    if path.suffix == ".json":
        for b in json.loads(path.read_text(encoding="utf-8"))["burns"]:
            burns[b["point_id"]] = (b, {k: b[f"R_{k}"] for k in (1, 2, 3) if b.get(f"R_{k}") is not None})
        return burns
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if not r["y"].strip():                # blank = not measured: never a value
                continue
            burns.setdefault(r["point_id"], (r, {}))[1][int(r["k"])] = float(r["y"])
    return burns


def from_veg2(path=None):
    path = Path(path) if path is not None else data_dir() / VEG2_JSON
    if not path.is_file():
        return []
    out = []
    for pid, (m, R) in _veg2_series(path).items():
        if lagging(R):
            ks = sorted(R)
            fy = int(m["fire_year"])
            out.append({"id": pid, "name": "", "lat": float(m["lat"]), "lon": float(m["lon"]), "fire_year": fy,
                        "last_year": fy + ks[-1], "r_last": R[ks[-1]], "r_prev": R[ks[-2]],
                        "ndvi_deficit_last": None, "source": "veg2"})
    return out


def from_db(conn):
    """Area results with status not_recovering (NDVI, first primary product present). Location = mean of burn points."""
    rank = {p: i for i, p in enumerate(PRIMARY_PRODUCTS)}
    best = {}
    for r in conn.execute("SELECT r.burn_id, r.product, r.result_json, b.name, b.fire_date FROM recovery_result r "
                          "JOIN burn_area b USING(burn_id) WHERE r.unit='area' AND r.vi='ndvi'"):
        if r["burn_id"] not in best or rank.get(r["product"], 99) < rank.get(best[r["burn_id"]]["product"], 99):
            best[r["burn_id"]] = r
    out = []
    for bid, r in best.items():
        res = json.loads(r["result_json"])
        if res.get("status") != "not_recovering":
            continue
        pts = conn.execute("SELECT lat, lon FROM recovery_point WHERE burn_id=? AND role='burn'", (bid,)).fetchall()
        if not pts:
            continue
        post = res.get("seasons_post") or []
        out.append({"id": bid, "name": r["name"], "lat": statistics.fmean(p["lat"] for p in pts),
                    "lon": statistics.fmean(p["lon"] for p in pts), "fire_year": int(r["fire_date"][:4]),
                    "last_year": post[-1] if post else None, "r_last": None, "r_prev": None,
                    "ndvi_deficit_last": res.get("d_last"), "source": "recovery"})
    return out


def rows(conn, path=None):
    return sorted(from_db(conn) + from_veg2(path), key=lambda r: (r["r_last"] is not None, r["r_last"] or 0))


def to_csv(items):
    """CSV bytes in the export convention (export.py): UTF-8, CRLF, null = empty field. ASCII header."""
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for r in items:
        w.writerow(["" if r[c] is None else (f"{r[c]:.6f}" if isinstance(r[c], float) else r[c]) for c in COLUMNS])
    return buf.getvalue().encode("utf-8")


def to_geojson(items):
    """GeoJSON bytes (RFC 7946, [lon, lat]) with the same rows and fields as to_csv."""
    from .export import geojson_bytes
    return geojson_bytes(_fc(items))


def _fc(items):
    from .export import collection, point
    feats = [point(r["lon"], r["lat"], {**{c: r[c] for c in COLUMNS if c not in ("lat", "lon")},
                                       "description_ru": f"Гарь {r['fire_year']} не восстановилась: {green_text(r)}"})
             for r in items]
    return collection(feats, "HARMONY: data/ml/burns_veg2_v1.json (ml/veg2) + DB recovery_result", RULE_RU)


def to_shapefile_zip(items):
    """Shapefile set in one .zip (shapefile.py) with the same rows and fields as to_geojson."""
    from .shapefile import zip_bytes
    return zip_bytes(_fc(items), "harmony_unrecovered_burns")


def green_text(r):
    if r["r_last"] is not None:
        return f"{r['r_last']:.0%} (до этого {r['r_prev']:.0%})"
    if r["ndvi_deficit_last"] is not None:
        return f"дефицит NDVI {r['ndvi_deficit_last']:.3f}"
    return "—"


# ---- window ------------------------------------------------------------------------------------------------------
def open_panel(win):
    """Non-modal dialog over MainWindow `win`. Row click centres win.map on the burn."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QPen
    from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                                   QTableWidget, QTableWidgetItem, QVBoxLayout)
    from .app import project

    class NumItem(QTableWidgetItem):           # sort column 3 by R, not by its text; no R sorts first
        def __lt__(self, other):
            a, b = self.data(Qt.UserRole + 1), other.data(Qt.UserRole + 1)
            return (a is not None, a or 0) < (b is not None, b or 0)

    items = rows(win.conn)
    dlg = QDialog(win)
    dlg.setAttribute(Qt.WA_DeleteOnClose)       # a closed list does not pile up under the window
    dlg.setWindowTitle("Гари, которые не восстановились")
    lay = QVBoxLayout(dlg)
    head = QLabel(f"<b>Гари, которые не восстановились: {len(items)}</b>")
    rule = QLabel(RULE_RU)
    rule.setWordWrap(True)
    lay.addWidget(head)
    lay.addWidget(rule)
    if not items:
        lay.addWidget(QLabel("Нет гарей по этому правилу в доступных данных."))
    table = QTableWidget(len(items), 6, dlg)
    table.setHorizontalHeaderLabels(["Место / координаты", "Год пожара", "Последний год", "Зелень от соседей",
                                     "Источник", "id"])
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.verticalHeader().setVisible(False)
    for i, r in enumerate(items):
        place = f"{r['lat']:.4f}, {r['lon']:.4f}" + (f" · {r['name']}" if r["name"] else "")
        cells = [place, r["fire_year"], r["last_year"], None, SRC_RU[r["source"]], r["id"]]
        for j, v in enumerate(cells):
            it = NumItem() if j == 3 else QTableWidgetItem()
            if j == 3:
                it.setText(green_text(r))
                it.setData(Qt.UserRole + 1, r["r_last"])
            elif isinstance(v, int):
                it.setData(Qt.DisplayRole, v)    # numeric sort
            else:
                it.setText("" if v is None else str(v))
            it.setData(Qt.UserRole, i)
            table.setItem(i, j, it)
    table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)   # keep our order until a header is clicked
    table.setSortingEnabled(True)
    table.resizeColumnsToContents()
    lay.addWidget(table, 1)
    marker = []

    def centre(row, _col=0):
        r = items[table.item(row, 0).data(Qt.UserRole)]
        x, y = project(r["lon"], r["lat"])
        m = win.map
        m.fitInView(QRectF(x - 40, y - 40, 80, 80), Qt.KeepAspectRatio)   # scene units are km: an 80 km frame
        m._centre_on_screen(QPointF(x, y))
        m._scale_changed()
        if not marker:
            marker.append(m.scene().addEllipse(-6, -6, 12, 12, QPen(QColor("#ff3b30"), 2), QBrush(Qt.NoBrush)))
            marker[0].setFlag(marker[0].GraphicsItemFlag.ItemIgnoresTransformations)
            marker[0].setZValue(1000)
        marker[0].setPos(x, y)
        m._cache = None                          # the map paints from a cached pixmap
        m.viewport().update()
        win.statusBar().showMessage(f"Гарь {r['id']}: {r['lat']:.5f}, {r['lon']:.5f}", 8000)

    table.cellClicked.connect(centre)
    dlg.finished.connect(lambda _: marker and win.map.scene().removeItem(marker[0]))

    def export_file(kind="csv"):
        ext, conv, label = {"csv": ("csv", to_csv, "CSV"), "geojson": ("geojson", to_geojson, "GeoJSON"),
                            "shp": ("zip", to_shapefile_zip, "Shapefile .zip")}[kind]
        path, _ = QFileDialog.getSaveFileName(dlg, f"Экспорт {label}", f"harmony_unrecovered_burns.{ext}",
                                              f"{label} (*.{ext})")
        if path:
            try:
                Path(path).write_bytes(conv(items))
                win.statusBar().showMessage(f"Экспорт: {len(items)} гарей в {path}", 8000)
            except OSError as e:
                QMessageBox.warning(dlg, "Экспорт", f"Не удалось сохранить: {e}")

    btns = QHBoxLayout()
    exp = QPushButton("Экспорт CSV")
    exp.clicked.connect(lambda: export_file("csv"))
    exp_geo = QPushButton("Экспорт GeoJSON")
    exp_geo.setToolTip("Точки WGS84 для QGIS / ArcGIS")
    exp_geo.clicked.connect(lambda: export_file("geojson"))
    exp_shp = QPushButton("Экспорт Shapefile")
    exp_shp.setToolTip("Один .zip: .shp/.shx/.dbf/.prj/.cpg, WGS84; QGIS / ArcGIS открывают его напрямую")
    exp_shp.clicked.connect(lambda: export_file("shp"))
    close = QPushButton("Закрыть")
    close.clicked.connect(dlg.close)
    btns.addStretch(1)
    btns.addWidget(exp)
    btns.addWidget(exp_geo)
    btns.addWidget(exp_shp)
    btns.addWidget(close)
    lay.addLayout(btns)
    dlg.table, dlg.items, dlg.centre, dlg.export_button, dlg.marker = table, items, centre, exp, marker
    dlg.geojson_button, dlg.shapefile_button = exp_geo, exp_shp
    dlg.resize(760, 460)
    dlg.show()
    return dlg
