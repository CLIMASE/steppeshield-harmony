"""Post-fire recovery ("После пожара") — rules of HARMONY_Degradation_Research.pdf, written from the method text.

Deficit of season y (May–September): D_y = median_t(NDVI_burn(t) - NDVI_control(t)) - B, d_y = -D_y, where B is
the mean burn-minus-control difference of the last 3 pre-fire seasons and the control series is the median over
control pixels. σ = spread (sample st. dev.) of the pre-fire seasonal differences; τ = max(0.1·d₁, 2σ).

Statuses (closed list): recovered, recovering, not_recovering, cover_change, insufficient, cropland.
Flags: reburned, possible_logging, source_sensitive. Status is set by these rules only; the forecast only fills
recovery_forecast. Pure standard library, no I/O.

Choices where the text is silent (DECISIONS.md, 2026-11-14):
- The fire-year season is neither pre- nor post-fire unless the fire is before 1 May; the first post-fire season is
  the first season that starts after the fire date.
- A season with fewer than MIN_COMPOSITES clean composites is dropped. Insufficient if < MIN_PRE pre-fire seasons
  remain, no post-fire season remains, or the control has < MIN_CONTROL pixels.
- recovering = d > τ and at least one of the last two season-to-season changes fell by more than σ;
  not_recovering = d > τ and the last two changes both fell by σ or less (needs 3 post-fire seasons). With too
  few post-fire seasons to apply either rule the status is insufficient with the reason given.
- possible_logging = d rises by more than τ between two post-fire seasons from the second season on.
"""
import json
import math
import statistics
from datetime import date, datetime, timezone

STATUSES = ("recovered", "recovering", "not_recovering", "cover_change", "insufficient", "cropland")
FLAGS = ("reburned", "possible_logging", "source_sensitive")
MIN_COMPOSITES, MIN_CONTROL, MIN_PRE, PRE_SEASONS = 6, 20, 2, 3
SEASON_MONTHS = range(5, 10)                 # May..September
FOREST, NONFOREST_AFTER = "forest", ("grassland", "shrubland")
DNBR_CLASSES = ((100, "unburned_or_regrowth"), (270, "low"), (440, "moderate_low"), (660, "moderate_high"))
# one-sided 90 % Student t quantiles by degrees of freedom (normal 1.2816 beyond 30)
T90 = {1: 3.078, 2: 1.886, 3: 1.638, 4: 1.533, 5: 1.476, 6: 1.440, 7: 1.415, 8: 1.397, 9: 1.383, 10: 1.372,
       12: 1.356, 15: 1.341, 20: 1.325, 25: 1.316, 30: 1.310}
LANDCOVER = {"forest", "grassland", "shrubland", "savanna", "cropland", "wetland", "barren", "urban", "water", "other"}


def t90(df):
    return T90.get(df) or (1.2816 if df > 30 else T90[max(k for k in T90 if k <= df)])


def severity_class(dnbr):
    """EFFIS / Key & Benson classes on dNBR x 1000: <100, 100–270, 270–440, 440–660, >=660."""
    if dnbr is None:
        return None
    for limit, name in DNBR_CLASSES:
        if dnbr < limit:
            return name
    return "high"


def season_diffs(composites):
    """composites: iterable of (date, burn_index, control_index, clean). -> {year: [burn - control, ...]} (clean only)."""
    out = {}
    for d, burn, ctrl, clean in composites:
        if clean and d.month in SEASON_MONTHS and burn is not None and ctrl is not None:
            out.setdefault(d.year, []).append(burn - ctrl)
    return out


def _forecast(d, tau):
    """d(t) = d1·exp(-k(t-1)), anchored at the observed d1: k by least squares through the origin on
    ln(d_t / d1) = -k (t - 1), t = 2..n. Seasons after the fire until d reaches τ: 1 + ln(d1/τ)/k.
    2 seasons: P50 only, marked rough. 3+ seasons: P10/P90 from the slope error with a Student t quantile; None when
    k <= 0 or the 90 % lower bound of k is not above zero."""
    if len(d) < 2 or d[0] <= 0 or tau <= 0:
        return None, "fewer than 2 post-fire seasons or no positive first-season deficit"
    pts = [(t - 1, math.log(v / d[0])) for t, v in enumerate(d, start=1) if t > 1 and v > 0]
    if not pts:
        return None, "deficit reached zero"
    sxx = sum(x * x for x, _ in pts)
    k = -sum(x * y for x, y in pts) / sxx
    if k <= 0:
        return None, "deficit does not decrease (k <= 0)"

    def seasons(kk):
        return round(1 + max(0.0, math.log(d[0] / tau)) / kk, 1)

    if len(pts) == 1:
        return {"p10": None, "p50": seasons(k), "p90": None, "k": round(k, 4), "rough": True,
                "method": "curve_2_seasons"}, None
    df = len(pts) - 1
    se = math.sqrt(sum((y + k * x) ** 2 for x, y in pts) / df / sxx)
    lo = k - t90(df) * se
    if lo <= 0:
        return None, "decrease of the deficit is not distinguishable from zero (slope within its error)"
    return {"p10": seasons(k + t90(df) * se), "p50": seasons(k), "p90": seasons(lo),
            "k": round(k, 4), "rough": False, "method": f"curve_{len(d)}_seasons"}, None


