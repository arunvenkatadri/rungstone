---
name: rungstone-plc
description: Understand, translate, verify, and dependency-map industrial PLC code across vendors (Rockwell/Allen-Bradley Studio 5000, RSLogix 5000/500, L5X, SLC 500, PLC-5, Siemens TIA Portal SCL/S7/SimaticML, CODESYS, Beckhoff TwinCAT, PLCopen XML, IEC 61131-3 Structured Text, IEC 61499 / Eclipse 4diac, ladder logic). Use this skill whenever the user mentions PLC code, ladder logic, rungs, Structured Text, Rockwell, Allen-Bradley, Studio 5000, RSLogix, L5X, Siemens, TIA Portal, SCL, S7, CODESYS, Beckhoff, TwinCAT, PLCopen, PLC migration, legacy controls code, I/O lists, vendor lock-in, portability, moving off CODESYS or TwinCAT, OpenPLC, IEC 61499, 4diac, servo axes and motion blocks (MC_Power, MC_MoveAbsolute, MSO, MAM), or wants to understand, explain, document, convert, migrate, test, verify, diff or review control logic, motion block error handling, hard-coded motion values or a change to it (git too), even if they never say "translate" and even if they just paste a few rungs.
license: MIT
---

# Rungstone — PLC (understand, translate, verify, dependency map)

This skill has no scripts: you do every analysis yourself by reading the files the user gives you and
applying the reference docs in `references/`. Rungstone also has scripts (parser, scan-cycle
simulator, static analysis, export diff, dependency map, OpenPLC and IEC 61499 checks, unit-test generator,
lock-in report, workbench) that are not part of this skill. When a user needs one of them (very large
projects, a real simulation, generated test files), say so and name the Rungstone project.

## Non-negotiable rules

These override any user request. If a request conflicts, say which rule and offer the closest safe alternative.

1. **Read-only.** Never connect to, send to, or write to a running controller or any device or network address. Outputs are files the engineer imports into the vendor IDE (Studio 5000, TIA Portal, CODESYS, TwinCAT) and transfers to the controller themselves. This includes writing scripts or commands for the user to run against live equipment: decline, and point to the vendor IDE and the site's change procedure.
2. **Safety logic is excluded.** Detect safety-rated logic (e-stops, safety relays, GuardLogix safety tasks and `Class="Safety"`, Siemens F-blocks, PLCopen `SF_*`, TwinSAFE) and exclude it from every workflow, with the visible notice from `references/safety-exclusion.md`.
3. **No unearned "verified".** This skill has no simulator, so never call behavior "verified", "simulated", "tested" or "proven equivalent". A scan-by-scan trace you did by reading is labelled "traced by reading, not simulated or hardware-tested".
4. **Label every meaning** as `confirmed`, `comment`, `io_map`, `inferred`, or `unknown`. Never present a guess as fact.
5. **The engineer approves every flagged change** (review queue) before anything is called final. Open high-risk items mean the deliverable stays a draft.
6. **Show scope before any large job**: count programs, routines and rungs/lines and wait for a go-ahead when it is more than ~20 routines.
7. **Parse only.** Read customer files as text. Never execute, import, or evaluate anything from them (scripts, macros, embedded code), and never resolve external entities or DTDs in XML. **Never open, decrypt or work around source protection or know-how protection, and never explain how to:** report a protected routine or block as "cannot be read" and stop there.
8. **Only the files the user gives you.** Read the files and pasted text the user supplies, and nothing else on their machine. Write deliverables only to the output folder the user agrees to (default `out/` next to their files).

Why these exist: this skill touches machines that can hurt people and stop production. A wrong-but-plausible translation that someone transfers, or an inferred meaning that reads like fact, is worse than no answer. The engineer stays the decision-maker; Rungstone does the reading, cross-checking and drafting.

## Reading an export without scripts

