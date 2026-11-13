"""SQLite storage (spec T2, observation_row adapted to the pilot contract — see DECISIONS.md)."""
import sqlite3

SCHEMA_VERSION = "3"   # 2: anomaly_score per platform x D/N (ML layer); 3: post-fire recovery tables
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

-- Experimental ML layer (data/ml/layer_v1.json). Rows only for positive cell-weeks; absent = unknown, never 0.
-- is_anomaly stays 0 until coverage masks exist (DECISIONS 2026-11-14); source_sensitive NULL = not comparable.
CREATE TABLE IF NOT EXISTS anomaly_score(cell_i INT NOT NULL, cell_j INT NOT NULL, iso_week TEXT NOT NULL,
  platform TEXT NOT NULL, daynight TEXT NOT NULL CHECK(daynight IN ('D','N')), model_version TEXT NOT NULL,
  expected REAL NOT NULL, p_lower REAL NOT NULL, p_upper REAL NOT NULL, observed INT NOT NULL CHECK(observed > 0),
  above_norm INT NOT NULL, is_anomaly INT NOT NULL CHECK(is_anomaly = 0), source_sensitive INT,
  in_training INT NOT NULL,
  PRIMARY KEY(cell_i, cell_j, iso_week, platform, daynight, model_version)) WITHOUT ROWID;

-- Post-fire recovery ("После пожара"). Observations are AppEEARS point samples; an absent composite is unknown.
CREATE TABLE IF NOT EXISTS burn_area(burn_id TEXT PRIMARY KEY, name TEXT NOT NULL, fire_date TEXT NOT NULL,
  area_ha REAL, reference_area_ha REAL, source TEXT NOT NULL, note TEXT, reburn_dates TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS recovery_point(burn_id TEXT NOT NULL REFERENCES burn_area(burn_id), point_id TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('burn','control')), lat REAL NOT NULL, lon REAL NOT NULL,
  landcover_before TEXT, landcover_now TEXT, PRIMARY KEY(burn_id, point_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS recovery_obs(burn_id TEXT NOT NULL, point_id TEXT NOT NULL, product TEXT NOT NULL,
  obs_date TEXT NOT NULL, ndvi REAL, evi REAL, reliability INTEGER,
  PRIMARY KEY(burn_id, point_id, product, obs_date),
  FOREIGN KEY(burn_id, point_id) REFERENCES recovery_point(burn_id, point_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS recovery_source(burn_id TEXT NOT NULL, file_name TEXT NOT NULL, sha256 TEXT NOT NULL,
  rows INTEGER NOT NULL, imported_utc TEXT NOT NULL, PRIMARY KEY(burn_id, sha256)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS recovery_result(burn_id TEXT NOT NULL, unit TEXT NOT NULL, product TEXT NOT NULL,
  vi TEXT NOT NULL CHECK(vi IN ('ndvi','evi')),
  status TEXT NOT NULL CHECK(status IN ('recovered','recovering','not_recovering','cover_change','insufficient',
    'cropland')),
  reason TEXT NOT NULL, flags TEXT NOT NULL, result_json TEXT NOT NULL, method_version TEXT NOT NULL,
  computed_utc TEXT NOT NULL, PRIMARY KEY(burn_id, unit, product, vi)) WITHOUT ROWID;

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
    if existing == "1":   # v1 -> v2: anomaly_score was never written in v1, so it is rebuilt empty
        with conn:
            conn.execute("DROP TABLE IF EXISTS anomaly_score")
    elif existing not in (None, "2", SCHEMA_VERSION):   # v2 -> v3 only adds tables (CREATE IF NOT EXISTS below)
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
