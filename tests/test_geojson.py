"""GeoJSON export (RFC 7946): structure, [lon, lat] order, counts equal the CSV/trace export, UTF-8, empty selection."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import db, export, unrecovered  # noqa: E402
from harmony.filters import FilterState  # noqa: E402

ALL = FilterState(date(2023, 1, 1), date(2027, 1, 1))
KZ = (46.0, 88.0, 40.0, 56.0)   # lon_min, lon_max, lat_min, lat_max: Kazakhstan with margin


def check_fc(case, fc):
    """Manual RFC 7946 checks (no QGIS needed): types, Point geometry, lon/lat in Kazakhstan, WGS84 range."""
    case.assertEqual(fc["type"], "FeatureCollection")
    case.assertNotIn("crs", fc)                       # RFC 7946: WGS84 implied, no crs member
    case.assertTrue(fc["source"] and fc["generated_utc"].endswith("Z"))
    for f in fc["features"]:
        case.assertEqual((f["type"], f["geometry"]["type"]), ("Feature", "Point"))
        lon, lat = f["geometry"]["coordinates"]
        case.assertTrue(KZ[0] <= lon <= KZ[1] and KZ[2] <= lat <= KZ[3], (lon, lat))
        case.assertIsInstance(f["properties"]["description_ru"], str)


class GeoJSON(unittest.TestCase):
    def test_detections_match_trace_and_lon_lat_order(self):
        for fs in (ALL, FilterState(date(2023, 6, 8), date(2023, 6, 15), platforms=frozenset({"Aqua"}),
                                    daynight=frozenset({"D"}), region_ids=frozenset({"east"}))):
            trace = json.loads(export.build(fs)["trace.json"])["detections"]
            fc = json.loads(export.geojson_bytes(export.detections_geojson(fs)).decode("utf-8"))
            check_fc(self, fc)
            self.assertEqual(len(fc["features"]), len(trace))
            for f in fc["features"]:
                d = trace[f["properties"]["id"]]
                self.assertEqual(f["geometry"]["coordinates"], [d["longitude"], d["latitude"]])
        self.assertEqual(len(export.detections_geojson(ALL)["features"]), 3395)
        p = export.detections_geojson(ALL)["features"][0]["properties"]
        self.assertTrue({"date_utc", "time_utc", "satellite", "instrument", "frp_mw", "confidence", "daynight",
                         "source"} <= set(p))

    def test_empty_selection_is_valid_empty_collection(self):
        fs = FilterState(date(2023, 1, 1), date(2023, 1, 2))
        fc = json.loads(export.geojson_bytes(export.detections_geojson(fs)))
        check_fc(self, fc)
        self.assertEqual(fc["features"], [])
        empty = json.loads(unrecovered.to_geojson([]))
        self.assertEqual((empty["type"], empty["features"]), ("FeatureCollection", []))

    def test_unrecovered_matches_csv_and_utf8(self):
        items = [{"id": "x", "name": "Гарь «Семей» ӘҒҚ", "lat": 50.41, "lon": 80.25, "fire_year": 2021,
                  "last_year": 2024, "r_last": None, "r_prev": None, "ndvi_deficit_last": 0.08, "source": "recovery"},
                 {"id": "w1", "name": "", "lat": 47.1, "lon": 70.2, "fire_year": 2018, "last_year": 2021,
                  "r_last": 0.7, "r_prev": 0.8, "source": "veg2", "ndvi_deficit_last": None}]
        raw = unrecovered.to_geojson(items)
        fc = json.loads(raw.decode("utf-8"))
        check_fc(self, fc)
        n_csv = len(unrecovered.to_csv(items).decode("utf-8").strip().split("\r\n")) - 1
        self.assertEqual(len(fc["features"]), n_csv)
        self.assertEqual(fc["features"][0]["properties"]["name"], "Гарь «Семей» ӘҒҚ")
        self.assertIn("Семей".encode("utf-8"), raw)                   # real UTF-8, not \u escapes
        self.assertEqual(fc["features"][0]["geometry"]["coordinates"], [80.25, 50.41])

    def test_write_geojson_with_recovery_points(self):
        conn = db.connect(":memory:")
        self.assertIsNone(export.recovery_points_geojson(conn))      # no study points: no file
        conn.execute("INSERT INTO burn_area VALUES('s','Семей 2023','2023-06-08',NULL,NULL,'t',NULL,'[]')")
        conn.execute("INSERT INTO recovery_point VALUES('s','p0','burn',50.45,80.5,NULL,NULL)")
        conn.execute("INSERT INTO recovery_point VALUES('s','c0','control',50.6,80.9,NULL,NULL)")
        with tempfile.TemporaryDirectory() as d:
            files = export.write_geojson(ALL, d, conn)
            names = [p.name for p in files]
            self.assertIn("detections.geojson", names)
            self.assertIn("recovery_points.geojson", names)
            for p in files:                                           # load back with the stdlib reader
                check_fc(self, json.loads(p.read_text(encoding="utf-8")))
            pts = json.loads((Path(d) / "recovery_points.geojson").read_text(encoding="utf-8"))["features"]
            self.assertEqual([f["geometry"]["coordinates"] for f in pts], [[80.9, 50.6], [80.5, 50.45]])
            self.assertEqual(pts[1]["properties"]["burn_name"], "Семей 2023")

    def test_burns_when_present(self):
        from unittest import mock
        burn = {"point_id": "w2015_4699_6966", "lat": 46.98854, "lon": 69.65854, "fire_year": 2015,
                "fire_date": "2015-09-09", "R_1": 1.252, "R_2": None, "R_3": 1.122, "drop_q": 1.061}
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(export, "data_dir", return_value=Path(d)):
                self.assertIsNone(export.burns_geojson())             # layer data absent: no file
                (Path(d) / "ml").mkdir()
                (Path(d) / "ml/burns_veg2_v1.json").write_text(json.dumps({"source": "s", "burns": [burn]}),
                                                               encoding="utf-8")
                fc = export.burns_geojson()
        check_fc(self, fc)
        f = fc["features"][0]
        self.assertEqual(f["geometry"]["coordinates"], [69.65854, 46.98854])
        self.assertEqual((f["properties"]["r_1"], f["properties"]["r_2"]), (1.252, None))   # not measured stays null


if __name__ == "__main__":
    unittest.main()
