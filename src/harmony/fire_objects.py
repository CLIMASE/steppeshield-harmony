"""Fire objects (research task 4): detections of all satellites grouped by closeness in space and time.

A grouping, not a count of fires: one fire can split into several objects (a gap in passes, clouds, a fast front)
and two fires can merge into one. Never show the number of objects as "fires" or add objects or FRP up across
satellites as a fact. Detections on static heat source cells (harmony.static_mask.is_static) do not become objects
and do not link others: mark them on the map with is_static. Detections in cells next to a static cell are not
treated specially (no rule for that yet), so an object there may still be a plant or a flare.
"""
import math
from datetime import datetime, time, timedelta, timezone
from typing import NamedTuple

from . import static_mask, tools

LABEL = ("Очаги — группы детекций, близких в пространстве и времени, по всем спутникам вместе. Это группировка, "
         "а не число пожаров: один пожар может распасться на несколько очагов, два — слиться в один. Детекции на "
         "постоянных источниках тепла в очаги не входят.")
PIXEL_NOTE = "нет данных о размере пикселя: scan/track в базе не хранятся, площадь не считается"
# ponytail: fixed single-linkage thresholds; tune on burned-area truth (HLS) once it exists.
LINK_KM = 2.0                      # MODIS pixel 1 km at nadir + geolocation error; VIIRS pixel 375 m
LINK_TIME = timedelta(hours=24)    # links consecutive passes (day and night) even if one pass saw nothing
KM_PER_DEG = 111.32


class FireObject(NamedTuple):
    first_utc: datetime
    last_utc: datetime
    platforms: tuple            # sorted platform names that saw the object
    n_by_platform: dict         # {platform: detections}; not comparable across sensors (pixel sizes differ)
    frp_sum_by_platform: dict   # {platform: MW summed over its detections, or None if any of them has no FRP}
    frp_max_by_platform: dict   # {platform: largest single detection MW, or None if none has FRP}
    lat: float                  # mean of the detections
    lon: float
    may_be_cut: bool            # within LINK_TIME of the filter's date edge: it may go on outside the dates
    area_km2: None              # None until the DB stores scan/track (PIXEL_NOTE)
    area_note: str
    det_ids: tuple


def _utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def group(dets, link_km=LINK_KM, link_time=LINK_TIME):
    """Single-linkage groups of (det_id, platform, utc, lat, lon, frp): two detections are linked when they are at
    most link_km apart and at most link_time apart; groups are the connected components. Returns lists of indexes."""
    parent = list(range(len(dets)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    dlat = link_km / KM_PER_DEG
    dlon = link_km / (KM_PER_DEG * math.cos(math.radians(60)))   # bucket wide enough up to 60° N
    buckets = {}
    for k, d in enumerate(dets):
        buckets.setdefault((math.floor(d[3] / dlat), math.floor(d[4] / dlon)), []).append(k)
    # ponytail: all pairs inside 3x3 buckets, fine for a pilot window; sort by time per bucket for a year of data.
    for (bi, bj), members in buckets.items():
        near = [m for di in (-1, 0, 1) for dj in (-1, 0, 1) for m in buckets.get((bi + di, bj + dj), ())]
        for a in members:
            _, _, ta, la, oa = dets[a][:5]
            for b in near:
                if b <= a:
                    continue
                _, _, tb, lb, ob = dets[b][:5]
                if abs(ta - tb) > link_time:
                    continue
                dx = (ob - oa) * KM_PER_DEG * math.cos(math.radians((la + lb) / 2))
                if math.hypot(dx, (lb - la) * KM_PER_DEG) <= link_km:
                    parent[find(a)] = find(b)
    comps = {}
    for k in range(len(dets)):
        comps.setdefault(find(k), []).append(k)
    return list(comps.values())


def fire_objects(conn, fs):
    """Fire objects of the non-static detections passing the FilterState (as query_detections), by first time."""
    where, params = tools._where(fs, *tools._clamp(fs), "acq_date", "region_id")
    if fs.bbox is not None:
        where += " AND lon >= ? AND lon < ? AND lat >= ? AND lat < ?"
        params += [fs.bbox[0], fs.bbox[2], fs.bbox[1], fs.bbox[3]]
    dets = [(r[0], r[1], _utc(r[2]), r[3], r[4], r[5]) for r in conn.execute(
        f"SELECT det_id, platform, acq_utc, lat, lon, frp FROM detection WHERE {where} ORDER BY acq_utc, det_id",
        params) if not static_mask.is_static(r[3], r[4])]
    start = datetime.combine(fs.date_from, time(), timezone.utc)
    end = datetime.combine(fs.date_to, time(), timezone.utc)
    out = []
    for comp in group(dets):
        ds = [dets[k] for k in comp]
        n_by, frps = {}, {}
        for _, p, _, _, _, frp in ds:
            n_by[p] = n_by.get(p, 0) + 1
            frps.setdefault(p, []).append(frp)
        first, last = min(d[2] for d in ds), max(d[2] for d in ds)
        out.append(FireObject(
            first, last, tuple(sorted(n_by)), n_by,
            {p: None if None in v else round(sum(v), 2) for p, v in frps.items()},
            {p: max((x for x in v if x is not None), default=None) for p, v in frps.items()},
            round(sum(d[3] for d in ds) / len(ds), 5), round(sum(d[4] for d in ds) / len(ds), 5),
            first - start < LINK_TIME or end - last <= LINK_TIME, None, PIXEL_NOTE,
            tuple(sorted(d[0] for d in ds))))
    return sorted(out, key=lambda o: (o.first_utc, o.det_ids))
