"""In-window data refresh ("Обновить данные"): FIRMS area API -> SQLite.

Flow: plan requests -> fetch every CSV (worker thread, cancellable) -> validate all records -> back up the DB ->
write everything in one transaction (main thread). Nothing is written if a fetch fails, a record is invalid or
the user cancels. Idempotent: a detection already in the DB (same det_id) is skipped and counted as a duplicate.
Provenance: every new detection keeps its source label (FIRMS source, area, dates) and CSV line; the batch keeps
the response sha256 and the fetch time (UTC). The MAP_KEY is read from keyring and never logged or stored.

Dates inside the pilot windows are frozen (pilot contract, oracle reconciliation): records there are skipped.
New calendar rows go to window_id "refresh_v1"; an empty row is NULL + coverage_unknown, never 0.
"""
import csv
import functools
import hashlib
import io
import json
import sqlite3
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .db import PLATFORM_NAME
from .ingest import EXCLUDED_SAT, REQUIRED_COLUMNS, SAT, _record_error, det_id, grid_cell

WINDOW_ID = "refresh_v1"
SOURCES = {"nrt": {"aqua": "MODIS_NRT", "snpp": "VIIRS_SNPP_NRT", "noaa20": "VIIRS_NOAA20_NRT"},
           "standard": {"aqua": "MODIS_SP", "snpp": "VIIRS_SNPP_SP", "noaa20": "VIIRS_NOAA20_SP"}}
API = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{source}/{bbox}/{days}/{start}"
CHUNK_DAYS = 5          # FIRMS area API: day range 1..5 per request
MAX_DAYS = 31
NO_KEY_TEXT = ("Ключ FIRMS (MAP_KEY) не найден в хранилище Windows.\n\n"
               "Как добавить: Панель управления → Диспетчер учётных данных → Учётные данные Windows → "
               "«Добавить общие учётные данные»: адрес firms_map_key@harmony, имя пользователя firms_map_key, "
               "пароль — ваш ключ с сайта firms.modaps.eosdis.nasa.gov/api/map_key.\n"
               "Или в командной строке: python -m harmony.keys set firms\n\n"
               "Ключ хранится только у вас; программа его не показывает и не записывает в файлы.")


class RefreshError(Exception):
    """Message is Russian and never contains the key."""


class Cancelled(RefreshError):
    pass


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Request:
    platform: str           # contract id: aqua / snpp / noaa20
    source: str             # FIRMS source name
    area: str
    bbox: tuple             # west, south, east, north
    start: date
    days: int

    @property
    def label(self):        # provenance label: no key, no URL
        return f"firms_api:{self.source}:{self.area}:{self.start.isoformat()}+{self.days}d"

    def url(self, key):
        return API.format(key=key, source=self.source, bbox=",".join(f"{v:g}" for v in self.bbox),
                          days=self.days, start=self.start.isoformat())

    def dates(self):
        return [(self.start + timedelta(days=k)).isoformat() for k in range(self.days)]


@dataclass
class Parsed:
    product: str
    dets: dict = field(default_factory=dict)        # det_id -> record dict
    keys: dict = field(default_factory=dict)        # (area, date, dn, platform) -> {"sources": set, "versions": set}
    batches: list = field(default_factory=list)     # (batch_id, label, sha256, rows, fetched_utc)
    frozen: int = 0                                  # records on pilot dates, skipped
    excluded: dict = field(default_factory=dict)    # Terra etc.
    fetched_utc: str = ""


@dataclass(frozen=True)
class Summary:
    added: int
    duplicates: int
    frozen: int
    rows_new: int
    rows_updated: int
    rows_skipped: int       # keys already covered by a pilot row
    backup: str | None

    def text(self):
        lines = [f"Новых обнаружений добавлено: {self.added}",
                 f"Повторы пропущены (уже были в базе): {self.duplicates}",
                 f"Строк календаря: новых {self.rows_new}, обновлено {self.rows_updated}"]
        if self.frozen:
            lines.append(f"Записи на датах окон пилота не меняются (пропущено): {self.frozen}")
        if self.backup:
            lines.append(f"Резервная копия базы: {self.backup}")
        return "\n".join(lines)


def frozen_dates(contract):
    out = set()
    for w in contract["windows"]:
        d, end = date.fromisoformat(w["start_inclusive"]), date.fromisoformat(w["end_exclusive"])
        while d < end:
            out.add(d.isoformat())
            d += timedelta(days=1)
    return out


