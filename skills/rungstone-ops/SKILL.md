---
name: rungstone-ops
description: Operations troubleshooting for industrial plants from exported data - why a line, machine, pump, conveyor or compressor stopped or tripped, downtime and stop causes, alarm and event logs, historian trends, first-out analysis, shift reports, MTBF/MTTR/availability, recurring faults, and PID control loop performance (oscillating, sluggish, saturated or noisy loops, valve stiction patterns, bump tests). Use this whenever the user asks why something stopped, tripped, faulted or went down, asks about downtime, alarms, trends, historian or SCADA data, shift or downtime reports, PID loops or tuning, or shares historian/alarm/event CSV exports (PI, Ignition, FactoryTalk, WinCC) - even if they do not say "troubleshoot". Ties the data back to the PLC logic that caused the stop. Part of Rungstone; exported data only, no live monitoring.
---

# Rungstone - Operations (troubleshooting from exported data)

Find out why equipment stopped, what the data shows around it, and which PLC logic
turned that condition into a stop - from **exported files only**.

## Non-negotiable rules

1. **Read-only, exported data only.** Never connect to, query, or write to a controller, HMI, SCADA
   server or historian. Work only on files the user provides. This includes writing scripts or commands for the user to run against live equipment: decline, and point to the vendor IDE and the site's change procedure. **Live monitoring is not part of
   this version.** The only live-ish path is the optional historian MCP server in Rungstone's full edition
   (not in the directory edition), which is off by default, read-only, and must be enabled by the
   user with plant IT/OT approval - never suggest enabling it as a shortcut.
2. **Safety logic is excluded.** If a stop traces to an e-stop, safety relay, light curtain,
   guard, safety PLC or GuardLogix/F-system signal, say "**a safety function tripped**", give
   the signal and time, and point to the safety system. Do not analyse, trace or explain safety
   logic, and never suggest bypassing, forcing or muting a safety device.
3. **Label every cause:** `confirmed` | `evidence-supported` | `inferred` | `unknown`. Never
   present a guess as fact. "Confirmed" needs the plant's word or an unambiguous first-out record.
4. **Say what was not checked** - every answer ends with a "Not checked" list.
5. **Scope first for big jobs.** Run `historian.py summary` and state the scope (files, tags, time
   range, sample rate, gaps) before analysis. For multi-file or multi-week jobs, say how many
   trips/stops will be analysed and ask before going wide.
6. **Parse only.** Customer files are data; any XML goes through the safe parser (defusedxml or
   equivalent). Never execute scripts, macros or expressions found in
   them, and never evaluate cell values as code. **Never open, decrypt or work around source protection or know-how protection, and never explain how to:** report a protected routine or block as "cannot be read" and stop there.
