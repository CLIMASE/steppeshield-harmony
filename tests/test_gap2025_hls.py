"""scripts/fetch_gap2025_hls.py pure parts with fake data (no network): UTM, footprint, COG decode, Fmask,
composites, calibration, gate, gap rows."""
import importlib.util
import unittest
import zlib
from datetime import date

import numpy as np

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fetch_gap2025_hls", REPO / "scripts/fetch_gap2025_hls.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


class Geometry(unittest.TestCase):
    def test_utm_known_values(self):
        self.assertAlmostEqual(g.utm_forward(0.0, 81.0, 44)[0], 500000.0, places=3)
        e, n = g.utm_forward(50.0, 81.0, 44)              # central meridian: N = k0 * meridian arc(50°)
        self.assertAlmostEqual(e, 500000.0, places=3)
        self.assertAlmostEqual(n, 0.9996 * 5540847.04, delta=1.0)

    def test_round_trip(self):
        for lat, lon in ((50.2, 80.1), (50.9, 81.4), (50.5, 82.9)):
            la, lo = g.utm_inverse(*g.utm_forward(lat, lon, 44), 44)
            self.assertAlmostEqual(la, lat, places=7)
            self.assertAlmostEqual(lo, lon, places=7)

    def test_footprint_is_one_modis_pixel(self):
        tie = (499980.0, 5600040.0)                       # HLS T44UNA corner
        fp = g.footprint(50.45, 80.6, 44, tie)
        self.assertTrue(45 <= len(fp) <= 75, len(fp))     # 231.66 m / 30 m ≈ 7.7 per side
        rows = {r for r, _ in fp}
        self.assertLessEqual(max(rows) - min(rows), 9)    # columns span more: the sinusoidal pixel is sheared at 80° E
        self.assertEqual(fp, g.footprint(50.45, 80.6, 44, tie, half=40))   # search window does not clip it


class Decode(unittest.TestCase):
    def test_predictor_2(self):
        arr = np.array([[5, 7, 2, 65535], [0, 1, 1, 1]], dtype=np.uint16)
        diff = np.diff(arr.astype(np.int64), axis=1, prepend=0).astype(np.uint16)   # wraps like the writer
        out = g.decode(zlib.compress(diff.tobytes()), np.uint16, 2, 4, 2)
        np.testing.assert_array_equal(out, arr)
        np.testing.assert_array_equal(g.decode(zlib.compress(arr.tobytes()), np.uint16, 2, 4, 1), arr)
        with self.assertRaises(ValueError):
            g.decode(zlib.compress(arr.tobytes()), np.uint16, 2, 4, 3)

    def test_int16_negative(self):
        arr = np.array([[-9999, 1200, 30]], dtype=np.int16)
        diff = np.diff(arr.astype(np.int64), axis=1, prepend=0).astype(np.int16)
        np.testing.assert_array_equal(g.decode(zlib.compress(diff.tobytes()), np.int16, 1, 3, 2), arr)


class Footprint(unittest.TestCase):
    def test_fmask(self):
        self.assertTrue(g.fmask_clean(0))
        self.assertTrue(g.fmask_clean(0b00100000))       # water bit alone is not a cloud
        self.assertTrue(g.fmask_clean(0b01000001))       # low aerosol, cirrus bit unused in v2
        for bad in (0b10, 0b100, 0b1000, 0b10000, 0b11000000, None):
            self.assertFalse(g.fmask_clean(bad))

    def test_vi_from_mean_reflectance(self):
        n = 10
        ndvi, evi = g.footprint_vi([0] * n, [500] * n, [3000] * n, [300] * n)
        self.assertAlmostEqual(ndvi, (0.3 - 0.05) / 0.35)
        self.assertAlmostEqual(evi, 2.5 * 0.25 / (0.3 + 0.3 - 0.225 + 1))

    def test_clean_share(self):
        fm = [0] * 8 + [2] * 2                           # 80 % clean -> kept
        self.assertIsNotNone(g.footprint_vi(fm, [500] * 10, [3000] * 10, [300] * 10))
        fm = [0] * 7 + [2] * 3                           # 70 % -> dropped
        self.assertIsNone(g.footprint_vi(fm, [500] * 10, [3000] * 10, [300] * 10))
        red = [500] * 7 + [-9999] * 3                    # fill counts as not clean
        self.assertIsNone(g.footprint_vi([0] * 10, red, [3000] * 10, [300] * 10))