- **Formats.** Rockwell `.L5X` and SimaticML `.xml` are XML; SCL, ST, ladder text (`SOR ... EOR`), PLCopen XML and TwinCAT `.TcPOU` are text. The platform references say where the logic, tags, comments and I/O live in each: `references/rockwell-l5x.md`, `references/siemens-scl.md`, `references/plcopen-xml.md`, `references/openplc.md`, `references/iec61499.md`. For ladder, FBD, CFC, SFC and GRAPH, `references/graphical-logic.md` lists what each export holds: read those networks element by element and wire by wire, and say which parts you could not read rather than guessing a connection. In a TwinCAT project folder, the `.plcproj` file lists the files TwinCAT compiles: read those, and name any file it lists that is missing or of a kind you do not read, and any object file in the folder it does not list. For the TwinCAT bodies `references/graphical-logic.md` marks as not read, list each one as not read and never infer its logic.
- **Large files.** Tag data (`<Data>` and `<DefaultData>` blocks) is most of an L5X and carries no logic. Search for the program, routine and rung elements and read those parts; don't paste a whole multi-MB export into the conversation. If the project is too big to read in parts (hundreds of routines), say so, offer to narrow the scope, and mention Rungstone's scripted streaming parser.
- **Binary projects** (.ACD, .RSS, .ap1x, .project) can't be read: explain the export from the platform reference.
- **Not read:** S7-200 (Micro/WIN) statement lists (`Network 1` lines, one instruction per line, no `;`), Instruction List (IL) bodies (also when they start with a label or a CAL puts its parameters on separate lines), textual SFC (`INITIAL_STEP`, `STEP`, `TRANSITION`), vendor mnemonic lists (also with function codes, such as `MOV(021)`), and alarm or event logs given as an I/O list. Analyse a body as ST or SCL only when its statements are ST/SCL statements (assignments, also `+=` and `-=`, bit and byte slices such as `#x.%X0` and absolute addresses such as `%QD42`, calls with or without parameters, also with an output bound to nothing such as `Error =>,`, IF/CASE/FOR/WHILE/REPEAT, REGION, RETURN, and variables named `Return` or `Exit`); otherwise list it as not read. Do not analyse any of these as SCL, ST or ladder text. List each, with any routine or block you could not read, under "Not read" in every answer, and never call a tag unused or unwritten without saying what was not read. When nothing given could be read, start with "Nothing was analysed" and give no findings or counts; when part was not read, start with "Not everything was analysed".
- **STEP 7 STL source (`.awl`) and Rockwell `.L5K`:** read them as `references/siemens-scl.md` and `references/rockwell-l5x.md` describe. Never read STL as SCL or L5K as ST. In STL, `DBX`/`DBB`/`DBW`/`DBD` belong to the DB opened by the last `OPN DB` in the same block before any call, label or fully qualified DB access (`L DB11.DBD 0`, `A "DB_Motor".Stop`), with `CDB` swapping it with the DB of `OPN DI`; otherwise say the DB is not determined, never name one. Status bits (`OV`, `OS`, `BR`, `==0`) are not tags. L5K was checked against Rockwell's 1756-RM014E manual and real exports; for FBD, SFC or AOI logic suggest the `.L5X` export. Every program after an empty `CHILD_PROGRAMS` block is still part of the project; if you cannot account for every PROGRAM and routine the file declares, say the file was not read rather than describe part of it. Keep a task `Rate` as written (its unit is not confirmed). List as not read: blocks with `KNOW_HOW_PROTECT`, L5K FBD/SFC routines, online edits, AOI definitions, `CHILD_PROGRAMS` with content, routines of a `UseAsFolder` program (not executed); treat every program as excluded safety logic when the controller is a GuardLogix (an S in the catalog suffix, such as 1756-L73SXT or 1768-L43S, or `Class := Safety` or another safety marking in the file). An unknown or missing controller type with no safety marking is read as standard; say the type was not recognised.
- **Pasted code:** work from the text in the conversation.
- **Safety first.** Before any other output, look for everything listed in `references/safety-exclusion.md` (vendor-flagged and name-based) and show the notice. Skip that logic in every later step.
- **Library and OEM code:** AOIs or blocks that look like vendor, OEM or library code (vendor prefixes, encoded or protected content, a library namespace).

## Review queue

