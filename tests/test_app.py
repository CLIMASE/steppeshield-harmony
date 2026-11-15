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
            card = w.analyst_view.toPlainText()                    # row ids shown in words: "…, Восток, Aqua: 18"
            self.assertIn("Восток, Aqua:", card)
            self.assertNotIn("S-NPP:", card)
            self.assertNotIn("|aqua", card)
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

    def test_detection_selects_its_calendar_row_and_viirs_on_top(self):
        w = self.win
        det = w.map.points[0].data(0)
        w.show_detection(det)
        d = w.conn.execute("SELECT * FROM detection WHERE det_id=?", (det,)).fetchone()
        sel = w.calendar.selectionModel().selectedRows()
        self.assertEqual(len(sel), 1)
        r = w.calendar.rows[sel[0].row()]
        self.assertEqual((r["date_utc"], r["daynight"], r["region_id"], r["platform"]),
                         (d["acq_date"], d["daynight"], d["region_id"], d["platform"]))
        self.assertIsNone(w.map.highlight)        # the point card stays; the row was not re-run
        self.assertIn("строка", w.inspector.toPlainText())
        z = {p.data(1): p.zValue() for p in w.map.points}
        self.assertLess(z["Aqua"], z["S-NPP"])
        w._tick()
        self.assertIn("UTC+5", w.clock.text())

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
            self.assertTrue(w.inspector.toPlainText().startswith("Ничего не выбрано"))
            self.assertTrue(all(p.opacity() == 1.0 for p in w.map.points))
        finally:
            w.checks["north"].setChecked(False)

    def test_ml_layer_toggle(self):
        w = self.win
        self.assertEqual(w.counts["ml_cells"], 0)            # off by default
        w.ml_box.setChecked(True)
        try:
            self.assertGreater(w.counts["ml_cells"], 0)
            self.assertEqual(len(w.map.cells), w.counts["ml_cells"])
            self.assertTrue(all(c.zValue() < 0 for c in w.map.cells))
            det = w.map.points[0].data(0)
            w.show_detection(det)
            self.assertIn("Эксперимент ML", w.inspector.toPlainText())
            self.assertIn("не аномалия", w.inspector.toPlainText())
            w.window_box.setCurrentIndex(1)                 # November 2026: no archive, no rows
            self.assertEqual(w.counts["ml_cells"], 0)
        finally:
            w.window_box.setCurrentIndex(0)
            w.ml_box.setChecked(False)

    def test_report_pdf(self):
        import tempfile
        w = self.win
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.pdf"
            c = w.report_to(path)
            data = path.read_bytes()
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertGreater(len(data), 10000)
        self.assertEqual(c["n_rows"], w.counts["calendar_rows"])
        self.assertEqual(c["n_detections"], w.counts["detections_on_map"])
        self.assertEqual(c["n_empty"], w.counts["empty_rows_labelled"])
        self.assertTrue(c["conclusion"].startswith("Карточка по правилам."))
        self.assertTrue(c["limitations"] and not any(x.startswith("rule_") for x in c["limitations"]))
        self.assertEqual(c["ml"]["models"], [])               # layer off: no model on the sheet
        with self.assertRaises(OSError):
            w.report_to(Path(d) / "missing_dir" / "x" / "r.pdf")
        from harmony import report
        from harmony.filters import FilterState
        from datetime import date
        empty = report.content(w.conn, FilterState(date(2023, 6, 8), date(2023, 6, 15),
                                                   platforms=frozenset({"NOAA-20"}), region_ids=frozenset({"east"})))
        self.assertEqual((empty["n_rows"], empty["n_detections"], empty["n_empty"]), (0, 0, 0))
        whole = report.content(w.conn, FilterState(date(2023, 1, 1), date(2027, 1, 1)))
        self.assertEqual((whole["n_rows"], whole["n_detections"]), (152, 3395))   # totals not capped

    def test_recovery_tab(self):
        w = self.win
        self.assertIn("не рассчитано", w.recovery_view.toPlainText())   # no recovery data in the bundled DB
        html = self.app_mod.recovery_html({"rows": [{
            "name": "Семей", "fire_date": "2023-06-08", "sensor": "MOD13Q1.061", "index": "NDVI",
            "status": "recovering", "flags": {"reburned": False, "possible_logging": False, "source_sensitive": True},
            "recovery_forecast": {"p10": 6.1, "p50": 6.9, "p90": 8.0, "rough": False, "method": "curve_3_seasons"},
            "forecast_reason": None, "d_first": 0.2, "d_last": 0.11, "tau": 0.02, "sigma": 0.004,
            "seasons_post": [2024, 2025, 2026], "control_points": 40, "method_version": "recovery_rules_v1"}]})
        self.assertIn("Восстанавливается", html)
        self.assertIn("6.1–8", html)
        self.assertIn("вывод зависит от спутника", html)
        # with stored results (synthetic burns, not real data) each burn gets its season-by-season deficit chart
        sys.path.insert(0, str(REPO / "evals"))
        import synthetic_burns
        from harmony import db, ingest, tools
        conn = db.connect(":memory:")
        ingest.ingest_pilot(conn, REPO / "data/pilot_v1")
        synthetic_burns.build(conn)
        out = tools.get_recovery(conn, w.bus.fs)
        html = self.app_mod.recovery_html(out, conn)
        computed = [r for r in out["rows"] if r["d_last"] is not None]
        self.assertTrue(computed)
        self.assertEqual(html.count("data:image/png;base64,"), len(computed))
        import base64
        from PySide6.QtGui import QImage
        for deficit, tau in (({"2024": -0.05, "2025": 0.1}, None), ({"2024": 0.1}, 0.02)):   # negative, no tau, 1 season
            uri = self.app_mod.deficit_chart(deficit, tau)
            img = QImage.fromData(base64.b64decode(uri.split(",", 1)[1]), "PNG")
            self.assertEqual((img.width(), img.height()), (250, 96))
        self.assertIs(self.app_mod.deficit_chart({"2024": 0.1}, 0.02), self.app_mod.deficit_chart({2024: 0.1}, 0.02))

    def test_instrument_plate_strip_and_limits(self):
        w = self.win
        self.assertIn("2023-06-08 … 2023-06-14 UTC", w.filter_label.text())
        self.assertIn("UTC", w.clock.text())
        self.assertNotIn("⊘", w.source_labels["S-NPP"].text())       # June 2023: no delivery stop in these dates
        self.assertEqual(len(w.strip.days), 7)
        self.assertEqual(sum(n or 0 for _, c, _ in w.strip.days for n in c.values()), w.counts["detections_on_map"])
        self.assertTrue(w.tabs.tabText(w.limits_tab).startswith("Ограничения"))
        w.window_box.setCurrentIndex(1)
        try:
            self.assertTrue(any(stop for _, _, stop in w.strip.days))  # red hatch on the delivery-stop day
            self.assertIn("⊘", w.source_labels["S-NPP"].text())
            self.assertGreaterEqual(w.counts_limits, 1)
        finally:
            w.window_box.setCurrentIndex(0)

    def test_day_click_shortcuts_and_context_prefill(self):
        w = self.win
        w.select_day("2023-06-10")
        self.qapp.processEvents()
        sel = w.calendar.selectionModel().selectedRows()
        self.assertEqual(w.calendar.rows[sel[0].row()]["date_utc"], "2023-06-10")
        inspector_before = w.inspector_dock.isVisible()
        timeline_before = w.timeline_dock.isVisible()               # the full table: hidden until «Календарь»
        w.focus_mode()
        self.assertFalse(w.filters_dock.isVisible() or w.timeline_dock.isVisible())
        w.inspector_dock.show()                                     # F4 inside focus mode
        w.focus_mode()
        self.assertTrue(w.filters_dock.isVisible())
        self.assertEqual(w.timeline_dock.isVisible(), timeline_before)
        self.assertEqual(w.inspector_dock.isVisible(), inspector_before)
        kpp = w.map.km_per_px()
        self.assertGreater(kpp, 0)
        w.map.ask_cell.emit(576, 765)
        self.assertIn("i 576 j 765", w.question.text())
        w.question.clear()
        self.assertGreater(w.map.scale_denominator(), 0)

    def test_day_strip_range_is_a_filter(self):
        from datetime import date
        w = self.win
        full = w.counts["calendar_rows"]
        try:
            w.strip.range_selected.emit(("2023-06-10", "2023-06-11"))
            self.qapp.processEvents()
            self.assertEqual((w.bus.fs.date_from, w.bus.fs.date_to), (date(2023, 6, 10), date(2023, 6, 12)))
            self.assertEqual({r["date_utc"] for r in w.calendar.rows}, {"2023-06-10", "2023-06-11"})
            self.assertEqual(len(w.strip.days), 7)                     # strip keeps the whole window
            self.assertEqual(w.strip.selected, (2, 3))
            self.assertIn("2023-06-10 … 2023-06-11", w.filter_label.text())
            w.checks["N"].setChecked(False)                            # other filters keep the range
            self.assertEqual(w.bus.fs.date_from, date(2023, 6, 10))
            w.checks["N"].setChecked(True)
        finally:
            w.strip.range_selected.emit(None)                          # double click: whole window again
        self.qapp.processEvents()
        self.assertEqual(w.counts["calendar_rows"], full)
        self.assertIsNone(w.strip.selected)
        # the mouse path: press on day 1, drag to day 4, release = range 09.06–12.06
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        got = []
        w.strip.range_selected.connect(got.append)
        cw = w.strip.width() / 7

        def ev(kind, k):
            pos = QPointF(cw * k + cw / 2, 10)
            return QMouseEvent(kind, pos, w.strip.mapToGlobal(pos), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        try:
            w.strip.mousePressEvent(ev(QEvent.MouseButtonPress, 1))
            w.strip.mouseMoveEvent(ev(QEvent.MouseMove, 4))
            w.strip.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, 4))
            self.assertEqual(got, [("2023-06-09", "2023-06-12")])
            clicked = []
            w.strip.day_clicked.connect(clicked.append)
            w.strip.mousePressEvent(ev(QEvent.MouseButtonPress, 2))
            w.strip.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, 2))
            w.strip.mouseDoubleClickEvent(ev(QEvent.MouseButtonDblClick, 2))   # double click: no day selection
            w.strip._click.setInterval(0)
            self.qapp.processEvents()
            self.assertEqual(clicked, [])
            w.strip.mousePressEvent(ev(QEvent.MouseButtonPress, 2))
            w.strip.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, 2))
            w.strip._click.start(0)
            from PySide6.QtTest import QTest
            QTest.qWait(20)
            self.assertEqual(clicked, ["2023-06-10"])                         # single click: the day, once
            w.strip.day_clicked.disconnect(clicked.append)
        finally:
            w.strip.range_selected.disconnect(got.append)
            w.set_day_range(None)

    def test_help_and_plain_labels(self):
        w = self.win
        self.assertEqual([w.checks[k].text() for k in ("east", "north", "D", "N")], ["Восток", "Север", "День", "Ночь"])
        self.assertEqual([b.text() for b in w.plate_buttons], ["Спросить ИИ", "Справка F1", "Команды Ctrl+K", "Презентация F5"])
        w.plate_buttons[0].click()
        self.assertTrue(w.inspector_dock.isVisible() and w.tabs.currentIndex() == 1)
        html = self.app_mod.help_html()
        for word in ("срабатывание спутника", "Шторка", "Ctrl+K", "F5", "не ноль", "Семей, 08–14.06.2023"):
            self.assertIn(word, html)
        dlg = w.show_help(modal=False)
        self.assertEqual(dlg.windowTitle(), "HARMONY: что здесь есть")
        dlg.deleteLater()
        self.assertIn("Кликните по точке", w.inspector.toPlainText())

    def test_plain_words_for_codes(self):
        """First-time user: codes and English fragments are shown in Russian words; data keys stay as stored."""
        w, m = self.win, self.app_mod
        self.assertEqual(m.humanize("x semey_context_20230608_14|east|2023-06-10|D|aqua: 5"),
                         "x 2023-06-10 день, Восток, Aqua: 5")
        self.assertNotIn("rule_", w.analyst_view.toPlainText())             # rule ids -> titles
        self.assertIn("Enter", w.analyst_view.toPlainText())                # empty analyst says what to do
        self.assertIn("точек на карте: 3217", w.state_label.text())
        w.tabs.setCurrentIndex(3)                                          # «Гари» open: a click shows «Объект»
        w.select_day("2023-06-10")
        self.assertEqual(w.tabs.currentIndex(), 0)
        self.qapp.processEvents()
        card = w.inspector.toPlainText()
        self.assertTrue(card.startswith("2023-06-10 UTC · день · Восток · Aqua"), card)
        self.assertIn("архив NASA", card)
        w.window_box.setCurrentIndex(1)                                    # delivery stop row: said in the card
        try:
            stop = next(i for i, r in enumerate(w.calendar.rows) if r["availability_event_ids"])
            w.calendar.selectRow(stop)
            self.assertIn("доставка данных остановлена 2026-11-02 15:40 UTC", w.inspector.toPlainText())
        finally:
            w.window_box.setCurrentIndex(0)
        det = next(p.data(0) for p in w.map.points if p.data(1) == "S-NPP")
        w.show_detection(det)
        text = w.inspector.toPlainText()
        self.assertNotIn("confidence", "\n".join(text.splitlines()[:4]))   # the raw NASA line below keeps its names
        self.assertIn("достоверность", text)
        self.assertNotIn("source_sensitive", text)
        cal = w.calendar                                                   # selection frame never cuts the date
        fm = cal.fontMetrics()
        self.assertGreater(cal.columnWidth(0), fm.horizontalAdvance("2023-06-10"))
        html = m.recovery_html({"rows": [{
            "name": "Тест", "fire_date": "2023-06-08", "sensor": "MOD13Q1.061", "index": "EVI",
            "status": "cover_change", "flags": {}, "recovery_forecast": None,
            "forecast_reason": "cover changed: no recovery term", "d_first": 0.03, "d_last": 0.0, "tau": 0.003,
            "sigma": 0.0, "seasons_post": [2024], "control_points": 24, "method_version": "recovery_rules_v1"}]})
        self.assertNotIn("cover changed", html)
        self.assertNotIn("recovery_rules_v1", html)
        self.assertIn("покров сменился", html)

    def test_bundled_mono_font(self):
        from PySide6.QtGui import QFontDatabase, QFontInfo, QFont
        from harmony import fonts
        self.assertEqual(fonts.load(), "IBM Plex Mono")
        self.assertIn("IBM Plex Mono", QFontDatabase.families())
        self.assertEqual(QFontInfo(QFont(fonts.MONO, 8)).family(), "IBM Plex Mono")
        self.assertIn('"IBM Plex Mono", Consolas', self.app_mod.qss())     # stylesheet source names both
        import tempfile
        from unittest import mock
        saved = fonts._loaded
        try:                                                             # no font files: Consolas, no crash
            fonts._loaded = None
            with tempfile.TemporaryDirectory() as d, mock.patch.object(fonts, "data_dir", lambda: Path(d)):
                self.assertEqual(fonts.load(), "Consolas")
        finally:
            fonts._loaded = saved

    def test_map_cache(self):
        from PySide6.QtCore import QPoint
        m = self.win.map
        img = m.viewport().grab().toImage()
        cache = m._cache
        self.assertIsNotNone(cache)
        # the cache carries the screen overlays: the scale bar (TEXT, 2 px) starts between the bottom cards
        dpr = img.devicePixelRatio()
        x, h = m.dashboard[0] + 2, round(m.dashboard[2])     # the band over the bottom cards
        col = {img.pixelColor(int(x * dpr), int(y * dpr)).name().upper() for y in range(h - 70, h)}
        self.assertIn(self.app_mod.TEXT.upper(), col)
        m.mouse = QPoint(300, 300)
        m.viewport().grab()
        self.assertIs(m._cache, cache)                  # crosshair move: blit, no re-render
        m.mouse = None
        self.win.select_day("2023-06-10")               # highlight changes items: the cache must go
        self.qapp.processEvents()
        m.viewport().grab()
        self.assertIsNot(m._cache, cache)
        cache = m._cache
        m.scale(1.25, 1.25)
        m.viewport().grab()
        self.assertIs(m._cache, cache)                  # zoom frame: the old picture scaled, no render...
        m._settled()                                    # ...until the view stops moving (120 ms timer)
        m.viewport().grab()
        self.assertIsNot(m._cache, cache)
        m.scale(0.8, 0.8)

    def test_satellite_curtain(self):
        w, m = self.win, self.win.map
        try:
            w.select_day("2023-06-10")                                     # a row highlight dims the points...
            w.curtain_box.setChecked(True)
            self.assertTrue(all(p.opacity() == 1.0 for p in m.points))     # ...the curtain shows them all again
            self.qapp.processEvents()
            img = m.viewport().grab().toImage()
            self.assertEqual(set(m._cache), {"aqua", "viirs"})
            self.assertTrue(all(it.isVisible() for it in m.points))       # halves never hide points for good
            renders = []
            orig = m._render_pixmap
            m._render_pixmap = lambda hide=(): renders.append(hide) or orig(hide)
            try:
                for _ in range(20):                                        # idle: the halves' own show/hide
                    self.qapp.processEvents()                              # must not cause re-renders
                    m.viewport().grab()
            finally:
                del m._render_pixmap
            self.assertEqual(renders, [])
            dpr = img.devicePixelRatio()
            xs = sorted(m.to_screen(p.pos()).x() for p in m.points)       # divider starts through the points
            self.assertTrue(xs[0] <= m.viewport().width() * m.curtain <= xs[-1])
            cx = round(m.viewport().width() * m.curtain)
            self.assertEqual(img.pixelColor(int(cx * dpr), int(200 * dpr)).name().upper(), self.app_mod.TEXT.upper())
            aqua = next(it for it in m.points if it.data(1) == "Aqua")
            self.assertTrue(m._shown_here(aqua, cx - 50) and not m._shown_here(aqua, cx + 50))
            from PySide6.QtCore import QEvent, QPoint
            from PySide6.QtGui import QHelpEvent
            pos = QPoint(5, 5)                                             # empty corner: tooltip handled, none shown
            self.assertTrue(m.viewportEvent(QHelpEvent(QEvent.ToolTip, pos, m.viewport().mapToGlobal(pos))))
        finally:
            w.curtain_box.setChecked(False)
        self.qapp.processEvents()
        m.viewport().grab()
        self.assertEqual(set(m._cache), {"all"})

    def test_cell_modes(self):
        """Demo step 3: on 9 June 2023 (east) the cell mode shows 2 cells seen only by S-NPP. Cell counts per
        satellite match the calendar rows (get_coverage) of the same filter; points stay, hidden."""
        w, m = self.win, self.win.map
        n_points = w.counts["detections_on_map"]
        w.set_day_range(("2023-06-09", "2023-06-09"))
        try:
            m.mode_box.setCurrentIndex(m.mode_box.findData("cells"))
            self.assertEqual(m.mode, "cells")
            rows = [r for r in w.calendar.rows if r["positive_count"] is not None]
            want = {}
            for r in rows:
                self.assertEqual(r["positive_cells"], len(r["cells"]))     # not truncated
                want.setdefault(r["platform"], set()).update(map(tuple, r["cells"]))
            self.assertEqual(m.grid_counts["cells"], {p: len(c) for p, c in want.items()})
            self.assertEqual(m.grid_counts["cells"], {"Aqua": 7, "S-NPP": 9})
            self.assertEqual(m.grid_counts["only"], {"Aqua": 0, "S-NPP": 2})
            self.assertEqual(len(want["S-NPP"] - want["Aqua"]), 2)
            self.assertTrue(m.points and not any(p.isVisible() for p in m.points))
            bold = [it for it in m.grid if it.data(2) == "only"]
            self.assertEqual(len(bold), 2)
            self.assertTrue(all("только у S-NPP" in it.toolTip() and it.pen().widthF() == 2 for it in bold))
            for it in bold:                                                # drawn on its own grid cell
                i, j = m.readout(m.to_screen(it.rect().center()))[2:]   # screen position, through the tilt
                self.assertIn((i, j), want["S-NPP"] - want["Aqua"])
            try:
                w.curtain_box.setChecked(True)                             # halves hide strips, never show points
                self.qapp.processEvents()
                m.viewport().grab()
                self.assertFalse(any(p.isVisible() for p in m.points))
                self.assertTrue(all(it.isVisible() for it in m.grid))
            finally:
                w.curtain_box.setChecked(False)
            w.presentation()                                               # theme switch keeps the mode
            try:
                self.assertEqual(m.mode, "cells")
                self.assertEqual(bold[0].scene(), None)                    # rebuilt in the paper colours
                frame = next(it for it in m.grid if it.data(2) == "only")
                self.assertEqual(frame.pen().color().name().upper(), self.app_mod.THEMES["light"]["TEXT"].upper())
            finally:
                w.presentation()
                self.qapp.processEvents()
            w.select_day("2023-06-09")                                     # a calendar row: its cells in yellow
            focus = [it for it in m.grid if it.pen().color().name().upper() == self.app_mod.FOCUS.upper()]
            row = w.calendar.rows[w.calendar.selectionModel().selectedRows()[0].row()]
            self.assertEqual(len(focus), row["positive_cells"])
            w.set_day_range(None)                                          # whole week: Aqua nights are empty,
            self.assertEqual(m.mode, "cells")                              # so "only S-NPP" there is unknown
            unk = [it for it in m.grid if "наблюдаемость неизвестна" in it.toolTip()]
            self.assertTrue(unk)
            self.assertFalse(any(it.data(2) == "only" for it in unk))
            self.assertEqual(sum(m.grid_counts["only"].values()),
                             sum(it.data(2) == "only" for it in m.grid))
            m.set_mode("coarse")
            self.assertEqual(m.mode_box.currentData(), "coarse")
            w.set_day_range(("2023-06-09", "2023-06-09"))
            coarse = {p: len({(i // 5, j // 5) for i, j in c}) for p, c in want.items()}
            self.assertEqual(m.grid_counts["cells"], coarse)
            with self.assertRaises(ValueError):
                m.set_mode("tiles")
            self.assertEqual(m.grid_counts["size_km"], 50)
            self.assertIn("карта: точки", w.palette("карта точки"))
            self.assertEqual(m.mode, "points")
        finally:
            m.fit()
            m.set_mode("auto")                                             # the default view is points in auto
            w.set_day_range(None)
        self.assertEqual(m.mode, "points")
        self.assertIsNone(m.grid_counts)
        self.assertEqual(m.grid, [])
        self.assertTrue(all(p.isVisible() for p in m.points))
        self.assertEqual(w.counts["detections_on_map"], n_points)

    def test_auto_mode_by_scale(self):
        """Auto: zooming out goes points -> 10 km cells -> 50 km cells; a mode picked by hand stays put while
        zooming until "auto" is picked again. Counts never change."""
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        w, m = self.win, self.win.map
        n = w.counts["detections_on_map"]

        def wheel(steps):                                                  # the map's wheel handler, not scale()
            c = QPointF(m.viewport().rect().center())
            for _ in range(abs(steps)):
                m.wheelEvent(QWheelEvent(c, m.viewport().mapToGlobal(c), QPoint(), QPoint(0, 120 if steps > 0 else -120),
                                         Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
        try:
            m.fit()
            self.assertTrue(m.auto)
            self.assertEqual((m.mode, m.mode_box.currentData()), ("points", "auto"))
            m.resetTransform()
            m.scale(3, 3)                                                  # 30 px per 10 km cell, whatever the data
            m._scale_changed()
            self.assertEqual(m.mode_box.itemText(0), "Авто: точки")
            seen = []
            for _ in range(20):
                wheel(-1)
                if not seen or seen[-1] != m.mode:
                    seen.append(m.mode)
            self.assertEqual(seen, ["points", "cells", "coarse"])        # the strategy's order when zooming out
            self.assertLess(10 * m.transform().m11(), self.app_mod.AUTO_CELL_PX[1])
            self.assertEqual(m.mode_box.itemText(0), "Авто: крупная сетка (50 км)")
            self.assertEqual(m.grid_counts["size_km"], 50)
            m.set_mode("points")                                           # by hand: pinned, zoom does not move it
            self.assertFalse(m.auto)
            self.assertEqual(m.mode_box.itemText(0), "Авто (по масштабу)")
            wheel(-2)
            wheel(20)
            self.assertEqual(m.mode, "points")
            m.set_mode("cells")
            wheel(-20)
            self.assertEqual(m.mode, "cells")
            self.assertIn("карта: авто (по масштабу)", w.palette("карта авто"))   # Ctrl+K: back to auto,
            self.assertTrue(m.auto)                                        # the scale decides at once
            self.assertEqual(m.mode, "coarse")
            m.set_mode("points")
            m.set_mode("auto")
            self.assertEqual(m.mode, "coarse")
            self.assertEqual(w.counts["detections_on_map"], n)
        finally:
            m.set_mode("auto")
            m.fit()
        self.assertEqual(m.mode, "points")

    def test_pixel_passport(self):
        """Point click draws the ground footprint from the NASA file's scan/track; nominal size without them."""
        import math
        w, m, a = self.win, self.win.map, self.app_mod
        d = w.conn.execute("SELECT * FROM detection WHERE platform='S-NPP' AND acq_date='2023-06-09' "
                           "AND region_id='east' ORDER BY det_id LIMIT 1").fetchone()
        w.show_detection(d["det_id"])
        card = w.inspector.toPlainText()
        self.assertIn("Паспорт пикселя", card)
        self.assertIn("из файла NASA", card)
        self.assertIn("разное число точек", card)
        lon, lat, scan, track, plat, heading = m._fp
        self.assertEqual((lon, lat, plat), (d["lon"], d["lat"], "S-NPP"))
        self.assertTrue(0.3 <= scan <= 0.9 and 0.3 <= track <= 0.9)          # VIIRS I-band: about 375 m
        self.assertEqual(d["daynight"], "D")
        self.assertTrue(-18 < heading < -14)                                  # day pass: north-north-west
        self.assertIn("повёрнута по витку: днём спутник идёт на север, к западу от меридиана на ≈ 1", card)
        poly = m.footprint[0].polygon()
        self.assertEqual(poly.size(), 4)
        x0, y0 = a.project(lon, lat)
        self.assertAlmostEqual(sum(p.x() for p in poly) / 4, x0, places=6)
        self.assertAlmostEqual(sum(p.y() for p in poly) / 4, y0, places=6)

        def ground(p, q):                                                     # side p->q in ground km via degrees
            (lo0, la0), (lo1, la1) = a.unproject(p.x(), p.y()), a.unproject(q.x(), q.y())
            return (a.R_KM * math.cos(math.radians(lat)) * math.radians(lo1 - lo0), a.R_KM * math.radians(la1 - la0))
        along, across = ground(poly[2], poly[1]), ground(poly[1], poly[0])   # independent: degrees -> km
        self.assertAlmostEqual(math.hypot(*along), track, places=3)
        self.assertAlmostEqual(math.hypot(*across), scan, places=3)
        self.assertAlmostEqual(math.degrees(math.atan2(*along)), heading, places=1)
        self.assertAlmostEqual(along[0] * across[0] + along[1] * across[1], 0, places=5)   # a rectangle on the ground
        self.assertAlmostEqual(a.track_heading("S-NPP", "D", 50), -16.1, places=1)
        self.assertAlmostEqual(a.track_heading("Aqua", "N", 50), -164.7, places=1)          # south-south-west
        self.assertIsNone(a.track_heading("Terra", "D", 50))
        self.assertIsNone(a.track_heading("S-NPP", None, 50))
        self.assertIsNone(a.track_heading("S-NPP", "D", 85))                # the orbit never gets that far north
        self.assertIsNone(a.track_heading("S-NPP", "D", 90))
        nodn = dict(d)                                                       # no D/N: unrotated, no turn sentence
        nodn["daynight"] = None
        self.assertNotIn("повёрнута", w._pixel_passport(nodn, None))
        r = m.footprint[0].polygon().boundingRect()
        k = math.cos(math.radians(lat)) / a.C50
        self.assertAlmostEqual(r.width() * k, 0.375, places=6)              # scan east-west, track north-south
        self.assertAlmostEqual(r.height() / k, 0.375, places=6)
        w.show_detection(d["det_id"])
        days = {}                                                          # the data agree: day passes go north
        for r in w.conn.execute("SELECT platform, substr(acq_utc, 1, 13) h, acq_utc, lat FROM detection "
                                "WHERE daynight = 'D'"):
            days.setdefault((r[0], r[1]), []).append((r[2], r[3]))
        moved = []
        for pts in days.values():
            first, last = min(t for t, _ in pts), max(t for t, _ in pts)
            mean = lambda t: sum(la for tt, la in pts if tt == t) / sum(tt == t for tt, _ in pts)
            if first != last and abs(mean(last) - mean(first)) >= 0.5:
                moved.append(mean(last) > mean(first))
        self.assertEqual(moved, [True] * 6)                                 # "6 of 6" in app.ORBIT's comment;
        # night passes in the pilot never span 0.5° within an hour, so "night = south" rests on the orbit alone
        self.assertEqual(m.footprint[0].pen().color().name().upper(), a.FOCUS.upper())
        m.set_mode("cells")                                                  # a mode switch keeps it
        try:
            self.assertEqual(len(m.footprint), 1)
        finally:
            m.set_mode("points")
        self.assertIn("номинальный размер", w._pixel_passport(d, {"scan": "nan", "track": "0.4"}))
        w.presentation()                                                     # a theme switch keeps it
        try:
            self.assertEqual(len(m.footprint), 1)
            self.assertEqual(m.footprint[0].pen().color().name().upper(), a.FOCUS.upper())
        finally:
            w.presentation()
            self.qapp.processEvents()                                        # let the dock layout settle
        self.assertIn("номинальный размер", w._pixel_passport(d, None))
        self.assertEqual(m._fp[2:4], (0.375, 0.375))
        aqua = w.conn.execute("SELECT * FROM detection WHERE platform='Aqua' LIMIT 1").fetchone()
        w._pixel_passport(aqua, {"scan": ""})
        self.assertEqual(m._fp[2:4], (1.0, 1.0))
        w.select_day("2023-06-09")                                           # a calendar row clears it
        self.assertEqual((m.footprint, m._fp), ([], None))
        w._pixel_passport(aqua, None)
        w.refresh(w.bus.fs)                                                  # a new point set clears it
        self.assertEqual((m.footprint, m._fp), ([], None))

    def test_local_time(self):
        """UTC stays the main time; Kazakhstan time UTC+5 next to it in the tooltip and the card."""
        a, w = self.app_mod, self.win
        self.assertEqual(a.kz_time("2023-06-09T08:15:00Z"), "13:15")
        self.assertEqual(a.kz_time("2023-06-09T20:30:00Z"), "2023-06-10 01:30")      # next local day
        self.assertEqual(a.utc_text("2023-06-09T08:15:00Z"), "2023-06-09 08:15 UTC")
        d = w.conn.execute("SELECT * FROM detection WHERE platform='Aqua' AND acq_date='2023-06-09' "
                           "ORDER BY det_id LIMIT 1").fetchone()
        item = next(p for p in w.map.points if p.data(0) == d["det_id"])
        tip = item.toolTip()
        self.assertLess(tip.index("UTC"), tip.index("по UTC+5"))
        self.assertIn(f"{a.utc_text(d['acq_utc'])} ({a.kz_time(d['acq_utc'])} по UTC+5, тогда было UTC+6)", tip)
        w.show_detection(d["det_id"])
        card = w.inspector.toPlainText()
        self.assertIn(f"{a.utc_text(d['acq_utc'])} · {a.kz_time(d['acq_utc'])} по UTC+5", card)
        self.assertIn("до 01.03.2024 в районах пилота было UTC+6", card)      # 2023: both pilot areas were UTC+6
        new = w.conn.execute("SELECT det_id FROM detection WHERE acq_date >= '2026-01-01' AND region_id='north' "
                             "LIMIT 1").fetchone()
        w.show_detection(new["det_id"])                                      # 2026: no historical note
        self.assertIn("по UTC+5 (время Казахстана)", w.inspector.toPlainText())
        self.assertNotIn("до 01.03.2024", w.inspector.toPlainText())
        w.refresh(w.bus.fs)

    def test_static_sources(self):
        """FIRMS type 2 (static land source) and 3 (offshore) are labelled, never dropped from the counts."""
        w, a = self.win, self.app_mod
        types = dict(w.conn.execute("SELECT det_id, type FROM detection").fetchall())
        marked = {p.data(0) for p in w.map.points if a.STATIC_NOTE in p.toolTip()}
        self.assertEqual(marked, {p.data(0) for p in w.map.points if types[p.data(0)] in ("2", "3")})
        self.assertEqual(len(marked), 20)                                    # east, 08–14.06.2023: 19 + 1
        self.assertEqual({types[d] for d in marked}, {"2", "3"})
        self.assertEqual(w.counts["detections_on_map"], 3217)
        static = next(iter(marked))
        w.show_detection(static)
        self.assertIn(a.STATIC_NOTE, w.inspector.toPlainText())
        fire = next(p.data(0) for p in w.map.points if types[p.data(0)] == "0")
        w.show_detection(fire)
        self.assertNotIn(a.STATIC_NOTE, w.inspector.toPlainText())
        w.refresh(w.bus.fs)

    def test_ctrl_c_over_map(self):
        """Ctrl+C with the cursor over the map copies degrees and the cell; elsewhere the focus widget copies."""
        from PySide6.QtCore import QEvent, QPoint, Qt
        from PySide6.QtGui import QGuiApplication, QKeyEvent
        w, m = self.win, self.win.map
        w.activateWindow()
        self.qapp.processEvents()
        if not w.isActiveWindow():
            self.skipTest("window cannot be activated on this platform")
        clip = QGuiApplication.clipboard()
        from PySide6.QtTest import QTest
        w.question.setText("вопрос")
        w.question.setFocus()
        pos = QPoint(m.viewport().width() // 2, m.viewport().height() // 2)
        try:
            m.mouse = pos                                                    # cursor over the map
            QTest.keyClick(w.question, Qt.Key_C, Qt.ControlModifier)        # full path, with ShortcutOverride
            lat, lon, i, j = m.readout(pos)
            self.assertEqual(clip.text(), f"{lat:.5f}, {lon:.5f} (ячейка 10 км: i {i}, j {j})")
            self.assertIn("Скопировано", w.statusBar().currentMessage())
            w.question.selectAll()                                           # selected text wins over the map
            QTest.keyClick(w.question, Qt.Key_C, Qt.ControlModifier)
            self.assertEqual(clip.text(), "вопрос")
            clip.setText("")
            m.mouse = None                                                   # cursor elsewhere: normal copy
            QTest.keyClick(w.question, Qt.Key_C, Qt.ControlModifier)
            self.assertEqual(clip.text(), "вопрос")
            self.assertFalse(w.eventFilter(w.question, QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.ControlModifier)))
        finally:
            m.mouse = None
            w.question.clear()

    def test_pass_ticks_and_step(self):
        """Observed passes as ticks on the day strip; Alt+→ / Alt+← step through them and light their points."""
        from harmony import passes
        from PySide6.QtCore import QEvent, QPoint
        from PySide6.QtGui import QHelpEvent
        w, s, m = self.win, self.win.strip, self.win.map
        want = passes.passes_for(w.bus.fs)
        self.assertEqual(s.passes, want)
        self.assertEqual(len(want), 60)                                      # June 2023: S-NPP 37, Aqua 23
        steps = [p for p in want if p.n_east]                               # east chosen: 33 passes recorded there
        self.assertEqual(len(steps), 33)
        first = steps[0]
        r = s._tick_rect(first)                                              # 08.06 06:52 UTC: first day, S-NPP row
        self.assertAlmostEqual(r.left(), (6 * 60 + 52) / 1440 * s.width() / len(s.days), places=3)
        self.assertEqual(r.top(), s.LANE + 4)
        img = s.grab().toImage()
        color = img.pixelColor(int((r.left() + 1) * img.devicePixelRatio()), int((r.top() + 1) * img.devicePixelRatio()))
        self.assertEqual(color.name().upper(), self.app_mod.PLATFORM_STYLE["S-NPP"][1].upper())
        self.assertIn("наблюдённый пролёт: спутник что-то зафиксировал", self.app_mod.pass_text(first))
        pos = r.center().toPoint()
        from unittest import mock
        with mock.patch.object(self.app_mod.QToolTip, "showText") as show:
            self.assertTrue(s.event(QHelpEvent(QEvent.ToolTip, pos, s.mapToGlobal(pos))))
        self.assertIn(f"S-NPP {first.start:%Y-%m-%d %H:%M}", show.call_args[0][1])
        empty = next(p for p in want if not p.n_east and not p.n_north)    # never "Восток 0": unknown
        self.assertIn("прошёл ли он над ними, неизвестно", self.app_mod.pass_text(empty))
        self.assertNotIn("Восток 0", self.app_mod.pass_text(empty))
        try:
            self.assertEqual(w.step_pass(1), first)
            self.assertEqual(w.step_pass(1), steps[1])
            self.assertEqual(w.step_pass(-1), first)
            self.assertIn("Пролёт 1 из 33", w.statusBar().currentMessage())
            self.assertIsNone(w.step_pass(-1))                               # no step out of the shown dates
            self.assertEqual(s.pass_sel, first)
            lit = [p for p in m.points if p.opacity() == 1.0]
            start, end = f"{first.start:%Y-%m-%dT%H:%M}:00Z", f"{first.end:%Y-%m-%dT%H:%M}:00Z"
            n = w.conn.execute("SELECT count(*) FROM detection WHERE platform=? AND acq_utc BETWEEN ? AND ? "
                               "AND region_id='east'", (first.platform, start, end)).fetchone()[0]
            self.assertEqual(len(lit), n)
            self.assertEqual(n, first.n_east)
            self.assertEqual(w.counts["detections_on_map"], len(m.points))  # counts unchanged
            self.assertIn("следующий пролёт (Alt+→)", w.palette("следующий пролёт"))
            self.assertEqual(s.pass_sel, steps[1])
            w.presentation()                                                 # theme switch keeps pass and light
            try:
                self.assertEqual(s.pass_sel, steps[1])
                self.assertEqual(m.highlight[0], "pass")
            finally:
                w.presentation()
                self.qapp.processEvents()
            w.select_day("2023-06-09")                                       # a calendar row replaces the pass
            self.assertIsNone(s.pass_sel)
            w.set_day_range(("2023-06-10", "2023-06-10"))                    # strip keeps the window's ticks,
            self.assertEqual(s.passes, want)                                 # steps stay inside the range
            ps = w.step_pass(1)
            self.assertEqual((ps.start.date().isoformat(), ps.n_east > 0), ("2023-06-10", True))
            self.assertEqual(f"{ps.start:%H:%M}", "20:09")                    # 07:54, 08:16, 09:36 skipped: east 0
            pale = next(p for p in s.passes if not p.n_east and f"{p.start:%H:%M}" == "07:54")  # skipped: stays, pale
            img = s.grab().toImage()
            dpr = img.devicePixelRatio()
            r = s._tick_rect(pale)
            px = img.pixelColor(int((r.left() + 1) * dpr), int((r.top() + 1) * dpr))
            self.assertNotEqual(px.name().upper(), self.app_mod.PLATFORM_STYLE[pale.platform][1].upper())
            pos = r.center().toPoint()
            with mock.patch.object(self.app_mod.QToolTip, "showText") as show:
                s.event(QHelpEvent(QEvent.ToolTip, pos, s.mapToGlobal(pos)))
            self.assertIn("Alt+→ его пропускает", show.call_args[0][1])
            from unittest import mock
            with mock.patch.object(self.app_mod.passes, "passes_for", return_value=[empty]):
                self.assertIsNone(w.step_pass(1))
            self.assertIn("нет пролётов с обнаружениями в выбранных областях", w.statusBar().currentMessage())
        finally:
            w.set_day_range(None)
        self.assertIsNone(s.pass_sel)

    def test_product_filter(self):
        """Archive (standard) / NRT boxes drive FilterState.products for every view; both on = the pilot counts."""
        w = self.win
        self.assertEqual(w.bus.fs.products, frozenset({"standard", "nrt"}))
        self.assertEqual(w.counts["detections_on_map"], 3217)
        try:
            w.checks["nrt"].setChecked(False)                                # June 2023 is archive data only
            self.assertEqual(w.bus.fs.products, frozenset({"standard"}))
            self.assertEqual(w.counts["detections_on_map"], 3217)
            self.assertIn("· архив NASA", w.filter_label.text())
            w.checks["standard"].setChecked(False)                           # last box of the group stays on
            self.assertTrue(w.checks["standard"].isChecked())
            w.checks["nrt"].setChecked(True)
            w.checks["standard"].setChecked(False)                           # NRT only: no June rows at all
            self.assertEqual(w.bus.fs.products, frozenset({"nrt"}))
            self.assertEqual(w.counts["detections_on_map"], 0)
            self.assertEqual(w.calendar.rows, [])
            self.assertEqual(w.calendar.item(0, 4).text(), "—")              # placeholder, never "0"
            self.assertEqual(w.strip.passes, [])
            self.assertIn("включить Архив NASA", w.palette("включить архив"))
            self.assertTrue(w.checks["standard"].isChecked())
            w.window_box.setCurrentIndex(1)                                  # Nov 2026 is NRT only:
            nov = w.counts["detections_on_map"]
            self.assertGreater(nov, 0)
            w.checks["nrt"].setChecked(False)                                # archive only removes real rows
            self.assertEqual((w.counts["detections_on_map"], w.calendar.rows), (0, []))
            w.checks["nrt"].setChecked(True)
            self.assertEqual(w.counts["detections_on_map"], nov)
        finally:
            w.window_box.setCurrentIndex(0)
            w.checks["standard"].setChecked(True)
            w.checks["nrt"].setChecked(True)
        self.assertEqual(w.counts["detections_on_map"], 3217)
        self.assertEqual(w.counts["calendar_rows"], 28)

    def test_header_counts_per_satellite(self):
        """Header: each satellite's own detection count in the filter, never a sum; no records = "—", never 0."""
        w = self.win
        cal = {}
        for r in w.calendar.rows:
            if r["positive_count"] is not None:
                cal[r["platform"]] = cal.get(r["platform"], 0) + r["positive_count"]
        self.assertEqual(cal, {"Aqua": 215, "S-NPP": 3002})
        self.assertEqual(w.source_counts, {"Aqua": "215", "S-NPP": "3002", "NOAA-20": "—"})
        self.assertIn("3002", w.source_labels["S-NPP"].text())
        self.assertNotIn(str(215 + 3002), " ".join(l.text() for l in w.source_labels.values()))
        self.assertIn("наблюдаемость неизвестна", w.source_labels["NOAA-20"].toolTip())
        from collections import Counter
        self.assertEqual(Counter(p.data(1) for p in w.map.points), {"Aqua": 215, "S-NPP": 3002})
        w.presentation()                                                     # F5 (13 pt): the plate still fits
        try:
            self.assertLessEqual(w.plate.minimumSizeHint().width(), 1920)
        finally:
            w.presentation()
            self.qapp.processEvents()
        try:
            w.window_box.setCurrentIndex(1)                                  # Nov 2026: S-NPP stopped, east empty
            self.assertEqual(w.source_counts["S-NPP"], "—")
            self.assertIn("доставка остановлена", w.source_labels["S-NPP"].toolTip())
            self.assertIn("⊘", w.source_labels["S-NPP"].text())
            w.window_box.setCurrentIndex(0)
            w.checks["S-NPP"].setChecked(False)                              # not selected: no number at all
            self.assertEqual(w.source_counts["S-NPP"], "")
            self.assertIn("не выбрана", w.source_labels["S-NPP"].toolTip())
            w.set_day_range(("2023-06-09", "2023-06-09"))                    # follows the filter
            self.assertEqual(w.source_counts["Aqua"], "38")
        finally:
            w.checks["S-NPP"].setChecked(True)
            w.set_day_range(None)
        self.assertEqual(w.source_counts["S-NPP"], "3002")

    def test_day_strip_bars_per_satellite(self):
        """Day strip: one bar per satellite in its colour, never one bar for Aqua + VIIRS; empty row hatched."""
        w, s, a = self.win, self.win.strip, self.app_mod
        days = {d: c for d, c, _ in s.days}
        self.assertEqual(days["2023-06-09"], {"Aqua": 38, "S-NPP": 188})
        self.assertIsNone(days["2023-06-10"]["Aqua"])                       # empty row: unknown, never 0
        self.assertGreater(days["2023-06-10"]["S-NPP"], 0)
        text = s.day_text(1)
        self.assertIn("09.06: Aqua 38 (часть строк пуста) · S-NPP 188 (часть строк пуста)", text)  # nights empty
        self.assertNotIn(str(38 + 188), text)
        self.assertIn("Aqua нет записей", s.day_text(2))
        img = s.grab().toImage()
        dpr = img.devicePixelRatio()
        w_day = s.width() / len(s.days)
        top = max((n for c in days.values() for n in c.values() if n), default=1)
        for bar, plat, n in s._bars(1 * w_day, w_day, days["2023-06-09"]):
            x = int(bar.center().x() * dpr)
            for y in (25, 26 - s.bar_h(n, top) + 0.5):                    # bottom and top row of every bar
                self.assertEqual(img.pixelColor(x, int(y * dpr)).name().upper(), a.PLATFORM_STYLE[plat][1].upper())
            above = img.pixelColor(x, int((26 - s.bar_h(n, top) - 1.5) * dpr))   # and nothing above it
            self.assertNotEqual(above.name().upper(), a.PLATFORM_STYLE[plat][1].upper())
        self.assertGreaterEqual(s.bar_h(38, 1926), 11)                      # Aqua's tens visible next to S-NPP
        self.assertLess(s.bar_h(38, top), s.bar_h(188, top))
        self.assertEqual(s.bar_h(top, top), 22)
        self.assertEqual(s.bar_h(top * 2, top), 22)                         # never over the lane
        self.assertGreater(s.bar_h(1, top), 2)
        self.assertEqual((s.bar_h(0, 0), s.bar_h(0, 1)), (2, 2))            # all-zero window: no division by zero
        self.assertIn("логарифм", text)
        r = s.scale_rect                                                    # the scale is named on the strip,
        self.assertIsNotNone(r)                                             # in the date row, left of the date
        self.assertGreaterEqual(r.top(), 39)
        ink = {img.pixelColor(int(x * dpr), int(r.center().y() * dpr)).name() for x in range(int(r.left()), int(r.right()))}
        self.assertGreater(len(ink), 1)                                     # text drawn there, not empty background
        s.days[1] = ("2023-06-09", {"Aqua": 0, "S-NPP": 188}, False)        # observed zero: no bar at all
        try:
            img = s.grab().toImage()
            bar = s._bars(w_day, w_day, s.days[1][1])[0][0]
            px = img.pixelColor(int(bar.center().x() * dpr), int(25 * dpr))
            self.assertNotEqual(px.name().upper(), a.PLATFORM_STYLE["Aqua"][1].upper())
        finally:
            w.refresh(w.bus.fs)

    def test_static_mask_mark(self):
        """harmony.static_mask cells are labelled once in the tooltip and the card; nothing hidden or uncounted."""
        from harmony import static_mask
        w, a = self.win, self.app_mod
        rows = {r[0]: r for r in w.conn.execute("SELECT det_id, lat, lon, type FROM detection")}
        on_mask = {p.data(0) for p in w.map.points if static_mask.is_static(*rows[p.data(0)][1:3])}
        self.assertEqual(len(on_mask), 35)                                   # east, 08–14.06.2023
        both = {d for d in on_mask if rows[d][3] in ("2", "3")}
        mask_only = on_mask - both
        self.assertTrue(both and mask_only)                                  # both cases exist in the pilot
        tips = {p.data(0): p.toolTip() for p in w.map.points}
        for d in mask_only:                                                  # FIRMS says fire (type 0): "вероятно"
            self.assertIn(a.MASK_NOTE, tips[d])
            self.assertNotIn("не растительный пожар", tips[d])
        for d in both:                                                       # one label, not two
            self.assertEqual(tips[d].count("не растительный пожар"), 1)
            self.assertIn("маска повторяемости тоже", tips[d])
        self.assertEqual({d for d, t in tips.items() if "маск" in t}, on_mask)
        self.assertEqual(w.counts["detections_on_map"], 3217)
        w.show_detection(next(iter(mask_only)))
        card = w.inspector.toPlainText()
        self.assertIn(a.MASK_NOTE, card)
        self.assertEqual(card.count("Постоянный источник тепла"), 1)        # the mask's own text, once
        other = next(d for d in tips if d not in on_mask)
        w.show_detection(other)
        self.assertNotIn("маска повторяемости", w.inspector.toPlainText())
        w.refresh(w.bus.fs)

    def test_fire_object_in_card(self):
        """Point card: its fire object (first/last detection, satellites with their own counts), no fire count."""
        from harmony import fire_objects, static_mask
        w = self.win
        objs = fire_objects.fire_objects(w.conn, w.bus.fs)
        big = max(objs, key=lambda o: len(o.det_ids))
        w.show_detection(big.det_ids[0])
        card = w.inspector.toPlainText()
        self.assertIn(f"первая детекция {big.first_utc:%Y-%m-%d %H:%M} UTC", card)
        self.assertIn(f"последняя {big.last_utc:%Y-%m-%d %H:%M} UTC", card)
        for p in big.platforms:
            self.assertIn(f"{p} (детекций {big.n_by_platform[p]})", card)
        self.assertNotIn(f"детекций {sum(big.n_by_platform.values())}", card)  # never added across satellites
        self.assertIn("а не число пожаров", card)
        cached = w._objects
        w.checks["S-NPP"].setChecked(False)                                  # a new filter regroups
        try:
            w.show_detection(next(p.data(0) for p in w.map.points))
            self.assertIsNot(w._objects, cached)
            self.assertNotIn("S-NPP (детекций", w.inspector.toPlainText())
        finally:
            w.checks["S-NPP"].setChecked(True)
        pos = {r[0]: (r[1], r[2]) for r in w.conn.execute("SELECT det_id, lat, lon FROM detection")}
        static = next(p.data(0) for p in w.map.points if static_mask.is_static(*pos[p.data(0)]))
        w.show_detection(static)
        self.assertIn("в очаги не входит", w.inspector.toPlainText())
        w.refresh(w.bus.fs)

    def test_about_window(self):
        """«О программе» from Ctrl+K and from the F1 help: harmony.about text; F1 lists it."""
        from unittest import mock
        from harmony import about
        w = self.win
        dlg = w.show_about(modal=False)
        try:
            self.assertIn("SteppeShield HARMONY", dlg.windowTitle())
            text = dlg.findChild(self.app_mod.QTextBrowser).toPlainText()
            self.assertIn("Чего не делает", text)
            self.assertIn("Спутники не складываются", text)
        finally:
            dlg.deleteLater()
        with mock.patch.object(w, "show_about") as shown:
            w.palette("о программе")
            shown.assert_called_once()
        self.assertIn("О программе", self.app_mod.help_html())
        help_dlg = w.show_help(modal=False)
        try:
            btn = next(b for b in help_dlg.findChildren(self.app_mod.QPushButton) if b.text() == "О программе")
            with mock.patch.object(w, "show_about") as shown:
                btn.click()
                shown.assert_called_once()
        finally:
            help_dlg.deleteLater()

    def test_command_palette(self):
        w = self.win
        self.assertEqual(w.palette("9 июня"), ["перейти к 2023-06-09"])
        sel = w.calendar.selectionModel().selectedRows()
        self.assertEqual(w.calendar.rows[sel[0].row()]["date_utc"], "2023-06-09")
        self.assertTrue(w.checks["north"].isChecked() is False)
        try:
            self.assertEqual(w.palette("север"), ["включить Север"])
            self.assertTrue(w.checks["north"].isChecked())
        finally:
            w.checks["north"].setChecked(False)
        self.assertEqual(w.palette("нет такой команды"), [])
        self.assertEqual(w.palette(""), [])                          # empty query runs nothing
        try:
            self.assertEqual(w.palette("20"), ["снять NOAA-20 (VIIRS)"])      # a whole number: not the year 2023
            self.assertFalse(w.checks["NOAA-20"].isChecked())
        finally:
            w.checks["NOAA-20"].setChecked(True)
        self.assertIn("экспорт CSV/JSON/GeoJSON/Shapefile (Ctrl+E)", [t for t, _ in w.commands()])

    def test_oblast_borders_layer(self):
        labels = [it.text() for it in self.win.map.frame if hasattr(it, "text")]
        self.assertIn("Абайская", labels)                  # 2022 reform: Semey is in Abai oblast
        self.assertEqual(sum(1 for t in labels if t not in ("ВОСТОК", "СЕВЕР")), 20)

    def test_fit_shows_the_bulk(self):
        """Fit frames the fire, not a few strays hundreds of km away: at most 2 % of the points out of view,
        and the view is much closer than the full extent of all points."""
        from PySide6.QtCore import QRectF
        m = self.win.map
        m.fit()
        self.qapp.processEvents()
        view = m.mapToScene(m.viewport().rect()).boundingRect()
        screen = QRectF(m.viewport().rect())                               # on screen: through the tilt
        out = sum(1 for p in m.points if not screen.contains(m.to_screen(p.pos())))
        self.assertLessEqual(out, len(m.points) // 50)
        xs = [p.pos().x() for p in m.points]
        self.assertLess(view.width(), (max(xs) - min(xs)) / 2)             # the default east window has strays
        m.viewport().grab()
        self.assertEqual(m.count_out(), out)                               # counted once the view settles
        self.assertGreater(out, 0)
        try:                                                               # curtain: both halves, same count
            self.win.curtain_box.setChecked(True)
            m.viewport().grab()
            self.assertEqual(m.count_out(), out)
        finally:
            self.win.curtain_box.setChecked(False)

    def test_dashboard_cards(self):
        """The mockup's cards read the window's filter: each satellite its own number, never a sum; an empty
        calendar row is "нет" (None), never 0; pills and satellite cards drive the same filter widgets."""
        from PySide6.QtWidgets import QLabel
        w = self.win
        rows, g = w.calendar.rows, w.cal_grid
        key = ("2023-06-10", "D", "Aqua")
        self.assertTrue(all(r["positive_count"] is None for r in rows if (r["date_utc"], r["daynight"], r["platform"]) == key))
        self.assertIsNone(g.cells[key])                                   # drawn "нет", not 0
        for plat in ("Aqua", "S-NPP"):
            own = sum(r["positive_count"] or 0 for r in rows if r["platform"] == plat)
            self.assertEqual(sum(v for (d, dn, p), v in g.cells.items() if p == plat and v), own)
        self.assertEqual(dict(w.week_bars.items),
                         {p: int(n) for p, n in w.source_counts.items() if n.isdigit()})   # one bar each, no total
        self.qapp.processEvents()                                         # old alert items are deleted later
        texts = " ".join(lab.text() for lab in w.alerts_card.findChildren(QLabel))
        self.assertNotIn("S-NPP остановлен", texts)                         # the 2026 stop is outside June 2023
        self.assertNotIn("Пик зависит", texts)                             # ML item only with the ML layer on
        self.assertIn("10.06 без записей", texts)
        self.assertEqual(w.sat_cards["S-NPP"].badge.text(), "Без остановки")
        self.assertEqual(w.sat_cards["NOAA-20"].badge.text(), "Нет данных")
        w.window_box.setCurrentIndex(1)                                    # November 2026: the stop is in the period
        try:
            self.qapp.processEvents()
            self.assertEqual(w.sat_cards["S-NPP"].badge.text(), "Остановлен")
            self.assertEqual(w.status_stop.value.text(), "1")
            self.assertIn("S-NPP остановлен", " ".join(lab.text() for lab in w.alerts_card.findChildren(QLabel)))
        finally:
            w.window_box.setCurrentIndex(0)
            self.qapp.processEvents()
        self.assertTrue(w.icon_buttons[2].dot)
        side = " ".join(lab.text() for lab in w.filters_dock.widget().findChildren(QLabel))
        self.assertNotIn("В работе", side)                                # only a stop event is known, not "online"
        self.assertIn("Без остановки", side)
        try:
            w.sat_cards["Aqua"].toggled.emit("Aqua", False)               # card click: Aqua out of the filter
            self.assertNotIn("Aqua", w.bus.fs.platforms)
            self.assertFalse(w.sat_cards["Aqua"].on)
        finally:
            w.sat_cards["Aqua"].toggled.emit("Aqua", True)
        self.assertIn("Aqua", w.bus.fs.platforms)
        try:
            w.show_tab("Календарь")
            self.assertTrue(w.timeline_dock.isVisible())
            w.show_tab("Сравнение")
            self.assertTrue(w.curtain_box.isChecked() and not w.timeline_dock.isVisible())
        finally:
            w.show_tab("Карта")
        self.assertFalse(w.curtain_box.isChecked() or w.timeline_dock.isVisible())
        w._grid_pick("2023-06-09", "D", "S-NPP")                         # calendar card cell -> its calendar row
        r = w.calendar.rows[w.calendar.selectionModel().selectedRows()[0].row()]
        self.assertEqual((r["date_utc"], r["daynight"], r["platform"]), ("2023-06-09", "D", "S-NPP"))
        self.assertEqual(w.popup_cell, ("2023-06-09", "D", "S-NPP"))
        w.calendar.clearSelection()
        w.map.show_detections(w.bus.fs)

    def test_tilt_round_trip(self):
        """Tilted map: screen -> scene undoes scene -> screen; flat again, screen is the plain view mapping."""
        from PySide6.QtCore import QPointF
        m = self.win.map
        self.assertFalse(m.tilt)                                          # flat by default (speed)
        self.assertEqual(len(m.relief.areas), 2)                          # east and north relief images load
        m.set_tilt(True)
        for p in m.points[::400]:
            back = m.scene_at(m.to_screen(p.pos()))
            self.assertLess(abs(back.x() - p.pos().x()) + abs(back.y() - p.pos().y()), 1e-3)
        g = m._geom()
        top, bottom = m.view_pos(QPointF(0, 0)), m.view_pos(QPointF(0, m.viewport().height()))
        self.assertLess(top.x(), -g[0] + 1)                               # far edge: wider ground than the screen
        self.assertAlmostEqual(bottom.x(), 0, delta=1)                    # near edge 1:1
        m.set_tilt(False)
        p = m.points[0].pos()
        self.assertEqual(m.to_screen(p), m.viewportTransform().map(p))

    def test_rule_card_said_once(self):
        """Offline: the note already says "карточка по правилам"; no second and third copy above the card."""
        from harmony import analyst
        w = self.win
        w._render(analyst.rule_card(w.conn, w.bus.fs, ""), "вопрос",
                  note="ИИ отключён в этом режиме: показана карточка по правилам.")
        self.assertEqual(w.analyst_view.toPlainText().lower().count("карточка по правилам"), 1)
        w._render(analyst.rule_card(w.conn, w.bus.fs, ""), "вопрос")       # no note: the head says it
        self.assertEqual(w.analyst_view.toPlainText().lower().count("карточка по правилам"), 1)
        w._render(analyst.rule_card(w.conn, w.bus.fs, ""), "вопрос", stale=True)   # stale head: the text says it
        self.assertEqual(w.analyst_view.toPlainText().lower().count("карточка по правилам"), 1)

    def test_presentation_mode(self):
        w, m = self.win, self.app_mod
        frame, items = len(w.map.frame), len(w.map.scene().items())
        w.select_day("2023-06-10")
        sel = w.calendar.selectionModel().selectedRows()
        self.assertTrue(sel, "2023-06-10 must be in the default filter")
        row = sel[0].row()
        from harmony import analyst
        w._render(analyst.rule_card(w.conn, w.bus.fs, ""), "вопрос")          # an answer with inline colours
        card = w.inspector.toPlainText()
        w.timeline_dock.show()                                   # the full table (the «Календарь» pill)
        try:
            w.presentation()
            self.qapp.processEvents()
            self.assertEqual(m.BG, "#F3F1EC")
            self.assertIn("13pt", self.qapp.styleSheet())
            self.assertEqual((w.map.overlay_pt, w.strip.height()), (11, 70))   # legend and strip grow for the room
            self.assertFalse(w.inspector_dock.isVisible() or w.calendar.isVisible())
            self.assertTrue(w.strip.isVisible() and w.filters_dock.isVisible())
            self.assertIn(m.PANEL, w.plate.styleSheet())
            self.assertEqual(len(w.map.frame), frame)           # redrawn, not duplicated
            self.assertEqual(w.map.frame[0].pen().color().name().upper(), m.LINE.upper())
            self.assertEqual(len(w.map.scene().items()), items)  # nothing duplicated
            self.assertEqual(w.calendar.selectionModel().selectedRows()[0].row(), row)   # selection kept
            self.assertEqual(w.inspector.toPlainText(), card)
            self.assertIn(m.TEXT.lower(), w.analyst_view.toHtml().lower())     # answer re-rendered on paper
        finally:
            if getattr(w, "_present_on", False):
                w.presentation()
            m.set_theme("dark")
            self.qapp.setStyleSheet(m.qss())
        self.qapp.processEvents()
        self.assertEqual(m.BG, m.THEMES["dark"]["BG"])
        self.assertIn("9pt", self.qapp.styleSheet())
        self.assertEqual((w.map.overlay_pt, w.strip.height()), (8, 50))
        self.assertTrue(w.inspector_dock.isVisible() and w.calendar.isVisible())
        # timeline hidden at entry (Ctrl+J): the table must come back with it, not stay hidden for good
        w.timeline_dock.hide()
        w.presentation()
        w.presentation()
        w.timeline_dock.show()
        self.qapp.processEvents()
        self.assertTrue(w.calendar.isVisible())
        # F5 widens the inspector to 470 px; after F5 it opens at its working width, not squeezed or still wide
        for opened_inside in (False, True):
            w.inspector_dock.hide()
            w.presentation()
            if opened_inside:
                w.inspector_dock.show()
                self.qapp.processEvents()
            w.presentation()
            w.inspector_dock.show()
            self.qapp.processEvents()
            self.assertTrue(250 <= w.inspector_dock.width() <= 350, (opened_inside, w.inspector_dock.width()))

    def test_export_follows_window_filter(self):
        import tempfile
        w = self.win
        import csv
        name = {"aqua": "Aqua", "snpp": "S-NPP", "noaa20": "NOAA-20"}
        for idx in (0, 1):                                    # both pilot windows
            w.window_box.setCurrentIndex(idx)
            try:
                with tempfile.TemporaryDirectory() as d:
                    files = {p.name for p in w.export_to(d)}
                    self.assertTrue({"calendar.csv", "detections.geojson", "detections_shp.zip"} <= files)
                    self.assertEqual([p.name for p in w.export_to(d, 2)][0], "detections_shp.zip")
                    with open(Path(d) / "calendar.csv", encoding="utf-8", newline="") as f:
                        got = [(r["date_utc"], r["daynight"], r["area_id"], name[r["platform"]],
                                int(r["positive_count"]) if r["positive_count"] else None,
                                int(r["positive_cells"]) if r["positive_cells"] else None) for r in csv.DictReader(f)]
                shown = [(r["date_utc"], r["daynight"], r["region_id"], r["platform"], r["positive_count"],
                          r["positive_cells"]) for r in w.calendar.rows]
                self.assertEqual(got, shown)                  # same rows, same values, same order as the table
            finally:
                w.window_box.setCurrentIndex(0)

    def test_mouse_click_on_point(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        w = self.win
        w.map.fit()
        self.qapp.processEvents()
        item = w.map.points[-1]
        pos = w.map.to_screen(item.pos()).toPoint()           # through the tilt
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


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class LiveAnalyst(unittest.TestCase):
    """Analyst tab with a scripted provider on a real DB file (the worker opens its own connection)."""

    @classmethod
    def setUpClass(cls):
        import json
        import shutil
        import tempfile
        from harmony import app
        from harmony.ai_provider import ProviderResponse, ScriptedProvider
        cls.json, cls.shutil = json, shutil
        cls.qapp = QApplication.instance() or QApplication([])
        cls.tmp = Path(tempfile.mkdtemp())
        cls.db_path = cls.tmp / "h.sqlite"
        cls.ProviderResponse, cls.ScriptedProvider = ProviderResponse, ScriptedProvider
        cls.script = []
        cls.win = app.MainWindow(app.open_db(cls.db_path), db_path=cls.db_path,
                                 provider_factory=lambda: ScriptedProvider(cls.script))
        cls.win.show()
        cls.qapp.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.win.conn.close()
        cls.shutil.rmtree(cls.tmp, ignore_errors=True)

    def step(self, name, args):
        call = {"call_id": name, "name": name, "arguments": self.json.dumps(args)}
        return self.ProviderResponse(None, [call], [{"type": "function_call", **call}], {"input_tokens": 10})

    def good(self, digest):
        ans = {"text": "В east 2023-06-08 днём у Aqua 18 обнаружений; это не пожары.",
               "evidence": ["semey_context_20230608_14|east|2023-06-08|D|aqua"],
               "limitations": ["rule_01_empty_row_unknown", "rule_02_detection_not_fire"], "filter_snapshot": digest}
        return [self.step("get_active_filter", {}),
                self.step("get_coverage", {"date_from": None, "date_to": None, "region_ids": None}),
                self.ProviderResponse(self.json.dumps(ans, ensure_ascii=False), [], [], {"output_tokens": 5})]

    def wait(self):
        # QTest.qWait keeps the GIL in PySide6 and starves the worker thread; sleep releases it.
        import time
        for _ in range(400):
            if not self.win.pending:
                return
            time.sleep(0.025)
            self.qapp.processEvents()
        self.fail("analyst did not answer")

    def ask(self, question):
        self.win.question.setText(question)
        self.win.ask()

    def test_checked_answer_with_clickable_evidence(self):
        type(self).script[:] = self.good(self.win.bus.fs.digest())
        self.ask("Сколько обнаружений Aqua 8 июня днём?")
        self.assertFalse(self.win.ask_btn.isEnabled())
        self.wait()
        text = self.win.analyst_view.toPlainText()
        self.assertIn("ответ прошёл проверку", text)
        self.assertIn("18 обнаружений", text)
        import re
        from PySide6.QtCore import QUrl
        href = re.search(r'href="(row:[^"]+)"', self.win.analyst_view.toHtml()).group(1)   # the real link
        self.win.analyst_view.anchorClicked.emit(QUrl(href))
        self.assertEqual(self.win.tabs.currentIndex(), 1)           # the answer stays in view
        sel = self.win.calendar.selectionModel().selectedRows()
        self.assertEqual(self.win.calendar.rows[sel[0].row()]["row_id"],
                         "semey_context_20230608_14|east|2023-06-08|D|aqua")
        log = self.win.conn.execute("SELECT mode FROM ai_log ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertEqual(log, "ai")

    def test_answer_for_old_filter_is_marked_stale(self):
        type(self).script[:] = self.good(self.win.bus.fs.digest())
        self.ask("Сколько обнаружений?")
        self.win.checks["north"].setChecked(True)            # filter changes while the analyst works
        try:
            self.wait()
            self.assertIn("Ответ относится к прежнему фильтру", self.win.analyst_view.toPlainText())
        finally:
            self.win.checks["north"].setChecked(False)

    def test_offline_gives_card_with_reason(self):
        type(self).script[:] = [ConnectionError("no network")]
        self.ask("Что с данными?")
        self.wait()
        text = self.win.analyst_view.toPlainText()
        self.assertIn("ИИ недоступен: ConnectionError", text)      # the reason, not just any card
        self.assertTrue(self.win.ask_btn.isEnabled())

    def test_ctrl_i_asks_about_selected_row(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        type(self).script[:] = [ConnectionError("offline")]
        self.win.calendar.selectRow(0)
        before = self.win.conn.execute("SELECT COUNT(*) FROM ai_log").fetchone()[0]
        QTest.keyClick(self.win, Qt.Key_I, Qt.ControlModifier)
        self.assertEqual(self.win.pending, 1)
        self.wait()
        q = self.win.question.text()
        self.assertTrue(q.startswith("Объясни строку semey_context_20230608_14|"))
        rows = self.win.conn.execute("SELECT question FROM ai_log WHERE id > (SELECT MAX(id) - 5 FROM ai_log)").fetchall()
        self.assertGreater(self.win.conn.execute("SELECT COUNT(*) FROM ai_log").fetchone()[0], before)
        self.assertIn(q, [r[0] for r in rows])

    def test_worker_failure_never_hangs(self):
        from harmony import app
        w = app.MainWindow(self.win.conn, db_path=self.tmp / "missing" / "nope.sqlite",
                           provider_factory=lambda: self.ScriptedProvider([]))
        w.question.setText("q")
        w.ask()
        import time
        for _ in range(200):
            if not w.pending:
                break
            time.sleep(0.025)
            self.qapp.processEvents()
        self.assertEqual(w.pending, 0)
        self.assertTrue(w.ask_btn.isEnabled())
        self.assertIn("сбой аналитика", w.analyst_view.toPlainText())
        w.close()

    def test_second_question_while_busy_is_announced(self):
        type(self).script[:] = self.good(self.win.bus.fs.digest())
        self.ask("первый")
        self.ask("второй")
        self.assertIn("ещё отвечает", self.win.statusBar().currentMessage())
        self.wait()

    def test_memory_db_runs_offline_cards_only(self):
        from harmony import app
        w = app.MainWindow(app.open_db(":memory:"))
        w.question.setText("q")
        w.ask()
        self.assertEqual(w.pending, 0)
        self.assertIn("ИИ отключён", w.analyst_view.toPlainText())
        w.close()


if __name__ == "__main__":
    unittest.main()
