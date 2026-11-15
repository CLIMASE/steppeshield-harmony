"""Layer «Семей 2023: восстановление»: outline tracer on tiny grids, shipped data vs docs/semey_recovery.md, wording
(no forecast, no not_recovering), toggle in the window. Rebuild check runs only where the recovery run is on disk."""
import collections
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "scripts"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from harmony import semey_layer  # noqa: E402
import build_semey_layer as bsl  # noqa: E402

WORK = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteppeShield/recovery/semey_ormany_2023_pc"


class Outline(unittest.TestCase):
    def test_square(self):
        rings = bsl.outline({(0, 0), (0, 1), (1, 0), (1, 1)})
        self.assertEqual(len(rings), 1)
        self.assertEqual(sorted(rings[0]), [(0, 0), (0, 2), (2, 0), (2, 2)])
        self.assertEqual(bsl.signed_area(rings[0]), 4)          # counter-clockwise outer ring

    def test_hole_and_islands(self):
        donut = {(r, c) for r in range(3) for c in range(3)} - {(1, 1)}
        rings = bsl.outline(donut | {(5, 5)})
        self.assertEqual(sorted(bsl.signed_area(r) for r in rings), [-1, 1, 9])   # hole clockwise

    def test_corner_lonlat(self):
        lon, lat = bsl.corner_lonlat(0.5, 0.5)                  # corner at the first grid node
        self.assertEqual((lon, lat), (80.2, 50.15))


class Data(unittest.TestCase):
    def test_matches_doc(self):
        d = semey_layer.load()
        self.assertEqual(len(d["points"]), 200)
        c = collections.Counter((p["landcover"], p["vi"], p["status"]) for p in d["points"])
        self.assertEqual(c, {("forest", "evi", "recovering"): 93, ("forest", "evi", "insufficient"): 68,
                             ("grassland", "ndvi", "insufficient"): 15, ("cropland", "ndvi", "cropland"): 24})
        self.assertEqual((d["area"]["evi"]["status"], d["area"]["ndvi"]["status"]), ("recovering", "insufficient"))
        self.assertEqual(d["seasons_dropped"], [2025])
        self.assertNotIn("p50", str(d))                         # the rough forecast is not shipped

    def test_outline(self):
        rings = semey_layer.rings()
        self.assertTrue(all(r[0] == r[-1] for r in rings))
        self.assertTrue(all(80.2 <= lon <= 81.4 and 50.15 <= lat <= 50.95 for r in rings for lon, lat in r))

    @unittest.skipUnless((WORK / "harmony_copy.sqlite").exists(), "Semey recovery run not on this machine")
    def test_rebuild_equals_shipped(self):
        self.assertEqual(bsl.build_points(WORK / "harmony_copy.sqlite"), semey_layer.load())

    def test_wording(self):
        s = semey_layer.summary()
        self.assertIn("EVI: восстанавливается, дефицит 0,126 → 0,115 (порог 0,013)", s)
        self.assertIn("NDVI: данных недостаточно — нет 3-го сезона, 2025 выпал", s)
        tips = [semey_layer.tooltip(p) for p in semey_layer.load()["points"]]
        for t in tips + [s]:
            self.assertNotIn("не восстанавливается:", t.lower())
            self.assertNotRegex(t, r"\d\d сезон|P50|лет до")    # no "27 seasons" forecast anywhere
            self.assertNotIn("not_recovering", t)
        rec = next(t for t, p in zip(tips, semey_layer.load()["points"]) if p["status"] == "recovering")
        self.assertIn("2024 — ", rec)
        self.assertIn("→ 2026 — ", rec)
        self.assertIn("не прогноз", rec)


try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class Toggle(unittest.TestCase):
    def test_toggle(self):
        from harmony import app
        qapp = QApplication.instance() or QApplication([])
        w = app.MainWindow(app.open_db(":memory:"))
        w.resize(1920, 1080)
        w.show()
        qapp.processEvents()
        self.assertFalse(w.semey_box.isChecked())               # off by default
        self.assertEqual(w.map.semey, [])
        w.semey_box.setChecked(True)
        self.assertEqual(len(w.map.semey), 201)                  # outline + 200 points
        self.assertTrue(all(i.scene() is w.map.scene() and -0.4 < i.zValue() < 0 for i in w.map.semey))
        out = os.environ.get("HARMONY_SEMEY_PNG")                # optional screenshot for a manual look
        if out:
            w.map.fitInView(w.map.semey[0], app.Qt.KeepAspectRatio)
            qapp.processEvents()
            w.grab().save(out)
        w.semey_box.setChecked(False)
        self.assertEqual(w.map.semey, [])
        w.close()


if __name__ == "__main__":
    unittest.main()
