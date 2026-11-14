"""Download the data of ml/veg/PREREG_VEG.md for the selected points. Resumable.

  python -X utf8 ml/veg/fetch_veg.py <work_dir> weather    # NASA POWER daily (MERRA-2), one file per 0.5-degree cell
  python -X utf8 ml/veg/fetch_veg.py <work_dir> ndvi       # one AppEEARS point task: MOD13Q1 NDVI + reliability, MCD12Q1

<work_dir>/points.csv comes from select_fires.py. The AppEEARS token is the one of scripts/appeears_login.py.
"""
import csv
import importlib.util
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
START, END = date(2015, 1, 1), date(2026, 10, 31)
POWER = "https://power.larc.nasa.gov/api/temporal/daily/point"
PARAMS = "T2M,PRECTOTCORR,RH2M"            # mean temperature, precipitation (mm/day), relative humidity at 2 m


def points(work):
    with open(work / "points.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def era_cell(lat, lon):
    """Centre of the 0.5-degree weather cell: many fire points share one weather series."""
    return round(round(lat * 2) / 2, 2), round(round(lon * 2) / 2, 2)


def weather(work):
    out = work / "weather"
    out.mkdir(exist_ok=True)
    cells = sorted({era_cell(float(p["lat"]), float(p["lon"])) for p in points(work)})
    print(f"{len(cells)} weather cells", flush=True)
    for n, (lat, lon) in enumerate(cells):
        path = out / f"{lat}_{lon}.json"
        if path.exists():
            continue
        url = POWER + "?" + urllib.parse.urlencode({
            "parameters": PARAMS, "community": "AG", "latitude": lat, "longitude": lon,
            "start": START.strftime("%Y%m%d"), "end": END.strftime("%Y%m%d"), "format": "JSON"})
        for attempt in range(240):               # about 2 hours of retries: the network here drops often
            try:
                with urllib.request.urlopen(url, timeout=120) as r:
                    data = json.loads(r.read())
                if set(PARAMS.split(",")) - set(data.get("properties", {}).get("parameter", {})):
                    raise ValueError(str(data)[:200])
                tmp = path.with_suffix(".part")
                tmp.write_text(json.dumps(data), encoding="utf-8")
                tmp.replace(path)
                break
            except urllib.error.HTTPError as e:
                print(f"{lat},{lon}: HTTP {e.code}; wait 65s", flush=True)
                time.sleep(65)
            except (OSError, ValueError) as e:
                print(f"{lat},{lon}: {e}; retry", flush=True)
                time.sleep(30)
        else:
            sys.exit(f"weather: no answer for {lat},{lon}")
        print(f"weather {n + 1}/{len(cells)}", flush=True)
        time.sleep(1.5)
    print("weather: done", flush=True)


def ndvi(work):
    import keyring
    spec = importlib.util.spec_from_file_location("fetch_recovery", REPO / "scripts/fetch_recovery.py")
    fr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fr)
    fr.BURN = {"burn_id": "veg_forecast"}                # only the task-name prefix
    token = keyring.get_password("harmony", "appeears_token")
    if not token:
        sys.exit("no AppEEARS token: run scripts\\appeears_login.py first")
    coords = [(p["point_id"], "fire", float(p["lat"]), float(p["lon"])) for p in points(work)]
    # Amendment 3: May-October composites only (AppEEARS time grows with the number of dates), plus 1 January of
    # 2017-2022 for the yearly land cover (MCD12Q1 is dated 1 January).
    dates = [{"startDate": "05-01", "endDate": "10-31", "recurring": True, "yearRange": [START.year, END.year]},
             {"startDate": "01-01", "endDate": "01-01", "recurring": True, "yearRange": [2017, 2022]}]
    files = fr.task(work, "veg_train", token,
                    [("MOD13Q1.061", "_250m_16_days_NDVI"), ("MOD13Q1.061", "_250m_16_days_pixel_reliability"),
                     ("MCD12Q1.061", "LC_Type1")], coords, START, END, dates=dates)
    print("ndvi: done", sorted(files), flush=True)


if __name__ == "__main__":
    work = Path(sys.argv[1])
    {"weather": weather, "ndvi": ndvi}[sys.argv[2]](work)
