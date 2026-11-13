"""Entry point for pyside6-deploy (Nuitka standalone build)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from harmony.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
