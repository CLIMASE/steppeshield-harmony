"""Map context layers (basemap.py, data/basemap): loaders, toggles, z-order, sources line. Offscreen Qt."""
import json
import math
import os
import sys
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
DATA = REPO / "data" / "basemap"

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # app tests need PySide6 (installed in CI)
    QApplication = None


class Files(unittest.TestCase):
    def test_vector_file(self):
        d = json.loads((DATA / "vector_v1.json").read_text(encoding="utf-8"))
        self.assertEqual(d["license"], "public domain")
        names = {t["name"] for t in d["towns"]}
        centres = {t["name"] for t in d["towns"] if t["tier"] == 0}
        self.assertEqual(len(centres), 20)                    # 3 cities + 17 oblast centres (2022)
        self.assertTrue({"Астана", "Алматы", "Семей", "Конаев", "Жезказган"} <= centres)
        self.assertFalse({"Нур-Султан", "Алма-Ата"} & names)  # old names replaced
        self.assertTrue(d["rivers"] and d["lakes"])
        for t in d["towns"]:
            self.assertTrue(46 <= t["lon"] <= 88 and 40 <= t["lat"] <= 56, t)

    def test_files_small(self):
        for f in DATA.iterdir():
            self.assertLess(f.stat().st_size, 15_000_000 if f.name.startswith("imagery") else 3_000_000, f.name)

    def test_imagery_meta(self):
        path = DATA / "imagery_v1.json"
        if not path.exists():
            self.skipTest("imagery layer not built")
        m = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("MCD43A4", m["source"])
        self.assertIn("doi:10.5067/MODIS/MCD43A4.061", m["source"])
        self.assertIn("no restrictions on use", m["license"])
        self.assertEqual(len(m["dates"]), 4)
        self.assertLess(m["missing_px_after_fill"], 0.005 * m["size_px"][0] * m["size_px"][1])   # grey gaps < 0.5 %
        from PySide6.QtGui import QImage
        img = QImage(str(DATA / "imagery_v1.jpg"))
        self.assertEqual([img.width(), img.height()], m["size_px"])


