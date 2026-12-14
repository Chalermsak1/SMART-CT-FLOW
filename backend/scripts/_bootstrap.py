"""Make `app` importable when scripts are run as `python scripts/<name>.py` from the backend folder."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
