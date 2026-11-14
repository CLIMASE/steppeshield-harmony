"""Pure parts of scripts/fetch_recovery.py: grid, burn edge removal, control ring, area, control rules."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("fetch_recovery", Path(__file__).resolve().parent.parent /
                                              "scripts/fetch_recovery.py")
fr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fr)


class Pure(unittest.TestCase):
    def setUp(self):
        self.pts = fr.grid((80.0, 50.0, 80.3, 50.2), 1.0)
        rows = {p[2] for p in self.pts.values()}
        self.mid = max(rows) // 2
        self.burned = {i for i, p in self.pts.items() if abs(p[2] - self.mid) <= 3 and 5 <= p[3] <= 12}

    def test_grid_spacing(self):
        a, b = self.pts["g0_0"], self.pts["g0_1"]
        self.assertAlmostEqual(fr.km_between(a[:2], b[:2]), 1.0, delta=0.01)
        a, b = self.pts["g0_0"], self.pts["g1_0"]
        self.assertAlmostEqual(fr.km_between(a[:2], b[:2]), 1.0, delta=0.01)

    def test_interior_drops_edge(self):
        core = fr.interior(self.burned, self.pts)
        self.assertEqual(len(core), 5 * 6)                       # 7 x 8 block minus its outer ring
        self.assertTrue(core < self.burned)

    def test_ring_distances(self):
        r = fr.ring(self.burned, self.pts)
        bl = [self.pts[i][:2] for i in self.burned]
        for i in r:
            d = min(fr.km_between(self.pts[i][:2], q) for q in bl)
            self.assertTrue(1.0 <= d <= 5.0)
        self.assertFalse(r & self.burned)

    def test_area_and_controls(self):
        self.assertEqual(fr.area_ha(633), 63300.0)
        cls = {"a": 10, "b": 10, "c": 12, "d": 1, "_dominant": "grassland"}
        elev = {"a": 300, "b": 450, "c": 300, "d": 300}
        self.assertEqual(fr.pick_controls({"a", "b", "c", "d"}, cls, elev, 320, recent_fire=set()), ["a"])
        self.assertEqual(fr.pick_controls({"a"}, cls, elev, 320, recent_fire={"a"}), [])
        self.assertEqual(fr.pick_controls({"c"}, dict(cls, _dominant="cropland"), elev, 300, set()), [])

    def test_parts_respect_appeears_limit(self):
        cs = [(f"g{i}", "grid", 50.0, 80.0) for i in range(2500)]
        split = fr.parts("survey_burn", cs)
        self.assertEqual([n for n, _ in split], ["survey_burn_p0", "survey_burn_p1", "survey_burn_p2"])
        self.assertTrue(all(len(c) <= fr.MAX_COORDS for _, c in split))
        self.assertEqual(sum((c for _, c in split), []), cs)
        self.assertEqual(fr.parts("x", cs[:1000]), [("x", cs[:1000])])

    def test_window_keeps_dates_inclusive(self):
        from datetime import date
        s = {"a": [("2012-12-01", 200.0), ("2013-01-01", 0.0), ("2023-12-31", 5.0), ("2024-01-01", 9.0)]}
        self.assertEqual(fr.window(s, date(2013, 1, 1), date(2023, 12, 31)),
                         {"a": [("2013-01-01", 0.0), ("2023-12-31", 5.0)]})

    def test_window_sorts_and_column_guards(self):
        import tempfile
        from datetime import date
        s = {"a": [("2025-01-01", 10.0), ("2022-01-01", 7.0)]}
        self.assertEqual(fr.window(s, date(2022, 1, 1), date(2025, 12, 31))["a"][0], ("2022-01-01", 7.0))
        with tempfile.TemporaryDirectory() as d:
            one = Path(d) / "a.csv"           # combined CSV: LC column empty on the DEM row
            one.write_text("ID,Date,MCD12Q1_061_LC_Type1,SRTMGL1_NC_003_SRTMGL1_DEM\n"
                           "g1,2022-01-01,10,\ng1,2000-02-11,,350\n", encoding="utf-8")
            self.assertEqual(fr.column({"a": one}, "LC_Type1"), {"g1": [("2022-01-01", 10.0)]})
            two = Path(d) / "b.csv"
            two.write_text("ID,Date,VNP13A1_002_500_m_16_days_NDVI\ng1,2022-01-01,0.5\n", encoding="utf-8")
            three = Path(d) / "c.csv"
            three.write_text("ID,Date,MOD13Q1_061__250m_16_days_NDVI\ng1,2022-01-01,0.4\n", encoding="utf-8")
            with self.assertRaises(SystemExit):        # two products for one suffix: refuse to mix
                fr.column({"b": two, "c": three}, "NDVI")


if __name__ == "__main__":
    unittest.main()
