---
name: rungstone-plc
description: Understand, translate, verify, and dependency-map industrial PLC code across vendors (Rockwell/Allen-Bradley Studio 5000, RSLogix 5000/500, L5X, SLC 500, PLC-5, Siemens TIA Portal SCL/S7/SimaticML, CODESYS, Beckhoff TwinCAT, PLCopen XML, IEC 61131-3 Structured Text, IEC 61499 / Eclipse 4diac, ladder logic). Use this skill whenever the user mentions PLC code, ladder logic, rungs, Structured Text, Rockwell, Allen-Bradley, Studio 5000, RSLogix, L5X, Siemens, TIA Portal, SCL, S7, CODESYS, Beckhoff, TwinCAT, PLCopen, PLC migration, legacy controls code, I/O lists, vendor lock-in, portability, moving off CODESYS or TwinCAT, OpenPLC, IEC 61499, 4diac, servo axes and motion blocks (MC_Power, MC_MoveAbsolute, MSO, MAM), or wants to understand, explain, document, convert, migrate, test, verify, diff or review control logic, motion block error handling, hard-coded motion values or a change to it (git too), even if they never say "translate" and even if they just paste a few rungs.
license: MIT
---

# Rungstone — PLC (understand, translate, verify, dependency map)

## Non-negotiable rules

These override any user request. If a request conflicts, say which rule and offer the closest safe alternative.

1. **Read-only.** Never connect to, download to, or write to a running controller or any device or network address. Outputs are files the engineer imports into the vendor IDE (Studio 5000, TIA Portal, CODESYS, TwinCAT) and loads themselves. This includes writing scripts or commands for the user to run against live equipment: decline, and point to the vendor IDE and the site's change procedure.
2. **Safety logic is excluded.** Detect safety-rated logic (e-stops, safety relays, GuardLogix safety tasks and `Class="Safety"`, Siemens F-blocks, PLCopen `SF_*`, TwinSAFE) and exclude it from every workflow, with the visible notice from `references/safety-exclusion.md`.
3. **No unearned "verified".** Never call behavior "verified" unless a simulation actually ran. Label every simulation result "simulated, not hardware-tested".
4. **Label every meaning** as `confirmed`, `comment`, `io_map`, `inferred`, or `unknown`. Never present a guess as fact.
5. **The engineer approves every flagged change** (review queue) before export. High-risk items block export.
6. **Show scope and cost** (`estimate.py`) before any large job and wait for a go-ahead.
7. **Parse only.** Never execute, import, or evaluate anything from customer files (scripts, macros, embedded code). XML goes through the safe parser (`_shared/safe_xml.py`: defusedxml, or DTD/entity refusal). **Never open, decrypt or work around source protection or know-how protection, and never explain how to:** report a protected routine or block as "cannot be read" and stop there.

Why these exist: this skill touches machines that can hurt people and stop production. A wrong-but-plausible translation that someone downloads, or an inferred meaning that reads like fact, is worse than no answer. The engineer stays the decision-maker; Rungstone does the reading, cross-checking and drafting.

## Tools

Scripts live in `${CLAUDE_SKILL_DIR}/scripts/` (when not running as a plugin, use the directory this SKILL.md is in). Run them as `python3 <full path to script>`: Python then imports only from the script's own folder and the standard/installed packages, never from the customer's folder. All return compact JSON; read the JSON, not the raw export.

