"""Synthetic burns with statuses known in advance, for D6 and demos of the post-fire layer. NOT real data:
ids synthetic_*, names «Тестовая гарь …», source "synthetic". Built through the real import and rules code."""
import csv
import math
import random
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import ingest, recovery  # noqa: E402

FIRE = "2023-06-08"
DROUGHT = {2021: -0.08, 2025: -0.06}


def _curve(d1, k):
    return {2024 + t: d1 * math.exp(-k * t) for t in range(3)}


SPECS = {   # burn_id: (deficit by season, landcover before/now, cropland, cloudy years, reburn dates, expected status)
    "synthetic_recovering": (_curve(0.2, 0.35), ("grassland", "grassland"), False, (), [], "recovering"),
    "synthetic_stuck": ({2024: 0.15, 2025: 0.16, 2026: 0.17}, ("grassland", "grassland"), False, (), [],
                        "not_recovering"),
    "synthetic_recovered": ({2023: 0.1, 2024: 0.08, 2025: 0.0, 2026: 0.0}, ("grassland", "grassland"), False, (), [],
                            "recovered"),
    "synthetic_cloudy": (_curve(0.2, 0.3), ("grassland", "grassland"), False, (2024, 2025, 2026), [], "insufficient"),
    "synthetic_cropland": ({2024: 0.1}, ("cropland", "cropland"), True, (), [], "cropland"),
    "synthetic_forest_grass": ({2024: 0.05, 2025: 0.0, 2026: 0.0}, ("forest", "grassland"), False, (), [],
                               "cover_change"),
    "synthetic_logging": ({2024: 0.15, 2025: 0.04, 2026: 0.25}, ("grassland", "grassland"), False, (), [],  # flag
                          "recovering"),
}


def _series(deficit, seed, cloudy):
    rnd = random.Random(seed)
    out, d = [], date(2018, 1, 1)
    while d.year <= 2026:
        green = 0.25 + 0.35 * max(0.0, math.sin(math.pi * (d.timetuple().tm_yday - 90) / 200))
        ctrl = green + DROUGHT.get(d.year, 0.0) + rnd.gauss(0, 0.003)
        burn = ctrl - 0.02 - deficit.get(d.year, 0.0) + rnd.gauss(0, 0.003)
        clean = d.year not in cloudy or d.month not in (6, 7, 8)
        out.append((d, burn, ctrl, clean))
        d += timedelta(days=16)
    return out


def build(conn):
    """Import every synthetic burn and run the rules; asserts each gets its expected status."""
    for n, (bid, (deficit, (lc0, lc1), crop, cloudy, reburns, expected)) in enumerate(SPECS.items()):
        with tempfile.TemporaryDirectory() as d:
            pts, res = Path(d) / "points.csv", Path(d) / f"{bid}-MOD13Q1-061-results.csv"
            with open(pts, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["point_id", "role", "lat", "lon", "landcover_before", "landcover_now"])
                for i in range(6):
                    w.writerow([f"b{i}", "burn", 50.5 + n / 100, 80.6 + i / 100, lc0, lc1])
                for i in range(24):
                    w.writerow([f"c{i}", "control", 50.55 + n / 100, 80.6 + i / 100, lc0, lc0])
            with open(res, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["ID", "Category", "Latitude", "Longitude", "Date", "MOD13Q1_061__250m_16_days_NDVI",
                            "MOD13Q1_061__250m_16_days_EVI", "MOD13Q1_061__250m_16_days_pixel_reliability"])
                for i in range(30):
                    pid, role = (f"b{i}", "burn") if i < 6 else (f"c{i - 6}", "control")
                    for day, burn, ctrl, clean in _series(deficit, 1000 * n + i, cloudy):
                        v = burn if role == "burn" else ctrl
                        w.writerow([pid, role, 50.5, 80.6, day.isoformat(), round(v, 4), round(v * 0.6, 4),
                                    0 if clean else 3])
            ingest.ingest_recovery(conn, {"burn_id": bid, "name": "Тестовая гарь " + bid.split("_", 1)[1].replace("_", " "),
                                          "fire_date": FIRE, "source": "synthetic (D6 test fixture, not real data)",
                                          "reburn_dates": reburns}, pts, [res])
        recovery.run(conn, bid, per_point=False)
        got = conn.execute("SELECT status FROM recovery_result WHERE burn_id=? AND unit='area' AND vi=?",
                           (bid, "evi" if lc0 == "forest" else "ndvi")).fetchone()[0]
        assert got == expected, (bid, got, expected)
    return list(SPECS)


if __name__ == "__main__":
    from harmony import db
    c = db.connect(":memory:")
    print(build(c))
