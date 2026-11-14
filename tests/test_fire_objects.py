"""Fire objects: single-linkage by distance and time on made-up detections, and the pilot."""
import math
import random
import unittest
from datetime import date, datetime, timedelta, timezone

from harmony import db, fire_objects as fo, static_mask
from harmony.app import open_db
from harmony.filters import FilterState

T0 = datetime(2023, 6, 8, 8, 30, tzinfo=timezone.utc)
KM = 1 / 111.32                   # one km of latitude in degrees


def det(k, lat, lon, hours=0.0, platform="S-NPP", frp=10.0):
    return (f"d{k}", platform, T0 + timedelta(hours=hours), lat, lon, frp)


def groups(dets):
    return sorted(sorted(dets[k][0] for k in g) for g in fo.group(dets))


class Group(unittest.TestCase):
    def test_distance_and_time(self):
        dets = [det(0, 50.0, 80.0), det(1, 50.0 + 1.9 * KM, 80.0, platform="Aqua"),   # 1.9 km: same object
                det(2, 50.0 + 4.0 * KM, 80.0),                                         # 2.1 km from d1: apart
                det(3, 50.0, 80.0, hours=24.5),                                        # same place, 24.5 h later
                det(4, 50.0, 80.0 + 1.5 / (111.32 * 0.6428), hours=-23)]               # 1.5 km east, 23 h before
        self.assertEqual(groups(dets), [["d0", "d1", "d4"], ["d2"], ["d3"]])

    def test_chain_links_a_moving_front(self):
        dets = [det(k, 50.0 + 1.5 * k * KM, 80.0, hours=10 * k) for k in range(6)]     # 7.5 km over 50 h
        self.assertEqual(groups(dets), [[f"d{k}" for k in range(6)]])

    def test_bucket_edge_is_not_a_wall(self):
        dlat = fo.LINK_KM / fo.KM_PER_DEG
        edge = 2800 * dlat                                        # a bucket boundary in latitude, about 50.3° N
        self.assertEqual(len(fo.group([det(0, edge - 0.5 * KM, 80.0), det(1, edge + 0.5 * KM, 80.0)])), 1)


    def test_matches_all_pairs(self):
        rnd = random.Random(7)
        for _ in range(40):
            lat0, lon0 = rnd.uniform(40, 56), rnd.uniform(46, 87)
            dets = [det(k, lat0 + rnd.uniform(0, 0.08), lon0 + rnd.uniform(0, 0.12), rnd.uniform(0, 60))
                    for k in range(60)]
            parent = list(range(len(dets)))

            def find(a):
                while parent[a] != a:
                    a = parent[a]
                return a
            for a in range(len(dets)):
                for b in range(a + 1, len(dets)):
                    (_, _, ta, la, oa, _), (_, _, tb, lb, ob, _) = dets[a], dets[b]
                    km = math.hypot((ob - oa) * fo.KM_PER_DEG * math.cos(math.radians((la + lb) / 2)),
                                    (lb - la) * fo.KM_PER_DEG)
                    if km <= fo.LINK_KM and abs(ta - tb) <= fo.LINK_TIME:
                        parent[find(a)] = find(b)
            brute = {}
            for k in range(len(dets)):
                brute.setdefault(find(k), []).append(dets[k][0])
            self.assertEqual(groups(dets), sorted(sorted(g) for g in brute.values()))


