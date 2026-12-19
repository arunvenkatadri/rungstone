---
description: Motion review of standard control code - motion block errors nobody reads and hard-coded motion values (PLCopen MC_*, Beckhoff, CODESYS SoftMotion, Siemens technology objects; Rockwell motion instructions as experimental). Things to look at, traced by reading.
argument-hint: "[files: .L5X, PLCopen .xml, .TcPOU, .st, .scl]"
---
Use the **rungstone-plc** skill, Workflow 10 (Motion review), on: $ARGUMENTS

If no files were given, use the source marked in use in the workbench (`state.py status` → `selected`); if none is chosen, look for PLC exports in the current folder and ask which to use. Follow the start-of-job steps (state init, parse, safety notice), run `motion_check.py`, read the code around each finding, and present it as references/motion-checks.md describes.

Say at the top that this covers standard control code only: safety-rated logic and safety motion functions (STO, SS1, SLS and the like) are excluded. Every item is something to look at, traced by reading, not simulated or hardware-tested; keep each item's reasoning, its "unsure" note and its "experimental" label (the block's documentation could not be confirmed by an independent reader, which is every Rockwell instruction; say so). These are two checks only: motion errors nobody reads, and hard-coded motion values. Do not add findings about power-on, stop paths, competing commands or sequencing as if the tool had checked them: those checks were removed because they were wrong on real code more often than right (see references/motion-checks.md, "Verification"). Never call the code or the machine safe, correct or ready, and if nothing was found say only that these checks found nothing to point at in the files supplied. The engineer who owns the machine decides every item.

When done, save the full answer as `.rungstone/reports/motion-<source name>.md` and the JSON as `.rungstone/motion.json`, so the workbench shows them.
