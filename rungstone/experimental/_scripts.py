"""Make Rungstone's readers (skills/rungstone-plc/scripts) importable for the experimental writers."""
import os
import sys

from rungstone.cli import SCRIPTS
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