class FromDb(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.conn.execute("INSERT INTO ingest_batch VALUES('b','t.csv','x','t',4,'2026-11-14T00:00:00Z')")
        cells = static_mask.load()
        plant = next(c for (i, j), c in cells.items()            # a static cell with no static cells near it
                     if not any((i + di, j + dj) in cells for di in range(-3, 4) for dj in range(-3, 4) if di or dj))
        near = plant["lat"] + 1.5 * KM                                        # 1.5 km from the plant cell
        rows = [("a", "S-NPP", "2023-06-08T08:30:00Z", 50.0, 80.0, 12.5),
                ("b", "Aqua", "2023-06-08T08:31:00Z", 50.005, 80.0, None),
                ("a2", "S-NPP", "2023-06-08T08:31:00Z", 50.002, 80.0, 1.5),
                ("c", "S-NPP", "2023-06-09T20:00:00Z", 50.0, 80.0, 3.0),          # 35.5 h later: a new object
                ("p", "S-NPP", "2023-06-08T08:30:00Z", plant["lat"], plant["lon"], 40.0),
                ("q", "S-NPP", "2023-06-08T08:30:00Z", near, plant["lon"], 5.0),
                ("r", "S-NPP", "2023-06-08T08:30:00Z", plant["lat"] - 1.5 * KM, plant["lon"], 5.0)]
        for i, p, t, lat, lon, frp in rows:
            self.conn.execute("INSERT INTO detection(det_id,platform,product,acq_utc,acq_date,daynight,lat,lon,"
                              "cell_i,cell_j,frp,region_id,batch_id) VALUES(?,?,'standard',?,?,'D',?,?,0,0,?,"
                              "'east','b')", (i, p, t, t[:10], lat, lon, frp))

    def test_objects(self):
        objs = fo.fire_objects(self.conn, FilterState(date(2023, 6, 8), date(2023, 6, 10)))
        by = {o.det_ids: o for o in objs}
        # the plant detection p is no object and does not link q and r (3 km apart through it)
        self.assertEqual(set(by), {("a", "a2", "b"), ("c",), ("q",), ("r",)})
        ab = by["a", "a2", "b"]
        self.assertEqual((ab.platforms, ab.n_by_platform, ab.frp_sum_by_platform, ab.frp_max_by_platform),
                         (("Aqua", "S-NPP"), {"S-NPP": 2, "Aqua": 1}, {"S-NPP": 14.0, "Aqua": None},
                          {"S-NPP": 12.5, "Aqua": None}))
        self.assertEqual((ab.first_utc.minute, ab.last_utc.minute, ab.area_km2), (30, 31, None))
        self.assertEqual(ab.area_note, fo.PIXEL_NOTE)
        self.assertTrue(ab.may_be_cut)                                  # within 24 h of the filter's first day
        self.assertTrue(by["c", ].may_be_cut)                           # within 24 h of its end
        three = fo.fire_objects(self.conn, FilterState(date(2023, 6, 7), date(2023, 6, 11)))
        self.assertFalse({o.det_ids: o for o in three}["c", ].may_be_cut)
        only_aqua = fo.fire_objects(self.conn, FilterState(date(2023, 6, 8), date(2023, 6, 10),
                                                           platforms=frozenset({"Aqua"})))
        self.assertEqual([o.det_ids for o in only_aqua], [("b",)])
        boxed = fo.fire_objects(self.conn, FilterState(date(2023, 6, 8), date(2023, 6, 10), bbox=(79, 49, 81, 51)))
        self.assertEqual({o.det_ids for o in boxed}, {("a", "a2", "b"), ("c",)})


class Pilot(unittest.TestCase):
    def test_june_2023(self):
        conn = open_db(":memory:")
        fs = FilterState(date(2023, 6, 8), date(2023, 6, 15))
        objs = fo.fire_objects(conn, fs)
        ids = [i for o in objs for i in o.det_ids]
        self.assertEqual(len(ids), len(set(ids)))                                     # each detection once
        n = conn.execute("SELECT count(*) FROM detection WHERE acq_date >= '2023-06-08' AND acq_date < "
                         "'2023-06-15'").fetchone()[0]
        static = sum(static_mask.is_static(r[0], r[1]) for r in conn.execute(
            "SELECT lat, lon FROM detection WHERE acq_date >= '2023-06-08' AND acq_date < '2023-06-15'"))
        self.assertTrue(static)
        self.assertEqual(len(ids) + static, n)                       # every non-static detection in one object
        self.assertTrue(any(o.platforms == ("Aqua", "S-NPP") for o in objs))       # one object, both satellites
        self.assertTrue(all(o.area_km2 is None and o.first_utc <= o.last_utc for o in objs))


if __name__ == "__main__":
    unittest.main()
