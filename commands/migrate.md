---
description: Migrate a CODESYS project to plain IEC 61131-3 for OpenPLC, Beremiz and Eclipse 4diac, into a new folder, with a portability report of questions and an original-vs-migrated test harness
argument-hint: "<CODESYS PLCopen XML export> [into <new folder>] [scenarios for <FB>: <file>]"
---
Use the **rungstone-plc** skill, Workflow 9 (Migrate CODESYS to open IEC 61131-3), on: $ARGUMENTS

If no export was named, use the source marked in use in the workbench (`state.py status` → `selected`); if none is chosen, look for PLCopen XML exports in the current folder and ask which to use. A binary `.project` can't be read: explain the PLCopenXML export instead. If no output folder was named, propose `migrated/<project name>/` and say that it must be a new folder; the source is never changed.

Follow the skill's start-of-job steps (state init, record the source, parse, safety notice, scope), then run the migration, present the result in the Migrate format from references/output-formats.md (summary, safety notice, questions for the engineer ranked high risk first, harness results labelled "simulated, not hardware-tested"), and add every high-risk question to the review queue. Nothing is final until the engineer approves; nothing is ever downloaded to a controller.

When done, save the full answer as `.rungstone/reports/migrate-<source name>.md` and record the generated files with `state.py output <files> --workflow translate`, so the workbench shows them.
