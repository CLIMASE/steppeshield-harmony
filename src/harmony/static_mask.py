"""Static heat source mask (data/static_mask/static_mask_v1.json, built by scripts/build_static_mask.py).

A mark only: it never changes pilot counts. A cell is static under the repeatability rule fixed in
data/static_mask/README.md before the result was seen (VIIRS 2012–2025, 0.01° cells).
"""
import json
import math
from functools import lru_cache

from .paths import data_dir

LABEL = "Постоянный источник тепла (ТЭЦ, завод, факел): детекции здесь повторяются много лет во все сезоны"


def cell(lat, lon):
    """0.01° cell (i, j) = (floor(lat*100), floor(lon*100)); rounding first keeps 50.12 in cell 5012."""
    return math.floor(round(lat * 100, 6)), math.floor(round(lon * 100, 6))


@lru_cache(maxsize=1)
def load():
    """{(i, j): cell record} of the static cells."""
    raw = json.loads((data_dir() / "static_mask/static_mask_v1.json").read_text(encoding="utf-8"))
    return {(c["i"], c["j"]): c for c in raw["cells"]}


def is_static(lat, lon):
    return cell(lat, lon) in load()
