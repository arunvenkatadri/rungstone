---
description: Draft a short dated changelog entry for one PLC change (before and after exports, folders or git revisions) from the what-changed report - what changed per POU or routine and in tag data in plain words, every attention item as a question, and everything not read or not compared - for the engineer to edit; never written into the changelog itself
argument-hint: "<before export or folder> <after export or folder> | git <before rev> [<after rev>] [folder]"
---
Use the **rungstone-plc** skill, Workflow 7c (Review what changed), step 5 (changelog draft), on: $ARGUMENTS

Two versions are needed, as for `/rungstone:what-changed`: two files, two project folders, or git revisions ("git HEAD~1 HEAD", optionally followed by the exports folder). If only one was given, ask for the other. Run `change_report.py` as the workflow says, then `changelog_draft.py --report` on its JSON, and present the draft as written: it is made from the report alone, so never drop or shorten an attention question or an item under *Could not read or compare*. Anything you add from your own reading is marked as such.

The draft is a draft. Never call the change fine, correct, safe or ready. Never write into the project's changelog or any existing file, and never append: the script only creates a new file, and the engineer copies what they keep. Safety-related items go to the safety team.

When done, the draft is in `.rungstone/reports/changelog-draft-<after name>.md` and the full report next to it; say so, and that the export files and the changelog are never modified. Offer `/rungstone:what-changed` for the full report and the visual page.
