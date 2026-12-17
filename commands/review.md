---
description: Review a PLC change like code - a plain-English summary of the diff and questions for the engineer about safety-related items, removed interlocks, outputs, timers, tasks, I/O mapping and types (questions only, never verdicts)
argument-hint: "<old export or folder> <new export or folder> | git <old rev> [<new rev>] [folder]"
---
Use the **rungstone-plc** skill, Workflow 7b (Review a change), on: $ARGUMENTS

The inputs are the same as for `/rungstone:diff`: two files, two project folders, or git revisions. If a diff of these versions is already in `.rungstone/diff.json`, review that; otherwise run the Diff first. Run `review_change.py`, read the code around each question, and present the Review output from references/output-formats.md.

Every item is a question for the engineer who owns the change. Never call the change fine, correct or ready; the engineer decides. Safety-related items go to the safety team.

When done, save the full answer as `.rungstone/reports/diff-review-<new name>.md` so the workbench shows it with the diff.