def assess(composites, fire_date, n_control, landcover_before=None, landcover_now=None, cropland=False,
           earlier_fires=0, reburn_dates=()):
    """One burn unit (pixel or burn area) for one sensor. Returns a dict; numbers are rounded for display only
    where noted. `reburn_dates`: later fires inside the series — the series is then recomputed from the latest."""
    flags = {f: False for f in FLAGS}
    reburns = sorted(x for x in reburn_dates if x > fire_date)
    if reburns:
        fire_date, earlier_fires, flags["reburned"] = reburns[-1], earlier_fires + len(reburns), True
    base = {"status": None, "reason": None, "flags": flags, "fire_date": fire_date.isoformat(),
            "fire_count": earlier_fires + 1, "n_control": n_control, "baseline": None, "sigma": None, "tau": None,
            "deficit": {}, "d_first": None, "d_last": None, "recovery_forecast": None, "forecast_reason": None}
    if cropland:
        return {**base, "status": "cropland", "reason": "MCD12Q1 class is cropland: agricultural burning, no land verdict"}
    first_post = fire_date.year + (1 if fire_date >= date(fire_date.year, 5, 1) else 0)
    diffs = season_diffs(composites)
    valid = {y: v for y, v in diffs.items() if len(v) >= MIN_COMPOSITES}
    last_pre = fire_date.year if fire_date.month > max(SEASON_MONTHS) else fire_date.year - 1   # Oct-Dec fire
    pre = sorted(y for y in valid if y <= last_pre)[-PRE_SEASONS:]
    post = sorted(y for y in valid if y >= first_post)
    dropped = sorted(y for y in diffs if y not in valid)
    if n_control < MIN_CONTROL:
        return {**base, "status": "insufficient", "reason": f"{n_control} control pixels < {MIN_CONTROL}"}
    if len(pre) < MIN_PRE:
        return {**base, "status": "insufficient",
                "reason": f"{len(pre)} pre-fire seasons with >= {MIN_COMPOSITES} clean composites < {MIN_PRE}"}
    if not post:
        return {**base, "status": "insufficient", "reason": "no post-fire season with enough clean composites"}
    med = {y: statistics.median(valid[y]) for y in pre + post}
    b = statistics.fmean(med[y] for y in pre)
    sigma = statistics.stdev([med[y] for y in pre])
    d = [-(med[y] - b) for y in post]
    tau = max(0.1 * d[0], 2 * sigma)
    res = {**base, "baseline": b, "sigma": sigma, "tau": tau, "deficit": dict(zip(post, d)),
           "d_first": d[0], "d_last": d[-1], "seasons_pre": pre, "seasons_post": post, "seasons_dropped": dropped}
    steps = [d[i - 1] - d[i] for i in range(1, len(d))]           # positive = deficit fell
    flags["possible_logging"] = any(-s > tau for s in steps[1:])  # sharp rise after the first post-fire year
    res["recovery_forecast"], res["forecast_reason"] = _forecast(d, tau)
    if landcover_before == FOREST and landcover_now in NONFOREST_AFTER:
        return {**res, "status": "cover_change", "reason": "forest before the fire, grass or shrub now",
                "recovery_forecast": None, "forecast_reason": "cover changed: no recovery term"}
    if d[-1] <= tau:
        return {**res, "status": "recovered", "reason": "deficit in the last season <= tau",
                "recovery_forecast": None, "forecast_reason": "already recovered"}
    if any(s > sigma for s in steps[-2:]):
        return {**res, "status": "recovering", "reason": "deficit > tau and fell by more than sigma in a season"}
    if len(steps) >= 2:
        return {**res, "status": "not_recovering",
                "reason": "deficit > tau and no fall by more than sigma two seasons in a row",
                "recovery_forecast": None, "forecast_reason": "deficit does not decrease"}
    return {**res, "status": "insufficient",
            "reason": f"{len(post)} post-fire season(s): too few to tell recovering from not recovering"}


def combine_sensors(results):
    """{sensor: assess() result}. Status of the first sensor (primary series); source_sensitive if statuses differ."""
    names = list(results)
    out = dict(results[names[0]])
    out["flags"] = dict(out["flags"], source_sensitive=len({r["status"] for r in results.values()}) > 1)
    out["sensor"] = names[0]
    out["by_sensor"] = {n: r["status"] for n, r in results.items()}
    return out