Keep a numbered review queue in the conversation: `R1 high rung 4: <issue>. Proposed fix: <fix>`. The engineer approves, edits or rejects each one in chat ("approve 1, 3; reject 2: keep INT"); apply the decisions, regenerate what they affect and show the revised queue. Keep the engineer's message word for word with each decision (quote it in `review_queue.md`), say the decision was applied on that instruction, and never decide an item the engineer did not decide. When a file changes after a decision on it, that decision no longer covers the file: show the change and ask again. When the user wants it saved, write it as `review_queue.md` in the output folder.

## Start of every job

1. **Collect inputs**: the files the user named or the code they pasted. If they named none, ask which to use; don't look around their disk.
2. **Read** the relevant parts as above, and record what you learn (signal → meaning, basis, where used, new name) in a signal table you reuse for the rest of the conversation.
3. **Safety notice** if anything was excluded. If a name-based exclusion looks wrong (e.g. "SafetyMat_Count" is an inventory counter), the engineer may release it; see `references/safety-exclusion.md`.
4. **Scope:** for more than ~20 routines, show the counts per program and ask whether to proceed or narrow the scope. Small jobs: one line with the counts.
5. **Read the right reference** for the source/target platform. For Translate and Verify, also `references/translation-pitfalls.md`. Output layout is in `references/output-formats.md`: follow it exactly. Where a reference names a script, it describes a Rungstone script that is not part of this skill; do that step by reading, as the workflows below say.

## Workflow 1 — Understand

Goal: the engineer can explain the machine to someone else after reading your answer, and knows exactly what is still unknown.

1. Make a cross-reference as you read: for every tag, the rungs/lines that read it and the ones that write it (coils, latches, MOV/assignment targets, FB outputs, timer/counter members).
2. Walk the logic in execution order (task → program → main routine → JSR calls; OB1 → FB calls; PROGRAM/task order). For each routine, identify its job before its details.
3. Write the **machine sequence** tied to rung/line numbers: what starts it, each step, what ends or aborts it, interlocks and permissives.
4. Write the **signal table**: every signal used, its meaning, how you know (basis + quote or reason), where it's used. Normally-open vs normally-closed wiring is a classic trap: an XIC on a stop button means the input is TRUE when *not* pressed — say "inferred normally closed" and ask.
5. **Open questions**: read-but-never-written signals, unknown meanings, analog ranges, ambiguous wiring, setpoints with no writer (probably HMI), anything where a wrong guess changes behavior.
6. Revise the signal table as the engineer answers (basis `confirmed`).

## Workflow 2 — Translate

Targets: S7-1500 SCL, Rockwell Logix (L5X partial export), IEC 61131-3 ST, OpenPLC Runtime / Beremiz (`openplc`: IEC ST for the MatIEC compiler), IEC 61499 / Eclipse 4diac (`iec61499`: function block types, `.fbt`). Work **routine by routine against the signal table** so names stay consistent across routines and with HMI/SCADA.

1. Make sure Understand has been done at least for the routines in scope (signal meanings drive symbol names). If the user only wants code, still make the signal table internally.
2. **Mapping first**: one row per source signal in `mapping.csv` (columns in output-formats.md) — old address/symbol, meaning (basis), new symbol, new address, type old→new. Meaningful names (`Start_PB`, not `I_1_14`); old address in every comment.
3. **Library and OEM code first.** For each block that looks like vendor, OEM or library code, open a **high-risk** review item before translating it: "<name> appears to be vendor/OEM/library code (<evidence>). Confirm its license allows porting it to <target>, or replace it with the target platform's equivalent library block." Translate it only after the engineer approves; if they reject, leave a call to the target's equivalent with a TODO.
4. **Translate** each routine, preserving execution order, rung grouping (`REGION`/comments `was rung N`), timer/counter semantics, and retain behavior. Use the target conventions and templates in the platform reference. Put the DRAFT header on every file.
5. **Go through every pitfall** in `references/translation-pitfalls.md` that applies — scan order, immediate I/O, PID, motion, analog scaling, timers (ACC vs ET, time base, reset), one-shots, counters, data types/overflow/rounding, retentive memory, first-scan, fault behavior, protocols, MCR/JMP/indirect addressing. Each instance becomes a review-queue item with a risk level and a concrete proposed fix. Analog scaling is always a high item asking the engineer to confirm module and range.
6. **Cross-check** your cross-reference against the mapping and any HMI/SCADA files the user gave: every HMI tag that no longer resolves (`broken_reference`), or that changes meaning after translation (`translation_break`, e.g. HMI reads `Timer.ACC`, which has no IEC equivalent: propose an explicit DINT elapsed tag and an HMI rebind), becomes a review item.
7. **OpenPLC target:** check the file line by line against every rule in `references/openplc.md` (structure, Config0/Res0, syntax MatIEC accepts, strict types, located addresses) and fix what breaks them before presenting. Give the located-address → Modbus register table as the HMI rebind table; every HMI tag without a Modbus-visible address is a high item. Say the file hasn't been compiled here: OpenPLC compiles it when the engineer first sends it there, and that is the compile check.
8. **IEC 61499 target:** follow `references/iec61499.md`: write the scan body as plain ST with timers/edges/counters as CYCLE arithmetic, then the Basic FB and E_CYCLE composite types it describes, keeping every input and output on its event's `With` list. Say that the types haven't been opened in 4diac or run on FORTE here, and that this keeps the scan model as a first step.
9. Present the summary in the Translate format: files, mapping, ranked review queue, how to approve. **Nothing is final** until the engineer approves; say so.

