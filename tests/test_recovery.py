"""Recovery rules on synthetic series with answers known in advance (a test of the code, not of real land)."""
import math
import random
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from harmony import recovery as rc  # noqa: E402

FIRE = date(2023, 6, 8)
DROUGHT = {2021: -0.08, 2025: -0.06}          # hits burn and control alike: must cancel out


def series(deficit_by_year, start=2018, end=2026, offset=-0.02, noise=0.003, seed=1, cloudy=()):
    """16-day composites. control = seasonal curve + drought; burn = control + offset - deficit(year)."""
    rnd = random.Random(seed)
    out, d = [], date(start, 1, 1)
    while d.year <= end:
        green = 0.25 + 0.35 * max(0.0, math.sin(math.pi * (d.timetuple().tm_yday - 90) / 200))
        ctrl = green + DROUGHT.get(d.year, 0.0) + rnd.gauss(0, noise)
        burn = ctrl + offset - deficit_by_year.get(d.year, 0.0) + rnd.gauss(0, noise)
        clean = d.year not in cloudy or d.month not in (6, 7, 8)
        out.append((d, burn, ctrl, clean))
        d += timedelta(days=16)
    return out


def curve(d1, k, years=(2024, 2025, 2026)):
    return {y: d1 * math.exp(-k * t) for t, y in enumerate(years)}


class Rules(unittest.TestCase):
    def test_steppe_fast_recovery(self):
        r = rc.assess(series({2023: 0.1, 2024: 0.12, 2025: 0.01, 2026: 0.0}), FIRE, 40)
        self.assertEqual(r["status"], "recovered")
        self.assertEqual(r["seasons_pre"], [2020, 2021, 2022])
        self.assertEqual(r["seasons_post"], [2024, 2025, 2026])      # fire-year season excluded
        self.assertAlmostEqual(r["tau"], max(0.1 * r["d_first"], 2 * r["sigma"]))

    def test_forest_slow_recovering_with_forecast(self):
        r = rc.assess(series(curve(0.2, 0.3)), FIRE, 40)
        self.assertEqual(r["status"], "recovering")
        f = r["recovery_forecast"]
        truth = 1 + math.log(0.2 / r["tau"]) / 0.3
        self.assertAlmostEqual(f["k"], 0.3, delta=0.03)
        self.assertAlmostEqual(f["p50"], truth, delta=0.6)
        self.assertTrue(f["p10"] <= f["p50"] <= f["p90"])

    def test_stuck_not_recovering(self):
        r = rc.assess(series({2024: 0.15, 2025: 0.15, 2026: 0.15}), FIRE, 40)
        self.assertEqual(r["status"], "not_recovering")
        self.assertIsNone(r["recovery_forecast"])                   # deficit does not decrease: no term promised
        noisy = rc.assess(series({2024: 0.15, 2025: 0.148, 2026: 0.15}, noise=0.0), FIRE, 40)
        self.assertIsNone(noisy["recovery_forecast"])

    def test_cropland_and_cover_change(self):
        self.assertEqual(rc.assess(series({}), FIRE, 40, cropland=True)["status"], "cropland")
        r = rc.assess(series({2024: 0.05, 2025: 0.0, 2026: 0.0}), FIRE, 40,
                      landcover_before="forest", landcover_now="grassland")
        self.assertEqual(r["status"], "cover_change")               # even though NDVI caught up

    def test_insufficient_cases(self):
        self.assertEqual(rc.assess(series({}), FIRE, 19)["status"], "insufficient")
        r = rc.assess(series({}, start=2022), FIRE, 40)
        self.assertIn("pre-fire seasons", r["reason"])
        r = rc.assess(series({2024: 0.15}, end=2024), FIRE, 40)
        self.assertEqual(r["status"], "insufficient")              # one post-fire season and d > tau
        cloudy = rc.assess(series({}, cloudy={2020, 2021}), FIRE, 40)
        self.assertIn(2020, cloudy["seasons_dropped"])            # June/July cloudy: < 6 clean composites

    def test_drought_cancels(self):
        a = rc.assess(series(curve(0.2, 0.3)), FIRE, 40)
        global DROUGHT
        saved, DROUGHT = DROUGHT, {}
        try:
            b = rc.assess(series(curve(0.2, 0.3)), FIRE, 40)
        finally:
            DROUGHT = saved
        self.assertEqual(a["status"], b["status"])
        for y in (2024, 2025, 2026):
            self.assertAlmostEqual(a["deficit"][y], b["deficit"][y], delta=0.01)

    def test_reburn_and_logging_flags(self):
        r = rc.assess(series({2024: 0.2, 2025: 0.2, 2026: 0.2}), FIRE, 40, reburn_dates=[date(2025, 7, 16)])
        self.assertTrue(r["flags"]["reburned"])
        self.assertEqual((r["fire_date"], r["fire_count"]), ("2025-07-16", 2))
        r = rc.assess(series({2024: 0.15, 2025: 0.04, 2026: 0.25}), FIRE, 40)
        self.assertTrue(r["flags"]["possible_logging"])
        r = rc.assess(series(curve(0.2, 0.3)), FIRE, 40)
        self.assertFalse(r["flags"]["possible_logging"])

    def test_two_seasons_small_change_is_insufficient(self):
        r = rc.assess(series({2024: 0.15, 2025: 0.149}, end=2025), FIRE, 40)
        self.assertEqual(r["status"], "insufficient")

    def test_statuses_closed_list(self):
        cases = [series({}), series(curve(0.2, 0.3)), series({2024: 0.15, 2025: 0.15, 2026: 0.15})]
        for s in cases:
            r = rc.assess(s, FIRE, 40)
            self.assertIn(r["status"], rc.STATUSES)
            self.assertEqual(set(r["flags"]), set(rc.FLAGS))

    def test_severity_and_sensors(self):
        self.assertEqual([rc.severity_class(x) for x in (50, 100, 300, 500, 700)],
                         ["unburned_or_regrowth", "low", "moderate_low", "moderate_high", "high"])
        a = rc.assess(series(curve(0.2, 0.3)), FIRE, 40)
        b = rc.assess(series({2024: 0.15, 2025: 0.15, 2026: 0.15}), FIRE, 40)
        both = rc.combine_sensors({"MODIS": a, "VIIRS": b})
        self.assertTrue(both["flags"]["source_sensitive"])
        self.assertEqual((both["status"], both["sensor"]), ("recovering", "MODIS"))


