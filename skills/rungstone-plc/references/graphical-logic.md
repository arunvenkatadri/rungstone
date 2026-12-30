# Graphical logic: reading LD, FBD, CFC, SFC and GRAPH exactly

> **No scripts here.** Where this page names a script (`diff_exports`, `graphics`), it describes a Rungstone script that is not part of these skills. Do that step by reading the files yourself, as the skill's workflow says, and never say the tool ran.

Ladder, function block diagrams, CFC, SFC and S7-GRAPH are read as an exact graph: every
element (contact, coil, block, variable, connector, step, transition, branch, action, jump,
comment) with its pins, and every wire from one pin to another. Nothing is summarized and no
connection is guessed: when part of an export can't be read, that part is listed as a gap
("not read from the export") on the network it belongs to, and everything else is still read.

## What is read, per format

Coverage is tested against files written for Rungstone, including edited copies made to break the readers. The
SimaticML GRAPH wrappers, SCL and STL call forms and InOut parameters were also run on public TIA Portal exports
(V14 SP1 to V21); the other rows are tested on authored files only. An element, child element or connection a reader does not recognise, at any depth, is
listed as a gap, and so is an operand it cannot render exactly.

| Format | Language | Read | What the export does not hold, or is not read |
|---|---|---|---|
| Rockwell L5X | RLL (ladder) | fully: series and parallel branches, contacts, coils, every instruction with its operands | element positions; instruction behaviour beyond contacts and coils is not modelled |
| Rockwell L5X | FBD sheets | fully: IRef/ORef, ICon/OCon, blocks, functions, AOI calls, wires, feedback wires, text boxes, positions | execution order (not in the export); values of pins the export does not list (tag data) |
| Rockwell L5X | SFC | fully: steps with preset and limit expressions, transitions (ST condition, or the BOOL tag that drives them), branches, actions (qualifier, preset, ST body), stops, references | plain presets (tag data); conditions or bodies in another language (gaps) |
| Siemens SimaticML | LAD, FBD | fully: contacts, coils, boxes, calls with their parameters, negated pins, labels, jumps, power rail, wires, constants, operands including absolute addresses (%I0.1, %DB1.DBX0.0), slices and indexes | element positions (none in the export) |
| Siemens SimaticML | GRAPH | partly: steps, transitions with their condition networks, branches, jumps, interlocks and supervisions (as `<Interlock>`/`<Supervision>` wrappers in real exports, or bare networks), pre/post operations (`<PermanentOperation>`), step actions | supervision alarm texts are read as part of the step (so a changed text is a change); alarm settings are not read; an empty condition network is shown as the wire the export holds (`RESULT := TRUE`), without interpreting it; anything else not recognised is a gap |
| PLCopen XML | LD, FBD | fully: every TC6 element, pin negation and edges, positions; execution order when every executing element has its own distinct `executionOrderId` | nothing known |
| PLCopen XML | SFC | partly: steps, macro steps and their bodies, transitions (inline ST, reference, wired or negated condition), branches, jump steps, action blocks | inline conditions or action bodies in FBD, LD or IL (gaps); divergence legs that can't be told apart (gaps) |
| PLCopen XML (CODESYS) | CFC | partly: as FBD, with the CFC execution order | CODESYS-only elements (gaps) |
| TwinCAT native `.TcPOU` | ST (body, methods, property accessors, actions, transitions) | fully | nothing known (text) |
| TwinCAT native `.TcPOU` | LD, FBD, IL (the network editor, `NWL`), CFC, UML | not read: the implementation is a serialized object archive whose element meaning is not published | everything in it; each one is listed as a gap on its POU, method or action, with a fingerprint that shows when it changed. Export the POU as PLCopen XML to read its graph |
| TwinCAT native `.TcPOU` | SFC | partly: step actions and transitions that TwinCAT keeps as their own `Action` and `Transition` objects are read when written in ST | the chart itself (steps, their order, branches, action qualifiers) is a gap, as above |

## How the graph is used

- **Understand:** each network is described as statements in execution order (`Motor := (Start OR Motor) AND NOT Stop`,
  `TON tDelay(IN := ..., PT := T#5S)`). For FBD and CFC the order comes from the export when it defines one
  (shown as `(* order: ... *)`), that is when every executing element carries its own distinct id; otherwise the
  text follows data flow and says so. Functions without an instance name are named by type and position
  (`LT#1`), never by the export's ids, so renumbering on save changes nothing. Charts are listed step by
  step with each transition's condition.
- **Redrawings:** `graphics FILE... -o .rungstone/graphics` writes one SVG per network, using the export's
  positions when it has them and a simple layered layout when it doesn't. Every drawing carries the label
  "Redrawing by Rungstone - not the vendor editor view" and lists the gaps it could not draw.
- **Dependency map:** readers and writers come from the graph (a contact reads, a coil writes, a block instance is
  written by its call, a variable wired into a block pin is read through that pin, and read and written when the pin is an InOut).
- **Check:** in addition to the text rules: sequences without exactly one initial step, unreachable steps, steps with
  no transition out, transitions with no condition, and values read before they are written in the export's
  execution order.
- **Diff and review:** two versions are compared element by element and wire by wire: blocks, contacts, coils,
  variables, steps, transitions, actions and comments added, removed or changed (parameters, negation, type,
  qualifier, conditions, execution order), and wires added or removed. Given a folder for drawings, `diff_exports` also writes a
  side-by-side drawing per changed network with removed elements in red, added in green and changed in amber.
  Execution order is compared as the relative order of the elements both versions have, so renumbering is not a
  change; an element that now runs at another place is reported with the `executionOrderId` values the export
  stores (`execution order 80 -> 90`), and one whose own stored value is the same but which others moved around
  by its position, with that stored value named. In a PLCopen LD body, which holds several networks with no
  element of its own for each, every element and wire change names its network: a connected group of elements
  and wires, numbered from 1 in the export's document order of its first element (a connector joins its
  continuations' network). The body's text items are numbered by network too (`network 1.3` is body 1, network
  3; `1.3.2` its second statement), and the JSON lists the export's `localId`s of each network a change touches. For each output, coil and block whose input now comes from a different expression (a rewired pin, a
  parallel leg, a dropped condition) the diff gives the old and new expression. The review asks about each of
  those, each removed or added condition, each changed parameter or preset, each sequence, jump or execution order
  change, and always asks for a comparison in the vendor software when graphical logic changed, because rules can
  miss a change.

## Limits

- Simulation does not run graphical networks: give ST/SCL source or ladder text for that.
- Safety-rated graphical logic (L5X safety instructions, F-blocks, PLCopen `SF_*`) is withheld, as everywhere.
- Diagrams are redrawings, not the vendor editor view: placement, routing and styling differ. Check anything
  important in the vendor software.
- No graphical files are written for import into a vendor editor.
- Elements are matched across versions by what they are (kind, operand, connections). Twins, elements alike in
  all of that, are matched by the element id the export stores (a PLCopen localId, an L5X FBD ID) when every id
  both versions share names the same kind of element with the same operand; otherwise by where they stand in the
  body, so a network put in front of copies of itself reads as that network added. When the ids were renumbered,
  which twin is which is Rungstone's reading of the export, not something the export states.
