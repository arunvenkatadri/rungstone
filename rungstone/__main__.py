"""Entry point for `python3 -m rungstone` and `python3 path/to/rungstone`."""
import os
import sys

if __package__ in (None, ""):
    # Run as a folder (python3 path/to/rungstone): make the package importable by its name.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rungstone.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
