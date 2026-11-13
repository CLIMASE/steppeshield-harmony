"""Oracle tests: the frozen pilot snapshot reproduces, and corrupted input is rejected."""
import csv
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "oracle"))
import pilot_oracle  # noqa: E402

ROOT = pilot_oracle.DEFAULT_ROOT


class PilotSnapshot(unittest.TestCase):
    def test_snapshot_reproduces(self):
        rep = pilot_oracle.run(ROOT)
        self.assertEqual(rep["failures"], [])
        self.assertEqual((rep["hashes_checked"], rep["rows"], rep["detections"], rep["empty_rows"]),
                         (31, 152, 3395, 98))
        self.assertEqual(rep["trace_detections"], 3395)
        self.assertEqual(rep["acceptance_checks"], 7)


class CorruptedInput(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "pilot_v1"
        shutil.copytree(ROOT, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_flipped_byte_fails_hash(self):
        p = self.root / "data/snpp_rolling7.csv"
        b = bytearray(p.read_bytes())
        b[-2] ^= 1
        p.write_bytes(bytes(b))
        rep = pilot_oracle.run(self.root)
        self.assertFalse(rep["ok"])
        self.assertIn("sha256 mismatch: data/snpp_rolling7.csv", rep["failures"])

    def test_missing_file_fails(self):
        (self.root / "data/noaa20_rolling7.csv").unlink()
        _, failures = pilot_oracle.check_hashes(self.root)
        self.assertIn("missing: data/noaa20_rolling7.csv", failures)

    def test_empty_row_turned_into_zero_is_caught(self):
        # Simulate the forbidden "no records = 0" bug in the shipped CSV.
        p = self.root / "completion/pilot_calendar.csv"
        rows = list(csv.reader(io.StringIO(p.read_text(encoding="utf-8"), newline="")))
        col = rows[0].index("positive_count")
        target = next(r for r in rows[1:] if r[col] == "")
        target[col] = "0"
        buf = io.StringIO(newline="")
        csv.writer(buf, lineterminator="\r\n").writerows(rows)
        p.write_text(buf.getvalue(), encoding="utf-8", newline="")
        rep = pilot_oracle.run(self.root)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("calendar.csv" in f and "positive_count" in f for f in rep["failures"]))

    def _edit_calendar_json(self, mutate):
        p = self.root / "completion/pilot_calendar.json"
        cal = json.loads(p.read_text(encoding="utf-8"))
        mutate(cal["rows"])
        p.write_text(json.dumps(cal, ensure_ascii=False), encoding="utf-8")
        return pilot_oracle.run(self.root)["failures"]

    def _row(self, rows, date_utc, platform, area="east"):
        return next(r for r in rows if (r["date_utc"], r["platform"], r["area_id"], r["daynight"])
                    == (date_utc, platform, area, "D"))

    def test_resealed_sums_still_caught(self):
        # Attacker changes data and regenerates SHA256SUMS.txt: the pinned hash catches it.
        p = self.root / "data/snpp_rolling7.csv"
        p.write_bytes(p.read_bytes() + b"\n")
        sums = self.root / "SHA256SUMS.txt"
        lines = sums.read_text(encoding="ascii").splitlines()
        new = pilot_oracle.sha256(p)
        lines = [f"{new}  data/snpp_rolling7.csv" if l.endswith("data/snpp_rolling7.csv") else l for l in lines]
        sums.write_bytes(("\r\n".join(lines) + "\r\n").encode("ascii"))
        _, failures = pilot_oracle.check_hashes(self.root)
        self.assertEqual(failures, ["sha256 mismatch: SHA256SUMS.txt (pinned)"])

    def test_duplicate_row_caught(self):
        failures = self._edit_calendar_json(lambda rows: rows.append(dict(rows[0])))
        self.assertTrue(any("duplicate row" in f for f in failures))
        self.assertIn("calendar.json: 153 rows, expected 152", failures)

    def test_timezone_shifted_period_caught(self):
        def shift(rows):
            self._row(rows, "2023-06-08", "aqua")["period_start_utc"] = "2023-06-08T00:00:00+05:00"
        self.assertTrue(any("period_start_utc" in f for f in self._edit_calendar_json(shift)))

    def test_delivery_flag_removed_caught(self):
        def drop(rows):
            r = self._row(rows, "2026-11-03", "snpp")
            r["availability_flags"] = ["positive_records_absent_in_snapshot"]
            r["availability_event_ids"] = []
        failures = self._edit_calendar_json(drop)
        self.assertTrue(any("availability_flags" in f for f in failures))
        self.assertTrue(any("availability_event_ids" in f for f in failures))

    def test_partial_snapshot_flag_caught(self):
        def drop(rows):
            r = self._row(rows, "2026-11-02", "aqua")
            r["partial_snapshot_date"] = False
            r["partial_snapshot_source_refs"] = []
        self.assertTrue(any("partial_snapshot" in f for f in self._edit_calendar_json(drop)))

    def test_positive_row_wrong_state_caught(self):
        def bad(rows):
            self._row(rows, "2023-06-08", "aqua")["observation_state"] = "positive_record_absent_observation_unknown"
        self.assertTrue(any("observation_state" in f for f in self._edit_calendar_json(bad)))

    def test_trace_source_line_caught(self):
        p = self.root / "completion/pilot_trace.json"
        tr = json.loads(p.read_text(encoding="utf-8"))
        first = next(iter(tr["detections"].values()))
        first["source_rows"][0]["line"] += 1
        p.write_text(json.dumps(tr), encoding="utf-8")
        self.assertTrue(any("trace: source rows mismatch" in f for f in pilot_oracle.run(self.root)["failures"]))


class Formulas(unittest.TestCase):
    def test_det_id_known_record(self):
        # Trace record: aqua 2023-06-08 0653 D 50.541 80.5949 (data/modis_2023_Kazakhstan.csv:10316)
        self.assertEqual(pilot_oracle.det_id("aqua", "2023-06-08", "0653", "D", 50.541, 80.5949),
                         "f00b8c3b62edeede359db8f17aed77c195452bef3e382caeb7f6cb30858cfc81")

    def test_grid_cell_known_record(self):
        cell = pilot_oracle.make_cell({"radius_km": 6371.0088, "standard_parallel_degrees": 50, "cell_km": 10})
        self.assertEqual(cell(50.541, 80.5949), [576, 765])

    def test_half_open_days(self):
        self.assertEqual(list(pilot_oracle.days("2026-11-02", "2026-11-04")), ["2026-11-02", "2026-11-03"])


if __name__ == "__main__":
    unittest.main()
