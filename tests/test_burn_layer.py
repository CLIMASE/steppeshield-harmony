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
        img = w.grab()
        out = os.environ.get("HARMONY_BURNS_PNG")                # optional screenshot for a manual look
        if out:
            img.save(out)
        w.burns_box.setChecked(False)
        self.assertEqual(w.map.burns, [])
        w.close()


if __name__ == "__main__":
    unittest.main()
