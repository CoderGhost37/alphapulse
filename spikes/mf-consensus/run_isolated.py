"""Run a spike script with the local imports needed under python -I."""

import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    directory = Path(__file__).resolve().parent
    sys.path.insert(0, str(directory))
    script = directory / sys.argv.pop(1)
    runpy.run_path(str(script), run_name="__main__")
