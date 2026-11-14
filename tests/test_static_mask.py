"""Static heat source mask: the pre-registered rule on made-up files, the cell definition, the real file."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

from harmony import static_mask
from harmony.app import open_db

spec = importlib.util.spec_from_file_location("build_static_mask", Path(__file__).resolve().parent.parent /
                                              "scripts/build_static_mask.py")
bsm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bsm)

HEAD = "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,confidence,version," \
       "bright_ti5,frp,daynight,type\n"


def row(lat, lon, day, typ="0", sat="N"):
    return f"{lat},{lon},330,0.4,0.4,{day},0800,{sat},VIIRS,n,2,280,5,D,{typ}\n"


class Rule(unittest.TestCase):
    def test_longest_run(self):
        self.assertEqual(bsm.longest_run({2012, 2013, 2015, 2016, 2017}), 3)
        self.assertEqual(bsm.longest_run({2012, 2014, 2016}), 1)
        self.assertEqual(bsm.longest_run(set()), 0)

    def test_build_on_made_up_files(self):
        plant = [row(50.125, 72.555, f"{y}-{m:02d}-10", "2") for y in (2014, 2015, 2016, 2019, 2021)
                 for m in (1, 4, 7, 10)]                                      # 5 years, 3 in a row, all seasons
        field = [row(51.005, 70.005, f"{y}-{m:02d}-10") for y in range(2012, 2025) for m in (4, 8, 10)]  # no winter
        one_winter = [row(52.005, 75.005, f"{y}-{m:02d}-10") for y in range(2014, 2020) for m in (4, 7, 10)] + \
                     [row(52.005, 75.005, "2015-01-10")]                       # winter in one year only
        gaps = [row(53.005, 76.005, f"{y}-{m:02d}-10") for y in (2012, 2014, 2016, 2018, 2020)
                for m in (1, 4, 7, 10)]                                       # never 3 years in a row
        neighbour = [row(50.135, 72.555, "2016-07-10", "2")]                   # type 2 next door, one detection
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.csv").write_text(HEAD + "".join(plant + field + gaps), encoding="utf-8")
            (Path(d) / "b.csv").write_text(HEAD + "".join(one_winter + neighbour).replace(",N,", ",N20,"),
                                           encoding="utf-8")
            out = bsm.build(d, [("a.csv", "N"), ("b.csv", "N20")])
        self.assertEqual([(c["i"], c["j"]) for c in out["cells"]], [(5012, 7255)])
        self.assertEqual(out["cells"][0]["n_type2"], 20)
        cmp_ = out["comparison"]
        self.assertEqual((cmp_["static_cells"], cmp_["static_cells_with_type2"], cmp_["cells_with_type2"],
                          cmp_["type2_cells_static"], cmp_["detections_type2"]), (1, 1, 2, 1, 21))
        self.assertEqual([s["rows"] for s in out["sources"]], [20 + 39 + 20, 19 + 1])

    def test_rule_edges(self):
        def stats(days):
            years = {int(d[:4]) for d in days}
            seasons = {bsm.SEASON[int(d[5:7])] for d in days}
            return {"years": years, "seasons": seasons,
                    "winter_years": {int(d[:4]) for d in days if bsm.SEASON[int(d[5:7])] == "DJF"}}
        all4 = lambda years: [f"{y}-{m:02d}-10" for y in years for m in (1, 4, 7, 10)]   # noqa: E731
        self.assertTrue(bsm.is_static_cell(stats(all4([2012, 2013, 2014, 2016, 2018]))))  # exactly 5 years, run 3
        self.assertFalse(bsm.is_static_cell(stats(all4([2012, 2013, 2014, 2016]))))       # 4 years
        self.assertFalse(bsm.is_static_cell(stats(all4([2012, 2013, 2015, 2016, 2018]))))  # longest run 2
        self.assertFalse(bsm.is_static_cell(stats([f"{y}-01-10" for y in range(2012, 2020)])))   # winter only
        no_spring = [d for d in all4(range(2012, 2020)) if d[5:7] != "04"]
        self.assertFalse(bsm.is_static_cell(stats(no_spring)))                          # three seasons
        one_winter = [d for d in all4(range(2012, 2020)) if d[5:7] != "01"] + ["2014-12-10", "2015-01-10"]
        self.assertTrue(bsm.is_static_cell(stats(one_winter)))      # Dec 2014 + Jan 2015 = 2 calendar years
        self.assertFalse(bsm.is_static_cell(stats(one_winter[:-1])))                    # one winter year

    def test_bad_rows_fail(self):
        for bad in (row(50, 70, "2015-01-10", "9"), row(50, 70, "20150110"), row(50, 70, "2015-01-10", sat="N20")):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "a.csv").write_text(HEAD + bad, encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    bsm.build(d, [("a.csv", "N")])


class Cell(unittest.TestCase):
    def test_floor_with_rounding(self):
        self.assertEqual(static_mask.cell(50.12, 72.55), (5012, 7255))
        self.assertEqual(static_mask.cell(50.129999, 72.559999), (5012, 7255))
        self.assertEqual(static_mask.cell(50.13, 72.56), (5013, 7256))


class RealFile(unittest.TestCase):
    def test_cells_obey_the_rule(self):
        cells = static_mask.load()
        self.assertTrue(cells)
        for c in cells.values():
            stats = {"years": set(c["years"]), "seasons": set(c["seasons"]), "winter_years": set(c["winter_years"])}
            self.assertTrue(bsm.is_static_cell(stats), c)
            self.assertTrue(static_mask.is_static(c["lat"], c["lon"]))

    def test_pilot_type2_detections_are_marked(self):
        conn = open_db(":memory:")
        type2 = conn.execute("SELECT lat, lon FROM detection WHERE type = '2'").fetchall()
        self.assertTrue(type2)
        self.assertTrue(all(static_mask.is_static(lat, lon) for lat, lon in type2))
        self.assertEqual(conn.execute("SELECT count(*) FROM detection").fetchone()[0], 3395)   # counts unchanged


if __name__ == "__main__":
    unittest.main()
