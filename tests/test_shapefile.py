"""Shapefile export: an independent stdlib reader (written here from the ESRI 1998 spec / dBASE III layout, not from
harmony.shapefile) parses .shp/.shx/.dbf back and compares with the GeoJSON of the same layer."""
import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import db, export, shapefile, unrecovered  # noqa: E402
from harmony.filters import FilterState  # noqa: E402

ALL = FilterState(date(2023, 1, 1), date(2027, 1, 1))


def read_shp(b):
    code, *_, words = struct.unpack(">7i", b[:28])
    version, typ = struct.unpack("<2i", b[28:36])
    bbox = struct.unpack("<4d", b[36:68])
    assert (code, version, typ, words * 2) == (9994, 1000, 1, len(b)), (code, version, typ, words, len(b))
    pts, pos, n = [], 100, 1
    while pos < len(b):
        num, clen = struct.unpack(">2i", b[pos:pos + 8])
        assert (num, clen) == (n, 10)
        t, x, y = struct.unpack("<i2d", b[pos + 8:pos + 28])
        assert t == 1
        pts.append((x, y))
        pos, n = pos + 8 + clen * 2, n + 1
    return bbox, pts


def read_shx(b):
    code, *_, words = struct.unpack(">7i", b[:28])
    assert (code, words * 2) == (9994, len(b))
    return [struct.unpack(">2i", b[i:i + 8]) for i in range(100, len(b), 8)]


def read_dbf(b, enc):
    ver, n, hlen, rlen = b[0], *struct.unpack("<IHH", b[4:12])
    assert ver == 3 and b[hlen - 1] == 0x0D and b[-1] == 0x1A and len(b) == hlen + n * rlen + 1
    fields, pos = [], 32
    while b[pos] != 0x0D:
        name = b[pos:pos + 11].split(b"\0")[0].decode("ascii")
        fields.append((name, chr(b[pos + 11]), b[pos + 16], b[pos + 17]))
        pos += 32
    assert 1 + sum(f[2] for f in fields) == rlen
    rows = []
    for i in range(n):
        rec, row, off = b[hlen + i * rlen:hlen + (i + 1) * rlen], {}, 1
        assert rec[:1] == b" "
        for name, typ, w, dec in fields:
            raw = rec[off:off + w]
            off += w
            s = raw.decode(enc).strip()
            row[name] = None if s in ("", "?") else (
                float(s) if typ == "N" and dec else int(s) if typ == "N" else s == "T" if typ == "L" else s)
        rows.append(row)
    return fields, rows


def check_zip(case, data, fc, stem):
    z = zipfile.ZipFile(io.BytesIO(data))
    case.assertEqual(sorted(z.namelist()), sorted([f"{stem}.{e}" for e in ("shp", "shx", "dbf", "prj", "cpg")]
                                                  + ["fields.txt"]))
    case.assertEqual(z.read(f"{stem}.cpg"), b"UTF-8")
    case.assertTrue(z.read(f"{stem}.prj").startswith(b'GEOGCS["GCS_WGS_1984"'))
    shp, shx = z.read(f"{stem}.shp"), z.read(f"{stem}.shx")
    bbox, pts = read_shp(shp)
    idx = read_shx(shx)
    feats = fc["features"]
    case.assertEqual(len(pts), len(feats))
    case.assertEqual(len(idx), len(feats))
    for (off, clen), i in zip(idx, range(len(idx))):        # each index entry points at record i+1
        case.assertEqual(struct.unpack(">i", shp[off * 2:off * 2 + 4])[0], i + 1)
    case.assertEqual(pts, [tuple(f["geometry"]["coordinates"]) for f in feats])    # exact doubles
    if pts:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        case.assertEqual(bbox, (min(xs), min(ys), max(xs), max(ys)))
    mapping = dict(ln.split(" = ") for ln in z.read("fields.txt").decode("utf-8").splitlines() if " = " in ln)
    mapping = {k.strip(): v for k, v in mapping.items()}
    fields, rows = read_dbf(z.read(f"{stem}.dbf"), "utf-8")
    case.assertTrue(all(len(f[0]) <= 10 for f in fields))
    case.assertEqual(len(rows), len(feats))
    for row, f in zip(rows, feats):
        for name, v in row.items():
            want = f["properties"].get(mapping[name])
            if isinstance(want, float):
                case.assertAlmostEqual(v, want, places=8)
            elif isinstance(want, str) and len(want.encode("utf-8")) > 254:
                case.assertTrue(want.startswith(v))
            elif isinstance(want, str):
                case.assertEqual(v, want.strip() or None)
            else:
                case.assertEqual(v, want)                     # None stays None (blank), never 0
    return fields, rows


