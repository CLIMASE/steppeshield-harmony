"""Observed passes: grouping by the 20-minute gap, boxes, the half-open date filter, and checks on the real file."""
import importlib.util
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from harmony import passes
from harmony.app import open_db
from harmony.filters import FilterState
from harmony.paths import data_dir

spec = importlib.util.spec_from_file_location("build_passes", Path(__file__).resolve().parent.parent /
                                              "scripts/build_passes.py")
bp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bp)

HEAD = "latitude,longitude,acq_date,acq_time,satellite,daynight\n"
CSV = HEAD + """50.0,80.0,2023-06-08,0830,N,D
51.0,79.0,2023-06-08,0835,N,D
51.5,65.0,2023-06-08,0855,N,D
45.0,70.0,2023-06-08,0916,N,D
50.0,80.0,2023-06-08,0832,Aqua,D
50.0,80.0,2023-06-08,0833,Terra,D
50.0,82.0,2023-06-08,1500,A,D
50.0,80.0,2023-06-08,2359,N,N
50.0,80.0,2023-06-09,0001,N,N
50.0,80.0,2023-06-09,0700,N,D
"""
AREAS = {"east": [78, 49, 82, 52], "north": [64, 50, 71, 53]}


def utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def read(text, platforms, start, end, box=None):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.csv"
        path.write_text(text, encoding="utf-8")
        return bp.read_detections(path, platforms, start, end, box)


class Grouping(unittest.TestCase):
    def test_gap_splits_and_counts(self):
        dets, first, last = read(CSV, {"aqua", "snpp"}, date(2023, 6, 8), date(2023, 6, 9))
        self.assertEqual((first, last), (utc("2023-06-08T08:30"), utc("2023-06-09T07:00")))   # whole file
        got = [(p["platform"], p["start_utc"], p["end_utc"], p["n"], p["n_east"], p["n_north"])
               for p in bp.group(dets, AREAS)]
        self.assertEqual(got, [
            ("Aqua", "2023-06-08T08:32:00Z", "2023-06-08T08:32:00Z", 1, 1, 0),             # Terra dropped
            ("Aqua", "2023-06-08T15:00:00Z", "2023-06-08T15:00:00Z", 1, 0, 0),             # lon == east: outside
            # 08:30, 08:35, 08:55 chain (each gap <= 20 min); 09:16 is 21 min later: a new pass
            ("S-NPP", "2023-06-08T08:30:00Z", "2023-06-08T08:55:00Z", 3, 2, 1),
            ("S-NPP", "2023-06-08T09:16:00Z", "2023-06-08T09:16:00Z", 1, 0, 0),
            ("S-NPP", "2023-06-08T23:59:00Z", "2023-06-08T23:59:00Z", 1, 1, 0)])          # 06-09 is outside

    def test_midnight_mixed_daynight_and_partial(self):
        dets, first, last = read(CSV, {"snpp"}, date(2023, 6, 8), date(2023, 6, 10))
        out = bp.group(dets, AREAS, bounds={"snpp": (first, last)})
        self.assertEqual([(p["start_utc"], p["end_utc"], p["daynight"], p["partial"]) for p in out], [
            ("2023-06-08T08:30:00Z", "2023-06-08T08:55:00Z", "D", True),                   # starts at file start
            ("2023-06-08T09:16:00Z", "2023-06-08T09:16:00Z", "D", False),
            ("2023-06-08T23:59:00Z", "2023-06-09T00:01:00Z", "N", False),                  # across midnight: one
            ("2023-06-09T07:00:00Z", "2023-06-09T07:00:00Z", "D", True)])                  # ends at file end
        dn = bp.group([("snpp", utc("2023-06-08T12:00"), "D", 0, 0), ("snpp", utc("2023-06-08T12:01"), "N", 0, 0)],
                      AREAS)
        self.assertEqual([p["daynight"] for p in dn], ["DN"])

    def test_kz_box_is_half_open(self):
        text = HEAD + "".join(f"{lat},{lon},2026-11-02,10{i:02d},N,D\n" for i, (lat, lon) in enumerate(
            [(50.0, 46.4), (50.0, 87.4), (40.5, 60.0), (55.5, 60.0), (50.0, 46.39)]))
        dets, _, _ = read(text, {"snpp"}, date(2026, 11, 2), date(2026, 11, 3), bp.KZ_BOX)
        self.assertEqual([(lat, lon) for _, _, _, lat, lon in dets], [(50.0, 46.4), (40.5, 60.0)])

    def test_unknown_satellite_and_bad_rows_fail(self):
        for row in ("50,80,2023-06-08,0830,N21,D", "50,80,2023-06-08,2460,N,D", "50,80,20230608,0830,N,D",
                    "50,80,2023-06-08,0830,N,X", "50,80,2023-06-08,0830,N"):
            with self.assertRaises(ValueError, msg=row):
                read(HEAD + row + "\n", {"snpp"}, date(2023, 6, 8), date(2023, 6, 9))


