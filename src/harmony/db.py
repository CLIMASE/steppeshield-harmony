"""SQLite storage (spec T2, observation_row adapted to the pilot contract — see DECISIONS.md)."""
import sqlite3

SCHEMA_VERSION = "1"
# Contract platform ids <-> display names used by the DB and AI tools (T2/T4).
PLATFORM_NAME = {"aqua": "Aqua", "snpp": "S-NPP", "noaa20": "NOAA-20"}
PLATFORM_ID = {v: k for k, v in PLATFORM_NAME.items()}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS ingest_batch(
  batch_id TEXT PRIMARY KEY, file_name TEXT NOT NULL, sha256 TEXT NOT NULL,
  schema TEXT NOT NULL, rows INTEGER NOT NULL, imported_utc TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS detection(
  rid INTEGER PRIMARY KEY,
  det_id TEXT NOT NULL UNIQUE,
  platform TEXT NOT NULL CHECK(platform IN ('Aqua','Terra','S-NPP','NOAA-20','NOAA-21')),
  product TEXT NOT NULL CHECK(product IN ('standard','nrt')),
  acq_utc TEXT NOT NULL, acq_date TEXT NOT NULL,
  daynight TEXT CHECK(daynight IN ('D','N')),
  lat REAL NOT NULL, lon REAL NOT NULL,
  cell_i INTEGER NOT NULL, cell_j INTEGER NOT NULL,
  frp REAL, confidence TEXT, type TEXT, version TEXT, region_id TEXT,
  batch_id TEXT NOT NULL REFERENCES ingest_batch(batch_id));
CREATE INDEX IF NOT EXISTS ix_det_date ON detection(acq_date, platform);
CREATE INDEX IF NOT EXISTS ix_det_cell ON detection(cell_i, cell_j, acq_date);

-- Provenance: every source row behind a detection (file + physical CSV line, header = 1).
CREATE TABLE IF NOT EXISTS detection_source(
  det_id TEXT NOT NULL REFERENCES detection(det_id), source TEXT NOT NULL, line INTEGER NOT NULL,
  PRIMARY KEY(det_id, source, line)) WITHOUT ROWID;

-- One row per window x region x UTC date x D/N x platform, empty rows included.
-- Empty row: n_detections/n_cells NULL (never 0), coverage_unknown.
CREATE TABLE IF NOT EXISTS observation_row(
  window_id TEXT NOT NULL, region_id TEXT NOT NULL, obs_date TEXT NOT NULL,
  daynight TEXT NOT NULL CHECK(daynight IN ('D','N')), platform TEXT NOT NULL,
  product TEXT NOT NULL CHECK(product IN ('standard','nrt')),
  n_detections INTEGER CHECK(n_detections IS NULL OR n_detections > 0),
  n_cells INTEGER CHECK(n_cells IS NULL OR n_cells > 0),
  coverage_status TEXT NOT NULL CHECK(coverage_status IN
    ('coverage_unknown','coverage_partial','coverage_full')),
  observation_state TEXT NOT NULL,
  availability_flags TEXT NOT NULL, availability_event_ids TEXT NOT NULL,
  partial_snapshot_source_refs TEXT NOT NULL, source_refs TEXT NOT NULL,
  record_versions TEXT NOT NULL,
  CHECK((n_detections IS NULL) = (n_cells IS NULL)),
  PRIMARY KEY(window_id, region_id, obs_date, daynight, platform)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS cell_day_agg(cell_i INT, cell_j INT, acq_date TEXT,
  platform TEXT, n INT, frp_sum REAL,
  PRIMARY KEY(cell_i, cell_j, acq_date, platform)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS source_event(event_id TEXT PRIMARY KEY, platform TEXT,
  starts_utc TEXT, ends_utc TEXT, kind TEXT, note TEXT);

CREATE TABLE IF NOT EXISTS anomaly_score(cell_i INT, cell_j INT, iso_week TEXT,
  model_version TEXT, expected REAL, p_upper REAL, observed INT,
  is_anomaly INT, source_sensitive INT,
  PRIMARY KEY(cell_i, cell_j, iso_week, model_version)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS ai_log(id INTEGER PRIMARY KEY, ts_utc TEXT, filter_digest TEXT,
  question TEXT, answer_json TEXT, mode TEXT, validator_result TEXT);
"""
RTREE = "CREATE VIRTUAL TABLE IF NOT EXISTS detection_rtree USING rtree(rid, min_lon, max_lon, min_lat, max_lat)"


def has_rtree(conn):
    """T2: probe R*Tree support with a temporary table; fall back to ix_det_cell if absent."""
    try:
        conn.execute("CREATE VIRTUAL TABLE temp._rtree_probe USING rtree(id, a, b)")
        conn.execute("DROP TABLE temp._rtree_probe")
        return True
    except sqlite3.OperationalError:
        return False


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    has_meta = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
    existing = meta(conn, "schema_version") if has_meta else None
    if existing not in (None, SCHEMA_VERSION):
        conn.close()
        raise RuntimeError(f"database schema {existing} != {SCHEMA_VERSION}; migration required")
    conn.executescript(SCHEMA)
    with conn:
        rtree = has_rtree(conn)
        if rtree:
            conn.execute(RTREE)
        conn.execute("INSERT OR REPLACE INTO meta VALUES('schema_version', ?)", (SCHEMA_VERSION,))
        conn.execute("INSERT OR REPLACE INTO meta VALUES('rtree', ?)", (str(int(rtree)),))
    return conn


def meta(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None
