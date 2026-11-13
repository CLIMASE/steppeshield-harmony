"""Where bundled data lives: source checkout, or next to the built executable."""
import os
import sys
from pathlib import Path


def data_dir():
    env = os.environ.get("HARMONY_DATA")
    candidates = [Path(env)] if env else []
    here = Path(__file__).resolve()
    if len(here.parents) > 2:
        candidates.append(here.parents[2] / "data")                     # source checkout
    candidates += [Path(sys.argv[0]).resolve().parent / "data",          # standalone build
                   here.parent.parent / "data"]                          # unpacked layouts
    for c in candidates:
        if (c / "pilot_v1").is_dir():
            return c
    raise FileNotFoundError("HARMONY data folder not found (set HARMONY_DATA)")


def user_db_path():
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteppeShield"
    base.mkdir(parents=True, exist_ok=True)
    return base / "harmony.sqlite"