class RealFile(unittest.TestCase):
    def test_file_is_what_the_script_builds(self):
        self.assertEqual((data_dir() / "passes/passes_v1.json").read_text(encoding="utf-8"), bp.dump(bp.build()))

    def test_june_2023_has_aqua_and_snpp(self):
        got = passes.passes_for(FilterState(date(2023, 6, 8), date(2023, 6, 15)))
        self.assertEqual({p.platform for p in got}, {"Aqua", "S-NPP"})
        self.assertTrue(all(p.window == "semey_context_20230608_14" and p.geo == "kz_country_file" and p.n > 0
                            and p.start <= p.end for p in got))

    def test_half_open_dates_and_filters(self):
        day = passes.passes_for(FilterState(date(2023, 6, 8), date(2023, 6, 9)))
        self.assertTrue(day)
        self.assertTrue(all(p.start.date() == date(2023, 6, 8) for p in day))
        self.assertTrue(any(p.start.date() == date(2023, 6, 9) for p in passes.load()))   # excluded, not missing
        aqua = passes.passes_for(FilterState(date(2023, 6, 8), date(2023, 6, 9), platforms=frozenset({"Aqua"})))
        self.assertEqual(aqua, [p for p in day if p.platform == "Aqua"])
        night = passes.passes_for(FilterState(date(2023, 6, 8), date(2023, 6, 9), daynight=frozenset({"N"})))
        self.assertEqual(night, [p for p in day if "N" in p.daynight])
        self.assertFalse(passes.passes_for(FilterState(date(2023, 6, 8), date(2026, 12, 1),
                                                       products=frozenset({"nrt"})))[0].start.year == 2023)

    def test_snpp_stops_before_delivery_stop(self):
        conn = open_db(":memory:")
        (stop,), = conn.execute("SELECT starts_utc FROM source_event WHERE platform='S-NPP' AND kind='delivery_stop'")
        stop = datetime.fromisoformat(stop.replace("Z", "+00:00"))
        snpp = passes.passes_for(FilterState(date(2026, 11, 2), date(2026, 11, 10), platforms=frozenset({"S-NPP"})))
        self.assertTrue(snpp)
        self.assertTrue(all(p.end < stop and p.geo == "kz_box" for p in snpp))
        self.assertTrue(all(p.start.date() == date(2026, 11, 2) for p in snpp))

    def test_nearest_steps(self):
        first = passes.passes_for(FilterState(date(2023, 6, 8), date(2023, 6, 9), platforms=frozenset({"Aqua"})))
        a, b = first[0], first[1]
        self.assertEqual(passes.nearest("Aqua", a.start, 1), b)
        self.assertEqual(passes.nearest("Aqua", b.start, -1), a)
        self.assertEqual(passes.nearest("Aqua", a.start), a)
        self.assertEqual(passes.nearest("Aqua", a.start.replace(tzinfo=None)), a)
        self.assertIsNone(passes.nearest("Aqua", utc("2000-01-01T00:00"), -1))
        self.assertIsNone(passes.nearest("Terra", utc("2023-06-08T00:00")))
        june = FilterState(date(2023, 6, 8), date(2023, 6, 15))
        last = passes.passes_for(june)[-1]
        self.assertIsNone(passes.nearest(last.platform, last.start, 1, fs=june))             # no jump to 2026
        self.assertIsNotNone(passes.nearest(last.platform, last.start, 1))


if __name__ == "__main__":
    unittest.main()