class Shapefile(unittest.TestCase):
    def test_detections_all_and_subset(self):
        for fs in (ALL, FilterState(date(2023, 6, 8), date(2023, 6, 15), platforms=frozenset({"Aqua"}))):
            fc = export.detections_geojson(fs)
            check_zip(self, shapefile.zip_bytes(fc, "detections"), fc, "detections")
        self.assertEqual(len(export.detections_geojson(ALL)["features"]), 3395)

    def test_empty_selection(self):
        fc = export.detections_geojson(FilterState(date(2023, 1, 1), date(2023, 1, 2)))
        fields, rows = check_zip(self, shapefile.zip_bytes(fc, "detections"), fc, "detections")
        self.assertEqual((rows, len(fields)), ([], 1))

    def test_field_names_deterministic_and_unique(self):
        names = shapefile.field_names(["description_ru", "landcover_before", "landcover_now", "abcdefghijKL",
                                       "abcdefghijMN", "ABCDEFGHIJ"])
        self.assertEqual(names, {"description_ru": "descr_ru", "landcover_before": "lc_before",
                                 "landcover_now": "lc_now", "abcdefghijKL": "abcdefghij", "abcdefghijMN": "abcdefgh_1",
                                 "ABCDEFGHIJ": "ABCDEFGH_2"})

    def test_unrecovered_utf8_nulls_long_text(self):
        items = [{"id": "x", "name": "Гарь «Семей» ӘҒҚ " + "я" * 200, "lat": 50.41, "lon": 80.25,
                  "fire_year": 2021, "last_year": 2024, "r_last": None, "r_prev": None, "ndvi_deficit_last": 0.08,
                  "source": "recovery"},
                 {"id": "w1", "name": "", "lat": 47.1, "lon": 70.2, "fire_year": 2018, "last_year": 2021,
                  "r_last": 0.7, "r_prev": 0.8, "source": "veg2", "ndvi_deficit_last": None}]
        fc = json.loads(unrecovered.to_geojson(items))
        fields, rows = check_zip(self, unrecovered.to_shapefile_zip(items), fc, "harmony_unrecovered_burns")
        self.assertTrue(rows[0]["name"].startswith("Гарь «Семей» ӘҒҚ"))
        self.assertIsNone(rows[0]["r_last"])
        self.assertEqual(rows[1]["r_last"], 0.7)
        self.assertEqual(dict((f[0], f[1]) for f in fields)["fire_year"], "N")

    def test_nan_is_null_and_bad_coordinate_refused(self):
        fc = {"features": [{"geometry": {"type": "Point", "coordinates": [70.0, 47.0]},
                            "properties": {"frp_mw": float("nan")}},
                           {"geometry": {"type": "Point", "coordinates": [71.0, 48.0]}, "properties": {"frp_mw": 2.5}}]}
        _, rows = read_dbf(zipfile.ZipFile(io.BytesIO(shapefile.zip_bytes(fc, "t"))).read("t.dbf"), "utf-8")
        self.assertEqual([r["frp_mw"] for r in rows], [None, 2.5])
        fc["features"][0]["geometry"]["coordinates"] = [float("inf"), 47.0]
        with self.assertRaises(ValueError):
            shapefile.zip_bytes(fc, "t")

    def test_write_with_recovery_points(self):
        conn = db.connect(":memory:")
        conn.execute("INSERT INTO burn_area VALUES('s','Семей 2023','2023-06-08',NULL,NULL,'t',NULL,'[]')")
        conn.execute("INSERT INTO recovery_point VALUES('s','p0','burn',50.45,80.5,NULL,NULL)")
        with tempfile.TemporaryDirectory() as d:
            files = export.write_geojson(ALL, d, conn, shapefile=True)
            names = [p.name for p in files]
            self.assertIn("detections_shp.zip", names)
            self.assertIn("recovery_points_shp.zip", names)
            check_zip(self, (Path(d) / "recovery_points_shp.zip").read_bytes(), export.recovery_points_geojson(conn),
                      "recovery_points")


if __name__ == "__main__":
    unittest.main()
