# Graphical logic: reading LD, FBD, CFC, SFC and GRAPH exactly

Ladder, function block diagrams, CFC, SFC and S7-GRAPH are read as an exact graph: every
element (contact, coil, block, variable, connector, step, transition, branch, action, jump,
comment) with its pins, and every wire from one pin to another. Nothing is summarized and no
connection is guessed: when part of an export can't be read, that part is listed as a gap
("not read from the export") on the network it belongs to, and everything else is still read.

## What is read, per format

| Format | Language | Read | What the export does not hold, or is not read |
|---|---|---|---|
| Rockwell L5X | RLL (ladder) | full: series and parallel branches, contacts, coils, every instruction with its operands | element positions (none in the export); a rung that does not parse is a gap |
| Rockwell L5X | FBD sheets | full: IRef/ORef, ICon/OCon, blocks, functions, AOI calls, wires, feedback wires, text boxes, positions | execution order (Logix orders by data flow; not in the export); values of pins the export does not list |
| Rockwell L5X | SFC | full: steps (initial), transitions with ST conditions, branches, actions (qualifier, ST body), stops, links, positions | non-ST transition conditions (listed as gaps) |
| Siemens SimaticML | LAD, FBD | full: contacts, coils, boxes, calls with their parameters, negated pins, power rail, wires, variables and constants | element positions (none in the export) |
| Siemens SimaticML | GRAPH | partly: steps, transitions with their condition networks, branches, jumps, interlocks and supervisions, step actions | read from authored files only; exports from a given TIA version may hold elements not read yet, and each one is listed as a gap |
| PLCopen XML (CODESYS, TwinCAT, Beremiz) | LD, FBD | full: rails, contacts, coils, blocks, variables, connectors and continuations, labels, jumps, returns, comments, positions, execution order (`executionOrderId`) | nothing known |
| PLCopen XML | SFC | full: steps, macro steps, transitions (inline, reference or wired condition), selection and simultaneous branches, jump steps, action blocks, positions | a divergence whose legs can't be told apart is a gap |
| PLCopen XML (CODESYS) | CFC | full: as FBD, with the CFC execution order | vendor-specific elements without a TC6 meaning are listed as gaps |
| TwinCAT native `.TcPOU` | LD, FBD, SFC, CFC | not read: the implementation is a serialized object archive whose element meaning is not published | everything; export the POU as PLCopen XML from TwinCAT to read its graph |

## How the graph is used

- **Understand:** each network is described as statements in execution order (`Motor := (Start OR Motor) AND NOT Stop`,
  `TON tDelay(IN := ..., PT := T#5S)`). For FBD and CFC the order comes from the export when it defines one
  (shown as `(* order: ... *)`); otherwise the text says the order was not in the export. Charts are listed step by
  step with each transition's condition.
- **Redrawings:** `graphics.py FILE... -o .rungstone/graphics` writes one SVG per network, using the export's
  positions when it has them and a simple layered layout when it doesn't. Every drawing carries the label
  "Redrawing by Rungstone - not the vendor editor view" and lists the gaps it could not draw.
- **Dependency map:** readers and writers come from the graph (a contact reads, a coil writes, a block instance is
  written by its call, a variable wired into a block pin is read through that pin).
- **Check:** in addition to the text rules: sequences without exactly one initial step, unreachable steps, steps with
  no transition out, transitions with no condition, and values read before they are written in the export's
  execution order.
- **Diff and review:** two versions are compared element by element and wire by wire: blocks, contacts, coils,
  variables, steps, transitions, actions and comments added, removed or changed (parameters, negation, type,
  qualifier, conditions, execution order), and wires added or removed. Given a folder for drawings, `diff_exports.py` also writes a
  side-by-side drawing per changed network with removed elements in red, added in green and changed in amber.
  The review asks about each removed condition, each changed parameter or preset, each sequence change and each
  execution order change.

## Limits

- Simulation does not run graphical networks: give ST/SCL source or ladder text for that.
- Safety-rated graphical logic (L5X safety instructions, F-blocks, PLCopen `SF_*`) is withheld, as everywhere.
- Diagrams are redrawings, not the vendor editor view: placement, routing and styling differ. Check anything
  important in the vendor software.
- No graphical files are written for import into a vendor editor.
