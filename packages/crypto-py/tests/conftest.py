# Threat model: only adjusts import paths for isolated tests; it introduces no cryptographic behavior.
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