# ---- from the database (AppEEARS point samples) to stored results -----------------------------------------------
METHOD_VERSION = "recovery_rules_v1"
CLEAN_RELIABILITY = (0, 1)                   # MOD13/VNP13 pixel reliability: 0 good, 1 marginal; 2 snow, 3 cloud
# first present = primary series. MOD13Q1.061+HLS.2.0 = MODIS with the 2025 periods missing on Planetary Computer
# filled from calibrated HLS (scripts/fetch_gap2025_hls.py, docs/gap2025_plan.md); written only when calibration passed
PRIMARY_PRODUCTS = ("MOD13Q1.061+HLS.2.0", "MOD13Q1.061", "VNP13A1.002", "VJ113A1.002")


def _load(conn, burn_id, product, vi):
    """{date: [(point_id, value or None if not clean)]} in one query."""
    col = {"ndvi": "ndvi", "evi": "evi"}[vi]          # column name from a fixed map, never from input
    by_date = {}
    for r in conn.execute(f"SELECT point_id, obs_date, {col} AS v, reliability FROM recovery_obs "
                          "WHERE burn_id=? AND product=?", (burn_id, product)):
        ok = r["v"] is not None and r["reliability"] in CLEAN_RELIABILITY
        by_date.setdefault(r["obs_date"], []).append((r["point_id"], r["v"] if ok else None))
    return by_date


def _series(by_date, burn_ids, control_ids):
    """Per composite date: (date, median burn VI, median control VI, clean). A composite is clean when at least half
    of the burn points and half of the control points are clean; medians use clean points only."""
    out = []
    for d, vals in sorted(by_date.items()):
        b = [v for p, v in vals if p in burn_ids and v is not None]
        c = [v for p, v in vals if p in control_ids and v is not None]
        clean = len(b) * 2 >= len(burn_ids) and len(c) * 2 >= len(control_ids) and b and c
        out.append((date.fromisoformat(d), statistics.median(b) if b else None,
                    statistics.median(c) if c else None, bool(clean)))
    return out


def run(conn, burn_id, per_point=True):
    """Compute and store recovery_result for the burn area (unit 'area') and, optionally, each burn point.
    Cropland burn points are left out of the area series; the area is cropland if all burn points are.
    Later fires come from burn_area.reburn_dates (stored at import), so a re-run never loses them."""
    burn = conn.execute("SELECT * FROM burn_area WHERE burn_id=?", (burn_id,)).fetchone()
    fire = date.fromisoformat(burn["fire_date"])
    reburn_dates = [date.fromisoformat(x) for x in json.loads(burn["reburn_dates"] or "[]")]
    pts = conn.execute("SELECT * FROM recovery_point WHERE burn_id=?", (burn_id,)).fetchall()
    control = {p["point_id"] for p in pts if p["role"] == "control"}
    burned = [p for p in pts if p["role"] == "burn"]
    crop = {p["point_id"] for p in burned if p["landcover_before"] == "cropland"}
    area_ids = {p["point_id"] for p in burned} - crop
    lc_before = statistics.mode([p["landcover_before"] for p in burned]) if burned else None
    lc_now = statistics.mode([p["landcover_now"] for p in burned]) if burned else None
    products = [p for p in PRIMARY_PRODUCTS if conn.execute(
        "SELECT 1 FROM recovery_obs WHERE burn_id=? AND product=? LIMIT 1", (burn_id, p)).fetchone()]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    stored = []
    for vi in ("ndvi", "evi"):
        by_unit = {}
        for product in products:
            by_date = _load(conn, burn_id, product, vi)
            units = [("area", area_ids)] + ([(p["point_id"], {p["point_id"]}) for p in burned] if per_point else [])
            for unit, ids in units:
                if unit == "area" and not burned:
                    res = dict(assess([], fire, 0), status="insufficient", reason="no burn points")
                elif unit == "area" and not ids:
                    res = assess([], fire, len(control), cropland=True)
                else:
                    p = next((x for x in burned if x["point_id"] == unit), None)
                    res = assess(_series(by_date, ids, control), fire, len(control),
                                 landcover_before=p["landcover_before"] if p else lc_before,
                                 landcover_now=p["landcover_now"] if p else lc_now,
                                 cropland=unit in crop, reburn_dates=reburn_dates)
                by_unit.setdefault(unit, {})[product] = res
                stored.append((burn_id, unit, product, vi, res))
        combined = {u: combine_sensors(r) for u, r in by_unit.items() if len(r) > 1}   # area and each point
        for i, (b, u, prod, v, r) in enumerate(stored):
            if v == vi and u in combined:
                c = combined[u]
                stored[i] = (b, u, prod, v, dict(r, flags=dict(r["flags"], source_sensitive=c["flags"][
                    "source_sensitive"]), by_sensor=c["by_sensor"]))
    with conn:
        conn.execute("DELETE FROM recovery_result WHERE burn_id=?", (burn_id,))
        conn.executemany("INSERT INTO recovery_result VALUES(?,?,?,?,?,?,?,?,?,?)", [
            (b, u, prod, v, r["status"], r["reason"], json.dumps(r["flags"], sort_keys=True),
             json.dumps(r, ensure_ascii=False, default=str, sort_keys=True), METHOD_VERSION, now)
            for b, u, prod, v, r in stored])
    return len(stored)
