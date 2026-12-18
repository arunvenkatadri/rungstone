# CODESYS to open IEC 61131-3 (migrate_codesys)

> **No scripts here.** Where this page names a script (`iec61499_check`, `migrate_codesys`, `openplc_check`, `simulate`), it describes a Rungstone script that is not part of these skills. Do that step by reading the files yourself, as the skill's workflow says, and never say the tool ran.

Read before presenting a migration. It drafts a CODESYS project as plain IEC 61131-3 for OpenPLC
Runtime, OpenPLC Editor / Beremiz and Eclipse 4diac, lists every CODESYS-specific construct with
what was done to it, and builds a harness that holds the original and the migrated blocks to the
same tests. It is a draft for the engineer, never a finished port.

## Contents
1. Input and output
2. What each construct becomes
3. What is left to the engineer
4. The test harness
5. Per target
6. How to present it

---

## 1. Input and output

Input: the PLCopen XML export only (CODESYS: Project > Export PLCopenXML). CODESYS-based tools
(Machine Expert, e!COCKPIT, ifm, Festo...) export the same format. Never ask for, open or decode
`.project`, `.library` or `.compiled-library` files. Safety logic is found and left out exactly as
in every other workflow.

Output goes to a **new folder** (the run refuses a folder that already has files in it, and a
folder that holds the source). Everything is written to a staging folder beside it and moved into
place only when the run worked, so a failed run leaves nothing behind. The source is read as text;
its sha256 is taken before and after the run (also when the run fails), and nothing is kept if
they differ. Every name used as a file name or in code must be a plain IEC identifier: an export
with names such as `../x` is refused before anything is written. XML that declares a DTD or
entities anywhere in the file is refused.

| File | What it is |
|---|---|
| `st/<name>.st` | One ST file: TYPEs, portable stand-ins for Util blocks, FUNCTION_BLOCKs, PROGRAMs, `CONFIGURATION Config0` / `RESOURCE Res0` |
| `plcopen/plc.xml` | The same code as PLCopen XML (TC6) for OpenPLC Editor and Beremiz |
| `4diac/<FB>.fbt`, `<FB>_App.fbt` | Basic FB + E_CYCLE wrapper for blocks that call no other block |
| `harness/<FB>/` | Scenarios, identity mapping, the block on its own, simulator comparison, CfUnit and plain IEC tests |
| `mapping.csv` | Every global: old qualified name, new name, address, type |
| `PORTABILITY.md`, `migration.json` | The portability report: constructs, questions, harness results |

## 2. What each construct becomes

| CODESYS | Draft | Report status |
|---|---|---|
| `EXTENDS` | Flattened: base variables, methods and properties copied in; `SUPER^()` inlines the base body; an `ABSTRACT` base is not written on its own | translated |
| `IMPLEMENTS` | Dropped; interface methods became inputs as below | translated |
| `METHOD M` | Input `M_Execute` (+ `M_<param>` inputs, `M_Result` output); the method code runs at the top of the block when `M_Execute` is TRUE and clears it. Method `VAR`/`VAR_TEMP`, its outputs and `M_Result` are reset to their start values on each run, and its inputs after it (as a fresh CODESYS call would see them). A call statement `inst.M(a := x);`, also after `THEN`/`ELSE`/`DO`, becomes `inst.M_a := x; inst.M_Execute := TRUE;` | needs a decision (timing, `VAR_INST`) |
| `PROPERTY P` (Get) | Output `P`, written at the end of each call by the getter code | needs a decision (timing) |
| `THIS^.x` | `x` | translated |
| `x S= c;` / `x R= c;` | `IF c THEN x := TRUE; END_IF;` (FALSE for R=) | translated |
| `w.3` on an integer | Reads `((w AND WORD#16#8) <> WORD#0)`, writes `IF/ELSE` with `OR` / `AND NOT` a mask of the variable's type | translated |
| Globals qualified by their list name (`qualified_only`) | Plain global `name` in the configuration's `VAR_GLOBAL` (`GVL_name` when it clashes), `VAR_EXTERNAL` in each POU that uses it | translated |
| Enum `E.Value` | IEC enum `E#Value`. Explicit numbers are dropped: a question asks whether anything reads the enum as a number | translated or needs a decision |
| `// comment` | `(* comment *)` (MatIEC takes only `(* *)`) | translated |
| `{attribute ...}` | Dropped (MatIEC copies braces into C). `enable_dynamic_creation` raises a question | translated |
| `LTIME`, `LDATE`, `LTOD`, `LDT` | `TIME`, `DATE`, `TOD`, `DT` with a range question | needs a decision |
| `PERSISTENT` / `RETAIN` | `RETAIN`, with a question on what must survive a transfer and a power cycle | needs a decision |
| `Util.BLINK`, `Util.HYSTERESIS` | `Compat_BLINK`, `Compat_HYSTERESIS`: plain IEC blocks written for Rungstone from the public description of the Util blocks, included in the file | needs a decision (check with the harness) |
| `Standard.TON` etc. | `TON` | translated |
| Tasks | IEC `TASK` with the same interval and priority; programs not in the export and safety programs are left out with a comment | needs a decision (several tasks) |
| `%IX`/`%QX`/`%IW` on globals | Kept as they are, with the I/O map question | needs a decision |
| `STRING(n)` / `STRING[n]` | `STRING` (MatIEC takes no length; its strings hold up to 126 characters). High risk when n > 126 | needs a decision |
| Variable or member named like an IEC keyword or standard function (`aT`, `Step`, `Max`) | Renamed `<name>_v` everywhere (IEC names may not end in `_`); listed in `mapping.csv` with an HMI-binding question | needs a decision |
| `REAL * INT` and the like | The integer side gets `INT_TO_REAL(...)` (CODESYS converts implicitly, MatIEC does not). `DINT`/`UDINT`/`LINT` to `REAL` (and `LINT` to `LREAL`) raises a precision question | translated or needs a decision |

