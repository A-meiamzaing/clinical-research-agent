"""Compatibility entry point. Prefer python -m examples.ledger_demo."""
from pathlib import Path
from tempfile import TemporaryDirectory
from examples.ledger_demo import run

if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        run(Path(folder))
