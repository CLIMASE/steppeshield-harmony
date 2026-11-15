"""scripts/fetch_recovery_pc.py with fake readers (no network): selection, item reading, CSV shape, import."""
import importlib.util
import json
import random
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fetch_recovery_pc", REPO / "scripts/fetch_recovery_pc.py")
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)
fr = pc.fr
sys.path.insert(0, str(REPO / "src"))
from harmony import db, ingest, recovery  # noqa: E402


def item(iid, bands):
    return SimpleNamespace(id=iid, assets={b: SimpleNamespace(href=f"{iid}/{b}") for b in bands})


class FetchPC(unittest.TestCase):
    def setUp(self):
        self.pts = fr.grid((80.0, 50.0, 80.4, 50.25), 1.0)
        mid = max(p[2] for p in self.pts.values()) // 2
        self.burned = {i for i, p in self.pts.items() if abs(p[2] - mid) <= 4 and 8 <= p[3] <= 18}
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cci_mapping_and_tiles(self):
        self.assertEqual(pc.CCI[70], "forest")
        self.assertEqual(pc.CCI[130], "grassland")
        self.assertEqual(pc.CCI[30], "cropland")
        self.assertTrue(set(pc.CCI.values()) <= recovery.LANDCOVER)
        self.assertEqual(pc.tile_of("MOD13Q1.A2023161.h23v03.061.2023178"), (23, 3))
        self.assertEqual(pc.half({"a": (23, 3, 4799, 11)}), {"a": (23, 3, 2399, 5)})
        self.assertEqual(pc.fired({date(2015, 7, 1): {"Burn_Date": {"a": 0, "b": 190, "c": -1, "d": None}}}),
                         {"b": True})

    def test_read_items_caches_and_skips(self):
        calls = []

        def read(href, cells):
            calls.append(href)
            return {rc: 10 * rc[0] + rc[1] for rc in cells}
        idx = {(23, 3): [(date(2024, 6, 1), item("I1", ("A", "B"))), (date(2024, 1, 1), item("I0", ("A",)))],
               (22, 3): [(date(2024, 6, 1), item("I2", ("A",)))]}
        where = {"p": (23, 3, 1, 2), "q": (23, 3, 3, 4)}
        bands = lambda d: ("A", "B") if d.month == 6 else ()           # noqa: E731
        got = pc.read_items(idx, where, bands, self.dir, read, threads=2)
        self.assertEqual(got[date(2024, 6, 1)]["A"], {"p": 12, "q": 34})
        self.assertEqual(sorted(calls), ["I1/A", "I1/B"])             # other tile and skipped date never read
        calls.clear()
        again = pc.read_items(idx, where, bands, self.dir, read, threads=2)
        self.assertEqual(calls, [])                                    # resumed from the cache
        self.assertEqual(again[date(2024, 6, 1)]["B"], {"p": 12, "q": 34})

    def test_selection_import_and_run(self):
        rnd = random.Random(fr.SEED)
        core, burn_pts, cand = fr.sample_burn(self.burned, self.pts, rnd)
        self.assertTrue(set(burn_pts) <= core)
        site_ids = sorted(set(burn_pts) | cand)
        bad = sorted(cand)[0]                                          # one candidate burned in the history
        crop = sorted(cand)[1]                                         # one candidate on cropland
        site = pc.site_info(site_ids, self.pts, cand,
                            lambda la, lo: 10 if (la, lo) == self.pts[crop][:2] else 70,
                            lambda la, lo: 300, {bad: True}, threads=2)
        site = json.loads(json.dumps(site))                            # as stored in site.json
        dom, elev, ctrl = fr.choose_controls(
            burn_pts, cand, {i: s["lc"] for i, s in site.items()}, {i: s["elev"] for i, s in site.items()},
            {i for i, s in site.items() if s["fire"]}, rnd, classes=pc.CCI)
        self.assertEqual((dom, elev), ("forest", 300))
        self.assertNotIn(bad, ctrl)
        self.assertNotIn(crop, ctrl)
        self.assertGreaterEqual(len(ctrl), 20)
        pc.write_points(self.dir / "points.csv", self.pts, burn_pts, ctrl, site)

        merged = {}
        for y in range(2019, 2027):
            for m, day in ((5, 9), (5, 25), (6, 10), (6, 26), (7, 12), (7, 28), (8, 13)):
                bands = {"250m_16_days_NDVI": {}, "250m_16_days_EVI": {}, "250m_16_days_pixel_reliability": {}}
                for i in burn_pts + ctrl:
                    burnt = i in burn_pts and y >= 2024
                    bands["250m_16_days_NDVI"][i] = 4000 if burnt else 6000
                    bands["250m_16_days_EVI"][i] = 2500 if burnt else 3500
                    bands["250m_16_days_pixel_reliability"][i] = 0
                merged[date(y, m, day)] = bands
        merged[date(2022, 9, 1)] = {"250m_16_days_NDVI": {burn_pts[0]: None}}   # no value: no row
        n = pc.write_vi(self.dir / "vi.csv", merged, burn_pts + ctrl)
        self.assertEqual(n, 8 * 7 * len(burn_pts + ctrl))
        header = (self.dir / "vi.csv").read_text(encoding="utf-8").splitlines()[0]
        self.assertIn("MOD13Q1_061__250m_16_days_NDVI", header)

        conn = db.connect(":memory:")
        ingest.ingest_recovery(conn, {**pc.BURN, "area_ha": 1.0}, self.dir / "points.csv", [self.dir / "vi.csv"])
        self.assertEqual(conn.execute("SELECT count(*) FROM recovery_point WHERE role='control'").fetchone()[0],
                         len(ctrl))
        lc_now = {r[0] for r in conn.execute("SELECT landcover_now FROM recovery_point")}
        self.assertEqual(lc_now, {None})                               # unknown, never a guessed class
        v = conn.execute("SELECT ndvi FROM recovery_obs LIMIT 1").fetchone()[0]
        self.assertAlmostEqual(v, 0.6 if v > 0.5 else 0.4)            # raw x10000 scaled on import
        recovery.run(conn, pc.BURN["burn_id"])
        area = conn.execute("SELECT status FROM recovery_result WHERE unit='area' AND vi='ndvi'").fetchone()[0]
        self.assertEqual(area, "not_recovering")                       # flat deficit over 3 post-fire seasons


if __name__ == "__main__":
    unittest.main()
