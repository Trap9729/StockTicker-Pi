import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The tools themselves, and the updater package (to check that what we build is what it accepts).
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "updater")]
