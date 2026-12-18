---
description: PID loop analysis from exported trend data - data quality, oscillation, overshoot, saturation, possible causes, and starting ranges to test only when a bump test fits well and every input is known (read-only)
argument-hint: "<historian/trend CSV> <SP, PV and OP tags> [mode tag] [PLC export or block description] [loop name]"
---
Use the **rungstone-ops** skill, PID loop review workflow, on: $ARGUMENTS

If no files were named, use the source marked in use in the workbench (`state.py status` → `selected`); if none is chosen, ask which file to use.

Find the SP, PV and OP (CV) tags and the auto/manual mode tag (`historian.py summary` lists the tags; ask when the names are ambiguous), and the PID block in the PLC export when one was given. Starting ranges need the scaling of the export against the block (`--pv-range`, `--op-range`, and `--block-io` for raw-gain blocks) and an open-loop bump test (a mode tag showing manual, or `--open-loop` when the user says the test was run in manual): ask for these, never guess them. Run `pid_loop.py` and present its report: data quality and what the data could not support, loop behaviour, possible causes stated as possibilities with their evidence, the process model and starting ranges to test only when the report gives them, and the "Not assessed" list. Starting ranges are never settings: the engineer decides, tests any change under site procedures and owns the result. Safety-related loops are excluded. Nothing is ever written to a controller.

When done, save the full answer as `.rungstone/reports/pid-<loop>-<date>.md` (when `.rungstone/` exists) so the workbench shows it.
