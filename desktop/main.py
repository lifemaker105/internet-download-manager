"""Allow both python -m desktop.main and python desktop/main.py."""
import sys
from pathlib import Path

if __name__ == "__main__":
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from main import main

    raise SystemExit(main())
