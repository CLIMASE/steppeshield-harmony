"""«Обновить данные»: FIRMS refresh with a fake fetcher (no network). Success, duplicates, cancel, network error,
invalid record, rollback, no key, oracle reconciliation of the pilot after a refresh, and the window flow."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.error
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "oracle"))

from harmony import db, ingest, refresh  # noqa: E402

PILOT = REPO / "data/pilot_v1"
CONTRACT = json.loads((PILOT / "completion/pilot_contract.json").read_text(encoding="utf-8"))
KEY = "FAKEKEY0123456789abcdef"
VIIRS = "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_ti5,frp,daynight"
MODIS = "latitude,longitude,brightness,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_t31,frp,daynight"
# source -> [(lat, lon, date, hhmm, sat, confidence, daynight)]
RECORDS = {
    "VIIRS_SNPP_NRT": [(50.5, 80.1, "2026-11-10", "0812", "N", "n", "D"),
                       (50.6, 80.2, "2026-11-10", "2015", "N", "h", "N"),
                       (50.7, 80.3, "2026-11-09", "0750", "N", "n", "D"),     # pilot date: frozen, skipped
                       (45.0, 80.0, "2026-11-10", "0812", "N", "n", "D")],    # outside both areas
    "VIIRS_NOAA20_NRT": [(51.5, 66.0, "2026-11-11", "0901", "N20", "l", "D")],
    "MODIS_NRT": [(51.0, 79.0, "2026-11-12", "0630", "Terra", "50", "D"),     # Terra: excluded
                  (51.1, 79.1, "2026-11-12", "0815", "Aqua", "77", "D")],
}
D0, D1 = date(2026, 11, 8), date(2026, 11, 13)          # 08..12 inclusive; 08, 09 are inside the pilot window
FETCHED = "2026-11-15T06:00:00Z"


def fake_fetch(url, records=RECORDS):
    *_, key, source, bbox, days, start = url.split("/")
    assert key == KEY
    west, south, east, north = map(float, bbox.split(","))
    lines = [MODIS if source.startswith("MODIS") else VIIRS]
    for lat, lon, d, t, sat, conf, dn in records.get(source, []):
        if west <= lon <= east and south <= lat <= north and start <= d:
            ver = "6.1NRT" if source.startswith("MODIS") else "2.0NRT"
            lines.append(f"{lat},{lon},330.1,0.4,0.4,{d},{t},{sat},X,{conf},{ver},290.2,5.5,{dn}")
    return ("\n".join(lines) + "\n").encode()


def pilot_conn(path=":memory:"):
    conn = db.connect(path)
    ingest.ingest_pilot(conn, PILOT)
    return conn


def snapshot(conn):
    return [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("detection", "detection_source", "observation_row", "ingest_batch")]


def do_refresh(conn, db_path=None, fetch=fake_fetch, **kw):
    reqs = refresh.plan(CONTRACT, D0, D1, "nrt", ["east", "north"])
    fetched = refresh.fetch_all(KEY, reqs, fetch, **kw)
    return refresh.apply(conn, refresh.parse(CONTRACT, fetched, "nrt", D1, FETCHED), refresh.backup(db_path))


class Core(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = pilot_conn()

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.base.backup(self.conn)
        self.conn.row_factory = sqlite3.Row

    def test_plan_chunks_of_five_days(self):
        reqs = refresh.plan(CONTRACT, D0, D1, "nrt", ["east", "north"])
        self.assertEqual(len(reqs), 2 * 1 * 3)
        self.assertEqual({r.days for r in reqs}, {5})
        self.assertEqual(len(refresh.plan(CONTRACT, date(2026, 10, 1), date(2026, 10, 12), "standard", ["east"])), 9)
        self.assertNotIn(KEY, reqs[0].label)
        with self.assertRaises(refresh.RefreshError):
            refresh.plan(CONTRACT, D0, date(2026, 12, 31), "nrt", ["east"])

    def test_success_with_provenance(self):
        before = snapshot(self.conn)
        s = do_refresh(self.conn)
        self.assertEqual((s.added, s.duplicates, s.frozen), (4, 0, 1))
        # 3 fetched days outside the pilot (10, 11, 12) x D/N x 3 platforms x 2 areas
        self.assertEqual((s.rows_new, s.rows_updated, s.rows_skipped), (36, 0, 0))
        self.assertEqual(snapshot(self.conn)[0], before[0] + 4)
        r = self.conn.execute("SELECT * FROM observation_row WHERE window_id='refresh_v1' AND region_id='east' AND "
                              "obs_date='2026-11-10' AND daynight='D' AND platform='S-NPP'").fetchone()
        self.assertEqual((r["n_detections"], r["n_cells"], r["product"]), (1, 1, "nrt"))
        self.assertIn("delivery_stop_before_date", r["availability_flags"])      # S-NPP stop event 2026-11-02
        empty = self.conn.execute("SELECT n_detections, coverage_status, observation_state FROM observation_row WHERE "
                                  "window_id='refresh_v1' AND platform='NOAA-20' AND region_id='east'").fetchall()
        self.assertTrue(all(e[0] is None for e in empty))                         # empty = NULL, never 0
        self.assertEqual({e[1] for e in empty}, {"coverage_unknown"})
        src = self.conn.execute("SELECT s.source, s.line, b.imported_utc, b.sha256 FROM detection d JOIN "
                                "detection_source s USING(det_id) JOIN ingest_batch b USING(batch_id) "
                                "WHERE d.platform='NOAA-20' AND d.acq_date='2026-11-11'").fetchone()
        self.assertEqual(src[0], "firms_api:VIIRS_NOAA20_NRT:north:2026-11-08+5d")
        self.assertEqual((src[1], src[2], len(src[3])), (2, FETCHED, 64))
        for t in ("ingest_batch", "detection_source", "observation_row", "meta"):
            dump = json.dumps([list(x) for x in self.conn.execute(f"SELECT * FROM {t}")])
            self.assertNotIn(KEY, dump)

    def test_rerun_is_idempotent(self):
        do_refresh(self.conn)
        after_first = snapshot(self.conn)
        s = do_refresh(self.conn)
        self.assertEqual((s.added, s.duplicates, s.rows_new, s.rows_updated), (0, 4, 0, 36))
        self.assertEqual(snapshot(self.conn), after_first)

    def test_cancel_leaves_db_unchanged(self):
        before, calls = snapshot(self.conn), []

        def fetch(url):
            calls.append(url)
            return fake_fetch(url)
        with self.assertRaises(refresh.Cancelled):
            do_refresh(self.conn, fetch=fetch, cancelled=lambda: len(calls) >= 2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(snapshot(self.conn), before)

    def test_network_error_leaves_db_unchanged_and_hides_key(self):
        before, calls = snapshot(self.conn), []

        def fetch(url):
            calls.append(url)
            if len(calls) == 3:
                raise urllib.error.URLError(f"timed out for {url}")
            return fake_fetch(url)
        with self.assertRaises(refresh.RefreshError) as cm:
            do_refresh(self.conn, fetch=fetch)
        self.assertNotIn(KEY, str(cm.exception))
        self.assertIn("Ошибка сети", str(cm.exception))
        self.assertEqual(snapshot(self.conn), before)

    def test_rejected_key_answer(self):
        with self.assertRaises(refresh.RefreshError) as cm:
            do_refresh(self.conn, fetch=lambda url: b"Invalid MAP_KEY.")
        self.assertIn("ключ не принят", str(cm.exception))

    def test_invalid_record_fails_whole_run(self):
        bad = dict(RECORDS, VIIRS_NOAA20_NRT=[(51.5, 66.0, "2026-11-11", "0901", "N20", "maybe", "D")])
        before = snapshot(self.conn)
        with self.assertRaises(refresh.RefreshError):
            do_refresh(self.conn, fetch=lambda url: fake_fetch(url, bad))
        self.assertEqual(snapshot(self.conn), before)

    def test_write_failure_rolls_back(self):
        reqs = refresh.plan(CONTRACT, D0, D1, "nrt", ["east", "north"])
        parsed = refresh.parse(CONTRACT, refresh.fetch_all(KEY, reqs, fake_fetch), "nrt", D1, FETCHED)
        list(parsed.dets.values())[-1]["platform"] = "Landsat"      # CHECK constraint fails after earlier inserts
        before = snapshot(self.conn)
        with self.assertRaises(sqlite3.IntegrityError):
            refresh.apply(self.conn, parsed)
        self.assertEqual(snapshot(self.conn), before)

    def test_future_days_get_no_rows(self):
        reqs = refresh.plan(CONTRACT, D0, D1, "nrt", ["east"])
        parsed = refresh.parse(CONTRACT, refresh.fetch_all(KEY, reqs, fake_fetch), "nrt", D1, "2026-11-11T03:00:00Z")
        days = {k[1] for k in parsed.keys}
        self.assertEqual(days, {"2026-11-10", "2026-11-11"})
        s = refresh.apply(self.conn, parsed)
        part = self.conn.execute("SELECT obs_date, partial_snapshot_source_refs FROM observation_row "
                                 "WHERE window_id='refresh_v1' AND platform='S-NPP' AND daynight='D'").fetchall()
        self.assertEqual({d: json.loads(p) != [] for d, p in part}, {"2026-11-10": False, "2026-11-11": True})
        self.assertEqual(s.rows_new, 2 * 2 * 3)

    def test_oracle_reconciliation_holds_after_refresh(self):
        """Pilot rows and detections in the DB still equal the independent oracle recount."""
        import pilot_oracle
        extra = dict(RECORDS, VIIRS_SNPP_NRT=RECORDS["VIIRS_SNPP_NRT"] + [(50.9, 81.0, "2026-11-08", "0700", "N", "n",
                                                                           "D")])   # new det_id on a pilot date
        s = do_refresh(self.conn, fetch=lambda url: fake_fetch(url, extra))
        self.assertEqual(s.frozen, 2)
        failures = []
        rows, dets, _ = pilot_oracle.recount(PILOT, CONTRACT, failures)
        self.assertEqual(failures, [])
        n_db = self.conn.execute("SELECT COUNT(*) FROM observation_row WHERE window_id<>'refresh_v1'").fetchone()[0]
        self.assertEqual((n_db, len(rows)), (152, 152))
        for (wid, a, d, dn, p), r in rows.items():
            plat = db.PLATFORM_NAME[p]
            got = self.conn.execute("SELECT n_detections FROM observation_row WHERE window_id=? AND region_id=? AND "
                                    "obs_date=? AND daynight=? AND platform=?", (wid, a, d, dn, plat)).fetchone()
            self.assertEqual(got[0], r["positive_count"], (wid, a, d, dn, p))
            ids = sorted(x[0] for x in self.conn.execute(
                "SELECT det_id FROM detection WHERE region_id=? AND acq_date=? AND daynight=? AND platform=?",
                (a, d, dn, plat)))
            self.assertEqual(ids, r["detection_refs"], (wid, a, d, dn, p))
        self.assertEqual(sum(r["positive_count"] or 0 for r in rows.values()), 3395)

    def test_backup_before_write(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            path = tmp / "h.sqlite"
            conn = pilot_conn(path)
            s = do_refresh(conn, db_path=path)
            self.assertTrue(Path(s.backup).is_file())
            old = sqlite3.connect(s.backup)
            self.assertEqual(old.execute("SELECT COUNT(*) FROM detection").fetchone()[0], 3395)
            old.close()
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM detection").fetchone()[0], 3399)
            conn.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class Dialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from harmony import app
        cls.app_mod = app
        cls.qapp = QApplication.instance() or QApplication([])
        cls.tmp = Path(tempfile.mkdtemp())
        cls.path = cls.tmp / "h.sqlite"
        cls.win = app.MainWindow(app.open_db(cls.path), db_path=cls.path)

    @classmethod
    def tearDownClass(cls):
        app = cls.app_mod
        for n in [n for n in app.WINDOWS if n.startswith(app.MainWindow.REFRESH_PREFIX)]:
            app.WINDOWS.pop(n)                  # module-level periods are shared with other test windows
        cls.win.close()
        cls.win.conn.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def dialog(self, **kw):
        from PySide6.QtCore import QDate
        dlg = refresh.RefreshDialog(self.win.conn, self.path, CONTRACT, self.win, today=date(2026, 11, 15), **kw)
        dlg.date_from.setDate(QDate(2026, 11, 8))
        dlg.date_to.setDate(QDate(2026, 11, 12))
        return dlg

    def wait(self, dlg, timeout=20):
        end = time.time() + timeout
        while dlg.worker is not None and time.time() < end:
            self.qapp.processEvents()
            time.sleep(0.01)
        self.assertIsNone(dlg.worker, "worker did not finish")

    def test_no_key_message(self):
        dlg = self.dialog(get_key=lambda: None, fetch=lambda url: self.fail("no fetch without a key"))
        dlg.start()
        self.assertIsNone(dlg.worker)
        self.assertIn("firms_map_key@harmony", dlg.log.toPlainText())
        dlg.deleteLater()

    def test_network_error_in_window(self):
        def fetch(url):
            raise urllib.error.URLError("no route")
        before = snapshot(self.win.conn)
        dlg = self.dialog(get_key=lambda: KEY, fetch=fetch)
        dlg.start()
        self.wait(dlg)
        self.assertIn("Ошибка сети", dlg.log.toPlainText())
        self.assertNotIn(KEY, dlg.log.toPlainText())
        self.assertIsNone(dlg.summary)
        self.assertEqual(snapshot(self.win.conn), before)
        self.assertTrue(dlg.start_btn.isEnabled())
        dlg.deleteLater()

    def test_cancel_in_window(self):
        def fetch(url):
            time.sleep(0.2)
            return fake_fetch(url)
        before = snapshot(self.win.conn)
        dlg = self.dialog(get_key=lambda: KEY, fetch=fetch)
        dlg.start()
        dlg.cancel()                         # while the first request runs
        self.wait(dlg)
        self.assertIn("Отменено", dlg.log.toPlainText())
        self.assertIsNone(dlg.summary)
        self.assertEqual(snapshot(self.win.conn), before)
        dlg.deleteLater()

    def test_z_success_updates_window(self):
        dlg = self.dialog(get_key=lambda: KEY, fetch=fake_fetch)
        dlg.applied.connect(self.win._data_refreshed)
        self.assertIn("запросов: 6", dlg.what.text())
        dlg.start()
        self.wait(dlg)
        self.assertEqual((dlg.summary.added, dlg.summary.duplicates), (4, 0), dlg.log.toPlainText())
        self.assertIn("Новых обнаружений добавлено: 4", dlg.log.toPlainText())
        name = "Обновлено, 10.11–12.11.2026"
        self.assertEqual(self.win.window_box.currentText(), name)
        self.assertEqual(self.app_mod.WINDOWS[name], (date(2026, 11, 10), date(2026, 11, 13)))
        c = self.win.counts                                               # default filter: east, all satellites
        self.assertEqual(c["detections_on_map"], 3)
        self.assertEqual(c["detections_on_map"], sum(r["positive_count"] or 0 for r in self.win.calendar.rows))
        self.assertEqual(c["calendar_rows"], 3 * 2 * 3)
        dlg.deleteLater()

    def test_zz_ctrl_r_in_real_window(self):
        """The real path: Ctrl+R on the main window opens the modal dialog; cancel, then a full run (a re-run of
        test_z: every record is a duplicate), then the oracle reconciliation of the pilot on the same DB."""
        from unittest import mock
        from PySide6.QtCore import QDate, Qt, QTimer
        from PySide6.QtTest import QTest
        import pilot_oracle

        def fetch(url):
            time.sleep(0.05)
            return fake_fetch(url)

        def via_ctrl_r(cancel):
            out = {}

            def drive():
                dlg = self.win.refresh_dlg
                dlg.date_from.setDate(QDate(2026, 11, 8))
                dlg.date_to.setDate(QDate(2026, 11, 12))
                QTest.mouseClick(dlg.start_btn, Qt.LeftButton)
                if cancel:
                    QTest.mouseClick(dlg.cancel_btn, Qt.LeftButton)
                self.wait(dlg)
                out.update(log=dlg.log.toPlainText(), summary=dlg.summary)
                dlg.reject()
            self.win.refresh_dlg = None
            self.win.show()
            self.win.activateWindow()
            self.qapp.processEvents()
            QTimer.singleShot(200, lambda: drive() if self.win.refresh_dlg else None)
            QTest.keyClick(self.win, Qt.Key_R, Qt.ControlModifier)     # returns when the modal dialog closes
            self.assertIsNotNone(self.win.refresh_dlg, "Ctrl+R did not open the dialog")
            return out

        with mock.patch.object(refresh, "http_fetch", fetch), mock.patch.object(refresh, "_keyring_key", lambda: KEY):
            before = snapshot(self.win.conn)
            out = via_ctrl_r(cancel=True)
            self.assertIn("Отменено", out["log"])
            self.assertEqual(snapshot(self.win.conn), before)
            out = via_ctrl_r(cancel=False)
        self.assertEqual((out["summary"].added, out["summary"].duplicates), (0, 4), out["log"])
        self.assertEqual(snapshot(self.win.conn), before)
        self.assertNotIn(KEY, out["log"])
        failures = []
        rows, _, _ = pilot_oracle.recount(PILOT, CONTRACT, failures)
        for (wid, a, d, dn, p), r in rows.items():
            got = self.win.conn.execute("SELECT n_detections FROM observation_row WHERE window_id=? AND region_id=? "
                                        "AND obs_date=? AND daynight=? AND platform=?",
                                        (wid, a, d, dn, db.PLATFORM_NAME[p])).fetchone()
            self.assertEqual(got[0], r["positive_count"])
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()
