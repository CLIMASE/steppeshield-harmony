"""Entry point of the standalone build (PyInstaller via scripts/build.ps1; Nuitka was tried first, DECISIONS.md)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from harmony.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