if __name__ == "__main__":
    unittest.main()


class Store(unittest.TestCase):
    """AppEEARS-shaped CSVs -> recovery tables -> stored statuses."""

    def make(self, folder, burn_deficit, n_burn=6, n_control=24, cropland_points=0):
        import csv
        pts = Path(folder) / "points.csv"
        res = Path(folder) / "task-MOD13Q1-061-results.csv"
        with open(pts, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["point_id", "role", "lat", "lon", "landcover_before", "landcover_now"])
            for i in range(n_burn):
                lc = "cropland" if i < cropland_points else "grassland"
                w.writerow([f"b{i}", "burn", 50.5, 80.5 + i / 100, lc, lc])
            for i in range(n_control):
                w.writerow([f"c{i}", "control", 50.6, 80.5 + i / 100, "grassland", "grassland"])
        with open(res, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["ID", "Category", "Latitude", "Longitude", "Date", "MODIS_Tile",
                        "MOD13Q1_061__250m_16_days_NDVI", "MOD13Q1_061__250m_16_days_EVI",
                        "MOD13Q1_061__250m_16_days_pixel_reliability"])
            for i in range(n_burn):
                for d, burn, _, clean in series(burn_deficit, seed=i):
                    w.writerow([f"b{i}", "burn", 50.5, 80.5, d.isoformat(), "h23v04", round(burn, 4),
                                round(burn * 0.6, 4), 0 if clean else 3])
            for i in range(n_control):
                for d, _, ctrl, clean in series(burn_deficit, seed=100 + i):
                    w.writerow([f"c{i}", "control", 50.6, 80.5, d.isoformat(), "h23v04", int(ctrl * 10000),
                                int(ctrl * 6000), 0 if clean else 3])
        return pts, res

    def setUp(self):
        from harmony import db
        self.conn = db.connect(":memory:")
        self.burn = {"burn_id": "semey_2023", "name": "test", "fire_date": "2023-06-08", "area_ha": None,
                     "reference_area_ha": 63333, "source": "synthetic test"}

    def test_ingest_and_run(self):
        import tempfile
        from harmony import ingest
        with tempfile.TemporaryDirectory() as d:
            pts, res = self.make(d, curve(0.2, 0.3))
            out = ingest.ingest_recovery(self.conn, self.burn, pts, [res])
            again = ingest.ingest_recovery(self.conn, self.burn, pts, [res])      # re-import changes nothing
        self.assertEqual(out["points"], 30)
        self.assertEqual(out, again)
        self.assertEqual(out["products"], ["MOD13Q1.061"])
        n = self.conn.execute("SELECT COUNT(*) FROM recovery_obs").fetchone()[0]
        self.assertEqual(n, out["observations"])
        rc.run(self.conn, "semey_2023")
        area = self.conn.execute("SELECT status FROM recovery_result WHERE unit='area' AND vi='ndvi'").fetchone()
        self.assertEqual(area[0], "recovering")
        statuses = {r[0] for r in self.conn.execute("SELECT status FROM recovery_result")}
        self.assertTrue(statuses <= set(rc.STATUSES))

    def test_bad_files_refused_before_write(self):
        import tempfile
        from harmony import ingest
        with tempfile.TemporaryDirectory() as d:
            pts, res = self.make(d, {})
            text = res.read_text(encoding="utf-8").replace("b0,burn", "zz,burn", 1)
            res.write_text(text, encoding="utf-8")
            with self.assertRaises(ingest.IngestError):
                ingest.ingest_recovery(self.conn, self.burn, pts, [res])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM recovery_obs").fetchone()[0], 0)

    def test_cropland_area_and_too_few_controls(self):
        import tempfile
        from harmony import ingest
        with tempfile.TemporaryDirectory() as d:
            pts, res = self.make(d, {}, n_burn=3, n_control=10, cropland_points=3)
            ingest.ingest_recovery(self.conn, self.burn, pts, [res])
        rc.run(self.conn, "semey_2023")
        area = self.conn.execute("SELECT status FROM recovery_result WHERE unit='area' AND vi='ndvi'").fetchone()
        self.assertEqual(area[0], "cropland")

    def test_empty_values_stay_unknown(self):
        from harmony import ingest
        self.assertIsNone(ingest._vi(""))
        self.assertIsNone(ingest._vi("-3000"))
        self.assertAlmostEqual(ingest._vi("5000"), 0.5)
        self.assertAlmostEqual(ingest._vi("0.5"), 0.5)