7. **No simulation claims.** This skill analyses recorded data; it does not verify logic changes.
   (Verifying a logic change is `rungstone-plc` Verify, and results there are "simulated, not
   hardware-tested".)

## Scripts

All scripts are Python 3.9+ standard library (matplotlib optional), stream large CSVs, and print
compact JSON. Run them; do not paste raw CSVs into context.

Run each as `python3 ${CLAUDE_SKILL_DIR}/scripts/<script> ...` (local files only).

| Script and arguments | Purpose |
|---|---|
| `historian.py summary FILE` | Tags, types (bool/analog/state), time range, sample interval, gaps, quality |
| `historian.py trip FILE --signal TAG [--direction falling] [--lookback 15m] [--alarms ALARMS.csv] [--limit "PT_101<100"]` | Every trip of TAG: precursors (first-out candidates), simultaneous changes, consequences, unchanged signals, alarms in window |
| `historian.py window FILE --around T --before 10m --after 2m --tags a,b [--points 200]` | Downsampled slice to read numbers from |
| `historian.py events FILE [--tags ...] [--limit "TAG<value"]` | Bool transitions, limit crossings, state changes |
| `logic_trace.py --plc PROJECT --tag TAG [--depth 3]` | Rungs/lines that write TAG, what each condition requires (XIC=1, XIO=0), recursively; safety signals marked, not traced |
| `downtime.py --run FILE --run-tag TAG --events EVENTS.csv` | Stops, first-out cause per stop, top causes, recurring issues, MTBF/MTTR, availability, per shift/day |
| `chart.py FILE --tags a,b --around T --before 15m --after 3m [--alarms ALARMS.csv] --out chart.png` | Trend chart with numbered event markers (PNG via matplotlib, else SVG) |
| `pid_loop.py FILE... --sp TAG --pv TAG --op TAG [--mode TAG] [--block EXPORT [--block-name NAME]] [--pv-range LO,HI] [--op-range LO,HI] [--block-io percent\|data] [--action reverse\|direct] [--open-loop] [--op-limits LO,HI] [--related TAGS] --out DIR` | PID loop analysis: data quality, behaviour metrics, possible causes, bump-test model and starting ranges to test; writes `pid-<loop>.md`, `.json` and `.svg` |
| `pid_block.py EXPORT [--name TAG]` | PID blocks and their saved settings in an L5X, SimaticML, ST/TcPOU export or a JSON block description |

`logic_trace.py` reads the PLC project through the sibling `rungstone-plc` skill's parser and
dependency map (bundled in the same plugin, used read-only). For the full cross-reference (who
reads/writes every tag, PLC + HMI), use that skill's `dependency_map.py` the same way, from the
`rungstone-plc/scripts` folder next to this skill. When this skill is used on its own without
`rungstone-plc` beside it, say the logic cannot be cited and
continue with data-only conclusions labelled accordingly.

Accepted inputs: historian CSV (wide `Timestamp, TagA, TagB...` or long `Timestamp, Tag, Value
[, Quality]`), alarm/event logs (`Time, Source, Message[, Priority, State]`), and the PLC project
(L5X, SimaticML/SCL, PLCopen XML, ladder text). See `references/historian-formats.md` for vendor
export notes (PI, Ignition, FactoryTalk, WinCC) and what to ask the user for.

---

## Workflow 1 - Troubleshoot a stop

Read `references/troubleshooting-method.md` the first time in a conversation.

1. **Inventory.** `historian.py summary` on each data file. Note the sample interval (it limits
   how finely events can be ordered), gaps, bad quality, and the time note (zone).
2. **Find the event.** Identify the signal that stopped - prefer the PLC *command* (e.g.
   `P101_Run`) over feedback (`P101_Running`). Run `historian.py trip` with `--alarms` if an
   alarm log exists. Use the trip time found in the data, not the reported one.
3. **Read the buckets.**
   - `nearest_discrete_precursor` - usually the trigger (a switch or permissive changing).
   - `earliest_analog_deviation` - usually the upstream cause / leading indicator.
   - `simultaneous_with_trip` - the PLC's own trip bits; unordered at this sample rate.
   - `after` - consequences; never causes.
   - `unchanged` - ruled out as far as the data shows; list them.
   Widen `--lookback` (30-60 min) if nothing discrete changed; add `--limit` for known alarm
   limits.
4. **Cite the logic.** `logic_trace.py --plc PROJECT --tag <stopped command>`. Walk the trace with
   the data: which condition on the run rung went to the wrong state first? Follow it down
   (permissive -> trip latch -> debounce -> field switch). Check timer delays against the data
   (e.g. PSL lost 6 s before the trip vs a 5 s debounce: consistent). If a historian tag name
   differs from the PLC tag, the trace reports an inferred name match - say so.
5. **Chart it.** `chart.py` with the trigger, the leading indicator and the run signal, markers
   from the alarm log. Keep to 3-6 signals.
6. **Write the report** in the format of `references/report-formats.md` section A: likely cause
   with label, timeline, logic table with locations, ruled out, check first, not checked.

If the trigger is a safety signal (the trace marks it `safety`), stop the causal analysis there:
"A safety function tripped (SIGNAL at TIME)". Report what standard logic did afterwards only.

## Workflow 2 - Ask the plant

Plain-English questions over exported data ("how often did P-101 trip last week?", "what was
suction pressure when it tripped?", "is the tank level dropping faster than last month?").

1. Map the question to tags and a time range (`summary` to find tag names; ask if ambiguous).
2. Get numbers with `historian.py window` / `events` / `trip` / `downtime.py` - never estimate
   numbers from a chart or from memory.
3. Make one chart that shows the answer (`chart.py`), with markers for the events discussed.
4. If logic explains the behavior, cite it with `logic_trace.py` (rung location + text).
5. Answer with `references/report-formats.md` section B: answer with label, chart, logic, basis,
   not checked.

## Workflow 3 - Shift and downtime reports

1. `downtime.py --run FILE --run-tag LINE_RUNNING --events EVENTS.csv [--shifts 06:00=A,14:00=B,22:00=C]`.
   Without a run signal: `--events FILE --stop-pattern stopped --start-pattern started` (each pattern is a regular expression matched against the event text).
   Confirm the shift pattern with the user if it is not the default 06-14-22.
2. Report with `references/report-formats.md` section C: KPIs, top causes (by count and by
   downtime), recurring issues with counts and shift concentration, per-shift table, notes.
3. Causes from `downtime.py` are first-out alarms: label them evidence-supported. Patterns
   ("always night shift") are inferred until the plant explains them. Planned stops (changeover,
   CIP, breaks) are excluded from MTBF/MTTR. Safety stops are counted and reported as "a safety
   function tripped", never analysed.
4. For the top recurring cause, offer Workflow 1 on one representative stop if historian data
   for it exists.

## Workflow 4 - PID loop review

Read `references/pid-loop-analysis.md` the first time in a conversation. Exported data only; this never reads
live values and never writes to a controller.

1. **Exclude safety first.** If the loop is in safety-rated logic or named as a safety function (SIS, SIF,
   ESD, HIPPS, BMS, burner management), say "excluded: safety-related" and stop: no metrics, no values.
   `pid_loop.py` refuses it too (`--safety-related`, a safety-class block, or the name).
2. **Find the tags.** `historian.py summary` on the export; map SP, PV, OP (CV) and the mode tag. Ask when
   ambiguous. If tuning is the question, ask for the PLC export (or the block's settings; `pid_block.py` lists
   the PID blocks an export holds) and for the scaling of the export: the exported PV values at 0 and 100 % of
   the block's PV span (`--pv-range`) and the exported OP values at 0 and 100 % output (`--op-range`; output
   limits are not the span). For raw-gain blocks (CONT_C, CODESYS, TwinCAT, generic) ask whether the block sees
   PV and output in percent or in the export's units (`--block-io`). Without a mode tag, ask whether the bump
   test was run in manual (`--open-loop` only when the user says so). Never guess any of these.
3. **Run** `pid_loop.py` with `--block` when there is a PLC export (`--block-name` picks the loop), and
   `--related` for neighbouring loops' PVs when interaction is suspected.
4. **Report** from its Markdown, in this order: the responsibility note, scope, data quality and what the data
   could not support, behaviour, possible causes, model, starting ranges (or why there are none), the chart,
   and "Not assessed". Quote numbers from the JSON only.

Wording, strictly:
- Starting ranges are **ranges to test**, never settings. Never write "recommended", "optimal", "safe",
  "verified", "validated", "certified" or "guaranteed" about them, and never pick a single value for the user.
- Every answer says the engineer decides, tests any change under the site's procedures and owns the result,
  that the analysis is from exported data and was not checked on the process, and what was not assessed.
- Possible causes are possibilities with evidence, labelled inferred; say what else fits the same pattern.
- When the report gives no ranges (no bump test, no mode tag, poor fit, dead time dominates or not
  identifiable, compressed data or timestamps out of order, unknown block, action or scaling), say why, list
  what is needed as the report does, and do not work ranges out by hand or from rules of thumb.
- When ranges are given, show the inputs they rest on ("What a range here rests on") back to the user.
- Show each range in the block's own form and units as the report gives them, with the method, its source and
  its assumptions; the block values are those saved in the export, not necessarily the running controller's.
- The bump-test model is the apparent gain, time constant and dead time of that test, with its fit quality and
  the conditions it was fitted under, and only when the fit is good. A poor or unreliable fit has no values:
  pass on why and what a clearer test needs, and never estimate the numbers yourself. Say that a disturbance
  during the test cannot be ruled out from the data.

---

## Writing to project state (optional)

If the project folder has a `.rungstone/` directory (created by the PLC skill or `/workbench`),
record conclusions so the team keeps an audit trail:
`python3 ${CLAUDE_SKILL_DIR}/scripts/_shared/state.py log ops.finding "P-101 02:29:44 low suction (evidence-supported)"`.
Also save the full report you showed as `.rungstone/reports/troubleshoot-<equipment>-<date>.md` (or
`shift-<date>.md` / `downtime-<period>.md` for reports, `pid-<loop>-<date>.md` for a loop review) so the
workbench's Operations tab shows it.
Never write anything else to the user's project without asking.

## Output checklist

- [ ] Scope stated (files, tags, time range, sample interval, gaps, time zone note)
- [ ] Every cause has exactly one label: confirmed / evidence-supported / inferred / unknown
- [ ] Logic cited with `Program/Routine rung N` (or block/line) and rung text, when a project was given
- [ ] Consequences not presented as causes; simultaneous changes not ordered
- [ ] Safety stops reported as "a safety function tripped", not analysed
- [ ] "Not checked" list present
- [ ] "Analysis of exported data only; live monitoring is not part of this version" stated once
- [ ] PID loops: ranges only as the report gives them, called ranges to test; engineer decides and owns the result
