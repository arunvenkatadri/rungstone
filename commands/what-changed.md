---
description: Review what an AI assistant (or a colleague) changed in a PLC project - one report from a before and an after export (files, folders or git revisions) - changes touching interlocks, stops and safety-related items first, textual and graphical logic with before/after drawings, tags and data, what the change can reach, and everything that could not be read or compared (descriptions and questions only, never verdicts)
argument-hint: "<before export or folder> <after export or folder> | git <before rev> [<after rev>] [folder]"
---
Use the **rungstone-plc** skill, Workflow 7c (Review what changed), on: $ARGUMENTS

Two versions are needed: the export before the change, then the export after it. They can be files, project folders, or git revisions ("git HEAD~1", "git main ai-edit", or one revision to compare with the working tree, optionally followed by the project folder). If only one was given, ask for the other. Run `change_report.py` as the workflow says and present its report as written: the attention list first, then *Could not read or compare* in full, then the changes. Anything you add from your own reading is marked as such.

Never call the change fine, correct, safe or ready, and never rank it pass or fail: the report describes what changed, and the engineer who owns the change decides. Safety-related items go to the safety team.

When done, the report is in `.rungstone/reports/what-changed-<after name>.md`, the visual page (experimental; changed ladder rungs drawn before and after, open it in a browser) in `.rungstone/reports/what-changed-<after name>.html`, and the drawings in `.rungstone/graphics/`, both in the project's `.rungstone/` folder in the working folder, so the workbench shows both; say so, and that the export files are never modified. In git mode those files show as untracked: mention adding `.rungstone/` to `.gitignore`. If the working folder is inside one of the export folders, write the report outside it instead (or into that export's top-level `.rungstone/` folder). Offer `/rungstone:check` on the after version.
