"""Keep legacy imports working from an uninstalled checkout."""
from pathlib import Path

__path__ = [str(Path(__file__).resolve().parents[1] / "src" / "agent")]
