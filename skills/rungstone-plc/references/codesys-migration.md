# CODESYS to open IEC 61131-3 (migrate_codesys.py)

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
folder that holds the source). The source is read as text; its sha256 is taken before and after
the run and the run fails if they differ.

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
| `METHOD M` | Input `M_Execute` (+ `M_<param>` inputs, `M_Result` output); the method code runs at the top of the block when `M_Execute` is TRUE and clears it. A call `inst.M(a := x);` becomes `inst.M_a := x; inst.M_Execute := TRUE;` | needs a decision (timing) |
| `PROPERTY P` (Get) | Output `P`, written at the end of each call by the getter code | needs a decision (timing) |
| `THIS^.x` | `x` | translated |
| `x S= c;` / `x R= c;` | `IF c THEN x := TRUE; END_IF;` (FALSE for R=) | translated |
| `w.3` on an integer | Reads `((w AND WORD#16#8) <> WORD#0)`, writes `IF/ELSE` with `OR` / `AND NOT` a mask of the variable's type | translated |
| Globals qualified by their list name (`qualified_only`) | Plain global `name` in the configuration's `VAR_GLOBAL` (`GVL_name` when it clashes), `VAR_EXTERNAL` in each POU that uses it | translated |
| Enum `E.Value` | IEC enum `E#Value`. Explicit numbers are dropped: a question asks whether anything reads the enum as a number | translated or needs a decision |
| `// comment` | `(* comment *)` (MatIEC takes only `(* *)`) | translated |
| `{attribute ...}` | Dropped (MatIEC copies braces into C). `enable_dynamic_creation` raises a question | translated |
| `LTIME`, `LDATE`, `LTOD`, `LDT` | `TIME`, `DATE`, `TOD`, `DT` with a range question | needs a decision |
| `PERSISTENT` / `RETAIN` | `RETAIN`, with a question on what must survive a download and a power cycle | needs a decision |
| `Util.BLINK`, `Util.HYSTERESIS` | `Compat_BLINK`, `Compat_HYSTERESIS`: plain IEC blocks written for Rungstone from the public description of the Util blocks, included in the file | needs a decision (check with the harness) |
| `Standard.TON` etc. | `TON` | translated |
| Tasks | IEC `TASK` with the same interval and priority; programs not in the export and safety programs are left out with a comment | needs a decision (several tasks) |
| `%IX`/`%QX`/`%IW` on globals | Kept as they are, with the I/O map question | needs a decision |

## 3. What is left to the engineer

These are marked in the code as `(* TODO(Mn): ... CODESYS original: ... *)` and listed in the
report with a question:

- **No equivalent on the open targets:** motion (`MC_*`, `AXIS_REF*`, SoftMotion), file access,
  sockets and serial, dynamic memory (`__NEW`/`__DELETE`), runtime and system libraries. The whole
  block becomes an interface-only stub (vendor-typed parameters removed, method and property
  inputs/outputs kept so callers compile) with the CODESYS body as a comment. Arguments that
  callers passed to removed parameters are dropped from the call and listed.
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

`openplc_check.py` reports the file clean only once the TODOs are resolved; until then the report gives
the current error count.

## 4. The test harness

For each migrated function block, `harness/<FB>/` holds:

- `scenarios.json`: starter scenarios (each BOOL input pulsed in turn; all BOOL inputs held), with
  numeric inputs at their declared initial values. They are a starting point only: replace them
  with real cases (normal cycle, faults, resets, limits). The engineer's own scenarios file can be
  given for a block instead.
- `mapping.csv`: same names on both sides (the migration keeps block input and output names).
- `<FB>_migrated.st`: the block with the types and blocks it needs.
- `compare_starter.json`: `simulate.py compare` of the original (from the export) against the
  migrated block, scan by scan. The simulator does not run CODESYS object orientation, so blocks
  with `EXTENDS`/`SUPER^`/methods show "not run" on the original side.
- `<FB>_Tests_cfunit.st` and `<FB>_tests_openplc.st`: the same assertions as CfUnit tests for
  CODESYS and as a plain IEC program for OpenPLC/Beremiz (pass/fail on %MW0-%MW2). Expected values
  come from the original when the simulator runs it, otherwise from the migrated block; then the
  CfUnit run against the original on CODESYS is the comparison, and every failed assertion is a
  behaviour difference to look at.

Every simulator result is "simulated, not hardware-tested". A match on starter scenarios only says
those input sequences gave the same outputs; it is no evidence that the blocks behave the same.

## 5. Per target

- **OpenPLC Runtime:** add `st/<name>.st` on the Programs page once `openplc_check.py` reports no errors. One task is
  the safe choice; OpenPLC is not hard real time and has no motion or safety (see `openplc.md`).
- **OpenPLC Editor / Beremiz:** open `plcopen/plc.xml`.
- **Eclipse 4diac:** blocks that call no timer, edge or other block get `.fbt` types (checked with
  `iec61499_check.py`). Others need Translate's `iec61499` target, which rewrites them with CYCLE
  arithmetic (see `iec61499.md`). The types have not been opened in 4diac or run on FORTE here.

## 6. How to present it

Follow the Migrate format in `output-formats.md`. Lead with the safety notice and the counts, then
the questions ranked high risk first: they are the engineer's decisions, phrased so the answer
changes what the code does. Add each high-risk question to the review queue with its `Mn` id and
the draft file as the artifact. Never call the draft finished, matching or ready to run; the
engineer decides every question, tests on the target and owns putting it into service.
