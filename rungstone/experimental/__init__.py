"""Experimental draft writers, reached only through the command line:

  python3 -m rungstone experimental-l5x-rungs ...
  python3 -m rungstone experimental-plcopen ...

They live here, outside skills/, so that no packaged skill edition (the plugin's skills, the .skill files, the
Codex and Grok packages, the directory edition) carries them and no assistant running a skill can find or run them.
tests/test_packages.py fails if a writer appears in any of those.

Every file they write is an untested draft for an engineer to review.

Release split: the round trips (l5x_rungs.py, plcopen.py) can be released as experimental commands. The modes
that write from a model (l5x_rungs_new.py, plcopen_new.py) are DRAFT_ONLY: a release leaves those two files out,
and the command line then offers no `new` mode (tests/test_cli.py checks this).
"""

DRAFT_ONLY = ("l5x_rungs_new", "plcopen_new")