class ImageryBuilder(unittest.TestCase):
    """scripts/build_basemap.py imagery steps on a tiny fake MODIS tile (no network)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(REPO / "scripts"))
        import build_basemap
        cls.b = build_basemap

    def test_resample_composite_fill_stretch(self):
        import numpy as np
        b = self.b
        n = 12                                                   # 12 px per tile side (real: 1200)
        tile = np.zeros((n, n, 3), np.int16)
        tile[..., 0] = np.arange(n)[None, :] * 100               # band 0 = column x 100
        tile[..., 1] = np.arange(n)[:, None] * 100               # band 1 = row x 100
        tile[..., 2] = b.NODATA
        tile[3, 4, 2] = 500
        grid = b.imagery_grid((62.0, 45.5, 64.0, 47.0), km=5.0)   # inside tile h22 v04
        out = b.resample({(22, 4): tile}, grid, km=5.0)
        H, W = grid[3], grid[2]
        self.assertEqual(out.shape, (H, W, 3))
        x0, y0 = grid[:2]
        for r, c in ((0, 0), (H // 2, W // 3), (H - 1, W - 1)):   # each output pixel = tile pixel under its centre
            lon = math.degrees((x0 + (c + 0.5) * 5) / (b.R_KM * b.C50))
            lat = math.degrees(math.asin(-(y0 + (r + 0.5) * 5) * b.C50 / b.R_KM))
            sx = b.R_M * math.radians(lon) * math.cos(math.radians(lat))
            sy = b.R_M * math.radians(lat)
            px = b.TILE_M / n
            col = int((sx - (b.X_MIN + 22 * b.TILE_M)) // px)
            row = int(((b.Y_MAX - 4 * b.TILE_M) - sy) // px)
            self.assertEqual((out[r, c, 0], out[r, c, 1]), (col * 100, row * 100))
        self.assertTrue((out[..., 2] == -1).sum() > 0)            # NODATA -> -1
        self.assertTrue((b.resample({(23, 4): tile}, grid, km=5.0) == -1).all())   # no tile under the grid

        stack = np.array([[[[100, -1, 7]]], [[[300, -1, -1]]], [[[200, 50, -1]]]])
        self.assertEqual(b.composite(stack)[0, 0].tolist(), [200, 50, 7])          # median of the valid dates
        self.assertEqual(b.composite(np.full((2, 1, 1, 1), -1))[0, 0, 0], -1)

        rgb = np.full((3, 3, 3), 1000)
        rgb[1, 1] = -1
        filled, left = b.fill(rgb)
        self.assertEqual((filled[1, 1].tolist(), left), ([1000] * 3, 0))
        self.assertEqual(b.fill(np.full((2, 2, 3), -1))[1], 4)                    # nothing to fill from

        s = b.stretch(np.array([-1, 0, b.STRETCH_MAX, 2 * b.STRETCH_MAX]))
        self.assertEqual(s.tolist(), [b.MISSING_GREY, 0, 255, 255])

    def test_forest_meta(self):
        path = DATA / "forest_v1.json"
        if not path.exists():
            self.skipTest("forest layer not built")
        m = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(m["license"], "CC-BY-4.0")
        self.assertIn("ESA WorldCover", m["source"])
        self.assertGreater(m["cells_ge_05"], 0)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class Layers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from harmony import app, basemap
        cls.app_mod, cls.bm = app, basemap
        cls.qapp = QApplication.instance() or QApplication([])
        cls.win = app.MainWindow(app.open_db(":memory:"))
        cls.win.resize(1600, 900)
        cls.win.show()
        cls.qapp.processEvents()

    def grab(self):
        m = self.win.map
        m._cache = None
        self.qapp.processEvents()
        t = time.perf_counter()
        img = m.viewport().grab().toImage()
        return img, time.perf_counter() - t

    def test_defaults_and_z_order(self):
        b = self.win.map.basemap
        self.assertIn("towns", b.items)
        for k, it in b.items.items():
            self.assertEqual(it.isVisible(), self.bm.DEFAULT[k], k)
            self.assertTrue(-10 < it.zValue() < -0.6, k)       # over the relief, under cell strips and points
        self.assertIn("города © Natural Earth", b.sources())

    def test_toggle_changes_picture_and_sources(self):
        m, b = self.win.map, self.win.map.basemap
        x0, y0 = self.app_mod.project(46, 56)
        x1, y1 = self.app_mod.project(88, 40)
        from PySide6.QtCore import QRectF, Qt
        m.fitInView(QRectF(x0, y0, x1 - x0, y1 - y0), Qt.KeepAspectRatio)
        try:
            for k in [k for k in b.items if k != "towns"]:      # imagery is on by default (window redesign)
                b.set_visible(m, k, False)
            base, _ = self.grab()
            for k in [k for k in b.items if k != "towns"]:
                b.set_visible(m, k, True)
                img, dt = self.grab()
                self.assertNotEqual(img, base, k)
                self.assertTrue(b.visible(k))
                self.assertLess(dt, 1.0, k)                      # one full render with 3k detections
                b.set_visible(m, k, False)
            self.assertEqual(self.grab()[0], base)
            b.set_visible(m, "water", True)
            self.assertIn("города, реки © Natural Earth", b.sources())
        finally:
            for k in b.items:
                b.set_visible(m, k, self.bm.DEFAULT[k])
            m.fit()

    def test_town_tiers_by_scale(self):
        t = self.win.map.basemap.items["towns"]
        far, near = t.shown(2.0), t.shown(0.1)
        self.assertEqual({x[1] for x in far}, {0})
        self.assertEqual(len(near), len(t.towns))

    def test_theme_colours_at_paint(self):
        b = self.win.map.basemap
        self.assertEqual(b.style()[0], self.app_mod.BG)
        dark = self.bm.water_color(self.app_mod.THEMES["dark"]["BG"])
        light = self.bm.water_color(self.app_mod.THEMES["light"]["BG"])
        self.assertNotEqual(dark.name(), light.name())


if __name__ == "__main__":
    unittest.main()
