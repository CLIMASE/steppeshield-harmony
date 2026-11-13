"""SQLite import + read-only AI tools against the frozen pilot snapshot and golden facts."""
import json
import shutil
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

PILOT = REPO / "data" / "pilot_v1"
GOLDEN = json.loads((REPO / "data/knowledge/golden_questions.json").read_text(encoding="utf-8"))
CALENDAR = json.loads((PILOT / "completion/pilot_calendar.json").read_text(encoding="utf-8"))["rows"]
TRACE = json.loads((PILOT / "completion/pilot_trace.json").read_text(encoding="utf-8"))["detections"]
ALL = FilterState(date(2023, 1, 1), date(2027, 1, 1))


def fs_from_golden(f):
    return FilterState(date.fromisoformat(f["from_utc"][:10]), date.fromisoformat(f["to_utc_exclusive"][:10]),
                       platforms=frozenset(db.PLATFORM_NAME[p] for p in f["platforms"]),
                       daynight=frozenset(f["daynight"]), region_ids=frozenset([f["area_id"]]))


class Imported(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.connect(":memory:")
        cls.result = ingest.ingest_pilot(cls.conn, PILOT)

    def test_counts(self):
        r = self.result
        self.assertEqual((r.detections, r.rows, r.empty_rows), (3395, 152, 98))
        self.assertEqual(r.excluded, {"Terra": 7241, "T": 2797})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM detection").fetchone()[0], 3395)
        self.assertEqual(db.meta(self.conn, "schema_version"), db.SCHEMA_VERSION)

    def test_rtree_available_and_filled(self):
        self.assertEqual(db.meta(self.conn, "rtree"), "1")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM detection_rtree").fetchone()[0], 3395)
        hits = self.conn.execute("SELECT COUNT(*) FROM detection_rtree WHERE min_lon>=78 AND max_lon<82 "
                                 "AND min_lat>=49 AND max_lat<52").fetchone()[0]
        self.assertEqual(hits, self.conn.execute("SELECT COUNT(*) FROM detection WHERE region_id='east'").fetchone()[0])

    def test_rows_match_calendar(self):
        rows =self.conn.execute("SELECT * FROM observation_row").fetchall()
        self.assertEqual(len(rows), 152)
        by_id = {tools.row_id(r): r for r in rows}
        for c in CALENDAR:
            rid = "|".join((c["window_id"], c["area_id"], c["date_utc"], c["daynight"], c["platform"]))
            r = by_id[rid]
            self.assertEqual((r["n_detections"], r["n_cells"]), (c["positive_count"], c["positive_cells"]), rid)
            self.assertEqual(r["observation_state"], c["observation_state"], rid)
            self.assertEqual(r["product"], c["data_kind"], rid)
            for field in ("availability_flags", "availability_event_ids", "partial_snapshot_source_refs",
                          "source_refs", "record_versions"):
                self.assertEqual(json.loads(r[field]), c[field], (rid, field))
            ids = {x[0] for x in self.conn.execute(
                "SELECT det_id FROM detection WHERE region_id=? AND acq_date=? AND daynight=? AND platform=?",
                (c["area_id"], c["date_utc"], c["daynight"], db.PLATFORM_NAME[c["platform"]]))}
            self.assertEqual(ids, set(c["detection_refs"]), rid)

    def test_provenance_matches_trace(self):
        src = {}
        for det, s, line in self.conn.execute("SELECT det_id, source, line FROM detection_source"):
            src.setdefault(det, set()).add((s, line))
        self.assertEqual(set(src), set(TRACE))
        for i, t in TRACE.items():
            self.assertEqual(src[i], {(r["source"], r["line"]) for r in t["source_rows"]}, i)

    def test_empty_row_cannot_be_zero(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE observation_row SET n_detections=0, n_cells=0 "
                              "WHERE n_detections IS NULL")

    def test_second_import_refused(self):
        with self.assertRaises(ingest.IngestError):
            ingest.ingest_pilot(self.conn, PILOT)

    # --- AI tools ---------------------------------------------------------------
    def test_golden_facts_via_get_coverage(self):
        checked = 0
        for case in GOLDEN["cases"]:
            if not case["filter"] or not case["facts"]:
                continue
            out = tools.get_coverage(self.conn, fs_from_golden(case["filter"]))
            rows = {r["row_id"]: r for r in out["rows"]}
            for fact in case["facts"]:
                r = rows[fact["row_id"]]
                for k, v in fact.items():
                    if k != "row_id":
                        self.assertEqual(r[k], v, (case["id"], k))
                checked += 1
        self.assertGreaterEqual(checked, 30)

    def test_query_detections_keeps_platforms_and_daynight_apart(self):
        fs = FilterState(date(2023, 6, 8), date(2023, 6, 9), region_ids=frozenset({"east"}))
        out = tools.call_tool(self.conn, fs, "query_detections", {"group_by": "day", "date_from": None,
                                                                  "date_to": None, "platforms": None,
                                                                  "region_ids": None})
        keys = {(r["platform"], r["daynight"]) for r in out["rows"]}
        self.assertEqual(len(keys), len(out["rows"]))
        aqua_d = next(r for r in out["rows"] if r["platform"] == "Aqua" and r["daynight"] == "D")
        self.assertEqual((aqua_d["n_detections"], aqua_d["n_cells"]), (18, 1))

    def test_arguments_cannot_widen_filter(self):
        fs = FilterState(date(2023, 6, 8), date(2023, 6, 9), platforms=frozenset({"Aqua"}),
                         region_ids=frozenset({"east"}))
        out = tools.query_detections(self.conn, fs, "platform", date_from="2023-01-01", date_to="2027-01-01",
                                     platforms=["S-NPP", "Aqua"], region_ids=["north", "east"])
        self.assertEqual(out["effective_filter"], {"date_from": "2023-06-08", "date_to": "2023-06-09",
                                                   "platforms": ["Aqua"], "region_ids": ["east"]})
        self.assertTrue(all(r["platform"] == "Aqua" and r["region_id"] == "east" for r in out["rows"]))

    def test_row_cap(self):
        full = tools.query_detections(self.conn, ALL, "cell")
        self.assertEqual((len(full["rows"]), full["truncated"]), (126, False))
        old, tools.MAX_ROWS = tools.MAX_ROWS, 50
        try:
            out = tools.query_detections(self.conn, ALL, "cell")
        finally:
            tools.MAX_ROWS = old
        self.assertEqual((len(out["rows"]), out["truncated"]), (50, True))

    def test_source_events(self):
        fs = FilterState(date(2026, 11, 2), date(2026, 11, 10))
        ev = tools.get_source_events(self.conn, fs)["rows"]
        self.assertEqual([e["event_id"] for e in ev], ["snpp_delivery_cessation_20261102"])
        self.assertEqual(tools.get_source_events(self.conn, FilterState(date(2023, 6, 8), date(2023, 6, 15)))["rows"], [])
        only_aqua = FilterState(date(2026, 11, 2), date(2026, 11, 10), platforms=frozenset({"Aqua"}))
        self.assertEqual(tools.get_source_events(self.conn, only_aqua)["rows"], [])

    def test_anomaly_not_computed(self):
        out = tools.call_tool(self.conn, ALL, "get_anomaly", {"cell_or_region": "576,765", "iso_week": "2023-W23"})
        self.assertEqual((out["status"], out["rows"], out["harmonized_index"]), ("not_computed", [], None))

    def test_search_knowledge(self):
        out = tools.call_tool(self.conn, ALL, "search_knowledge", {"query": "пустая строка наблюдаемость", "k": None})
        self.assertLessEqual(len(out["rows"]), 5)
        self.assertEqual(out["rows"][0]["knowledge_id"], "rule_01_empty_row_unknown")

    def test_active_filter_digest(self):
        a = tools.get_active_filter(self.conn, ALL)
        self.assertEqual(a["filter_snapshot"], ALL.digest())
        other = FilterState(date(2023, 1, 1), date(2027, 1, 1), daynight=frozenset({"D"}))
        self.assertNotEqual(other.digest(), ALL.digest())

    def test_bad_tool_calls_rejected(self):
        for name, args in (("drop_table", {}), ("get_coverage", "{not json"), ("get_coverage", "[]"),
                           ("get_anomaly", {"cell_or_region": "1,2", "iso_week": "2023-W00"}), ("get_coverage", {"sql": "DROP TABLE detection"}),
                           ("query_detections", {"group_by": None}),
                           ("get_anomaly", {"cell_or_region": "1,2", "iso_week": "June"})):
            with self.assertRaises(tools.ToolError, msg=name):
                tools.call_tool(self.conn, ALL, name, args)
        with self.assertRaises(tools.ToolError):
            tools.get_coverage(self.conn, FilterState(date(2023, 6, 8), date(2023, 6, 9), min_confidence="h"))

    def test_tool_arguments_validated(self):
        bad = [("search_knowledge", {"query": "x", "k": -1}), ("search_knowledge", {"query": "x", "k": 9}),
               ("get_coverage", {"region_ids": []}), ("get_coverage", {"region_ids": "east"}),
               ("query_detections", {"group_by": "week"}),
               ("query_detections", {"group_by": "day", "platforms": ["Terra2"]}),
               ("get_anomaly", {"cell_or_region": "576,765", "iso_week": "2025-W23"})]  # outside dates
        fs = FilterState(date(2023, 6, 8), date(2023, 6, 15))
        for name, args in bad:
            with self.assertRaises(tools.ToolError, msg=(name, args)):
                tools.call_tool(self.conn, fs, name, args)
        out = tools.search_knowledge(self.conn, fs, "пустая строка", k=-1)
        self.assertEqual(len(out["rows"]), 1)

    def test_bbox_never_leaks_through_coverage(self):
        fs = FilterState(date(2023, 6, 8), date(2023, 6, 15), bbox=(0, 0, 1, 1))
        self.assertEqual(tools.query_detections(self.conn, fs, "day")["rows"], [])
        with self.assertRaises(tools.ToolError):
            tools.get_coverage(self.conn, fs)
        with self.assertRaises(tools.ToolError):
            tools.get_anomaly(self.conn, fs, "576,765", "2023-W23")

    def test_no_conflicting_duplicates_in_pilot(self):
        self.assertEqual(self.result.conflicts, ())
        self.assertEqual(db.meta(self.conn, "pilot_duplicate_conflicts"), "[]")

    def test_schemas_are_strict(self):
        self.assertEqual(sorted(t["name"] for t in tools.TOOL_SCHEMAS), sorted(tools.TOOLS))
        for t in tools.TOOL_SCHEMAS:
            p = t["parameters"]
            self.assertTrue(t["strict"])
            self.assertFalse(p["additionalProperties"])
            self.assertEqual(sorted(p["required"]), sorted(p["properties"]), t["name"])


class RejectedInput(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "pilot"
        shutil.copytree(PILOT, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _reseal(self, src):
        """Re-hash a modified file in its manifest so only content validation can catch it."""
        mpath = self.root / ("data/manifest_rolling7.json" if "rolling7" in src else "data/manifest_country.json")
        m = json.loads(mpath.read_text(encoding="utf-8"))
        entries = m if isinstance(m, list) else list(m.values())
        next(e for e in entries if e["path"] == src)["sha256"] = ingest.file_sha256(self.root / src)
        mpath.write_text(json.dumps(m), encoding="utf-8")

    def _assert_nothing_written(self, conn):
        for table in ("detection", "observation_row", "ingest_batch", "source_event"):
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)

    def test_hash_mismatch(self):
        p = self.root / "data/snpp_rolling7.csv"
        p.write_bytes(p.read_bytes().replace(b"nominal", b"nominaL", 1))
        conn = db.connect(":memory:")
        with self.assertRaises(ingest.IngestError) as e:
            ingest.ingest_pilot(conn, self.root)
        self.assertIn("data/snpp_rolling7.csv: sha256 does not match manifest", e.exception.errors)
        self._assert_nothing_written(conn)

    def test_invalid_record_names_file_and_line(self):
        src = "data/snpp_rolling7.csv"
        p = self.root / src
        lines = p.read_text(encoding="utf-8").split("\n")
        lines[1] = lines[1].replace(",nominal,", ",medium,", 1)
        p.write_text("\n".join(lines), encoding="utf-8", newline="")
        self._reseal(src)
        conn = db.connect(":memory:")
        with self.assertRaises(ingest.IngestError) as e:
            ingest.ingest_pilot(conn, self.root)
        self.assertIn(f"{src}:2: invalid VIIRS confidence 'medium'", e.exception.errors)
        self._assert_nothing_written(conn)

    def _mutate_line(self, src, line_no, old, new):
        p = self.root / src
        lines = p.read_text(encoding="utf-8").split("\n")
        assert old in lines[line_no - 1], (src, line_no, lines[line_no - 1])
        lines[line_no - 1] = lines[line_no - 1].replace(old, new, 1)
        p.write_text("\n".join(lines), encoding="utf-8", newline="")
        self._reseal(src)

    def _errors(self):
        conn = db.connect(":memory:")
        with self.assertRaises(ingest.IngestError) as e:
            ingest.ingest_pilot(conn, self.root)
        self._assert_nothing_written(conn)
        return e.exception.errors

    def test_bad_values_rejected_not_dropped(self):
        src = "data/modis_2023_Kazakhstan.csv"
        # line 10316 is an in-window Aqua record (trace f00b8c3b...): 2023-06-08, frp 38
        self._mutate_line(src, 10316, ",2023-06-08,", ",20230608,")
        self.assertIn(f"{src}:10316: invalid acq_date '20230608'", self._errors())

    def test_nan_frp_rejected(self):
        src = "data/modis_2023_Kazakhstan.csv"
        self._mutate_line(src, 10316, ",38,", ",nan,")
        self.assertIn(f"{src}:10316: invalid frp 'nan'", self._errors())

    def test_ragged_row_rejected(self):
        src = "data/noaa20_rolling7.csv"
        self._mutate_line(src, 2, ",N", ",N,extra")
        self.assertIn(f"{src}:2: wrong number of fields", self._errors())

    def test_contract_hash_checked(self):
        p = self.root / "completion/pilot_contract.json"
        p.write_bytes(p.read_bytes() + b" ")
        self.assertIn("completion/pilot_contract.json: sha256 does not match SHA256SUMS.txt", self._errors())

    def test_missing_sums_refused(self):
        (self.root / "SHA256SUMS.txt").unlink()
        self.assertEqual(self._errors(), ["SHA256SUMS.txt: missing"])

    def test_schema_version_mismatch_refused(self):
        path = self.tmp / "old.sqlite"
        conn = db.connect(path)
        with conn:
            conn.execute("UPDATE meta SET value='0' WHERE key='schema_version'")
        conn.close()
        with self.assertRaises(RuntimeError):
            db.connect(path)

    def test_file_db_with_wal(self):
        path = self.tmp / "h.sqlite"
        conn = db.connect(path)
        ingest.ingest_pilot(conn, PILOT)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        conn.close()


if __name__ == "__main__":
    unittest.main()