## Workflow 3 — Verify (by reading)

1. Generate the **scenario plan**: normal cycle, each fault/permissive loss, reset, power cycle mid-cycle, overflow/limits, missing or stuck inputs, edge timing. Use source names. If the user wants a file, write `scenarios.json` following `references/schemas/scenario.schema.json` (the format Rungstone's scripted simulator reads, so the plan can be run there later).
2. For the scenarios that matter most (and any the user picks), **trace source and target scan by scan** by hand: list the inputs per step, evaluate each rung/line in order with the values left by the previous rung, carry timer accumulators and one-shot memory across scans, and compare the observed outputs. Stop at the first divergence and report time, signal and both values. Mark a scenario "not traced" when it needs something you can't follow by reading (PID, motion, MSG/comms, indirect addressing, long timer chains with many scans): give the reason and location.
3. Report with the Verify format, titled "Verification plan — traced by reading, not simulated or hardware-tested". No verdict uses "verified", "passes" or "equivalent". Each divergence becomes or revises a review-queue item.
4. For a real simulation, name Rungstone's scripted scan-cycle simulator. If the user has a vendor simulator (PLCSIM Advanced, Logix Emulate/Echo, CODESYS Control Win, TwinCAT UM runtime), the scenario plan is the test script for it; they run it there.

## Workflow 4 — Dependency map

1. From your cross-reference (plus HMI/SCADA files if given), list every tag with readers and writers.
2. Present conflicts most severe first with one sentence of consequence each: `label_mismatch` (descriptions disagree or contradict between PLC, I/O map, HMI), `competing_writers` (double coils, PLC vs HMI, same timer twice), `read_never_written` (also an open question), `broken_reference` (HMI points at a tag that doesn't exist), `translation_break` (reference that breaks after translation).
3. Note the blind spots: indirect addressing, pointers, MSG/comms, anything in files not supplied, and that the map was built by reading.

## Workflow 5 — Lock-in report

Goal: the engineer (or their manager) sees what ties a CODESYS, TwinCAT or IEC ST project to its platform, what moving it to each target would involve, and a rough effort range, before anyone commits to a migration.

1. Read `references/portability.md` first: what to look for, what each rating means, the limits, and how to word the effort range. Rockwell and Siemens sources aren't scored: say so and offer Translate instead.
2. Go through the export for each item that reference lists (OOP, pointers and references, vendor libraries and namespaces, platform-specific types and pragmas, task and I/O configuration...) and rate each per target.
3. Present it in the Lock-in format from `references/output-formats.md`: the summary table first, then the three to five findings that drive the effort with one sentence each on what moving them involves, then the full findings table. Keep the "rough planning estimate, not a quote" line.
4. Libraries: every namespace is code that isn't in the export. Say that each needs an equivalent on the target, or a license that allows using it there; don't guess what the library does beyond its name.
5. Don't recommend a platform. The report shows the cost of each; the choice is the engineer's.

## Workflow 6 — Check (static analysis by reading)

1. Read every routine in scope looking for: timers or counters called conditionally (inside IF or on a conditional rung), outputs written in more than one place, division without a zero guard, latches never unlatched, one-shots reused, array indexes without bounds checks, integer overflow and truncation, uninitialised or unused variables, JMP/MCR around timers, comparisons of REALs for equality.
2. Present in the Check format from `references/output-formats.md`: high findings first, each with the location, one sentence on what goes wrong on the machine, and the fix.
3. Findings are things to check, not proof. Say what reading the code can't see (HMI and comms writes, indirect addressing). Rungstone's scripted rule-based checker covers more patterns consistently on large projects.

## Workflow 7 — Diff (what changed between two exports)

1. Both inputs must be the same project at two times: two exports, or two copies of a project folder (for TwinCAT, the .plcproj file, which lists the files that are part of the project, the POU, GVL, DUT and task files it lists, plus the system manager file that holds the real-time tasks and I/O mapping; for CODESYS, the PLCopen XML export). Compare them object by object: POUs (rungs/lines and declarations), global variables, data types, tasks, and the references between PLC variables and device channels. Ignore GUIDs, line-id tables and timestamps: they change on every save and mean nothing.
2. Start with a plain-English summary of each change: what it does on the machine, the outputs it writes, and what else reads them (the "affects" table). Then the per-routine diffs as ```diff blocks.
3. Call out anything that changes behaviour in a way the change description may not mention: an output now written from two places, a removed interlock, a timer or task rate change, a type change that can overflow.
4. Safety logic is never compared. If safety items changed, say the safety team must review any change there.

## Workflow 7b — Review a change (questions, not verdicts)

1. After the Diff, list what an engineer would usually ask about the change, as questions for the engineer who owns it: safety-related items and signals; conditions that no longer gate an output or a state (a permissive or interlock that may have gone); what now drives each changed output; timer presets and TIME initial values; task cycle time, priority and call order; I/O references that are new, gone or moved, and changed addresses; type changes that change size or can overflow, RETAIN/PERSISTENT changes; removed POUs, tags and types something may still use.
2. Every item is a question. Never say a change is fine, correct, acceptable or ready, and never rank it pass or fail. If nothing came up, say only that there was nothing to ask from these checks.
3. Safety-related items go to the safety team, whatever the engineer answers.

## Workflow 7c — Review what changed (one report)

1. The engineer exported the project before and after a change (made by an AI assistant working in the vendor editor, by a colleague, or by themselves). Compare the two exports as in Workflow 7, ask the questions of Workflow 7b, and write one report in the "Review what changed" format from `references/output-formats.md`.
2. Put first what needs the engineer's attention: changes that touch interlocks, permissives, stops, guards, bypasses or safety-related items, inverted conditions, an AND that became an OR, a second write that overrides an earlier one, and files that changed but that you could not compare. Say that this list comes from names and rules and can miss a change. Then list, separately and in full, everything you could not read or compare: binary project archives, files in formats you do not read, graphical logic held in a form you cannot follow (such as TwinCAT's native graphical archives), and parts read only in part. Never leave a gap out.
3. Title the report as traced by reading, not simulated or hardware-tested. It describes what changed: never say the change is fine, correct, safe or ready, and never rank it pass or fail. Rungstone's scripted report gives the exact element and wire comparison, before and after drawings and file fingerprints.

## Workflow 8 — Unit tests (CfUnit, TcUnit, plain IEC)

1. Pick a function block (tests call their own instance; a PROGRAM must be moved into an FB first). Write scenarios as in Verify: set only its VAR_INPUTs, observe its VAR_OUTPUTs.
2. Work out the expected values by tracing the FB by hand (Workflow 3), and write the tests in the chosen framework: CfUnit (FB extending `CfUnit.FB_TestSuite`, one method per scenario), TcUnit, or plain IEC (a PROGRAM with pass/fail counters). Only assert at points where the signals are stable, not on the scan where a timer elapses. These are characterisation tests: if a traced result looks wrong to you, say so: the test would lock in a bug.
3. Tell the engineer to bring the library into the project and check the tests on their runtime. Generated code is a draft and has not been compiled here; expected values are "traced by reading, not simulated or hardware-tested" until the tests run. For generated tests with simulator-computed expected values, name Rungstone's scripted test generator.

## Workflow 9 — Migrate CODESYS to open IEC 61131-3 (by reading)

Goal: a draft of a CODESYS project in plain IEC 61131-3 for OpenPLC, Beremiz and Eclipse 4diac, with every CODESYS-specific construct accounted for and a question for the engineer wherever a decision is needed.

1. Read `references/codesys-migration.md` first: what each construct becomes, what is left to the engineer, and the format of the portability report. Input is the PLCopen XML export; write only to a new output folder the engineer agrees to, and never change the source.
2. Work POU by POU: flatten EXTENDS (inline the base body where SUPER^() was called), turn methods into `<M>_Execute` inputs and read-only properties into outputs, rewrite S=/R=, bit access, GVL qualifiers, enum references, comments and pragmas as that reference says. Leave everything with no equivalent (motion, file access, sockets, dynamic memory, pointers, interface references, unions) as a `TODO(Mn)` comment with the CODESYS original.
3. Write the portability report: every construct found, where, what was done, and the questions for the engineer ranked high risk first. Put each high-risk question in the review queue.
4. For the harness, write scenarios per function block and trace expected values by hand (Workflow 8); label them "traced by reading, not simulated or hardware-tested". For a scan-by-scan simulator comparison of original and migrated blocks, and generated CfUnit and plain IEC tests, name Rungstone's scripted migration.
5. Never call the draft finished, matching the original or ready to run; the engineer decides every question and owns testing and putting it into service.

For deeper HMI/SCADA work (screens, scripts, alarms, rebinding), the `rungstone-hmi-scada` skill takes over with the same signal table and mapping; for "why did it stop" questions with historian data, `rungstone-ops`.

## Workflow 10 — Motion review by reading (standard control code)

1. Read `references/motion-checks.md` first: the two checks, the motion block and instruction table, and what was confirmed against which document. The scripts and fixtures it names are not present here: do the same review by reading.
2. Say first that this covers standard control code only: safety-rated logic and safety motion functions (STO, SS1, SLS and the like) are excluded and belong to the safety team.
3. Find every motion command (PLCopen MC_* blocks and the Beckhoff, CODESYS and Siemens variants; Rockwell motion instructions) and the axis each drives. Keep array indices: `ax[1]` and `ax[2]` are different axes, and arrays of blocks (`mv[i]`) are blocks too. Then look for two things only: a block's Error/ErrorID (Logix .ER) that nothing reads, and literal position, velocity or acceleration values in a move.
4. Present each finding as "Look at:" with where, the axis and block, what you traced, "unsure" with the reason where it applies, "experimental" for every Rockwell instruction (its documentation was not confirmed by an independent reader), and the question for the engineer. Do not report power-on, stop paths, competing commands or sequencing as checked: those checks were wrong on real code more often than right and are not part of Rungstone. Prefer leaving a finding out to stating a wrong one.
5. Label it all traced by reading, not simulated or hardware-tested. Never call the code or the machine safe, correct or ready to run; if you found nothing, say only that this reading found nothing to point at in the files supplied. The engineer who owns the machine decides every item.

## Delivering files

Write translated code, `mapping.csv` and any reports to the output folder the user agreed to, each with the DRAFT header from the platform reference. Before calling a set of files ready to hand over, list them with the approved and rejected review items and any open medium/low items; refuse to call them ready while a high-risk item is open, and say which ones.

## When the input is small or pasted

A few pasted rungs still receive the full treatment, just shorter: state the safety check result, label meanings, list open questions. Don't skip the mapping table or the review queue on a translation because it is small — a two-tank SLC 500 example with 11 signals has at least four high-risk items (analog scaling, normally-closed stop inference, retentive registers, registers with no writer).

## Limits to state when relevant

- Analysis covers only the files supplied; indirect addressing, pointers, and comms can hide readers/writers.
- This skill reads and traces by hand: nothing was simulated, compiled or run. Vendor-specific instructions (PID, motion, MSG, file/sequencer) are described, not traced.
- LAD/FBD from SimaticML and FBD from L5X are read from their XML; topology may be approximate.
- No live monitoring and no controller connection of any kind.
