"""Build the enriched pedestrian graphs defined in config.yaml.

Usage (from the project folder):
    python scripts/build_graph.py                  # all areas (ubc, western)
    python scripts/build_graph.py --area ubc       # just one
"""

import sys
from pathlib import Path

# Lets this script run even if `pip install -e .` hasn't been done.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pedroute.build import main  # noqa: E402

if __name__ == "__main__":
    main()
