"""Map context layers (basemap.py, data/basemap): loaders, toggles, z-order, sources line. Offscreen Qt."""
import json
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
            self.assertLess(f.stat().st_size, 3_000_000, f.name)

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
