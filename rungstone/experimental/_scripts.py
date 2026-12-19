"""Make Rungstone's readers (skills/rungstone-plc/scripts) importable for the experimental writers."""
import os
import sys

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "skills", "rungstone-plc", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