def plan(contract, date_from, date_to, product, areas):
    """date_to exclusive (UTC). One request per platform x area x chunk of <= 5 days."""
    n = (date_to - date_from).days
    if not 1 <= n <= MAX_DAYS:
        raise RefreshError(f"Период должен быть от 1 до {MAX_DAYS} дней, выбрано {n}")
    reqs = []
    for area in areas:
        bbox = tuple(contract["geography"]["areas"][area])
        for k in range(0, n, CHUNK_DAYS):
            start = date_from + timedelta(days=k)
            for p, src in SOURCES[product].items():
                reqs.append(Request(p, src, area, bbox, start, min(CHUNK_DAYS, n - k)))
    return reqs


def http_fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "steppeshield-harmony/1.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read()


def fetch_all(key, requests, fetch=http_fetch, cancelled=lambda: False, log=lambda s: None,
              progress=lambda i, n: None):
    """[(request, bytes)]; raises Cancelled or RefreshError (key masked in every message)."""
    out = []
    for i, req in enumerate(requests):
        if cancelled():
            raise Cancelled("Отменено пользователем; база не изменена")
        try:
            data = fetch(req.url(key))
        except Exception as e:  # network / HTTP: whole run fails, nothing written
            msg = str(e).replace(key, "***") if key else str(e)
            raise RefreshError(f"Ошибка сети на запросе {req.label}: {type(e).__name__}: {msg}") from None
        if not data.startswith(b"latitude"):
            head = data[:80].decode("utf-8", "replace").strip().replace(key, "***")
            raise RefreshError(f"FIRMS не вернул CSV на запросе {req.label} (ключ не принят или превышен "
                               f"лимит запросов): {head!r}")
        out.append((req, data))
        log(f"{req.label}: {max(len(data.splitlines()) - 1, 0)} записей")
        progress(i + 1, len(requests))
    if cancelled():
        raise Cancelled("Отменено пользователем; база не изменена")
    return out


def parse(contract, fetched, product, date_to=None, fetched_utc=None):
    """Validate every record first (the pilot ingest rules); any invalid record fails the whole run."""
    grid, frozen = contract["grid"], frozen_dates(contract)
    res, errors = Parsed(product, fetched_utc=fetched_utc or now_utc()), []
    for req, data in fetched:
        span = set(req.dates())
        reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
        header = reader.fieldnames or []
        if REQUIRED_COLUMNS - set(header):
            errors.append(f"{req.label}: нет столбцов {sorted(REQUIRED_COLUMNS - set(header))}")
            continue
        versions, n = set(), 0
        for rec in reader:
            n += 1
            if None in rec or None in rec.values():
                errors.append(f"{req.label}:{reader.line_num}: неверное число полей")
                continue
            sat = rec["satellite"]
            p = SAT.get(sat)
            if sat in EXCLUDED_SAT:
                res.excluded[sat] = res.excluded.get(sat, 0) + 1
                continue
            if p != req.platform:
                errors.append(f"{req.label}:{reader.line_num}: неожиданный спутник {sat!r}")
                continue
            err = _record_error(rec, p)
            if err:
                errors.append(f"{req.label}:{reader.line_num}: {err}")
                continue
            d = rec["acq_date"]
            lat, lon = float(rec["latitude"]), float(rec["longitude"])
            west, south, east, north = req.bbox
            if d not in span or not (west <= lon < east and south <= lat < north):   # half-open, as the pilot
                continue
            if d in frozen:
                res.frozen += 1
                continue
            versions.add(rec["version"])
            hhmm = rec["acq_time"].zfill(4)
            i = det_id(p, d, hhmm, rec["daynight"], lat, lon)
            rec_d = res.dets.setdefault(i, {
                "platform": PLATFORM_NAME[p], "product": product, "acq_utc": f"{d}T{hhmm[:2]}:{hhmm[2:]}:00Z",
                "acq_date": d, "daynight": rec["daynight"], "lat": lat, "lon": lon, "cell": grid_cell(grid, lat, lon),
                "frp": float(rec["frp"]) if rec["frp"] else None, "confidence": rec["confidence"],
                "type": rec.get("type"), "version": rec["version"], "region_id": req.area,
                "batch_id": None, "sources": []})
            rec_d["sources"].append((req.label, reader.line_num))
            if rec_d["batch_id"] is None:
                rec_d["batch_id"] = _batch_id(req, data)
        res.batches.append((_batch_id(req, data), req.label, hashlib.sha256(data).hexdigest(), n, res.fetched_utc))
        for d in span - frozen:          # rows only for fetched days up to today: a future day is not "unknown"
            if (date_to is None or d < date_to.isoformat()) and d <= res.fetched_utc[:10]:
                for dn in ("D", "N"):
                    k = res.keys.setdefault((req.area, d, dn, req.platform), {"sources": set(), "versions": set()})
                    k["sources"].add(req.label)
                    k["versions"] |= versions
    if errors:
        raise RefreshError(f"Данные FIRMS не прошли проверку ({len(errors)} ошибок), база не изменена. "
                           f"Первая: {errors[0]}")
    return res


