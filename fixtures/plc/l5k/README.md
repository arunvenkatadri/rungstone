# Rockwell L5K fixtures

Written for Rungstone's tests (original content). None is a real project file, and the reader has been
tested on these files only.

- `Fill_Station.L5K`: the project in `fixtures/plc/timers_hmi/Fill_Station.L5X`, written in L5K syntax.
  The tests check that both give the same model, the same cross-reference and the same simulation.
- `Packer.L5K`: a UDT with BIT members on a hidden host, description escapes (`$N`, `$Q`, `$T`), aliases,
  a member comment, program tags, a ladder routine with rung comments (one with a `;` inside the
  comment) and branches, an ST routine, an FBD routine (not read), an AOI definition (not read) and a
  periodic task.
- `Guard_Cell.L5K`: a GuardLogix controller (`1756-L61S`). Its programs are excluded as possible safety
  logic.

## How each part of the reader was checked

**The L5K reader is experimental.** Source: Rockwell Automation, *Logix5000 Controllers Import/Export Reference
Manual*, publication 1756-RM084K-EN-P, May 2005 (RSLogix 5000 version 15, `IE_VER := 2.6`). The copy read was
hosted by a third party, because Rockwell's literature site refused automated reads; its page footers carry that
publication number. An independent review could not reach that copy or Rockwell's site, so **every row below is
unconfirmed at the source**. The newer editions of this manual were not read; v24 and later files have parts
(`CHILD_PROGRAMS`, `MainRoutineName`) that edition does not describe, and those are handled from the form of real
files reported by the review, written here from scratch.

| Part | Read from (unconfirmed) |
|---|---|
| Header remarks, `IE_VER := 2.6;`, `CONTROLLER name (attributes)` ... `END_CONTROLLER`, component order | 1756-RM084K, chapter 2 |
| `(* ... *)` comments and the description escapes `$$`, `$'`, `$Q`, `$L`, `$N`, `$P`, `$R`, `$T`, `$xxxx` | chapter 2 |
| `DATATYPE` members and `BIT name host : bit`, `Hidden := 1` | chapter 3, "Define a Data Type" |
| `MODULE` attributes `Parent`, `CatalogNumber`, `Slot`, `Description` | chapter 3, "Define a Module" |
| `TAG` declarations `name : TYPE[dims] (attributes) := value;`, aliases `name OF alias (attributes);`, `Comment<specifier>` | chapter 3, "Define a Tag" |
| `PROGRAM` with `Main`, `Fault`, `Type`, `Description`; program `TAG` block; `ROUTINE`, `ST_ROUTINE`, `FBD_ROUTINE`, `SFC_ROUTINE` | chapter 3, "Define a Program" |
| `TASK` with `Type`, `Rate`, `Priority` and `program;` lines | chapter 3, "Define a Task" |
| Rungs `N: neutral text;`, other rung types for online edits, `RC: "comment";` before a rung, branches `[ , ]` | chapter 4 |
| `ST_ROUTINE` lines that start with a single quote; `LOGIC` blocks for online edits | chapter 6 |
| The rung text: neutral text is kept exactly as written (with its `;`), as the `.L5X` reader keeps it | chapter 4; the `Fill_Station` comparison |
| `CHILD_PROGRAMS` ... `END_CHILD_PROGRAMS` in a program; `MainRoutineName` / `FaultRoutineName` program attributes | not in that edition: the review of real v24+ files. An empty block is skipped; one with content is listed as not read. |

## Safeguards that do not depend on the documentation

- **Completeness check.** Every `PROGRAM` and routine declared in the file (outside add-on instruction
  definitions) must reach the model, or be listed as not read. If any is missing, the reader did not understand
  part of the structure, and the whole file is reported as not read rather than read in part.
- **Unknown components** (in a program or the controller) are skipped to their own `END_` line and listed as not
  read; their `END_` keyword is never taken as a name. `ENCODED_DATA` (source-protected content) is listed as
  "cannot be read".

## What could not be confirmed, and what is not done

- **GuardLogix.** The edition read says nothing about safety programs, safety tasks or safety tags in L5K. So
  no program, routine or tag is read when the controller is, or may be, a safety controller: a Logix catalog
  number (1756, 1768, 1769, 5069) with an S in its suffix (1756-L61S, 1756-L73SXT, 1756-L7SP, 1768-L43S,
  1768-L45S, 1769-L36ERMS, 5069-L320ERS2 ...), a `Class := Safety` or safety attribute anywhere in the file, a
  missing controller type, or one the reader does not know. Each program is listed as excluded safety logic.
  This over-excludes on purpose. Export such a project as `.L5X`.
- **Task rate.** The unit of `Rate` is not confirmed for any `IE_VER` (the edition read gives microseconds for
  2.6; a v12 file shows `Rate := 10.000`). The value is kept as written (`rate_raw`) with a warning, never
  converted.
- **`$"` in a description.** The escape table does not list it, but the manual's own program example uses it.
  It is read as a double quote.
- **The quote that starts an ST line.** The manual prints it as a typographic quote. The reader accepts the
  ASCII `'` and the typographic `‘`.
- **Not described in that edition, so not read:** add-on instruction definitions (later versions), and any
  other component it does not describe. Each is listed under "Not read".
- **Not read:** FBD and SFC routines (their L5K text form is not decoded), ST routines with online edits
  (which edit runs is not known from the file), module I/O point comments, the controller's minor revision,
  and tag data values.
- TON, TOF, RTO, CTU and CTD are written with their preset and accum values in L5K (`TON(t,30000,0)`) and
  with `?` in `.L5X`. The rung text keeps what the file says, so this is where the L5K and L5X models of the
  same project differ.
