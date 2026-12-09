"""Put the tooling directories on sys.path so tests can import the scripts as modules."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for sub in ("ci", "release", "migration"):
    path = str(ROOT / "tools" / sub)
    if path not in sys.path:
        sys.path.insert(0, path)
