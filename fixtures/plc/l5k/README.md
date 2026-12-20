# Rockwell L5K fixtures

Written for Rungstone's tests (original content). None is a real project file.

- `Fill_Station.L5K`: the project in `fixtures/plc/timers_hmi/Fill_Station.L5X`, written in L5K syntax.
  The tests check that both give the same model, the same cross-reference and the same simulation.
- `Packer.L5K`: a UDT with BIT members on a hidden host, description escapes (`$N`, `$Q`, `$T`), aliases,
  a member comment, program tags, a ladder routine with rung comments (one with a `;` inside the
  comment) and branches, an ST routine, an FBD routine (not read), an AOI definition (not read) and a
  periodic task.
- `Guard_Cell.L5K`: a GuardLogix controller (`1756-L61S`). Its programs and its controller tags are excluded as
  safety logic; a change to either is reported as a safety-related change, by fingerprint.

## How each part of the reader was checked

Source: Rockwell Automation, *Logix 5000 Controllers Import/Export Reference Manual*, publication
1756-RM014E-EN-P, November 2026, read in the owner's copy (nothing from it is copied here). The page column
gives where each form is described. "Real exports" means two real project exports, each with the `.L5X`
export of the same project (a 1769-L24ER-QB1B project, version 36, and a 1756-L72 project, version 37). For
both, the L5K model equals the `.L5X` model in data types, I/O modules, tags (with aliases, descriptions and
member comments), routines, every rung and ST line (791 of 791) and tasks. There are two differences: the
controller's minor revision, which the L5K does not carry, and `ExternalAccess` on 30 tags (18 in one project,
12 in the other), which the L5K leaves out where the `.L5X` writes `Read/Write`. RM014E gives no default
(p.129), so the L5K model has no value for those tags. Every row is also covered by the authored fixtures
and tests.

| Part | RM014E | Real exports |
|---|---|---|
| `CONTROLLER name (attributes)` ... `END_CONTROLLER`; `ProcessorType` | p.55, p.57 | yes |
| `REMARK,` records are comments | p.50 | no (authored only) |
| Description escapes `$$`, `$'`, `$Q`, `$L`, `$N` (CR LF), `$P`, `$R`, `$T`, `$xxxx` | p.41, p.50 | `$N` only |
| `DATATYPE` members and `BIT name host : bit`, `Hidden := 1` | p.76-77 | yes |
| `MODULE` with `Parent`, `CatalogNumber` | p.65 and after | yes |
| `TAG` statements `name : type (attributes) := value;`, aliases `name OF alias (attributes);` | p.124 | yes |
| Typed aliases `name OF alias : type (attributes);` | p.124 | no (authored only) |
| `Comment<specifier>` member comments; `Constant := Yes/No`; `ExternalAccess` | p.125, p.129 | yes |
| `PROGRAM` with `Main`, `Fault`, `Class`; program `TAG`; `ROUTINE`, `ST_ROUTINE`, `FBD_ROUTINE`, `SFC_ROUTINE` | p.195-196 | yes (no FBD, SFC or `Class`) |
| `UseAsFolder := 1`: the routines are not executed | p.197 | no (`UseAsFolder := 0` only) |
| `CHILD_PROGRAMS` (an empty block is skipped; one with content is listed as not read) | p.195 | yes (empty) |
| Rungs `RC: "comment";` and `<RungType> : <neutral text>;`; `TON(timer,preset,accum)` | p.208, p.221 | yes |
| `ST_ROUTINE` lines that start with a quote; `LOGIC` blocks for online edits (not read) | p.285, p.289-290 | yes (no `LOGIC`) |
| `ADD_ON_INSTRUCTION_DEFINITION` (not read); `ENCODED_DATA` (cannot be read) | p.97, p.112 | yes (AOI only) |
| `TASK` with `Type`, `Class`, `Rate`, `Priority` and `program;` lines; `Rate` only for a periodic task | p.313, p.315 | yes (continuous only) |
| Safety markings: `Class := Safety` on a program or task, safety tags, `SafetySignature`, `SafetyLocked`, `SafetyTagMap` | p.61, p.121, p.171, p.196, p.313 | no (no safety project) |

Not in RM014E, so not relied on:

- `IE_VER := ...;` is recorded as written and never interpreted.
- `(* ... *)` comments are not described; real exports start with such a header, and the reader blanks them.
- `$"` in a description appears only in the CSV appendix (p.365). It is read as a double quote.
- The unit of a task's `Rate`: p.313 gives microseconds, but the safety task example on p.315 is in
  milliseconds. The value is kept as written (`rate_raw`) with a warning, never converted.
- `MainRoutineName` / `FaultRoutineName` are the `.L5X` names (p.196); an L5K uses `Main` and `Fault`. Both are
  accepted.
- `$NoName` as a module name: the `.L5X` twin of a real export has no name there, so it is read as no name.
- `$N` is CR LF (p.41). An `.L5X` description reaches the model with LF only (XML parsing turns CR LF into LF),
  so L5K line ends are made LF too.
- When an L5K leaves out `ExternalAccess`, nothing is filled in: p.129 gives no default (an `.L5X` export
  writes one for every tag).

## Safeguards that do not depend on the documentation

- **Completeness check.** Every `PROGRAM` and routine declared in the file (outside add-on instruction
  definitions) must reach the model, or be listed as not read. If any is missing, the reader did not understand
  part of the structure, and the whole file is reported as not read rather than read in part.
- **Unknown components** (in a program or the controller) are skipped to their own `END_` line and listed as not
  read; their `END_` keyword is never taken as a name. A tag statement in no form described on p.124 is listed
  as not read. `ENCODED_DATA` (source-protected content) is listed as "cannot be read".

## Safety controllers

Every program, routine and tag of a safety controller is excluded and listed as safety logic: a Logix catalog
number with an S in its suffix (1756-L61S, 1756-L73SXT, 1756-L7SP, 1768-L43S, 1769-L36ERMS, 5069-L320ERS2 ...),
or a safety marking anywhere in the file (table above). A controller type the reader does not recognise
(1769-L24ER-QB1B, an emulator, a 1789 SoftLogix) or a missing type, with no S in its suffix and no safety marking
in the file, is read as standard logic, and the output says the type was not recognised.

## Not read

FBD and SFC routines (their L5K text form is not decoded), ST routines with online edits (which edit runs is not
known from the file), add-on instruction definitions, a `CHILD_PROGRAMS` block with content, the routines of a
program used as a folder, module I/O point comments, the controller's minor revision and tag data values. Each
is listed under "Not read" where it occurs. Tag values and module `ConfigData`, `InputData` and `OutputData` are
still compared by diff, review and what-changed, by a fingerprint of the value as written: a change is reported as
"data changed, values not compared in detail". The `.L5X` export of the same project reads FBD, SFC and add-on
instructions.

TON, TOF, RTO, CTU and CTD are written with their preset and accum values in L5K (`TON(t,30000,0)`) and with `?`
in `.L5X`. The rung text keeps what the file says, so this is where the L5K and L5X models of the same project
differ.
