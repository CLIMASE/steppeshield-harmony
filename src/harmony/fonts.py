"""Bundled monospace font for numbers, dates, coordinates and hashes: IBM Plex Mono (SIL OFL 1.1, data/fonts)."""
from .paths import data_dir

MONO = "IBM Plex Mono"
FALLBACK = "Consolas"
_loaded = None


def load():
    """Register the bundled TTFs once per process; returns the family to use (Consolas if loading failed)."""
    global _loaded
    if _loaded is None:
        from PySide6.QtGui import QFontDatabase
        ok = [QFontDatabase.addApplicationFont(str(p)) for p in sorted((data_dir() / "fonts").glob("*.ttf"))]
        _loaded = MONO if ok and all(i >= 0 for i in ok) else FALLBACK
    return _loaded