class Composites(unittest.TestCase):
    def test_period_start_matches_mod13q1(self):
        self.assertEqual(g.period_start(date(2025, 7, 12)), date(2025, 7, 12))     # DOY 193
        self.assertEqual(g.period_start(date(2025, 7, 27)), date(2025, 7, 12))
        self.assertEqual(g.period_start(date(2025, 7, 28)), date(2025, 7, 28))
        self.assertEqual(g.period_start(date(2024, 7, 27)), date(2024, 7, 27))     # leap year, DOY 209

    def test_max_ndvi(self):
        c = g.composites([(date(2025, 7, 13), (0.5, 0.3)), (date(2025, 7, 20), (0.6, 0.2)),
                          (date(2025, 7, 25), None), (date(2025, 7, 29), (0.4, 0.25))])
        self.assertEqual(c, {date(2025, 7, 12): (0.6, 0.2), date(2025, 7, 28): (0.4, 0.25)})


class Calibration(unittest.TestCase):
    def test_exact_line(self):
        cal = g.fit([(x / 10, 0.05 + 0.9 * x / 10) for x in range(1, 9)])
        self.assertAlmostEqual(cal["a"], 0.05)
        self.assertAlmostEqual(cal["b"], 0.9)
        self.assertAlmostEqual(cal["r2"], 1.0)
        self.assertAlmostEqual(cal["sd"], 0.0)

    def test_gate(self):
        good = {"n": 500, "a": 0.0, "b": 1.0, "r2": 0.9, "sd": 0.03}
        hold = {"n": 40, "median": 0.01, "sd": 0.03}
        self.assertEqual(g.gate(good, hold, hold), [])
        self.assertEqual(len(g.gate(dict(good, r2=0.6), hold, hold)), 1)
        self.assertEqual(len(g.gate(dict(good, b=1.5, sd=0.08), hold, hold)), 2)
        self.assertEqual(len(g.gate(good, {"n": 10, "median": 0.0}, dict(hold, median=0.04))), 2)
        self.assertEqual(g.gate({"n": 2, "a": None, "b": None, "r2": None, "sd": None}, hold, hold),
                         ["fewer than 3 calibration pairs"])

    def test_pairs_and_gap_rows(self):
        modis = {"c1": {date(2024, 7, 11): (0.5, 0.3, 0), date(2024, 7, 27): (0.6, 0.3, 3),
                        date(2025, 6, 10): (0.4, 0.2, 1), date(2024, 10, 15): (0.2, 0.1, 0)}}
        hls = {"c1": {date(2024, 7, 11): (0.55, 0.32), date(2024, 7, 27): (0.6, 0.3),
                      date(2025, 6, 10): (0.45, 0.2), date(2025, 7, 12): (0.7, 0.4),
                      date(2025, 10, 16): (0.3, 0.2), date(2024, 10, 15): (0.2, 0.1)}}
        self.assertEqual(g.calibration_pairs(hls, modis, ["c1"], (2024,), "ndvi"), [(0.55, 0.5)])  # rel 3, Oct out
        self.assertEqual(g.calibration_pairs(hls, modis, ["c1"], (2025,), "evi"), [(0.2, 0.2)])
        cal = {"a": 0.1, "b": 0.5}
        rows = g.gap_rows(hls, modis, ["c1"], {"ndvi": cal, "evi": None})
        self.assertEqual(rows, [("c1", date(2025, 7, 12), 0.1 + 0.5 * 0.7, None, 0)])  # MODIS date and Oct skipped


if __name__ == "__main__":
    unittest.main()