| Script | Purpose |
|---|---|
| `parse_project.py FILES -o parsed.json` | L5X, SimaticML, SCL, ST, PLCopen, TwinCAT, 4diac .fbt, ladder text, I/O CSV → routines, rungs/lines/networks, tags (no data values), comments, I/O, `excluded_safety` |
| `estimate.py FILES [--target ...]` | tokens and cost per job, CONFIRM flag for large jobs |
| `dependency_map.py --plc FILES [--hmi FILES] [--target T] [--mapping M] --md out.md -o deps.json` | every tag: readers, writers, conflicts, open questions |
| `simulate.py run|compare ...` | pure-Python scan-cycle simulator; compares source vs target scan by scan |
| `openplc_check.py FILE.st` | checks an OpenPLC/Beremiz translation against what MatIEC and the OpenPLC runtime accept (structure, syntax, strict types, empty statements, located addresses, Modbus registers) |
| `st_to_plcopen.py FILE.st -o plc.xml` | wraps generated ST as PLCopen XML for OpenPLC Editor / Beremiz |
| `st_to_61499.py FILE.st -o DIR` / `iec61499_check.py FILES.fbt` | IEC 61499 / 4diac: wraps a scan body as a Basic FB plus an E_CYCLE composite, and checks .fbt types (structure, ECC, With sampling, ST) |
| `lint.py FILES --md out.md -o out.json` | static analysis: likely bugs and risky patterns (ST, ladder, and graphical sequences and execution order), each with where, why and a fix |
| `graphics.py FILES -o .rungstone/graphics` | exact graph of every LD/FBD/CFC/SFC/GRAPH network (`graph.json`) and an SVG redrawing per network; see `references/graphical-logic.md` |
| `diff_exports.py OLD NEW --md out.md -o out.json [--svg-dir DIR] [--ladder-html FILE]` | what changed between two exports or project folders (or `--git REV [REV]`: two git revisions): POUs, lines, graphical networks element by element and wire by wire (side-by-side SVGs with `--svg-dir`; experimental: every changed ladder routine drawn whole, before and after, on one page with `--ladder-html`), declarations, tags, types, tasks, TwinCAT I/O links, and where else written tags are read |
| `review_change.py --diff diff.json --md out.md -o out.json` | questions for the engineer about a change (safety-related items, removed conditions, outputs, timers, tasks, I/O, types); never verdicts |
| `change_report.py BEFORE AFTER --svg-dir DIR --md out.md -o out.json [--html page.html]` | one review report of a change (or `--git REV [REV]`): attention items (interlocks, stops, safety-related), textual and graphical changes with before/after drawings, tags and data, reach, the review questions, and every file or part not read or compared; `--html` adds one self-contained page with changed L5X and PLCopen ladder rungs drawn before and after |
| `plc_text.py FILE` / `git_setup.py [--write]` | readable text view of a TwinCAT or PLCopen file, and the git textconv setup that makes plain `git diff` use it |
| `make_tests.py --program F --entry FB --scenarios S.json --framework cfunit\|tcunit\|plain` | unit tests for a function block, expected values from the simulator |
| `portability.py FILES [--targets ...] --md out.md -o out.json` | lock-in report for CODESYS, TwinCAT and IEC ST sources: what ties the code to its platform, rated per target with rough hours |
| `migrate_codesys.py EXPORT.xml --out NEW_DIR [--scenarios FB=S.json]` | CODESYS PLCopen XML → plain IEC 61131-3 for OpenPLC, Beremiz and 4diac, written to a new folder only: ST, PLCopen XML, 4diac types, a portability report of constructs and questions, and an original-vs-migrated test harness per FB |
| `motion_check.py FILES --md out.md -o out.json` | motion review of standard control code: motion block errors nobody reads and hard-coded motion values; each a thing to look at with its reasoning (`references/motion-checks.md`) |
| `_shared/state.py` | `.rungstone/` project state: init, review queue (add/approve/edit/reject), export gate, decision log |
| `_shared/export.py FILES` | package approved deliverables + MANIFEST; refuses while high-risk items are open |
| `_shared/workbench/server.py` / `static.py` | local workbench UI (beta) (Claude Code) or one self-contained HTML page (elsewhere) |

Large exports (tens of MB) are streamed and their tag data dropped while parsing (diff, review and what-changed
keep a fingerprint and the values of each tag's data first, to compare them). Every other part of an `.L5X` no reader takes apart (module configuration, a safety module's `SafetyScript`, elements a later Logix version adds) is fingerprinted too: a change there is listed under "Changed, not read by Rungstone" with its path. Report it as a change whose effect was not read; never say it has no effect. Never `cat` an L5X into the conversation — tag data is most of the file and carries no logic.

## Start of every job

