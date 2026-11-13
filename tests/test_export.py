"""Export trio (calendar.csv + metadata.json + trace.json) follows the window filter and the pilot encoding."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import export  # noqa: E402
from harmony.filters import FilterState  # noqa: E402
from harmony.paths import data_dir  # noqa: E402

PILOT = data_dir() / "pilot_v1/completion"
ALL = FilterState(date(2023, 1, 1), date(2027, 1, 1))


class Export(unittest.TestCase):
    def test_full_filter_reproduces_pilot_files(self):
        out = export.build(ALL)
        self.assertEqual(out["calendar.csv"], (PILOT / "pilot_calendar.csv").read_bytes())
        self.assertEqual(out["trace.json"], (PILOT / "pilot_trace.json").read_bytes())
        meta = json.loads(out["metadata.json"])
        f = meta.pop("export_filter")
        self.assertEqual(meta, json.loads((PILOT / "pilot_metadata.json").read_text(encoding="utf-8")))
        self.assertEqual((f["rows"], f["detections"], f["digest"]), (152, 3395, ALL.digest()))
        self.assertEqual(f["dates_inclusive"], ["2023-01-01", "2026-12-31"])
        self.assertTrue(out["metadata.json"].endswith(b"}" + bytes([13, 10])))

    def test_subset_is_consistent(self):
        fs = FilterState(date(2023, 6, 8), date(2023, 6, 15), platforms=frozenset({"Aqua"}),
                         daynight=frozenset({"D"}), region_ids=frozenset({"east"}))
        out = export.build(fs)
        lines = out["calendar.csv"].decode("utf-8").split("\r\n")
        rows = [ln for ln in lines[1:] if ln]
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(",east,2023-06-" in r and ",D,aqua," in r for r in rows))
        trace = json.loads(out["trace.json"])["detections"]
        self.assertTrue(trace and all(d["platform"] == "aqua" and d["daynight"] == "D" for d in trace.values()))
        meta = json.loads(out["metadata.json"])["export_filter"]
        self.assertEqual((meta["rows"], meta["detections"]), (7, len(trace)))

    def test_empty_row_stays_empty_not_zero(self):
        text = export.build(ALL)["calendar.csv"].decode("utf-8")
        cal = json.loads((PILOT / "pilot_calendar.json").read_text(encoding="utf-8"))["rows"]
        empty = [r for r in cal if r["positive_count"] is None]
        self.assertTrue(empty)
        self.assertNotIn(",0,", text.split("\r\n")[1 + cal.index(empty[0])])

    def test_bbox_refused_and_write(self):
        with self.assertRaises(ValueError):
            export.build(FilterState(date(2023, 6, 8), date(2023, 6, 15), bbox=(80, 50, 81, 51)))
        with self.assertRaises(ValueError):
            export.build(FilterState(date(2023, 6, 8), date(2023, 6, 15), min_confidence="h"))
        with tempfile.TemporaryDirectory() as d:
            files = export.write(ALL, d)
            self.assertEqual([p.name for p in files], list(export.FILES))
            self.assertTrue(all(p.stat().st_size > 0 for p in files))


if __name__ == "__main__":
    unittest.main()
