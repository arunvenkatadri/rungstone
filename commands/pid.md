---
description: PID loop analysis from exported trend data - data quality, oscillation, overshoot, saturation, possible causes and the PID block as read; describes behaviour, gives no tuning values (read-only)
argument-hint: "<historian/trend CSV> <SP, PV and OP tags> [mode tag] [PLC export or block description] [loop name]"
---
Use the **rungstone-ops** skill, PID loop review workflow, on: $ARGUMENTS

If no files were named, use the source marked in use in the workbench (`state.py status` → `selected`); if none is chosen, ask which file to use.

Find the SP, PV and OP (CV) tags and the auto/manual mode tag (`historian.py summary` lists the tags; ask when the names are ambiguous, and ask what numeric or coded mode values mean: `--auto-values`, `--manual-values`), and the PID block in the PLC export when one was given. Without a mode tag, a bump test is fitted only when the user says it was run in manual (`--open-loop`). Run `pid_loop.py` and present its report: data quality and what the data could not support, loop behaviour, possible causes stated as possibilities with their evidence, the bump-test model as an observation of that test (with its fit quality and conditions), the PID block's form, units, action and saved settings as read, and the "Not assessed" list. This review describes behaviour and gives no tuning values: no gains or times to try, none worked out by hand either; the engineer decides, tests any change under site procedures and owns the result. Safety-related loops are excluded. Nothing is ever written to a controller.

When done, save the full answer as `.rungstone/reports/pid-<loop>-<date>.md` (when `.rungstone/` exists) so the workbench shows it.
