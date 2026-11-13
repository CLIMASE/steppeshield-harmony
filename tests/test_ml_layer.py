"""Experimental ML layer: import, filter semantics, get_anomaly, schema migration v1 -> v2."""
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import db, ingest, tools  # noqa: E402
from harmony.filters import FilterState  # noqa: E402
from harmony.paths import data_dir  # noqa: E402

LAYER = data_dir() / "ml/layer_v1.json"
JUNE = FilterState(date(2023, 6, 8), date(2023, 6, 15))
GRID = {"standard_parallel_degrees": 50, "radius_km": 6371.0088, "cell_km": 10}


class MlLayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(":memory:")
        ingest.ingest_pilot(cls.conn, data_dir() / "pilot_v1")
        cls.n = ingest.ingest_ml_layer(cls.conn, LAYER)
        cls.doc = json.loads(LAYER.read_text(encoding="utf-8"))

    def test_import(self):
        self.assertEqual(self.n, len(self.doc["rows"]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM anomaly_score WHERE is_anomaly != 0").fetchone()[0], 0)
        self.assertEqual(db.meta(self.conn, "ml_layer_sha256"), ingest.file_sha256(LAYER))

    def test_filter_semantics(self):
        everything = tools.anomaly_rows(self.conn, JUNE)
        self.assertEqual(len(everything), self.n)            # the layer covers exactly the June 2023 weeks
        self.assertEqual(tools.anomaly_rows(self.conn, FilterState(date(2026, 11, 2), date(2026, 11, 10))), [])
        aqua = FilterState(date(2023, 6, 8), date(2023, 6, 15), platforms=frozenset({"Aqua"}))
        self.assertEqual(tools.anomaly_rows(self.conn, aqua), [])   # Aqua is excluded: kept model is not NB (s1)
        self.assertFalse(any(r["platform"] == "Aqua" for r in self.doc["rows"]))
        east = tools.anomaly_rows(self.conn, FilterState(date(2023, 6, 8), date(2023, 6, 15),
                                                        region_ids=frozenset({"east"})))
        self.assertTrue(0 < len(east) < len(everything))
        self.assertTrue(all("east" in tools.cell_regions(r["cell_i"], r["cell_j"]) for r in east))
        night = FilterState(date(2023, 6, 8), date(2023, 6, 15), daynight=frozenset({"N"}))
        self.assertTrue(all(r["daynight"] == "N" for r in tools.anomaly_rows(self.conn, night)))

    def test_get_anomaly_cell(self):
        r = self.doc["rows"][0]
        out = tools.get_anomaly(self.conn, JUNE, f"{r['cell_i']},{r['cell_j']}", r["iso_week"])
        self.assertEqual(out["status"], "experimental")
        self.assertTrue(all(x["is_anomaly"] is False and x["observed"] > 0 for x in out["rows"]))
        self.assertIn(r["platform"], {x["platform"] for x in out["rows"]})

    def test_cell_center_inverts_grid(self):
        for lat, lon in ((50.541, 80.5949), (43.2, 76.9), (55.1, 61.4)):
            i, j = ingest.grid_cell(GRID, lat, lon)
            self.assertEqual(ingest.grid_cell(GRID, *reversed(tools.cell_center(i, j))), (i, j))

    def test_bad_layer_refused(self):
        r0 = self.doc["rows"][0]
        flip = True if r0["source_sensitive"] is None else None
        for bad_row in (dict(r0, expected=10 ** 6), dict(r0, iso_week="2023-W60"),
                        dict(r0, above_norm=not r0["above_norm"]), dict(r0, source_sensitive=flip)):
            bad = dict(self.doc, rows=[bad_row] + self.doc["rows"][1:])
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "layer.json"
                p.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ingest.IngestError, msg=str(bad_row)):
                    ingest.ingest_ml_layer(self.conn, p)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM anomaly_score").fetchone()[0], self.n)


class Migration(unittest.TestCase):
    def test_v1_database_upgrades(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.sqlite"
            old = sqlite3.connect(path)
            old.executescript("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);"
                              "INSERT INTO meta VALUES('schema_version','1');"
                              "CREATE TABLE anomaly_score(cell_i INT, cell_j INT, iso_week TEXT, model_version TEXT,"
                              " expected REAL, p_upper REAL, observed INT, is_anomaly INT, source_sensitive INT,"
                              " PRIMARY KEY(cell_i, cell_j, iso_week, model_version)) WITHOUT ROWID;")
            old.close()
            conn = db.connect(path)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(anomaly_score)")}
            self.assertTrue({"platform", "p_lower", "above_norm", "in_training"} <= cols)
            self.assertEqual(db.meta(conn, "schema_version"), db.SCHEMA_VERSION)
            conn.close()


if __name__ == "__main__":
    unittest.main()