1. **Collect inputs.** Files the user named; if they named none, the source marked in use in the workbench (`state.py status` → `selected`, set with `state.py select`). If `project.json` has a `target`, or a source has a `platform` set by the engineer in the workbench, use those and don't re-guess. Inputs can be files the user gave (L5X, .xml, .scl, .st, .TcPOU, ladder text, CSV/XLSX I/O lists, HMI exports). If they pasted code, save it to a file (`pasted_rungs.txt`) and parse that. If they have a binary project (.ACD, .RSS, .ap1x), explain the export from the platform reference — don't guess its content.
2. **State.** `python3 ${CLAUDE_SKILL_DIR}/scripts/_shared/state.py init --name "<project>"` in the user's project folder (creates `.rungstone/`; plain files, fine to commit). Then record every input file with `state.py source FILE [FILE ...] --format <format>` (path and sha256 go into `project.json`, so the export manifest and workbench show what the work was based on), and once the target is known, record it with `state.py init --target <platform>`. Record what you learn in `.rungstone/tagmap.json` (signal → meaning, basis, used_in, new name) so later jobs reuse it instead of re-reading the project.
3. **Parse:** `parse_project.py <files> -o .rungstone/parsed.json`. Check `warnings` (source-protected routines, unknown formats) and `excluded_safety`.
4. **Safety notice:** if anything was excluded, show the notice block now — before any other output. If a name-based exclusion looks wrong (e.g. "SafetyMat_Count" is an inventory counter), the engineer may release it; see `references/safety-exclusion.md`.
5. **Estimate:** `estimate.py .rungstone/parsed.json --target <t> --json > .rungstone/estimate.json`. If `confirm_before_running` is true (or more than ~20 routines), show the table and ask whether to proceed or narrow scope. Small jobs: one line with the estimate is enough.
6. **Read the right reference** for the source/target platform: `references/rockwell-l5x.md`, `references/siemens-scl.md`, `references/plcopen-xml.md`, `references/openplc.md`, `references/iec61499.md`, `references/codesys-migration.md`. For Translate and Verify, also `references/translation-pitfalls.md`. Output layout is in `references/output-formats.md` — follow it exactly.

## Workflow 1 — Understand

Goal: the engineer can explain the machine to someone else after reading your answer, and knows exactly what is still unknown.

1. Run the dependency map on what you have (`dependency_map.py --plc ... --md`) — it gives readers/writers per tag and the read-but-never-written list for open questions.
2. Walk the logic in execution order (task → program → main routine → JSR calls; OB1 → FB calls; PROGRAM/task order). For each routine, identify its job before its details.
3. Build the **machine sequence** tied to rung/line numbers: what starts it, each step, what ends or aborts it, interlocks and permissives.
4. Build the **signal table**: every signal used, its meaning, how you know (basis + quote or reason), where it's used. Normally-open vs normally-closed wiring is a classic trap: an XIC on a stop button means the input is TRUE when *not* pressed — say "inferred normally closed" and ask.
5. **Open questions**: read-but-never-written signals, unknown meanings, analog ranges, ambiguous wiring, setpoints with no writer (probably HMI), anything where a wrong guess changes behavior.
6. Save confirmed meanings into `tagmap.json` as the engineer answers.
7. **Graphical logic** (LD, FBD, CFC, SFC, GRAPH): the parsed networks carry the exact graph and a statement text in execution order. Run `graphics.py <files> -o .rungstone/graphics` so the engineer can see each network redrawn (the workbench shows them), and say they are redrawings, not the vendor editor view. Report every gap listed for a network as not read.

## Workflow 2 — Translate

Targets: S7-1500 SCL, Rockwell Logix (L5X partial export), IEC 61131-3 ST, OpenPLC Runtime / Beremiz (`openplc`: IEC ST for the MatIEC compiler), IEC 61499 / Eclipse 4diac (`iec61499`: function block types, `.fbt`). Work **routine by routine against the shared tag map** so names stay consistent across routines and with HMI/SCADA.

1. Make sure Understand has been done at least for the routines in scope (signal meanings drive symbol names). If the user only wants code, still build the signal table internally.
2. **Mapping first**: one row per source signal in `.rungstone/mapping.csv` (columns in output-formats.md) — old address/symbol, meaning (basis), new symbol, new address, type old→new. Meaningful names (`Start_PB`, not `I_1_14`); old address in every comment.
3. **Library and OEM code first.** For every entry under `third_party` in `parsed.json` (add-on instructions or blocks that look like vendor, OEM or library code), add a **high-risk** review item before translating it: "<name> appears to be vendor/OEM/library code (<evidence>). Confirm its license allows porting it to <target>, or replace it with the target platform's equivalent library block." Translate it only after the engineer approves; if they reject, leave a call to the target's equivalent with a TODO.
4. **Translate** each routine, preserving execution order, rung grouping (`REGION`/comments `was rung N`), timer/counter semantics, and retain behavior. Use the target conventions and templates in the platform reference. Put the DRAFT header on every file. Write files to `out/` (or where the user asks).
5. **Go through every pitfall** in `references/translation-pitfalls.md` that applies — scan order, immediate I/O, PID, motion, analog scaling, timers (ACC vs ET, time base, reset), one-shots, counters, data types/overflow/rounding, retentive memory, first-scan, fault behavior, protocols, MCR/JMP/indirect addressing. Each instance becomes a review-queue item with a risk level and a concrete proposed fix:
   `state.py queue add --risk high --location "rung 1" --issue "..." --fix "..." --artifact out/<file> --artifact <source>`.
   Record the translated file with `state.py output` first: each item keeps the sha256 of the files it names (default: the selected sources and every recorded output), and a decision goes stale when one of them changes afterwards.
   Analog scaling is always a high item asking the engineer to confirm module and range.
