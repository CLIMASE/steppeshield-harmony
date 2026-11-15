"""scripts/analyze_recovery.py: Spearman, dNBR from NIR/MIR, hypothesis verdicts, sensitivity runs restore the rules.
Synthetic burns only (evals/synthetic_burns.py); the Semey numbers come from the real run, never from here."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "evals"))
spec = importlib.util.spec_from_file_location("analyze_recovery", REPO / "scripts/analyze_recovery.py")
ar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ar)
from harmony import db, recovery  # noqa: E402
import synthetic_burns  # noqa: E402


class Pure(unittest.TestCase):
    def test_spearman(self):
        self.assertAlmostEqual(ar.spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)
        self.assertAlmostEqual(ar.spearman([1, 2, 3, 4], [4, 3, 2, 1]), -1.0)
        self.assertAlmostEqual(ar.spearman([1, 2, 2, 3], [1, 2, 2, 3]), 1.0)      # ties get average ranks
        self.assertIsNone(ar.spearman([1, 2], [1, 2]))
        self.assertIsNone(ar.spearman([1, 1, 1], [1, 2, 3]))

    def test_dnbr_from_nir_mir(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "vi-MOD13Q1-061-results.csv"
            p.write_text("ID,Date,MOD13Q1_061__250m_16_days_NIR_reflectance,MOD13Q1_061__250m_16_days_MIR_reflectance,"
                         "MOD13Q1_061__250m_16_days_pixel_reliability\n"
                         "b1,2022-06-26,0.30,0.10,0\n"      # pre NBR 0.5
                         "b1,2023-06-26,0.20,0.20,1\n"      # post NBR 0.0 -> dNBR 500
                         "b1,2023-07-12,0.20,0.20,3\n"      # cloud: ignored
                         "b1,2023-07-28,-0.1,0.20,0\n"      # fill value: ignored
                         "b1,2023-08-13,0.10,0.30,0\n"      # after the window: ignored
                         "b2,2023-06-26,0.20,0.20,0\n",     # no pre-fire value: no dNBR
                         encoding="utf-8")
            self.assertEqual(ar.nbr_by_point([p], 2023), {"b1": 500.0})

    def test_hypothesis_verdicts(self):
        res = {f"s{i}": {"status": "recovering", "tau": 0.02, "deficit": {2025: 0.05, 2026: 0.04},
                         "landcover_before": "grassland"} for i in range(3)}
        res["s3"] = {"status": "recovered", "tau": 0.02, "deficit": {2025: 0.01, 2026: 0.0},
                     "landcover_before": "grassland"}
        res["f1"] = {"status": "cover_change", "tau": 0.02, "deficit": {2026: 0.01}, "landcover_before": "forest"}
        h = ar.hypotheses(res, {"f1": 700.0, "s0": 100.0, "s1": 300.0}, {"f1": 0.3, "s0": 0.05, "s1": 0.1})
        self.assertEqual(h["H1"]["verdict"], "refuted")            # 3 of 4 steppe points still behind
        self.assertFalse(h["H1"]["depends_on_reading"])
        self.assertEqual(h["H2"]["tested_on"], 0)                  # the only high-severity forest point changed cover
        self.assertIsNone(h["H2"]["verdict"])
        self.assertEqual(h["H3"]["verdict"], "supported")
        self.assertEqual(h["H4"]["verdict"], "supported")
        self.assertIsNone(ar.hypotheses({}, {}, {})["H1"]["verdict"])     # nothing to test: no verdict
        two = {f"s{i}": dict(res["s0"]) for i in range(2)}
        two["s1"]["deficit"] = {2025: 0.0, 2026: 0.0}
        self.assertEqual(ar.hypotheses(two, {}, {})["H1"]["verdict"], "supported")   # 1 of 2: a tie is not "most"
        lone = {"f": {"status": "insufficient", "landcover_before": "forest", "deficit": {}}}
        self.assertIsNone(ar.hypotheses(lone, {}, {})["H4"]["verdict"])      # no forest point judged: no verdict
        hi = {"f": {"status": "recovering", "tau": 0.02, "deficit": {2026: 0.05}, "landcover_before": "forest"}}
        self.assertEqual(ar.hypotheses(hi, {"f": 700.0}, {})["H2"]["verdict"], "supported")
        self.assertIsNone(ar.hypotheses(hi, {}, {})["H4"]["verdict"])   # class after the fire unknown: no verdict
        hi["f"]["landcover_now"] = "forest"
        self.assertEqual(ar.hypotheses(hi, {}, {})["H4"]["verdict"], "refuted")


class OnSyntheticBurn(unittest.TestCase):
    def test_point_results_and_sensitivity_restore(self):
        conn = db.connect(":memory:")
        synthetic_burns.build(conn)
        before = (recovery.MIN_COMPOSITES, recovery.MIN_CONTROL, recovery.MIN_PRE)
        base = ar.point_results(conn, burn_id="synthetic_stuck")
        self.assertEqual(len(base), 6)
        alt = ar.point_results(conn, {"MIN_CONTROL": 30}, burn_id="synthetic_stuck")   # 24 controls < 30
        self.assertTrue(all(r["status"] == "insufficient" for r in alt.values()))
        one = ar.point_results(conn, {"MIN_PRE": 1}, burn_id="synthetic_stuck")
        self.assertEqual(len(one), 6)
        self.assertEqual((recovery.MIN_COMPOSITES, recovery.MIN_CONTROL, recovery.MIN_PRE), before)
        orig = recovery.assess
        recovery.assess = lambda *a, **k: 1 / 0                       # a crash inside still restores the rules
        try:
            with self.assertRaises(ZeroDivisionError):
                ar.point_results(conn, {"MIN_COMPOSITES": 9}, burn_id="synthetic_stuck")
        finally:
            recovery.assess = orig
        self.assertEqual(recovery.MIN_COMPOSITES, before[0])
        self.assertTrue(ar.ndvi_deficit_2026(conn, burn_id="synthetic_stuck"))

    def test_main_writes_summary(self):
        import io
        import json
        from contextlib import redirect_stdout
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            dbp = str(Path(d) / "h.sqlite")
            conn = db.connect(dbp)
            synthetic_burns.build(conn)
            recovery.run(conn, "synthetic_stuck")                       # per-point results, as fetch_recovery does
            conn.close()
            vi = Path(d) / "vegetation_index"
            vi.mkdir()
            rows = ["ID,Date,MOD13Q1_061__250m_16_days_NIR_reflectance,MOD13Q1_061__250m_16_days_MIR_reflectance,"
                    "MOD13Q1_061__250m_16_days_pixel_reliability"]
            rows += [f"b{i},2022-06-26,0.30,0.10,0" for i in range(6)] + [f"b{i},2023-06-26,0.20,0.15,0" for i in range(6)]
            (vi / "x-MOD13Q1-061-results.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            with mock.patch.object(ar, "BURN_ID", "synthetic_stuck"), redirect_stdout(io.StringIO()):
                ar.main(d, dbp)
            s = json.loads((Path(d) / "semey_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(s["burn_points"], 6)
        self.assertEqual(s["rules_vs_stored"]["mismatch"], [])
        self.assertEqual(s["rules_vs_stored"]["compared_points"], 6)
        self.assertFalse(s["sensitivity"]["MIN_PRE=1"]["evaluable"])
        self.assertTrue(s["sensitivity"]["MIN_CONTROL=30"]["review_threshold"])   # 24 controls: every status flips
        self.assertTrue(all("deficit" in a for a in s["area_results"]))
        self.assertEqual(set(s["hypotheses"]), {"H1", "H2", "H3", "H4"})


if __name__ == "__main__":
    unittest.main()
