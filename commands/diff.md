---
description: What changed between two exports, two project folders or two git revisions of a PLC project (CODESYS, TwinCAT and more) - per-POU diffs in plain English, declarations, tasks, I/O mapping, the outputs each change writes and what else reads them
argument-hint: "<old export or folder> <new export or folder> | git <old rev> [<new rev>] [folder]"
---
Use the **rungstone-plc** skill, Workflow 7 (Diff), on: $ARGUMENTS

Two versions are needed: the older first, then the newer. They can be files, project folders, or git revisions ("git HEAD~1", "git main feature-branch", or one revision to compare with the working tree, optionally followed by the project folder). If only one file was given, ask for the other. Follow the start-of-job steps (state init, safety notice for both versions), run `diff_exports.py` (with `--git` for revisions, and `--svg-dir .rungstone/graphics` so graphical networks that changed get a side-by-side redrawing; when ladder routines changed, also `--ladder-html .rungstone/reports/ladder-<new name>.html`, and give its path as an experimental redrawing, with its count of rungs shown as text or withheld), and present the Diff output from references/output-formats.md, starting with a plain-English summary of each change. An `.ACD` given by name is read for its ladder rungs and structured text only (experimental): say so first, and name what was not read.

When done, save the full answer as `.rungstone/reports/diff-<new name>.md` so the workbench shows it, and offer `/rungstone:review` for the questions a reviewer would ask.
