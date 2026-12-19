"""Round 1 entry script (experimental, unsupported). See LOCAL_MODELS.md at the top of the branch local-models.

  python3 -I round1.py --check      preflight checks only
  python3 -I round1.py --list       the runs that would run
  python3 -I round1.py              every published round 1 run, monitors on
  python3 -I round1.py --smoke --harness claude    one short task, not part of the data
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import round12  # noqa: E402

if __name__ == "__main__":
    sys.exit(round12.main(1, sys.argv[1:]))
