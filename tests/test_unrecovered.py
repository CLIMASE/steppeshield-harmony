"""Ecologist panel "Гари, которые не восстановились": rule, sources, CSV, window (offscreen)."""
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from harmony import db, unrecovered as u  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

HEAD = "point_id,fire_year,k,y,lat,lon\n"


def veg2_csv(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="")
    f.write(HEAD + text)
    f.close()
    return f.name


def add_burn(conn, bid, status, d_last=0.08):
    conn.execute("INSERT INTO burn_area VALUES(?,?,?,?,?,?,?,?)", (bid, f"Гарь {bid}", "2021-07-01", None, None,
                                                                    "test", None, "[]"))
    for i, (lat, lon) in enumerate(((50.0, 80.0), (50.2, 80.2))):
        conn.execute("INSERT INTO recovery_point VALUES(?,?,?,?,?,?,?)", (bid, f"p{i}", "burn", lat, lon, None, None))
    res = {"status": status, "d_last": d_last, "seasons_post": [2022, 2023, 2024]}
    conn.execute("INSERT INTO recovery_result VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (bid, "area", "MOD13Q1.061", "ndvi", status, "r", "{}", json.dumps(res), "v1", "now"))


class Rule(unittest.TestCase):
    def test_lagging(self):
        self.assertTrue(u.lagging({1: 0.7, 2: 0.85, 3: 0.89}))
        self.assertFalse(u.lagging({1: 0.7, 2: 0.85, 3: 0.95}))     # latest season back to normal
        self.assertFalse(u.lagging({1: 0.7, 2: 0.95, 3: 0.85}))     # only one season below
        self.assertFalse(u.lagging({1: 0.5}))                        # one season is not enough
        self.assertFalse(u.lagging({1: 0.5, 3: 0.5}))                # seasons must be consecutive
        self.assertFalse(u.lagging({1: 0.8, 2: 0.9}))                # threshold is strict

    def test_veg2_rows(self):
        p = veg2_csv("a,2018,1,0.8,47.1,70.1\na,2018,2,0.85,47.1,70.1\na,2018,3,0.88,47.1,70.1\n"
                     "b,2018,1,0.8,48,71\nb,2018,2,0.95,48,71\nc,2018,1,0.5,49,72\nc,2018,2,,49,72\n")
        try:
            got = u.from_veg2(p)
        finally:
            os.unlink(p)
        self.assertEqual([r["id"] for r in got], ["a"])
        self.assertEqual((got[0]["fire_year"], got[0]["last_year"], got[0]["r_last"]), (2018, 2021, 0.88))
        self.assertEqual(u.from_veg2(REPO / "no_such.csv"), [])

    def test_real_veg2_file(self):
        got = u.from_veg2()                                          # shipped data/ml/burns_veg2_v1.json
        self.assertEqual(len(got), 15)                               # counted when the rule was fixed (2026-11-15)
        self.assertTrue(all(r["r_last"] < u.R_LOW and r["r_prev"] < u.R_LOW for r in got))
        if u.VEG2_CSV.is_file():                                     # full-precision source: same burns
            self.assertEqual(sorted(r["id"] for r in u.from_veg2(u.VEG2_CSV)), sorted(r["id"] for r in got))

    def test_db_statuses(self):
        conn = db.connect(":memory:")
        self.assertEqual(u.from_db(conn), [])                        # no recovery data: nothing extra
        add_burn(conn, "x", "not_recovering")
        add_burn(conn, "y", "insufficient")
        add_burn(conn, "z", "recovering")
        got = u.from_db(conn)
        self.assertEqual([r["id"] for r in got], ["x"])
        self.assertAlmostEqual(got[0]["lat"], 50.1)
        self.assertEqual((got[0]["fire_year"], got[0]["last_year"], got[0]["source"]), (2021, 2024, "recovery"))

    def test_csv(self):
        conn = db.connect(":memory:")
        add_burn(conn, "x", "not_recovering", d_last=0.0712)
        p = veg2_csv("a,2018,1,0.8,47.1,70.1\na,2018,2,0.85,47.1,70.1\n")
        try:
            data = u.to_csv(u.rows(conn, p))
        finally:
            os.unlink(p)
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", data)
        got = list(csv.DictReader(io.StringIO(data.decode("utf-8"))))
        self.assertEqual(tuple(got[0]), u.COLUMNS)
        self.assertEqual([r["id"] for r in got], ["x", "a"])
        self.assertEqual((got[0]["r_last"], got[0]["ndvi_deficit_last"], got[0]["name"]), ("", "0.071200", "Гарь x"))
        self.assertEqual((got[1]["r_last"], got[1]["last_year"]), ("0.850000", "2020"))


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class Panel(unittest.TestCase):
    def test_panel_lists_and_centres(self):
        from PySide6.QtCore import QPointF
        from harmony import app
        qapp = QApplication.instance() or QApplication([])
        conn = app.open_db(":memory:")
        win = app.MainWindow(conn)
        add_burn(conn, "x", "not_recovering")             # after the window: the recovery tab needs full results
        win.resize(1280, 800)
        win.show()
        btn = win.pills["unrecovered"]
        self.assertEqual(btn.text(), "Гари, которые не восстановились")
        self.assertTrue(btn.isVisible())
        dlg = u.open_panel(win)
        qapp.processEvents()
        n = len(dlg.items)
        self.assertGreaterEqual(n, 1)
        self.assertEqual(dlg.table.rowCount(), n)
        self.assertIn(f": {n}", dlg.findChildren(app.QLabel)[0].text())
        self.assertIn("Гарь x", dlg.table.item(0, 0).text())
        self.assertTrue(dlg.geojson_button.isVisible() and dlg.geojson_button.text() == "Экспорт GeoJSON")
        self.assertTrue(dlg.shapefile_button.isVisible() and dlg.shapefile_button.text() == "Экспорт Shapefile")
        dlg.centre(0)
        qapp.processEvents()
        r = dlg.items[dlg.table.item(0, 0).data(256)]
        x, y = app.project(r["lon"], r["lat"])
        m = win.map
        mid = m.mapToScene(m.viewport().rect().center())
        self.assertLess(abs(mid.x() - x) + abs(mid.y() - y), 5.0)    # within 5 km of the burn
        self.assertEqual(dlg.marker[0].pos(), QPointF(x, y))
        dlg.table.sortItems(3)                                         # numeric sort of R; no-R rows first
        rs = [dlg.items[dlg.table.item(i, 0).data(256)]["r_last"] for i in range(n)]
        vals = [v for v in rs if v is not None]
        self.assertEqual(vals, sorted(vals))
        self.assertEqual(rs[:len(rs) - len(vals)], [None] * (len(rs) - len(vals)))
        out = os.environ.get("HARMONY_SHOT")
        if out:
            win.grab().save(str(Path(out) / "unrecovered_map.png"))
            dlg.grab().save(str(Path(out) / "unrecovered_panel.png"))
        dlg.close()
        win.close()


if __name__ == "__main__":
    unittest.main()
