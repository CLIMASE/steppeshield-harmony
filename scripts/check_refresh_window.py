"""Drive the real MainWindow on a COPY of the user DB: Ctrl+R, cancel mid-run, real FIRMS run, checks, screenshots.

  python -I -X utf8 scripts/check_refresh_window.py <repo> <empty_tmp_dir> <screenshot_dir>

The live DB is only read (sqlite backup, mode=ro); LOCALAPPDATA is pointed at <empty_tmp_dir>, so paths.user_db_path()
opens the copy. Needs firms_map_key in keyring "harmony" (never printed); without it use tests/test_refresh.py.
Prints a JSON report. Result of 15.11.2026: docs/refresh/README.md.
"""
import hashlib, json, os, sqlite3, sys, time
from pathlib import Path
repo, tmp, shots = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
live = Path(os.environ["LOCALAPPDATA"]) / "SteppeShield/harmony.sqlite"
os.environ["LOCALAPPDATA"] = str(tmp)                     # paths.user_db_path() now points at the copy
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path[:0] = [str(repo / "src"), str(repo / "oracle")]
copy = tmp / "SteppeShield/harmony.sqlite"
copy.parent.mkdir(parents=True, exist_ok=True)
src = sqlite3.connect(f"file:{live.as_posix()}?mode=ro", uri=True); dst = sqlite3.connect(copy); src.backup(dst); dst.close(); src.close()
from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from harmony import app, keys, paths
assert paths.user_db_path() == copy and copy != live
qapp = QApplication([])
win = app.MainWindow(app.open_db(paths.user_db_path()), db_path=paths.user_db_path())
win.show(); win.activateWindow(); qapp.processEvents(); win.map.fit(); qapp.processEvents()
win.grab().save(str(shots / "1_before.png"))

def state():
    c = win.conn
    h = hashlib.sha256()
    for t in ("detection", "detection_source", "observation_row", "ingest_batch"):
        for r in c.execute(f"SELECT * FROM {t} ORDER BY 1,2,3"):
            h.update(repr(tuple(r)).encode())
    return h.hexdigest()[:16], c.execute("SELECT COUNT(*) FROM detection").fetchone()[0]

has_key = bool(keys.get_firms_key())
report = {"db_copy": str(copy), "real_fetcher": has_key, "before": state(), "before_counts": dict(win.counts),
          "periods_before": [win.window_box.itemText(i) for i in range(win.window_box.count())]}
if not has_key:
    sys.exit("no FIRMS key: use tests/test_refresh.py (fake fetcher)")
live_stat = (live.stat().st_size, live.stat().st_mtime_ns)

def wait(cond, timeout=180):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        qapp.processEvents(); time.sleep(0.02)
    return cond()

def drive(cancel, out):
    dlg = win.refresh_dlg
    out["dialog_title"] = dlg.windowTitle()
    dlg.date_from.setDate(QDate(2026, 10, 1)); dlg.date_to.setDate(QDate(2026, 10, 5))
    out["what"] = dlg.what.text()
    QTest.mouseClick(dlg.start_btn, Qt.LeftButton)
    if cancel:
        out["progress_seen"] = wait(lambda: dlg.bar.value() >= 1, 60)
        QTest.mouseClick(dlg.cancel_btn, Qt.LeftButton)
    out["finished"] = wait(lambda: dlg.worker is None)
    out["log"] = dlg.log.toPlainText().splitlines()
    out["summary"] = None if dlg.summary is None else dlg.summary.__dict__
    dlg.grab().save(str(shots / ("2_cancel_dialog.png" if cancel else "3_done_dialog.png")))
    dlg.reject()

def via_ctrl_r(cancel):
    out = {}
    win.refresh_dlg = None
    win.activateWindow(); qapp.processEvents()                 # offscreen: focus is not returned after a modal
    QTimer.singleShot(300, lambda: drive(cancel, out) if win.refresh_dlg else None)
    QTest.keyClick(win, Qt.Key_R, Qt.ControlModifier)          # opens the modal dialog; returns when it closes
    out["opened_by_ctrl_r"] = win.refresh_dlg is not None
    return out

report["cancel_run"] = via_ctrl_r(True)
report["after_cancel"] = state()
report["real_run"] = via_ctrl_r(False)
qapp.processEvents(); win.map.fit(); qapp.processEvents()
report["after_run"] = state()
report["after_counts"] = dict(win.counts)
report["period_now"] = win.window_box.currentText()
report["period_chip"] = win.period_chip.text()
report["calendar_rows_shown"] = len(win.calendar.rows)
report["calendar_positive_sum"] = sum(r["positive_count"] or 0 for r in win.calendar.rows)
win.grab().save(str(shots / "4_after.png"))
# oracle reconciliation on the copy
import pilot_oracle
contract = json.loads((repo / "data/pilot_v1/completion/pilot_contract.json").read_text(encoding="utf-8"))
fails = []
rows, _, _ = pilot_oracle.recount(repo / "data/pilot_v1", contract, fails)
bad = 0
for (wid, a, d, dn, p), r in rows.items():
    plat = app.db.PLATFORM_NAME[p]
    got = win.conn.execute("SELECT n_detections FROM observation_row WHERE window_id=? AND region_id=? AND obs_date=? "
                           "AND daynight=? AND platform=?", (wid, a, d, dn, plat)).fetchone()
    ids = sorted(x[0] for x in win.conn.execute("SELECT det_id FROM detection WHERE region_id=? AND acq_date=? AND "
                                                "daynight=? AND platform=?", (a, d, dn, plat)))
    bad += (got is None or got[0] != r["positive_count"] or ids != r["detection_refs"])
report["oracle"] = {"failures": fails, "rows": len(rows), "mismatches": bad,
                    "pilot_rows_in_db": win.conn.execute("SELECT COUNT(*) FROM observation_row WHERE window_id<>'refresh_v1'").fetchone()[0],
                    "detections": sum(r["positive_count"] or 0 for r in rows.values())}
report["live_db_unchanged"] = live_stat == (live.stat().st_size, live.stat().st_mtime_ns)
print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
