"""ml/veg2/range2.py: binning, quantiles, coverage, pinball on made-up rows; the shipped report matches a re-run."""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("veg_range", REPO / "ml/veg2/range2.py")
rg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rg)


def row(pid, drop, lc, k, y):
    return {"point_id": pid, "drop_q": drop, "lc": lc, "k": k, "y": y}


class Range(unittest.TestCase):
    def test_terciles_per_cell_not_per_row(self):
        # cell "a" has 3 rows; per-cell cuts must ignore the repetition
        train = [row("a", 0.0, 130, k, 1.0) for k in (1, 2, 3)] + [row("b", 3.0, 130, 1, 1.0), row("c", 6.0, 130, 1, 1.0)]
        self.assertEqual(rg.tercile_cuts(train), [2.0, 4.0])

    def test_bin_edges_and_land_cover(self):
        cuts = [0.5, 0.8]
        self.assertEqual(rg.bin_of(row("x", 0.4999, 130, 1, 1), cuts), (0, "grass", 1))
        self.assertEqual(rg.bin_of(row("x", 0.5, "150", 2, 1), cuts), (1, "other", 2))
        self.assertEqual(rg.bin_of(row("x", 0.8, 40, 3, 1), cuts), (2, "other", 3))

    def test_quantiles_linear(self):
        p10, p50, p90 = rg.q3([float(i) for i in range(11)])   # 0..10: numpy default gives 1, 5, 9
        self.assertAlmostEqual(p10, 1.0)
        self.assertAlmostEqual(p50, 5.0)
        self.assertAlmostEqual(p90, 9.0)

    def test_coverage_and_pinball(self):
        qs = (0.9, 1.0, 1.1)
        self.assertTrue(rg.covered(0.9, qs) and rg.covered(1.1, qs))
        self.assertFalse(rg.covered(1.1001, qs))
        self.assertAlmostEqual(rg.pinball(1.0, (1.0, 1.0, 1.0)), 0.0)
        # y = 1.2: losses 0.1*0.3, 0.5*0.2, 0.9*0.1 -> mean 0.07
        self.assertAlmostEqual(rg.pinball(1.2, qs), (0.03 + 0.1 + 0.09) / 3)

    def test_small_bin_falls_back_to_pooled_land_cover(self):
        train = [row(f"g{i}", 0.01 * i, 130, 1, 1.0) for i in range(66)] + \
                [row(f"o{i}", 0.11 * i, 150, 1, 0.5) for i in range(6)]    # "other" bins have < 20 rows
        cuts, table, uncond = rg.fit(train)
        self.assertTrue(all(b[1] != "other" for b in table))
        q = rg.lookup(row("new", 0.05, 150, 1, 0), cuts, table)
        self.assertEqual(q, table[(0, "all", 1)]["q"])
        self.assertEqual(uncond[1], rg.q3([r["y"] for r in train]))

    def test_shipped_report_matches_rerun(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            new = rg.main(REPO / "ml/veg2/results/rows.csv", d)
        old = json.loads((REPO / "ml/veg2/results/range_report.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(json.dumps(new)), old)
        self.assertFalse(old["success_rule_met"])   # negative result, so no range is shown in the window


if __name__ == "__main__":
    unittest.main()