def _batch_id(req, data):
    return hashlib.sha256(req.label.encode() + b"\0" + data).hexdigest()[:16]


def backup(db_path):
    """Copy of the DB next to it before any write; None for an in-memory DB."""
    if not db_path or str(db_path) == ":memory:" or not Path(db_path).is_file():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = Path(db_path).with_name(f"{Path(db_path).name}.before-refresh-{stamp}.sqlite")
    src, dst = sqlite3.connect(db_path), sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


def apply(conn, parsed, backup_path=None):
    """One transaction. Pilot rows are never touched; refresh rows are recomputed from the detection table."""
    added = dups = rows_new = rows_upd = rows_skip = 0
    rtree = conn.execute("SELECT value FROM meta WHERE key='rtree'").fetchone()
    rtree = rtree is not None and rtree[0] == "1"
    events = [(e["event_id"], e["platform"], e["starts_utc"][:10]) for e in
              conn.execute("SELECT event_id, platform, starts_utc FROM source_event WHERE kind='delivery_stop'")]
    today = parsed.fetched_utc[:10]
    with conn:
        conn.executemany("INSERT OR IGNORE INTO ingest_batch VALUES(?,?,?,?,?,?)",
                         [(b, label, sha, "firms_area_api_csv", n, ts) for b, label, sha, n, ts in parsed.batches])
        for i, d in parsed.dets.items():
            cur = conn.execute(
                "INSERT INTO detection(det_id,platform,product,acq_utc,acq_date,daynight,lat,lon,"
                "cell_i,cell_j,frp,confidence,type,version,region_id,batch_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(det_id) DO NOTHING",      # only a same-id duplicate is skipped; CHECK failures raise
                (i, d["platform"], d["product"], d["acq_utc"], d["acq_date"], d["daynight"], d["lat"], d["lon"],
                 d["cell"][0], d["cell"][1], d["frp"], d["confidence"], d["type"], d["version"], d["region_id"],
                 d["batch_id"]))
            if cur.rowcount == 0:       # already in the DB: keep its original provenance untouched
                dups += 1
                continue
            added += 1
            conn.executemany("INSERT INTO detection_source VALUES(?,?,?)", [(i, s, ln) for s, ln in d["sources"]])
            if rtree:
                conn.execute("INSERT INTO detection_rtree VALUES(?,?,?,?,?)",
                             (cur.lastrowid, d["lon"], d["lon"], d["lat"], d["lat"]))
        for (area, day, dn, p), info in sorted(parsed.keys.items()):
            plat = PLATFORM_NAME[p]
            have = conn.execute("SELECT window_id, product FROM observation_row WHERE region_id=? AND obs_date=? "
                                "AND daynight=? AND platform=?", (area, day, dn, plat)).fetchall()
            if any(r[0] != WINDOW_ID for r in have):
                rows_skip += 1
                continue
            # ponytail: one product per refresh row; a later run with the other product keeps the first row's product
            product = have[0][1] if have else parsed.product
            n, cells = conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT cell_i || ',' || cell_j) FROM detection WHERE region_id=? AND "
                "acq_date=? AND daynight=? AND platform=? AND product=?", (area, day, dn, plat, product)).fetchone()
            flags = ["positive_records_present" if n else "positive_records_absent_in_snapshot"]
            ev_ids = []
            for ev_id, ev_plat, stop_day in events:
                if ev_plat == plat and day >= stop_day:
                    flags.append("delivery_stop_during_date" if day == stop_day else "delivery_stop_before_date")
                    ev_ids.append(ev_id)
            srcs = sorted(info["sources"])
            conn.execute("INSERT OR REPLACE INTO observation_row VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                WINDOW_ID, area, day, dn, plat, product, n or None, cells or None, "coverage_unknown",
                "positive_detection_present" if n else "positive_record_absent_observation_unknown",
                json.dumps(flags), json.dumps(ev_ids), json.dumps(srcs if day >= today else []),  # today: partial
                json.dumps(srcs), json.dumps(sorted(info["versions"]))))
            rows_upd += bool(have)
            rows_new += not have
        conn.execute("INSERT OR REPLACE INTO meta VALUES('last_refresh_utc', ?)", (parsed.fetched_utc,))
    return Summary(added, dups, parsed.frozen, rows_new, rows_upd, rows_skip, backup_path)


