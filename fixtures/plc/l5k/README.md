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

Source: Rockwell Automation, *Logix5000 Controllers Import/Export Reference Manual*, publication
1756-RM084K-EN-P, May 2005 (RSLogix 5000 version 15, `IE_VER := 2.6`). The copy read was hosted by a third
party, because Rockwell's literature site refused automated reads. Its page footers carry that publication
number. The newer editions of this manual were not read.

| Part | Checked against |
|---|---|
| Header remarks, `IE_VER := 2.6;`, `CONTROLLER name (attributes)` ... `END_CONTROLLER`, component order | 1756-RM084K, chapter 2 |
| `(* ... *)` comments and the description escapes `$$`, `$'`, `$Q`, `$L`, `$N`, `$P`, `$R`, `$T`, `$xxxx` | chapter 2 |
| `DATATYPE` members and `BIT name host : bit`, `Hidden := 1` | chapter 3, "Define a Data Type" |
| `MODULE` attributes `Parent`, `CatalogNumber`, `Slot`, `Description` | chapter 3, "Define a Module" |
| `TAG` declarations `name : TYPE[dims] (attributes) := value;`, aliases `name OF alias (attributes);`, `Comment<specifier>` | chapter 3, "Define a Tag" |
| `PROGRAM` with `Main`, `Fault`, `Type`, `Description`; program `TAG` block; `ROUTINE`, `ST_ROUTINE`, `FBD_ROUTINE`, `SFC_ROUTINE` | chapter 3, "Define a Program" |
| `TASK` with `Type`, `Rate`, `Priority` and `program;` lines; `Rate` in microseconds | chapter 3, "Define a Task" |
| Rungs `N: neutral text;`, other rung types for online edits, `RC: "comment";` before a rung, branches `[ , ]` | chapter 4 |
| `ST_ROUTINE` lines that start with a single quote; `LOGIC` blocks for online edits | chapter 6 |
| The rung text: neutral text is kept exactly as written (with its `;`), as the `.L5X` reader keeps it | chapter 4; the `Fill_Station` comparison |

## What could not be confirmed, and what is not done

- **GuardLogix.** The edition read says nothing about safety programs, safety tasks or safety tags in L5K. So
  no program, routine or tag of a GuardLogix controller is read: each program is listed as excluded safety
  logic. Export such a project as `.L5X`.
- **Task rate in newer files.** The edition read gives `Rate` in microseconds for `IE_VER 2.6`. For any other
  `IE_VER` the value is kept as written (`rate_raw`) with a warning, not converted.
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
  with `?` in `.L5X`. The rung text keeps what the file says.
