# Threat model: only adjusts import paths for isolated tests; it introduces no cryptographic behavior.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