## 3. What is left to the engineer

These are marked in the code as `TODO_Pending := TRUE; (* TODO(Mn): ... CODESYS original: ... *)`
and listed in the report with a question. The `TODO_Pending` assignment keeps every body a valid
statement list, so the file still compiles; compiling says nothing about completeness. When the
line is a control header (`IF`, `ELSIF`, `WHILE`, `FOR`, `UNTIL`, `CASE`), the structure is kept so
no statement slides into another branch: the condition becomes `FALSE` (`UNTIL TRUE`, `FOR v := 1 TO 0`),
and a `CASE` (or a `FOR` over a removed variable) is commented out up to its `END_`. Headers written
over several lines are joined first, so they are disabled as a whole. Each disabled header raises a
high-risk question that quotes the original condition, says which branch takes over and names the
signals now ignored; these questions open PORTABILITY.md ("Read first"), and the POU is reported as
needing manual work. `openplc_check` reports bodies whose IF/CASE/FOR/WHILE/REPEAT do not nest
and close, empty branches, and statements inside a condition.

- **No equivalent on the open targets:** motion (`MC_*`, `AXIS_REF*`, SoftMotion), file access,
  sockets and serial, dynamic memory (`__NEW`/`__DELETE`), runtime and system libraries. The whole
  block becomes an interface-only stub (vendor-typed parameters removed, method and property
  inputs/outputs kept so callers compile) with the CODESYS body as a comment. Arguments that
  callers passed to removed parameters are dropped from the call and listed.
- **Variables of a type with no portable equivalent** (pointers, `REFERENCE TO`, arrays of function
  block instances, instances of safety blocks that were not migrated): the declaration is removed
  and every line that uses the variable becomes a TODO. A program that calls a safety block is
  therefore never reported as cleanly translated.
- **Line by line:** pointers, `REFERENCE TO`, raw memory functions, `__TRY`/`__CATCH` (the guarded
  code is kept and runs unguarded; the handler is a comment), interface-typed variables and calls
  through them (the question lists the instances assigned to them), dropped `UNION` members,
  library calls by namespace, generic `TO_<type>()` conversions, conditional compilation,
  `CONTINUE`, method return values used in expressions, property setters.
- **Bodies in CFC** are drafted as ST from the chart's blocks in order and marked for review;
  LD, FBD, SFC and IL bodies are not translated.
- **Located variables inside a function block** (`AT %I*`) lose the address: MatIEC allows them
  only in programs and the configuration.
- Names that no declaration in the export explains (device-tree axes, missing GVLs).

`openplc_check` reports the file clean only once the TODOs are resolved; until then the report gives
the current error count.

## 4. The test harness

For each migrated function block, `harness/<FB>/` holds:

- `scenarios.json`: starter scenarios (each BOOL input pulsed in turn; all BOOL inputs held; the
  first BOOL held while each other one is pulsed six times, so counters and limits can trip), with
  numeric inputs at their declared initial values. Outputs that no scenario changes are reported as
  not exercised, with a question. They are a starting point only: replace them
  with real cases (normal cycle, faults, resets, limits). The engineer's own scenarios file can be
  given for a block instead.
- `mapping.csv`: same names on both sides, except inputs and outputs renamed for being keywords.
- `<FB>_migrated.st`: the block with the types and blocks it needs.
- `compare_starter.json`: `simulate compare` of the original (from the export) against the
  migrated block, scan by scan. The simulator does not run CODESYS object orientation, so blocks
  with `EXTENDS`/`SUPER^`/methods show "not run" on the original side.
- `<FB>_Tests_cfunit.st` and `<FB>_tests_openplc.st`: the same assertions as CfUnit tests for
  CODESYS and as a plain IEC program for OpenPLC/Beremiz (pass/fail on %MW0-%MW2). Expected values
  come from the original when the simulator runs it, otherwise from the migrated block. The report
  says which, per block. With the migrated block as the basis the OpenPLC tests are circular (they
  only check the runtime against the simulator); the comparison is then the CfUnit run against the
  original on CODESYS, where every failed assertion is a behaviour difference to look at.

Every simulator result is "simulated, not hardware-tested". A match on starter scenarios only says
those input sequences gave the same outputs; it is no evidence that the blocks behave the same.

## 5. Per target

- **OpenPLC Runtime:** add `st/<name>.st` on the Programs page once `openplc_check` reports no errors. OpenPLC
  runs one cyclic task; it is not hard real time and has no motion or safety (see `openplc.md`).
- **OpenPLC Editor / Beremiz:** open `plcopen/plc.xml`.
- **Eclipse 4diac:** blocks that call no timer, edge or other block get `.fbt` types (checked with
  `iec61499_check`). Others need Translate's `iec61499` target, which rewrites them with CYCLE
  arithmetic (see `iec61499.md`). The types have not been opened in 4diac or run on FORTE here.

## 6. How to present it

Follow the Migrate format in `output-formats.md`. Lead with the safety notice and the counts, then
the questions ranked high risk first: they are the engineer's decisions, phrased so the answer
changes what the code does. Add each high-risk question to the review queue with its `Mn` id and
the draft file as the artifact. Never call the draft finished, matching or ready to run; the
engineer decides every question, tests on the target and owns putting it into service.
