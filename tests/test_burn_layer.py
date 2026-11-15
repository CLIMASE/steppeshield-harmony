"""Layer «Восстановление гарей»: shipped data matches rows.csv, colour bands, tooltip wording, toggle in the window."""
import csv
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from harmony import burn_layer  # noqa: E402

ROWS = REPO / "ml/veg2/results/rows.csv"


class Data(unittest.TestCase):
    def test_matches_rows_csv(self):
        import build_burn_layer
        burns = burn_layer.load()
        self.assertEqual(len(burns), 463)
        self.assertEqual(burns, build_burn_layer.build()["burns"])   # shipped file == rebuild from the repo
        with open(ROWS, encoding="utf-8", newline="") as f:
            self.assertEqual(sum(b[f"R_{k}"] is not None for b in burns for k in (1, 2, 3)),
                             sum(1 for _ in csv.DictReader(f)))
        self.assertTrue(all(b["fire_date"].startswith(str(b["fire_year"])) for b in burns))

    def test_bands(self):
        self.assertEqual(burn_layer.band(1.0)[0], burn_layer.band(0.95)[0])
        self.assertNotEqual(burn_layer.band(0.9499)[0], burn_layer.band(0.95)[0])
        self.assertEqual(burn_layer.band(0.85)[0], burn_layer.band(0.9)[0])
        self.assertNotEqual(burn_layer.band(0.8499)[0], burn_layer.band(0.85)[0])
        self.assertEqual(len({c for _, c, _ in burn_layer.BANDS}), 3)

    def test_latest_and_tooltip(self):
        b = {"point_id": "x", "lat": 50.0, "lon": 80.0, "fire_year": 2022, "fire_date": "2022-06-01",
             "R_1": 0.8, "R_2": 0.97, "R_3": None, "drop_q": 0.5}
        self.assertEqual(burn_layer.latest(b), (2, 0.97))
        t = burn_layer.tooltip(b)
        for s in ("2023: 0,80", "2024: 0,97", "2025: нет измерения", "до пожара = 1,00", "не прогноз",
                  "на уровне до пожара или выше", "(2024, +2 г.)"):
            self.assertIn(s, t)
        self.assertNotIn("прогноз:", t.lower())


try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


class Footprint(unittest.TestCase):
    """The 3 x 3 MOD13Q1 block each burn value was measured on (ml/veg2/PREREG_VEG2.md)."""

    def test_block_geometry(self):
        import math
        sys.path.insert(0, str(REPO / "ml" / "veg"))
        sys.path.insert(0, str(REPO / "ml" / "veg2"))
        from fetch_veg_pc import sinusoidal
        from select_fires2 import pixel_latlon
        from harmony.app import project
        for b in burn_layer.load()[::23]:
            c = burn_layer.block_lonlat(b["lat"], b["lon"])
            self.assertEqual(len(c), 4)
            h, v, row, col = sinusoidal(b["lat"], b["lon"])
            mid_lat, mid_lon = pixel_latlon(h, v, row, col)            # centre pixel = the pixel of the point
            self.assertAlmostEqual(sum(p[1] for p in c) / 4, mid_lat, places=6)
            self.assertAlmostEqual(sum(p[0] for p in c) / 4, mid_lon, places=4)
            xy = [project(*p) for p in c]                               # both projections are equal-area
            area = abs(sum(xy[i][0] * xy[i - 1][1] - xy[i - 1][0] * xy[i][1] for i in range(4))) / 2
            self.assertAlmostEqual(area, (3 * burn_layer.PIX_M / 1000) ** 2, delta=0.005)
            lons, lats = [p[0] for p in c], [p[1] for p in c]
            self.assertTrue(min(lons) < b["lon"] < max(lons) and min(lats) < b["lat"] < max(lats))


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class Toggle(unittest.TestCase):
    def test_toggle(self):
        from harmony import app
        qapp = QApplication.instance() or QApplication([])
        w = app.MainWindow(app.open_db(":memory:"))
        w.resize(1920, 1080)
        w.show()
        qapp.processEvents()
        self.assertFalse(w.burns_box.isChecked())                # off by default
        self.assertEqual(w.map.burns, [])
        w.burns_box.setChecked(True)
        self.assertEqual(len(w.map.burns), 463)
        self.assertTrue(all(i.scene() is w.map.scene() and -0.4 < i.zValue() < 0 for i in w.map.burns))
        self.assertIn("не прогноз", w.map.burns[0].toolTip())
        # zoomed in on a burn: its block replaces the triangle (translucent fill, not the opaque triangle colour)
        from PySide6.QtGui import QColor
        b = next(x for x in burn_layer.load() if burn_layer.latest(x))
        colour = QColor(burn_layer.band(burn_layer.latest(b)[1])[0])
        m = w.map

        def centre_pixel(px_per_km):
            m.resetTransform()
            m.scale(px_per_km, px_per_km)
            m.centerOn(*app.project(b["lon"], b["lat"]))
            m._cache = None
            qapp.processEvents()
            img = m.viewport().grab().toImage()
            pt = m.mapFromScene(*app.project(b["lon"], b["lat"]))
            return img.pixelColor(pt.x() * img.width() // m.viewport().width(),
                                  pt.y() * img.height() // m.viewport().height())
        far, near = centre_pixel(0.5), centre_pixel(40)
        self.assertEqual(far.name(), colour.name())                   # opaque triangle
        self.assertNotEqual(near.name(), colour.name())              # block blended over the map
        self.assertLess(abs(near.hue() - colour.hue()) if colour.saturation() > 40 else 0, 25)
        m.fit()
        img = w.grab()
        out = os.environ.get("HARMONY_BURNS_PNG")                # optional screenshot for a manual look
        if out:
            img.save(out)
        w.burns_box.setChecked(False)
        self.assertEqual(w.map.burns, [])
        w.close()


if __name__ == "__main__":
    unittest.main()
