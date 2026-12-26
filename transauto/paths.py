import sys
from pathlib import Path

PACKAGE = Path(__file__).parent
FROZEN = getattr(sys, "frozen", False)
DATA = (Path(sys.executable).parent if FROZEN else PACKAGE.parent) / "data"