def period(conn):
    """(first, last_exclusive) dates of the refreshed calendar rows, or None."""
    a, b = conn.execute("SELECT MIN(obs_date), MAX(obs_date) FROM observation_row WHERE window_id=?",
                        (WINDOW_ID,)).fetchone()
    return None if a is None else (date.fromisoformat(a), date.fromisoformat(b) + timedelta(days=1))


def run(conn, db_path, contract, date_from, date_to, product, areas, key, fetch=http_fetch, **kw):
    """Headless path (tests, scripts): fetch, parse, back up, apply."""
    fetched = fetch_all(key, plan(contract, date_from, date_to, product, areas), fetch, **kw)
    parsed = parse(contract, fetched, product, date_to)
    return apply(conn, parsed, backup(db_path))


# ---- dialog -----------------------------------------------------------------------------------------------------
@functools.cache
def _qt():
    from PySide6.QtCore import QDate, QThread, Signal
    from PySide6.QtWidgets import (QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                                   QPlainTextEdit, QProgressBar, QVBoxLayout)

    class Worker(QThread):
        log = Signal(str)
        progress = Signal(int, int)
        done = Signal(object)        # (Parsed, backup path)
        failed = Signal(str)

        def __init__(self, contract, reqs, product, date_to, key, db_path, fetch):
            super().__init__()
            self.args = (contract, reqs, product, date_to, key, db_path, fetch)
            self.cancel = False

        def run(self):
            contract, reqs, product, date_to, key, db_path, fetch = self.args
            try:
                fetched = fetch_all(key, reqs, fetch, lambda: self.cancel, self.log.emit, self.progress.emit)
                parsed = parse(contract, fetched, product, date_to)
                if self.cancel:
                    raise Cancelled("Отменено пользователем; база не изменена")
                self.log.emit("Резервная копия базы…")
                self.done.emit((parsed, backup(db_path)))
            except RefreshError as e:
                self.failed.emit(str(e))
            except Exception as e:  # never crash the window from a worker
                self.failed.emit(f"Ошибка: {type(e).__name__}: {e}".replace(key, "***"))

    class RefreshDialog(QDialog):
        applied = Signal(object)     # Summary, after the DB was written

        def __init__(self, conn, db_path, contract, parent=None, fetch=None, get_key=None, today=None):
            super().__init__(parent)
            self.conn, self.db_path, self.contract, self.fetch = conn, db_path, contract, fetch or http_fetch
            self.get_key = get_key or _keyring_key
            self.worker, self.summary = None, None
            self.setWindowTitle("Обновить данные")
            self.setMinimumWidth(560)
            today = today or datetime.now(timezone.utc).date()
            self.date_from, self.date_to = QDateEdit(), QDateEdit()
            for w, d in ((self.date_from, today - timedelta(days=4)), (self.date_to, today)):
                w.setCalendarPopup(True)
                w.setDisplayFormat("dd.MM.yyyy")
                w.setDate(QDate(d.year, d.month, d.day))
                w.setMaximumDate(QDate(today.year, today.month, today.day))
                w.dateChanged.connect(self._describe)
            self.product = QComboBox()
            self.product.addItem("Оперативные (NRT, последние ~2 месяца)", "nrt")
            self.product.addItem("Архив NASA (стандартный, с задержкой ~2–3 месяца)", "standard")
            self.product.currentIndexChanged.connect(self._describe)
            self.region = QComboBox()
            for text, keys in (("Обе области", ("east", "north")), ("Восток", ("east",)), ("Север", ("north",))):
                self.region.addItem(text, keys)
            self.region.currentIndexChanged.connect(self._describe)
            form = QFormLayout()
            form.addRow("С (UTC)", self.date_from)
            form.addRow("По (UTC, включительно)", self.date_to)
            form.addRow("Данные", self.product)
            form.addRow("Область", self.region)
            self.what = QLabel()
            self.what.setWordWrap(True)
            self.bar = QProgressBar()
            self.bar.setValue(0)
            self.log = QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setMinimumHeight(140)
            self.buttons = QDialogButtonBox()
            self.start_btn = self.buttons.addButton("Загрузить", QDialogButtonBox.AcceptRole)
            self.cancel_btn = self.buttons.addButton("Закрыть", QDialogButtonBox.RejectRole)
            self.start_btn.clicked.connect(self.start)
            self.cancel_btn.clicked.connect(self.cancel)
            lay = QVBoxLayout(self)
            lay.addLayout(form)
            lay.addWidget(self.what)
            lay.addWidget(self.bar)
            lay.addWidget(self.log, 1)
            lay.addWidget(self.buttons)
            self._describe()

        def _choice(self):
            d0, d1 = self.date_from.date().toPython(), self.date_to.date().toPython() + timedelta(days=1)
            return d0, d1, self.product.currentData(), list(self.region.currentData())

        def _describe(self):
            d0, d1, product, areas = self._choice()
            try:
                n = len(plan(self.contract, d0, d1, product, areas))
            except RefreshError as e:
                self.what.setText(str(e))
                self.start_btn.setEnabled(False)
                return
            self.start_btn.setEnabled(self.worker is None)
            self.what.setText(
                f"Будет загружено из NASA FIRMS (ключ MAP_KEY из хранилища Windows): "
                f"{', '.join(f'{PLATFORM_NAME[p]} — {s}' for p, s in SOURCES[product].items())}; "
                f"запросов: {n}. Даты окон пилота не меняются. Перед записью делается резервная копия базы; "
                f"при ошибке или отмене база остаётся прежней.")

        def say(self, text):
            self.log.appendPlainText(text)

        def start(self):
            key = self.get_key()
            if not key:
                self.say(NO_KEY_TEXT)
                return
            d0, d1, product, areas = self._choice()
            reqs = plan(self.contract, d0, d1, product, areas)
            self.bar.setRange(0, len(reqs))
            self.bar.setValue(0)
            self.start_btn.setEnabled(False)
            self.cancel_btn.setText("Отмена")
            self.say(f"Загрузка {d0.isoformat()} … {(d1 - timedelta(days=1)).isoformat()} UTC, запросов {len(reqs)}")
            self.worker = Worker(self.contract, reqs, product, d1, key, self.db_path, self.fetch)
            self.worker.log.connect(self.say)
            self.worker.progress.connect(lambda i, n: self.bar.setValue(i))
            self.worker.done.connect(self._fetched)
            self.worker.failed.connect(self._failed)
            self.worker.start()

        def cancel(self):
            if self.worker is not None and self.worker.isRunning():
                self.worker.cancel = True
                self.say("Отмена…")
                self.cancel_btn.setEnabled(False)
            else:
                self.reject()

        def _finish(self):
            self.worker.wait()
            self.worker = None
            self.cancel_btn.setText("Закрыть")
            self.cancel_btn.setEnabled(True)
            self._describe()

        def _fetched(self, payload):
            parsed, backup_path = payload
            try:
                self.summary = apply(self.conn, parsed, backup_path)
            except sqlite3.Error as e:   # the transaction rolled back
                self._failed(f"Запись в базу не удалась, изменения отменены: {e}")
                return
            self.say("Готово.\n" + self.summary.text())
            self._finish()
            self.applied.emit(self.summary)

        def _failed(self, text):
            self.say(text)
            self._finish()

        def closeEvent(self, e):
            if self.worker is not None and self.worker.isRunning():
                self.cancel()
                e.ignore()
            else:
                super().closeEvent(e)

        def reject(self):
            if self.worker is not None and self.worker.isRunning():
                self.cancel()
            else:
                super().reject()

    return RefreshDialog


def _keyring_key():
    from .keys import get_firms_key
    try:
        return get_firms_key()
    except Exception:   # no keyring backend / locked store: same message as "no key"
        return None


def RefreshDialog(*args, **kwargs):
    return _qt()(*args, **kwargs)
