"""Observed satellite passes (data/passes/passes_v1.json, built by scripts/build_passes.py).

Only passes in which the satellite recorded at least one detection are known: no pass here does not mean the
satellite was not overhead, and a pass with no detection in a pilot area may or may not have covered it.
Times are UTC to the minute. Nov 2026 counts come from a box around Kazakhstan that takes in neighbours (geo).
"""
import json
from datetime import datetime, timezone
from functools import lru_cache
from typing import NamedTuple

from .paths import data_dir

LABEL = ("Наблюдённые пролёты: только те, в которых спутник что-то зафиксировал над Казахстаном "
         "(ноябрь 2026 — над прямоугольником вокруг Казахстана, вместе с соседними районами)")


class Pass(NamedTuple):
    platform: str        # "Aqua" | "S-NPP" | "NOAA-20", as in FilterState.platforms
    start: datetime      # UTC, first detection of the pass
    end: datetime        # UTC, last detection of the pass
    n: int               # detections; geo says where they were counted
    n_east: int          # of them inside the pilot area "east"
    n_north: int         # of them inside the pilot area "north"
    daynight: str        # "D", "N" or "DN"
    product: str         # "standard" | "nrt", as in FilterState.products
    geo: str             # "kz_country_file" (FIRMS Kazakhstan file) | "kz_box" (box around KZ, neighbours too)
    partial: bool        # within 20 min of the source file's first/last time: may be cut short
    window: str          # pilot window id


def _utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@lru_cache(maxsize=1)
def load():
    """All passes, sorted by start time."""
    raw = json.loads((data_dir() / "passes/passes_v1.json").read_text(encoding="utf-8"))
    return tuple(sorted((Pass(p["platform"], _utc(p["start_utc"]), _utc(p["end_utc"]), p["n"], p["n_east"],
                              p["n_north"], p["daynight"], p["product"], p["geo"], p["partial"], p["window"])
                         for p in raw["passes"]), key=lambda p: (p.start, p.platform)))


def passes_for(fs):
    """Passes matching the FilterState's platforms, products and day/night that start on a UTC date in
    [date_from, date_to). Regions and bbox are not applied: whether a pass covered an area without detections in it
    is unknown, so nothing is dropped for it; n_east / n_north say where the pass recorded something."""
    return [p for p in load() if p.platform in fs.platforms and p.product in fs.products
            and set(p.daynight) & fs.daynight and fs.date_from <= p.start.date() < fs.date_to]


def nearest(platform, when, direction=0, fs=None):
    """Pass of `platform` closest to `when` by start time; direction=1: first starting after `when`, -1: last
    starting before it (step to the next / previous pass). With `fs`, only passes_for(fs) are candidates, so a step
    never jumps out of the shown dates. None if there is none. A naive `when` is taken as UTC."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    cand = [p for p in (load() if fs is None else passes_for(fs)) if p.platform == platform]
    if direction > 0:
        return next((p for p in cand if p.start > when), None)
    if direction < 0:
        return next((p for p in reversed(cand) if p.start < when), None)
    return min(cand, key=lambda p: abs(p.start - when), default=None)
