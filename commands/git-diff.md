---
description: Make plain git diff show TwinCAT and CODESYS (PLCopen XML) project files as readable text - POUs, GVLs, DUTs, tasks and I/O links without GUIDs - for one repository
argument-hint: "[repository folder] [extra file patterns, e.g. plc/*.xml]"
---
Use the **rungstone-plc** skill, Workflow 7 step 5 (readable `git diff`), on: $ARGUMENTS

Run `git_setup.py --repo <folder>` (current folder if none given; add `--pattern` for each extra pattern, such as the folder holding CODESYS PLCopen exports). Show the engineer exactly what it would change: the lines added to `.gitattributes` and the textconv setting in this repository's own git config (never the global one). Run it again with `--write` only after they agree, then `--check` to confirm it is ready, and show a short `git diff` of one changed file if there is one.

Say that this changes only how diffs are displayed (the files themselves stay as they are, and `git diff --no-textconv` shows the raw XML), that safety-related objects appear as a fingerprint line only, and that `--remove` shows what it would undo and `--remove --write` undoes it. After Rungstone is updated, run it again: the setting names this copy's path.
