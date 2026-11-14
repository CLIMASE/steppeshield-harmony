"""ml/veg/train.py on made-up data: the pipeline runs end to end and the pure parts are right.
No real result comes from here; real numbers only from the real run (ml/veg/PREREG_VEG.md)."""
import csv
import importlib.util
import json
import math
import random
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("veg_train", REPO / "ml/veg/train.py")
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
try:
    import lightgbm  # noqa: F401
    import sklearn  # noqa: F401
    HAVE_ML = True
except ImportError:
    HAVE_ML = False


def fake_series(rnd, fire, drop, recover):
    """16-day NDVI: seasonal curve, a drop after the fire that shrinks by `recover` per year."""
    out, d = [], date(2015, 1, 1)
    while d <= date(2026, 10, 31):
        green = 0.15 + 0.3 * max(0.0, math.sin(math.pi * (d.timetuple().tm_yday - 100) / 180))
        years = (d - fire).days / 365.25
        loss = drop * math.exp(-recover * years) if d > fire else 0.0
        out.append((d, round(green * (1 - loss) + rnd.gauss(0, 0.005), 4)))
        d += timedelta(days=16)
    return out


class Pure(unittest.TestCase):
    def test_season_median_needs_clean_composites(self):
        s = [(date(2020, 5, 1) + timedelta(days=16 * i), 0.3 + i / 100) for i in range(5)]
        self.assertAlmostEqual(vt.season_median(s, 2020), 0.32)
        self.assertIsNone(vt.season_median(s[:4], 2020))
        self.assertIsNone(vt.season_median(s, 2021))

    def test_weather_is_raw_and_complete(self):
        monthly = {(y, m): (10.0, 15.0, 50.0) for y in range(2014, 2027) for m in range(1, 13)}
        self.assertEqual(vt.weather_year(monthly, 2020), {"p_season": 50.0, "t_season": 15.0, "rh_season": 50.0,
                                                          "p_winter": 70.0})
        self.assertEqual(vt.winter_precip(monthly, 2020), 70.0)
        del monthly[(2020, 7)]
        self.assertIsNone(vt.weather_year(monthly, 2020))
        self.assertEqual(vt.winter_precip(monthly, 2020), 70.0)       # winter does not need the season

    def test_forecast_features_hold_nothing_after_the_forecast_time(self):
        self.assertFalse([f for f in vt.FORECAST_F if f.endswith("_target") or f.endswith("season_fire")])
        self.assertEqual([f for f in vt.FORECAST_F if "fire" in f and f != "fire_month"], ["p_winter_fire"])
        monthly = {(y, m): (10.0, 15.0, 50.0) for y in range(2014, 2027) for m in range(1, 13)}
        fire = date(2020, 6, 10)
        series = [(date(y, 5, 9) + timedelta(days=16 * i), 0.4) for y in range(2017, 2024) for i in range(8)]
        series = [(d, v) for d, v in series if not (fire < d <= fire + timedelta(days=80))]
        series += [(fire + timedelta(days=20), 0.2),      # inside: ends at fire + 35
                   (fire + timedelta(days=60), 0.05)]     # starts inside, ends at fire + 75: must be ignored
        p = {"point_id": "a", "lat": 50.0, "lon": 70.0, "fire_year": 2020, "fire_date": "2020-06-10", "n_det": 2,
             "frp_sum": 5, "frp_max": 3, "night_share": 0, "late_det": 0}
        rows, dropped = vt.build_rows([p], {"a": sorted(series)}, {"a": {2019: 10}}, {vt.era_cell(50.0, 70.0): monthly})
        self.assertEqual(dropped, {})
        self.assertAlmostEqual(rows[0]["drop"], 0.5)
        self.assertEqual(rows[0]["cluster"], "50.0_70.0")
        rows, dropped = vt.build_rows([dict(p, late_det=3)], {"a": sorted(series)}, {"a": {2019: 10}},
                                      {vt.era_cell(50.0, 70.0): monthly})
        self.assertEqual((rows, dropped), ([], {"second fire in the same year": 1}))

    def test_weather_file_fill_values_drop_the_month(self):
        with tempfile.TemporaryDirectory() as d:
            keys = [f"2020{m:02d}{day:02d}" for m, n in ((6, 30), (7, 31)) for day in range(1, n + 1)]
            par = {"T2M": {k: 20.0 for k in keys}, "PRECTOTCORR": {k: 1.0 for k in keys}, "RH2M": {k: 40.0 for k in keys}}
            par["PRECTOTCORR"]["20200715"] = -999.0                       # one missing day: July is not counted
            (Path(d) / "50.5_80.5.json").write_text(json.dumps({"properties": {"parameter": par}}), encoding="utf-8")
            w = vt.load_weather(d)
        self.assertEqual(w, {(50.5, 80.5): {(2020, 6): (30.0, 20.0, 40.0)}})
        self.assertEqual(vt.era_cell(50.4, 80.7), (50.5, 80.5))

    def test_bootstrap_interval_sign(self):
        rows = [{"point_id": f"p{i}"} for i in range(40)]
        lo, hi = vt.bootstrap_diff(rows, [0.1] * 40, [0.3] * 40, n=200)
        self.assertTrue(lo <= hi < 0)
        # one big cluster with the opposite sign: resampling clusters must widen the interval across zero
        rows = [{"point_id": f"p{i}", "cluster": "big" if i < 30 else f"c{i}"} for i in range(40)]
        lo, hi = vt.bootstrap_diff(rows, [0.5] * 30 + [0.0] * 10, [0.0] * 30 + [0.5] * 10, n=400)
        self.assertTrue(lo < 0 < hi)

    def test_split_by_fire_year(self):
        rows = [{"fire_year": y} for y in (2018, 2021, 2022, 2023)]
        tr, va, te = vt.split(rows)
        self.assertEqual((len(tr), len(va), len(te)), (2, 1, 1))