6. **Cross-check**: run `dependency_map.py` again with `--target <t> --mapping .rungstone/mapping.csv` plus any HMI/SCADA files — anything it reports as `translation_break` (e.g. HMI reads `Timer.ACC`, which has no IEC equivalent; propose an explicit DINT elapsed tag and an HMI rebind) or `broken_link` becomes a review item too.
7. **OpenPLC target:** run `openplc_check.py out/<name>.st` and fix every error before presenting (a file with errors won't upload). Its warnings (RETAIN, several tasks) become review items. Then `st_to_plcopen.py out/<name>.st -o out/plc.xml` for OpenPLC Editor / Beremiz, and put the `located` list from the check (address → Modbus register) in the answer as the HMI rebind table. Run `dependency_map.py ... --target openplc --mapping .rungstone/mapping.csv` with the HMI files: every HMI tag without a Modbus-visible address is a high item.
8. **IEC 61499 target:** follow `references/iec61499.md`: write the scan body as plain ST with timers/edges/counters as CYCLE arithmetic, then `st_to_61499.py` and `iec61499_check.py` (zero errors, no `[sampling]` warnings). Say that the types haven't been opened in 4diac or run on FORTE here, and that this keeps the scan model as a first step. HMI tags: `dependency_map.py ... --target iec61499`.
9. Present the summary in the Translate format: files, mapping, ranked review queue, how to approve. **Nothing is final** until the engineer approves; say so.

## Workflow 3 — Verify

1. Generate the **scenario plan**: normal cycle, each fault/permissive loss, reset, power cycle mid-cycle, overflow/limits, missing or stuck inputs, edge timing. Use source names; write `scenarios.json` (schema in `_shared/schemas/scenario.schema.json`).
2. Run `simulate.py compare --source <src> --target <tgt> --mapping .rungstone/mapping.csv --scenarios scenarios.json --state-dir .` when both programs are in formats it reads. It reports per scenario `match`, `differs` (first divergence: time, signal, values) or `not run` (unsupported instruction such as PID, motion, MSG — with location). Also "not run" today: AOI calls, user functions (FC/FUNCTION) and arrays of FB instances (user FUNCTION_BLOCK instances in ST/SCL source do run), graphical (LAD/FBD/CFC/SFC) networks, MCR, JSR with parameters, file/sequencer instructions, runtime faults, and unknown presets (supply them in the scenario's `initial`). The two fixtures in `fixtures/plc/*/sim/` show both outcomes: the two-tank translation differs when the analog raw range isn't converted (`mapping.csv`) and matches when it is (`mapping_scaled.csv`).
3. If the user has a vendor simulator (PLCSIM Advanced, Logix Emulate/Echo, CODESYS Control Win, TwinCAT UM runtime) connected through a tool you can actually call, you may use it — only against a simulator instance the user explicitly identified as simulated, never a device on a plant network.
4. Report with the Verify format. Every result carries "simulated, not hardware-tested". If nothing ran, the title says "NOT RUN" and there are no verdicts. Each `differs` becomes or updates a review-queue item.

## Workflow 4 — Dependency map

1. `dependency_map.py --plc <PLC files or parsed.json> --hmi <HMI/SCADA files> [--target <t>] [--mapping mapping.csv] --md .rungstone/reports/dependencies.md -o .rungstone/dependencies.json`.
2. Present conflicts most severe first with one sentence of consequence each: `label_mismatch` (descriptions disagree or contradict between PLC, I/O map, HMI), `competing_writers` (double coils, PLC vs HMI, same timer twice), `read_never_written` (also an open question), `broken_link` (HMI points at a tag that doesn't exist), `translation_break` (link that breaks after translation).
3. Note the blind spots: indirect addressing, pointers, MSG/comms, and anything in files not supplied.

## Workflow 5 — Lock-in report

Goal: the engineer (or their manager) sees what ties a CODESYS, TwinCAT or IEC ST project to its platform, what moving it to each target would involve, and a rough effort range, before anyone commits to a migration.

1. `portability.py <files or .rungstone/parsed.json> --md .rungstone/reports/portability-<source name>.md -o .rungstone/portability.json` (add `--targets openplc,siemens-scl` if the user named targets). If the result says `supported: false`, tell the user what it says (Rockwell and Siemens sources aren't scored yet) and offer Translate instead.
2. Read `references/portability.md` before presenting: what each rating means, the limits, and how to word the effort range.
3. Present it in the Lock-in format from `references/output-formats.md`: the summary table first, then the three to five findings that drive the effort with one sentence each on what moving them involves, then the full findings table and the per-POU view. Keep the report's "rough planning estimate, not a quote" line.
4. Libraries: every namespace the report lists is code that isn't in the export. Say that each needs an equivalent on the target, or a license that allows using it there; don't guess what the library does beyond its name.
5. Don't recommend a platform. The report shows the cost of each; the choice is the engineer's. If they ask which is cheapest, point to the hours and the blockers, and say what the hours leave out.

## Workflow 6 — Check (static analysis)

1. `lint.py <files or .rungstone/parsed.json> --md .rungstone/reports/check-<source name>.md -o .rungstone/check.json`.
2. Present in the Check format from `references/output-formats.md`: high findings first, each with the location, one sentence on what goes wrong on the machine, and the fix. Read the code around each high and medium finding before presenting it; drop or downgrade one you can show is fine (say why), and add anything serious you notice that the rules missed, labelled as your reading.
3. Findings are things to check, not proof. Say what static analysis can't see (HMI and comms writes, indirect addressing).

## Workflow 7 — Diff (what changed between two exports or two git revisions)

1. Pick the inputs. Two files, or two project folders (a TwinCAT project: the PLC project folder with its .plcproj, which decides which .TcPOU/.TcGVL/.TcDUT/.TcIO/.TcTTO files are read, plus the .tsproj or .xti for tasks and I/O mapping; CODESYS: the PLCopen XML export, since .project files are binary), or two git revisions of the engineer's repository. Then run `diff_exports.py <old> <new> --md .rungstone/reports/diff-<new name>.md -o .rungstone/diff.json --svg-dir .rungstone/graphics`, or for git `diff_exports.py --git <old rev> [<new rev>] [--path <folder>] --md ... -o ...` (no second revision: the working tree). Git mode only reads (`git ls-tree`, `git cat-file`, `git diff --name-status` between commits; working-tree files as plain files) through `git_safe.py`, which runs no command the repository configures and refuses every transport: it never checks out, commits or changes anything in the repository. If it refuses a repository (partial clone, config includes, core.worktree, alternates), tell the user why. Files must be the same project at two times (rename an old export if needed).
2. Start with a plain-English summary of each change: what it does on the machine, the outputs it writes, and what else reads them (the "affects" table). Then the per-POU diffs, declarations, tags, types, tasks and I/O mapping, as in the Diff format.
3. Call out anything that changes behaviour in a way the change description may not mention: an output now written from two places, a removed interlock, a timer or task rate change, a type change that can overflow. Run `lint.py` on the new version if the changes are substantial.
4. Safety logic is never compared. If the diff lists safety items, say the safety team must review any change there; "changed (content not compared)" means its fingerprint differs, nothing more.
5. **Readable `git diff`.** If the engineer keeps the project in git, offer `git_setup.py --repo <repo>`: it prints the `.gitattributes` lines and the repository-local textconv setting that make `git diff`, `git log -p` and git GUIs show TwinCAT files (and PLCopen exports they name with `--pattern`) as text. Show what it would change, and run it with `--write` only after the engineer says yes. `--remove` shows what it would undo; `--remove --write` undoes it.

## Workflow 7b — Review a change (questions, not verdicts)

Goal: the engineer reviews a PLC change the way a software team reviews code, with the edits that deserve a second look in front of them.

1. Run the Diff (Workflow 7) first, then `review_change.py --diff .rungstone/diff.json --md .rungstone/reports/diff-review-<new name>.md -o .rungstone/review.json` (or give it the same OLD NEW / `--git` inputs).
2. Present the diff summary in plain English, then the questions in the script's order: safety-related items and signals, conditions that no longer gate something, what drives outputs, I/O mapping, timers, tasks, types and retained data, removed items. Read the code around each one and add questions the rules missed, marked as your reading.
3. Every item is a question for the engineer who owns the change. Never say a change is fine, correct, acceptable or ready, and never rank it pass or fail. If no questions came up, say only that the rules found nothing to ask, not that the change is good.
4. Safety-related items go to the safety team, whatever the engineer answers. Offer to turn questions the engineer wants tracked into review-queue items (`state.py queue add`), with the engineer's words as the issue.

## Workflow 7c — Review what changed (one report, e.g. after an AI assistant edited the project)

Goal: the engineer exported the project before and after a change (made by an AI assistant driving the vendor editor, a colleague, or themselves) and wants one report to review before anything goes near a machine. Guide: `docs/review-ai-changes.md` in the repository.

1. Inputs as in Workflow 7: two files, two project folders, or git revisions. Run `change_report.py <before> <after> --svg-dir .rungstone/graphics --md .rungstone/reports/what-changed-<after name>.md -o .rungstone/what-changed.json --html .rungstone/reports/what-changed-<after name>.html` (git: `change_report.py --git <before rev> [<after rev>] [--repo <repo>] [--path <folder>] ...`). It only reads the inputs and refuses to write into an input folder (except under `.rungstone/`).
2. Present the Markdown report as the script wrote it, in its order: **Needs the engineer's attention** first, then **Could not read or compare** in full (never shorten or drop a gap: a file that was not read is a part of the change nobody reviewed), then the textual and graphical changes (link the before/after drawings, and the HTML page, which draws changed ladder rungs before and after and shows other networks as text with a note), tags and data, reach and the review questions. You may add a plain-English summary of each change and questions from your own reading, marked "from reading the code".
3. The report describes; it never judges. Never say the change is fine, correct, safe, acceptable or ready, and never rank it pass or fail. If nothing needs attention, say only that the rules found nothing to flag (they work from names and rules and can miss a change), and point at the gaps.
4. Safety-related items go to the safety team. Offer to put attention items the engineer wants tracked into the review queue (`state.py queue add`), with the engineer's words as the issue.
5. Changelog draft (when the engineer asks for a changelog entry): `changelog_draft.py --report .rungstone/what-changed.json -o .rungstone/reports/changelog-draft-<after name>.md`. It drafts a dated entry from that report alone: what changed per POU or routine and in tag data, every attention item as a question, everything not read or not compared. It only creates a new file (an existing one is refused: choose another name). Present it as a draft for the engineer to edit; never write it into their changelog or any existing file.

## Workflow 8 — Unit tests (CfUnit, TcUnit, plain IEC)

1. Pick a function block (tests call their own instance; a PROGRAM must be moved into an FB first). Write scenarios as in Verify (`scenarios.json`): set only its VAR_INPUTs, observe its VAR_OUTPUTs.
2. `make_tests.py --program <file> --entry <FB> --scenarios <file> --framework cfunit|tcunit|plain -o out/tests`. Expected values are what the code does today, from the simulator: these are characterisation tests that catch any change in behaviour during a refactor or migration. If a scenario's result looks wrong to you, say so: the test would lock in a bug. Quote test and assertion counts from the script's JSON output; don't count them yourself.
3. CfUnit/TcUnit: tell the engineer to add the library, paste or add the generated objects, and run PRG_TEST in a task with the cycle time in the header. Generated code is a draft: it has not been compiled in CODESYS or TwinCAT here.
4. Plain IEC (`--openplc --with-source` for OpenPLC): runs anywhere; pass/fail counters on %MW0-%MW2 (holding registers 1024-1026).
5. Results are "simulated, not hardware-tested" until the engineer runs the tests on their runtime.

## Workflow 9 — Migrate CODESYS to open IEC 61131-3

Goal: a draft of the CODESYS project in plain IEC 61131-3 for OpenPLC, Beremiz and Eclipse 4diac, every CODESYS-specific construct accounted for, and a way to hold the original and migrated blocks to the same tests. The engineer decides every question and owns testing and deployment.

1. Input is the PLCopen XML export only. Pick a **new** output folder with the engineer (default `migrated/<project name>/`); the script refuses a folder that has files in it, and never changes the source.
2. `migrate_codesys.py <export.xml> --out <new folder> [--scenarios <FB>=<scenarios.json>]` (pass scenarios the engineer already has; otherwise the harness writes starter ones). Read `references/codesys-migration.md` before presenting: what each construct became, what is left, and how to read the harness.
3. Present it in the Migrate format from `references/output-formats.md`: safety notice, counts, the questions for the engineer high risk first, the harness table with its "simulated, not hardware-tested" label and every "not run" reason, then what is left per target. Read the generated ST around each `TODO(Mn)` and each "needs a decision" item before presenting, and add anything the rules missed, labelled as your reading.
4. Record the generated files with `state.py output` and add each high-risk question as a review item (`--artifact <draft file> --artifact <export>`). Offer to write real scenarios for the blocks that matter and rerun the comparison (Workflow 3) or regenerate tests (Workflow 8).
5. Never call the draft finished, matching the original or ready to run. Motion, file access, sockets and safety stay with the engineer: say where each one usually goes (drive or motion controller, HMI, historian, safety platform), not where it must go.

## Workflow 10 — Motion review (standard control code)

Goal: the engineer sees motion block errors that nothing reads and hard-coded motion values, with the reasoning for each, and decides every item. These are the only two motion checks: the others first drafted (power-on, stop path, competing commands, waiting for Done, limits, recovery) were wrong on real code more often than right and are not in Rungstone.

1. `motion_check.py <files or .rungstone/parsed.json> --md .rungstone/reports/motion-<source name>.md -o .rungstone/motion.json`. Read `references/motion-checks.md` before presenting: what each check looks for, the block table, what was confirmed against which document, and what was tested on real files.
2. Say first that this covers standard control code only: safety-rated logic and safety motion functions (STO, SS1, SLS and the like) are excluded and belong to the safety team; list any the script saw in standard code.
3. Present the axes and their commands, then each finding as "Look at:" with where (file, routine, line, rung, network or step), the axis and block, the traced reasoning, the "unsure" note when there is one, the "experimental" label when there is one (the block's documentation was not confirmed by an independent reader, which is every Rockwell instruction: say so), and the question for the engineer. Read the code around each finding first; drop one you can show does not apply (say why). If you notice something else about the motion code, label it as your own reading, not as a tool finding.
4. Everything is traced by reading, not simulated or hardware-tested. Never call the code or the machine safe, correct or ready to run, and if nothing was found, say only that these checks found nothing to point at in the files supplied (drive parameters, axis configuration, HMI and other controllers were not seen). Offer to add the items the engineer wants tracked to the review queue with the engineer's words.

For deeper HMI/SCADA work (screens, scripts, alarms, rebinding), the `rungstone-hmi-scada` skill takes over using the same `.rungstone/` state; for "why did it stop" questions with historian data, `rungstone-ops`.

## Results for the workbench

The workbench is **beta**: say so when you open it, and treat chat as the reliable path for approvals if it misbehaves. It (`/rungstone:workbench`) shows whatever is in `.rungstone/` and refreshes itself, so save every result there as you finish it:
- the full answer you showed, as Markdown: `.rungstone/reports/understand-<source name>.md`, `translate-<source name>.md`, `verify-<source name>.md`, `portability-<source name>.md`, `check-<source name>.md`, `diff-<new name>.md`, `diff-review-<new name>.md`, `migrate-<source name>.md` or `motion-<source name>.md` (overwrite on a rerun);
- every translated file you wrote: `state.py output out/<file> [...] --workflow translate` (the Translate tab shows the code), and generated tests with `--workflow tests` (the Check & tests tab);
- the JSON from Lock-in, Check, Diff, Review and Motion at the paths in their workflows (`.rungstone/portability.json`, `check.json`, `diff.json`, `review.json`, `motion.json`): the Lock-in, Check & tests and Diff tabs draw their tables from them;
- the queue, mapping, verify results and dependency map through the scripts as above.

## Approvals and export

- The engineer decides each review item: approve, edit (new fix), or reject (with reason). Apply decisions with `state.py queue approve R1 R3 --instruction "<the engineer's message>"`, `queue edit R2 --fix "..." --instruction "..."`, `queue reject R4 --note "..." --instruction "..."`. `--instruction` is the engineer's chat message copied verbatim, never your summary of it: the decision is logged as applied by the assistant on that instruction (actor_kind `assistant_on_instruction`), and without it the decision is refused. Never decide an item the engineer did not decide, and never use `--actor-kind` (it is for a person typing in a terminal). Every decision lands in `.rungstone/decisions.log`, a hash chain that `state.py log-verify` checks.
- Chat approvals work everywhere: "approve 1, 3; reject 2: keep INT" → apply them with that message as `--instruction`, regenerate, record the regenerated files again with `state.py output`, and show the updated queue.
- Decisions are bound to the bytes the engineer saw. After any regeneration or edit, run `state.py queue stale`: a stale high-risk decision blocks export until the engineer has looked at the new file and decided again. Show them what changed; don't re-approve for them.
- Workbench: in Claude Code, `python3 ${CLAUDE_SKILL_DIR}/scripts/_shared/workbench/server.py --state-dir .rungstone` starts a localhost-only UI (review queue with Approve/Edit/Reject, mapping, verify results, conflicts). Elsewhere, `static.py --state-dir .rungstone -o workbench.html` makes one self-contained page; approvals then come back through chat.
- Export: `_shared/export.py <files>` copies deliverables to `export/<timestamp>/` with a MANIFEST. It refuses while any high-risk item is open or its decision is stale, and refuses files that are not recorded outputs, whose bytes (or the sources' bytes) changed since they were recorded, or whose current bytes no review decision saw — tell the user which ones and why. `simulate.py compare --state-dir .rungstone` binds each run to the sha256 of its inputs (`verify_history.jsonl` keeps every run); MANIFEST says when the exported files were not the ones simulated.

## When the input is small or pasted

A few pasted rungs still get the full treatment, just shorter: parse them from a file, state the safety check result, label meanings, list open questions. Don't skip the mapping table or the review queue on a translation because it is small — the two-tank example has 11 signals and at least four high-risk items (analog scaling, normally-closed stop inference, retentive registers, registers with no writer).

## Limits to state when relevant

- Static analysis sees only the files supplied; indirect addressing, pointers, and comms can hide readers/writers.
- Motion review reads code only: drive parameters, axis configuration (soft limits, homing mode, encoder type) and the drive's own fault reactions are not in an export. It has two checks (unread motion errors, hard-coded motion values); Rockwell findings are experimental and unsure. An independent review ran both on real open-licence TwinCAT and CODESYS projects; Siemens and Rockwell code was tested on authored files only (`references/motion-checks.md`, "Verification").
- The simulator approximates standard instructions only; vendor-specific ones (PID, motion, MSG, file/sequencer) show as "not run". It does not model asynchronous I/O or exact task timing.
- Graphical logic is read as an exact graph (`references/graphical-logic.md` lists what each format holds); TwinCAT native graphical bodies (LD/FBD/IL, CFC, SFC charts) are not read and are reported as gaps. Drawings are redrawings, not the vendor editor view.
- Not read: S7-200 statement lists, Instruction List (IL) bodies, textual SFC, vendor mnemonic lists, alarm or event logs saved as CSV, and any body Rungstone's ST/SCL reader cannot read. They are never analysed as another language. Each result's `coverage` says `complete`, `partial` or `none`; when it is not `complete`, say so first: "Nothing was analysed" or "Not everything was analysed". Every script returns them, and any routine or block it could not read, in `not_read`; put that list in every answer as "Not read", and never call a tag unused or unwritten without saying what was not read. The scripts return 0 whenever they ran; for a pass or fail gate (CI, a merge check), point the engineer to the command line, `python3 -m rungstone`, whose exit code counts what was not read.
- STEP 7 Classic STL source (`.awl`) is read into networks with the operands each statement reads and writes: dependency map, cross-reference, logic trace, diff and review work on it; lint, simulate, unit tests and translation do not (each says so). Rockwell `.L5K` is read into the same model as `.L5X` (except timer and counter preset operands, and task rates kept as written), except FBD/SFC routines, online edits, AOI definitions, `CHILD_PROGRAMS` with content, the routines of a program used as a folder (`UseAsFolder`, also in `.L5X`) and every program of a GuardLogix controller (an S in the catalog suffix or a safety marking in the file; listed). A controller type the reader does not recognise, with no safety marking, is read as standard and the output says so: repeat that. The L5K format was checked against Rockwell's 1756-RM014E manual and on two real exports with their `.L5X` twins; for FBD, SFC or AOI logic, suggest the `.L5X` export. `check` does not run on STL; say so. The STL reader was tested on authored files only: say so when you report on it (`README.md`, "STL source and L5K").
- No live monitoring and no controller connection of any kind.
