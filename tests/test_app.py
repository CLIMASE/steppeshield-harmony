"""Window smoke tests (offscreen Qt). One FilterState drives map, calendar, inspector and analyst card."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # app tests need PySide6 (installed in CI)
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from harmony import app
        cls.app_mod = app
        cls.qapp = QApplication.instance() or QApplication([])
        cls.win = app.MainWindow(app.open_db(":memory:"))
        cls.win.show()
        cls.qapp.processEvents()

    def test_default_view(self):
        c = self.win.counts
        self.assertEqual((c["calendar_rows"], c["empty_rows_labelled"]), (28, 7))
        self.assertEqual(c["detections_on_map"], sum(r["positive_count"] or 0 for r in self.win.calendar.rows))

    def test_empty_rows_never_zero(self):
        cal = self.win.calendar
        for i, r in enumerate(cal.rows):
            if r["positive_count"] is None:
                self.assertEqual(cal.item(i, 4).text(), "нет записей")
                self.assertIn("наблюдаемость неизвестна", cal.item(i, 6).text())
            self.assertNotEqual(cal.item(i, 4).text(), "0")

    def test_one_filter_for_all_views(self):
        w = self.win
        w.checks["S-NPP"].setChecked(False)
        try:
            self.assertEqual(w.bus.fs.platforms, frozenset({"Aqua", "NOAA-20"}))
            self.assertTrue(w.calendar.rows)
            self.assertTrue(all(r["platform"] == "Aqua" for r in w.calendar.rows))
            aqua = sum(r["positive_count"] or 0 for r in w.calendar.rows)
            self.assertEqual(w.counts["detections_on_map"], aqua)
            self.assertIn("|aqua", w.analyst_view.toPlainText())
            self.assertNotIn("|snpp", w.analyst_view.toPlainText())
        finally:
            w.checks["S-NPP"].setChecked(True)

    def test_delivery_stop_window(self):
        w = self.win
        w.window_box.setCurrentIndex(1)
        try:
            stop = [i for i, r in enumerate(w.calendar.rows) if r["availability_event_ids"]]
            self.assertTrue(stop)
            self.assertIn("доставка остановлена", w.calendar.item(stop[0], 6).text())
        finally:
            w.window_box.setCurrentIndex(0)

    def test_row_selection_highlights_map_and_inspector(self):
        w = self.win
        w.calendar.selectRow(0)
        self.qapp.processEvents()
        row = w.calendar.rows[0]
        on = [p for p in w.map.points if p.opacity() == 1.0]
        self.assertEqual(len(on), row["positive_count"])
        self.assertIn(row["row_id"], w.inspector.toPlainText())

    def test_detection_shows_source_line(self):
        w = self.win
        det = w.map.points[0].data(0)
        w.show_detection(det)
        text = w.inspector.toPlainText()
        src, line = w.conn.execute("SELECT source, line FROM detection_source WHERE det_id=?", (det,)).fetchone()
        self.assertIn(f"строка {line}", text)
        self.assertIn("latitude,longitude", text)
        self.assertIn("не вероятность", text)

    def test_last_box_in_group_stays_checked(self):
        w = self.win
        w.checks["D"].setChecked(False)
        try:
            w.checks["N"].setChecked(False)          # last one: refused
            self.assertTrue(w.checks["N"].isChecked())
            self.assertEqual(w.bus.fs.daynight, frozenset({"N"}))
            self.assertTrue(all(r["daynight"] == "N" for r in w.calendar.rows))
        finally:
            w.checks["D"].setChecked(True)

    def test_platform_outside_window_is_explicit(self):
        w = self.win
        w.checks["Aqua"].setChecked(False)
        w.checks["S-NPP"].setChecked(False)          # only NOAA-20 left, 2023 window
        try:
            self.assertEqual(w.counts["calendar_rows"], 0)
            self.assertIn("не входит в окно", w.calendar.item(0, 6).text())
            self.assertIn("не входит в окно", w.analyst_view.toPlainText())
            self.assertNotIn("нет записей в выборке нет", w.analyst_view.toPlainText())
        finally:
            w.checks["Aqua"].setChecked(True)
            w.checks["S-NPP"].setChecked(True)

    def test_filter_change_resets_selection_and_inspector(self):
        w = self.win
        w.calendar.selectRow(2)
        self.qapp.processEvents()
        w.checks["north"].setChecked(True)
        try:
            self.assertEqual(w.calendar.selectionModel().selectedRows(), [])
            self.assertEqual(w.inspector.toPlainText(), "Ничего не выбрано")
            self.assertTrue(all(p.opacity() == 1.0 for p in w.map.points))
        finally:
            w.checks["north"].setChecked(False)

    def test_mouse_click_on_point(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        w = self.win
        w.map.fit()
        self.qapp.processEvents()
        item = w.map.points[-1]
        pos = w.map.mapFromScene(item.pos())
        QTest.mouseClick(w.map.viewport(), Qt.LeftButton, pos=pos)
        self.assertIn("строка", w.inspector.toPlainText())

    def test_smoke_cli(self):
        import json
        import shutil
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        try:
            out = tmp / "s.png"
            self.assertEqual(self.app_mod.main(["--smoke", str(out)]), 0)
            self.assertTrue(out.stat().st_size > 1000)
            counts = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(counts["map_share"], 0.75)
            self.assertEqual((counts["calendar_rows"], counts["empty_rows_labelled"]), (28, 7))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