@unittest.skipUnless(HAVE_ML, "lightgbm / scikit-learn not installed")
class EndToEnd(unittest.TestCase):
    def test_runs_on_made_up_data(self):
        rnd = random.Random(1)
        with tempfile.TemporaryDirectory() as d:
            work, out = Path(d) / "w", Path(d) / "o"
            (work / "veg_train").mkdir(parents=True)
            (work / "weather").mkdir()
            pts = []
            for i in range(180):
                year = 2018 + i % 6
                pts.append({"point_id": f"v{i}", "lat": 50 + (i % 9) / 10, "lon": 70 + (i % 7) / 10, "fire_year": year,
                            "fire_date": f"{year}-06-10", "fire_month": 6, "n_det": 2 + i % 5, "frp_sum": 10 + i % 30,
                            "frp_max": 5 + i % 9, "night_share": 0.5, "semey": int(year == 2023 and i % 2)})
            with open(work / "points.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, list(pts[0]))
                w.writeheader()
                w.writerows(pts)
            with open(work / "veg_train" / "x-MOD13Q1-061-results.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["ID", "Date", "MOD13Q1_061__250m_16_days_NDVI", "MOD13Q1_061__250m_16_days_pixel_reliability"])
                for p in pts:
                    drop = 0.2 + 0.01 * p["n_det"] * 5
                    for day, v in fake_series(rnd, date.fromisoformat(p["fire_date"]), drop, 0.5):
                        w.writerow([p["point_id"], day.isoformat(), v, 0])
            with open(work / "veg_train" / "x-MCD12Q1-061-results.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["ID", "Date", "MCD12Q1_061_LC_Type1"])
                for p in pts:
                    for y in range(2015, 2026):
                        w.writerow([p["point_id"], f"{y}-01-01", 12 if p["point_id"] == "v0" else 10])
            days = [date(2014, 1, 1) + timedelta(days=k) for k in range((date(2026, 10, 31) - date(2014, 1, 1)).days + 1)]
            for cell in {vt.era_cell(p["lat"], p["lon"]) for p in pts}:
                keys = [x.strftime("%Y%m%d") for x in days]              # NASA POWER layout
                (work / "weather" / f"{cell[0]}_{cell[1]}.json").write_text(json.dumps({"properties": {"parameter": {
                    "T2M": {k: 10.0 + rnd.random() for k in keys}, "PRECTOTCORR": {k: rnd.random() for k in keys},
                    "RH2M": {k: 50.0 + rnd.random() for k in keys}}}}), encoding="utf-8")
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()):
                vt.main(work, out)
            rep = json.loads((out / "report_veg.json").read_text(encoding="utf-8"))
            self.assertEqual(rep["cells"]["dropped"], {"cropland": 1})
            self.assertEqual(set(rep["test_mae"]["pooled"]),
                             {"B0_R_equals_1", "B1_train_mean", "B2_ridge", "LGBM_F", "LGBM_W"})
            self.assertIn(rep["best_baseline"], ("B0_R_equals_1", "B1_train_mean", "B2_ridge"))
            self.assertEqual(len(rep["F_minus_best_baseline"]["ci90"]), 2)
            self.assertEqual(len(rep["F_minus_best_baseline"]["ci90_1deg_clusters"]), 2)
            self.assertLessEqual(rep["test_clusters_1deg"], rep["test_clusters"])
            self.assertIsInstance(rep["success_rule_met"], bool)
            self.assertTrue((out / "model_F.txt").exists() and (out / "rows.csv").exists())
            self.assertTrue(rep["test_mae"]["semey_cells"])


if __name__ == "__main__":
    sys.exit(unittest.main())
