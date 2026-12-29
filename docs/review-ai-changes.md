# Review what an AI changed in a PLC project

AI assistants can now work inside the vendor's own editors: open a routine in Studio 5000, TIA Portal,
CODESYS or TwinCAT, add a rung, rewire a function block, change a timer. That is quick, and it leaves you
with a project file that changed in ways you did not see happen. This guide is for the controls engineer
who has to decide whether that change goes anywhere near a machine.

The idea is simple: **the AI (or a colleague) writes, Rungstone shows you what changed in everything it reads
and lists everything it did not compare, and you decide.** Rungstone reads exports only. It never connects to a PLC, never downloads anything to one, and never
changes the exports it reads. It describes the change and asks questions about it; it never says the change
is right. You, and your site's change procedure, own every decision.

## The loop

1. **Export before.** Before anyone (or anything) touches the project, export it in a format Rungstone reads
   (see [per vendor](#what-is-and-is-not-read-per-vendor) below) into a folder of its own, for example
   `review/before/`. If the project lives in git, a commit is enough.
2. **Make the change.** The AI assistant edits the project in the vendor editor, or a colleague does, or you
   do. Keep the controller out of it: no download, no online edit. The change stays in the project file.
3. **Export after.** Export again, the same way and with the same scope, into `review/after/` (or commit).
   Export the whole project, not only the routine the AI said it changed: a report can only show changes in
   what it was given.
4. **Run the report.**
   - With the assistant: `/rungstone:what-changed review/before review/after`, or
     `/rungstone:what-changed git HEAD~1 HEAD`.
   - With no AI model: `python3 -m rungstone what-changed review/before review/after -o review/what-changed.md`
     (drawings go to `review/what-changed-drawings/`), or `--git HEAD~1 HEAD --repo <project>`.
     See [no-ai-mode.md](no-ai-mode.md).

   Both run the same script (`change_report.py`) and write the same report. Export files are never modified:
   no export file is created, changed or overwritten. The command line writes the report only where you point
   it (`-o`, `--md`, `--svg-dir`; with none it prints to the screen), and refuses any path inside an input
   folder except that folder's top-level `.rungstone/` folder. With the assistant, the report goes to
   `.rungstone/reports/` and the drawings to `.rungstone/graphics/` in the session's working folder, which in
   git mode is usually the repository: those files appear there as untracked files, so add `.rungstone/` to
   `.gitignore` if you do not want to commit them. When the report is written into an input's top-level
   `.rungstone/` folder, it also leaves a small marker file there, so a later run lists that folder as one
   entry; PLC source files inside it are still compared.
5. **Read it in order.** Attention items first, then what could not be read, then the changes (below).
6. **Decide.** Answer the questions, fix what needs fixing in the vendor editor, export again and run the
   report again until the change is the one you meant. Then the change goes through your site's procedure:
   testing, commissioning, sign-off, by the people who sign off changes there.

Try it on the example in the repository: `python3 -m rungstone what-changed fixtures/plc/ai_change/before
fixtures/plc/ai_change/after -o /tmp/what-changed.md`. In that change the guard interlock contact is gone from
a ladder rung and a jog contact now sits in parallel with the start contact, the door condition is gone from
the press logic, a timer went from 2 s to 5 s, a recipe member shrank from INT to SINT, and three files were
not read or were read only in part. They make four entries under *Could not read or compare*: the TwinCAT POU
appears once as a file and once for its graphical body.

## When an AI assistant drove the vendor editor

- **Review the exports, not the assistant's summary.** An assistant's description of what it did is not a
  record of what changed. The report is built from the two exports alone.
- **Export from the editor yourself**, after the assistant is done, with the project saved. If the assistant
  produced the export, check its date and scope.
- **Read the "Could not read or compare" list closely.** An assistant working in an editor can change things a logic
  export does not hold or Rungstone does not read: device configuration, HMI screens, the native graphical archive of
  a TwinCAT POU, a binary project file. Every file in the two exports is either compared or listed there with whether
  its bytes differ between before and after; hidden folders are compared like any other. Two folders are listed as one
  entry each and are not attention items: a real git directory (`.git` with its HEAD, objects and refs) and
  Rungstone's own `.rungstone` folder at the top of an input, recognised by the marker file the report leaves there
  when it writes into it. Any other folder with one of those names is compared like the rest. A link to a folder is
  listed but not followed. A project file that changed but was not compared is also an attention item: it is a part of
  the change nobody reviewed, so open it in its own tool. Documents, images and other files that are no project files
  are only named ([which files count](no-ai-mode.md#which-files-count)). What the exports do not hold (settings kept
  only in the controller, a part of the project you did not export) cannot appear at all.
- **Safety-related logic stays out.** Rungstone excludes safety-rated logic everywhere: it is never read,
  shown or compared. If a safety program, F-block, GuardLogix safety task or TwinSAFE file is in the export,
  the report names it and says whether it changed, from a fingerprint of its content or its file's bytes, without
  reading or analysing that content; GUIDs, line ids and whitespace do not count as a change. Where no
  fingerprint can be taken it says so. The safety team reviews it in the vendor's safety tools. An AI assistant should not be editing safety logic at all.
- **Nothing here tests the machine.** The report is traced by reading the exports, not simulated or
  hardware-tested. For behaviour, use the scan-cycle simulator (`/rungstone:verify`, results labelled
  simulated, not hardware-tested) and then test under your site's procedure.

## What the report contains

| Section | What it shows |
|---|---|
| Needs the engineer's attention | Changes that touch interlocks, permissives, stops, guards, bypasses or safety-related items: conditions that no longer gate an output, contacts added in parallel, rewired block inputs, inverted conditions (a contact or a `NOT`), an AND that became an OR, a second top-level write that overrides an earlier one, a new write inside an IF, CASE or loop to a signal a top-level line already writes (a bypass), a condition set to a constant TRUE or FALSE outside any IF, CASE or loop (comments, strings and pragmas never count as code here), branch legs and instructions that now run in another order, rungs that moved, rungs the safety net found changed where the comparison could not say what, control-flow instructions (AFI, JMP, JSR, MCR...) added, removed, moved or given another operand, ladder bodies without a stored execution order whose elements moved into another order, I/O addresses, tasks, time values, files that changed but were not compared, and changed logic, declarations or tags whose names read like those signals (mostly English abbreviations such as ILK, INTLK, ESTP, EMO and ESD, plus common German, French and Spanish terms such as NotAus, Verriegelung, Freigabe, arrêt d'urgence and paro de emergencia). Look here first. The list comes from names and rules and can miss a change: a signal with an unusual name, or a change written in a form the rules do not recognise, does not appear here |
| Could not read or compare | Files not read (binary archives, formats Rungstone does not read), files and networks read only in part, safety-related logic excluded on purpose, and what Rungstone never compares. Each unread file says whether its bytes changed |
| Textual logic changes | Structured Text, SCL and ladder text, line by line or rung by rung, with what each change writes |
| Graphical logic changes | LD, FBD, CFC, SFC and GRAPH networks element by element and wire by wire, what now drives each coil and block input, and a side-by-side before and after drawing of each changed network (Rungstone's redrawing, not the vendor editor view) |
| Tags, data types and declarations | Tags added, removed or changed (type, address, retain), data types, declaration lines with initial values, task cycle times and priorities, TwinCAT I/O mapping |
| What else the change can reach | Physical outputs the changed logic writes, where else each written tag is read, and removed tags or POUs the after version still names |
| Review questions | The questions an engineer usually asks about such a change (`/rungstone:review`); questions, not findings |
| Inputs | Every file on each side with its format, whether it was read, and its sha256 |

It is Markdown with a JSON twin (`--json`, or `-o` with the assistant). The command line exits with 1 when anything
changed, needs attention or could not be read, and with 3 when nothing could be read, so a CI job can stop a merge
until someone looks.

## What is and is not read per vendor

From the support tables in the [README](../README.md#supported-formats). "Read" means compared in the report;
everything else appears under "Could not read or compare".

| Vendor and export | Textual logic | Graphical logic | Tags and data | Not read, or read in part |
|---|---|---|---|---|
| Rockwell Studio 5000 `.L5X` | ST routines | RLL rungs, FBD sheets and SFC charts, read as graphs | tags (types, aliases, descriptions), UDTs, AOI definitions, tag data values (presets, setpoints, UDT and AOI members, module configuration; `.L5K` values and other forms by fingerprint only) | `.ACD` projects; safety-rated tag data (fingerprint only); parts no reader takes apart, such as module `ConfigData` (a change is listed as changed, not read by Rungstone, with its path); source-protected routines and AOIs; FBD execution order (not in the export); SFC conditions or bodies in another language than ST |
| RSLogix 500 / PLC-5 ladder text | rungs as text | | | `.RSS` projects; data table values |
| Siemens TIA Portal SimaticML `.xml`, SCL source `.scl` | SCL, STL | LAD and FBD fully; GRAPH in part | tag tables, DBs, UDTs | `.ap*`/`.zap*` archives; what logic reads a start value (start values are compared, their use is not traced); know-how protected blocks; GRAPH elements Rungstone does not recognise (listed as gaps) |
| CODESYS PLCopen XML | ST | LD and FBD fully; SFC and CFC in part | GVLs, DUTs, tasks, `AT` addresses | `.project` files; the device tree and I/O mapping other than `AT` addresses; CODESYS-only CFC elements and some SFC forms (listed as gaps) |
| Beckhoff TwinCAT `.TcPOU` `.TcGVL` `.TcDUT` `.TcTTO`, `.tsproj`/`.xti` | ST POUs and their declarations | none from native files: their LD/FBD/SFC/CFC bodies are a serialized archive, compared by fingerprint only (export those POUs as PLCopen XML to compare them as graphs) | GVLs, DUTs, tasks, I/O mapping links | native graphical bodies (fingerprint only); TwinSAFE files (safety, excluded) |
| IEC 61131-3 ST source, OpenPLC | ST | | declarations | |
| IEC 61499 `.fbt` (Eclipse 4diac) | algorithms (ST) and interfaces | composite FB networks as one line of text | | the execution control chart (states and transitions) is listed, not compared |
| HMI/SCADA files, documents, other files | | | | not compared by this report (the dependency map reads HMI tag files separately) |

Graphical coverage is tested against files written for Rungstone, including edited copies built to break the
readers, not against a corpus of real vendor exports. Anything a reader does not recognise, at any depth, is
listed as a gap on its network rather than guessed.

## The visual page (`--html`)

`python3 -m rungstone what-changed <before> <after> --html what-changed.html` (or with `--git`) also writes one
HTML file to open in any browser. The page is experimental: its drawings are built from the export and have not
been compared with the vendor editor's view, so read the rung text and the Markdown report alongside it; the
Markdown report is the same with or without `--html`. It shows the change the way a code-review site shows a
software diff:

- each changed ladder rung drawn twice, before and after, side by side (one above the other when the rung is
  wide): contacts, coils, instruction boxes with their operands, branches, and the rung comment. Removed
  elements are marked red on the before side, added ones green on the after side, changed ones amber, and an
  element that stayed but is connected differently (moved into or out of a branch) purple. Added and removed
  rungs are drawn on their one side only;
- under each pair of drawings, numbered sentences: what changed, element by element, each with the attention
  questions about that element numbered under it (1a, 1b), then the questions about the rung as a whole. An
  element whose own instruction and operands did not change, and whose neighbours did, is "reconnected", never
  removed and added. The same number sits on the element each sentence is about, in the before drawing, the
  after drawing or both, placed clear of the names and values. A removed element leaves a faint dashed ghost
  marked "was here" in the after drawing, and an added one a dashed empty slot marked "added here" in the
  before drawing, where its neighbours are the same on both sides; a removed branch leg leaves a dashed ghost
  leg under what is left of its branch (or under the run its one remaining leg became). Elsewhere there is no
  ghost, only the number on the side where the element is. Numbers and ghosts sit in a layer over the drawing
  and are not part of the logic. The rung text is under the sentences;
- the rung text of a Logix rung, once per rung, before and after side by side (one above the other on a narrow
  window), laid out by its own structure as the drawing reads it: each branch leg on its own line, indented by
  nesting depth and numbered within its branch ("leg 1", "leg 2"), the brackets (or `BST`, `NXB`, `BND`) on
  their own lines. Instruction names are coloured by what they do, from the sets the drawing and the comparison
  already use: condition tests (contacts and compare boxes, italic), instructions that write (coils, and boxes
  whose operands say what they write, bold), control flow (framed, as in the drawing) and any other instruction.
  For the colour only, the page also counts as writes some instructions the Logix instruction reference
  documents as writing an operand that the comparison's list does not hold (SQRT, GSV, SSV, MSG, PID, FAL,
  FFL, BSL, SQO, CTUD, string conversions...). ONS, OSR and OSF test the rung and also write their storage bit:
  they are shown as writes, so the write is not hidden. Constants are muted, and a member prefix that repeats
  through the rung (`EquipmentPhaseTest.`) is dimmed, never hidden or shortened; every colour on the rung text,
  dimmed prefix included, has a contrast of at least 4.5:1 against what it sits on. The change marks and sentence numbers on the instructions are the drawing's own
  (removed: dashed outline, added: solid, changed: double, connections changed: dotted), not a second
  comparison; in an element the comparison calls changed, the operands its sentence names as changed are
  underlined. Leg numbers, "(empty leg)" and the numbers are labels drawn by the page's style, not text, so
  copying the laid-out text copies only the rung text. While it builds the page, Rungstone checks every rung:
  the laid-out text with its whitespace removed must equal the exported text with its whitespace removed,
  character for character. Only the ASCII space, tab, carriage return and line feed count as layout whitespace:
  a rung holding any other character between its instructions (a no-break space, a line separator) would show
  it as a plain space, so it is shown as its one line instead, with the character named. A rung that is not
  read, that does not read back exactly, whose branches nest more than 12 deep (too deep to indent readably),
  or whose layout fails for any other reason is shown as its one line with a note saying why; that never stops
  the page. A rung whose text is empty says so. The exported text is under it in a collapsed line for copying.
  Known limit: that line, like the rung text line on main, does not keep the whitespace around the rung text
  (most L5X files wrap it in line breaks); everything between its first and last character is as exported. Where a routine's other rung text changes are listed as text, a rung that has its
  own card links to it instead of being printed again;
- order is logic, and Rungstone reads it, it does not simulate it, so it never concludes that an order change
  has no effect. Logix runs a rung left to right and a branch's legs top to bottom: legs listed in another order,
  at any depth, are a changed rung with the sentence "legs of this branch now run in a different order (...;
  Rungstone does not work out whether the result changes): ... before, ... now", and instructions that now run in
  another order outside such legs (`XIC(A) XIC(B)` -> `XIC(B) XIC(A)`) get "instructions of this rung now run in a
  different order". An attention question asks whether the new order is intended when the instructions that moved
  touch the same tag, counted conservatively: by base name, so members and elements of one tag are one tag
  (`Motor.Run` and `Motor.Stop`, `A[1]` and `A[I]`, a `COP` or `FLL` over an array and anything in it), an index
  read counts as a read (`MOV(1,I)` before `XIC(A[I])`), an alias counts as the tag it stands for, and a
  subroutine call or add-on instruction counts as touching everything. The writing instructions of those legs are
  marked amber; legs that touch nothing in common (plain contacts, say) are said about the rung, with no mark
  and no question;
- a rung whose text now stands in another place moved: one entry, "moved from rung 3 to rung 7, its text
  unchanged", naming the rungs it now runs before or after, with an attention question when one of them reads or
  writes what it writes or writes what it reads, never as logic removed in one place and added in another;
- a safety net under the comparison (`change_invariants.py`), with its own reading of the rung text and none of
  the comparison's pairing. What it compares, and only this:
  - a pair of Logix rungs, by their rung text: if the text differs (spacing that means nothing aside), the rung
    must be reported with a sentence; each instruction with its operands that one side holds more often than the
    other must be named by a sentence of its own (an added, removed or changed sentence about that instruction:
    two more `XIC(A)` need two, and a mark another sentence puts on it does not count); if the instructions both
    sides hold run in another order, a sentence must say so;
  - a pair of other networks (PLCopen LD/FBD/SFC bodies, L5X FBD sheets and SFC charts, Siemens LAD/FBD
    networks), by the elements and connections Rungstone read: each element (its kind, operand or expression,
    type, instance, modifiers, its block pins' names, directions, negation and edges as the export stores them
    with the element, and for a comment the element it is attached to; not its id, position or size) one side
    holds more often must be named by a sentence of its own, a changed connection (a wire's kind, such as a Logix
    feedback wire, included) must be said, and so must a change of the execution order the export stores. For the
    order, exactly one thing is treated as equal: order 0 on more than one element of a network is the same as no
    `executionOrderId` at all, because Beremiz writes 0 on every element that has no order of its own where other
    exports leave the attribute out. Every other stored value, a single 0 included (CODESYS counts from 0), is a
    position, compared relative to the others (every value renumbered alike is no change), and an element with no
    order of its own stands apart from the ordered ones. Any other difference (an order given to one element,
    removed, or moved to another element or to another of two copies; all 0 against all 3) is a change.
    When all of these are the same as counts, the two networks must still be
    the same under an exact one-to-one renaming of ids (every wire, pin input, constant, rail feed, wire kind,
    order and anchor kept), or the net asks for a sentence: an input, a constant or a rail feed moved between two
    elements that look alike changes no count. A pin, or a
    pin's direction, that the export does not store with the element and Rungstone works out from a wire (an L5X
    block stores no pin directions; a Siemens part lists only some of its pins; an SFC step's actions are
    elements of their own) is a fact of that wire, and the net checks it as a connection. A comment's anchor is
    part of the comment, named by the net's own means and never by the comparison's pairing: by what the element
    is when no other element on either side is the same, else by what it is together with what it is wired to,
    one hop each way, when that is unique on both sides. When neither tells the element apart (two copies wired
    the same way), the comment counts as changed unless the whole network, anchors included, is the same under
    that renaming. The net works the renaming out exactly; past a work limit (200,000 steps, reached with a few
    hundred elements that all look alike) it does not try and the network is reported. A pure renumbering is the
    only difference the net lets go unsaid;
  - a network with a part Rungstone does not read: its export's own XML (in a fixed form, positions and sizes
    aside) is compared as a whole. When it differs, the network says "this network changed and Rungstone could
    not read all of it: review it in its own tool", in its entry and in what needs the engineer's attention, next
    to whatever the comparison found in the part it read;
  - every network of either side must be in exactly one pair (or be added or removed).

  Where the comparison falls short, the rung says "this rung changed and Rungstone could not say exactly what:
  read the rung text" and is listed under what needs the engineer's attention; `rungstone what-changed` then
  exits with its code for a change found (as it does whenever anything changed; the skill's `change_report.py`
  exits 0 either way). What the net does not compare: a Logix rung whose text Rungstone cannot read (it is shown
  as its text, and listed as read in part); textual languages (ST, SCL, IL, STL), which the line-by-line text
  diff covers; whether a sentence is right in what it says beyond naming the instruction; connections inside a
  network part that was not read; and anything outside the logic (tags, types, tasks), which the report
  compares on its own. A bug in the comparison of what the net compares gives an extra or vague report rather
  than silence; elsewhere the net is no guarantee;
- what the comparison says about a network element beyond its name: a block whose pins changed ("pins inputs
  IN1, STOP; outputs OUT -> inputs IN1; outputs OUT", or for a pin's negation or edge alone "pin STOP negated:
  (none) -> yes"), a comment now attached to another element ("comment note is now attached to block TOFR_01 (it
  was attached to nothing)", "comment why moved from input A [->block T1.TimerEnable] to input A [->block
  T2.TimerEnable]", where the brackets tell two elements of the same kind and name apart by their wiring), a
  constant placed on a sheet and wired to nothing (an element of its own; a wired
  constant is told as the parameter of what it feeds), and, on the page, a power rail added or removed ("removed
  right rail"). A pin the export gives no name is written "(pin with no name)". Known limits, in plain words: an
  L5X block's pins are the ones the export lists as visible, so showing or hiding a pin in the editor is reported
  as a pin change; when a comment moves between, or a connection changes at, one of several copies of an element
  that look the same, their own connections included, the report names the copy by a number that is only its
  order in the export, says so, and keeps it under what needs the engineer's attention to check in the vendor
  software (the page names such an end by its connections, and says when even that does not tell the copies
  apart); a wire that becomes a feedback wire is said as a wire removed and one added "(feedback wire)", and on
  the page as "connection ...: a plain wire -> feedback wire"; two identical unwired constants are told apart only by a
  number (`input 100 [] #1`);
- the work Rungstone does to pair identical elements on the page (a rung of hundreds of the same instruction) is
  limited to 10,000,000 steps per rung or network (a few seconds). Past it, pairing stops where it is, every
  identical element that may have changed is marked as one that cannot be told apart, and the card says that the
  work limit was reached and that the connections listed may be more than changed. In the report, two long rungs
  (whose text lengths multiply to more than 2,000,000) are compared for pairing by an upper bound of their
  similarity, not the full measure, so no input runs the pairing unbounded;
- control-flow instructions (AFI, NOP, JMP and LBL, TND, MCR, JSR, SBR, RET, FOR, BRK, EVENT, SFP, SFR, EOT,
  UID, UIE) act on the rung, the scan or what runs, not on data. They are drawn light blue with an inner
  rounded frame, the drawing's tooltip says what each does, and adding, removing or moving one (or a whole rung
  that holds one), or changing its operand (`JSR(Fill,0)` -> `JSR(Drain,0)`), is an attention question that says, in plain words, what it does to the rung or the scan (`AFI` makes the rung condition false
  from that point, or, inside a branch leg, that leg's condition only; `JMP` names its label's rung and the rungs
  it skips, or repeats when it jumps back; `LBL` names the rungs that jump to it; `MCR` names the rungs of its
  zone; where the label or the zone's other end is not found, it says which could not be worked out; `TND` ends
  the scan of the routine). A removed control-flow instruction is asked about as control flow, never as a
  condition that no longer gates an output. What drives
  an output reads `FALSE` after an `AFI`, and passes through the others. Control-flow instructions Rungstone
  does not describe (JXR, NXT) say to check their effect in the vendor documentation;
- rung text written with keyword branches (`BST ... NXB ... BND`) is read as branches. A bare word the page does
  not know as an instruction stops the rung: it is not drawn, its text is shown, and it is listed as read in
  part, so an unknown word can never hide a branch;
- a check made while the page is built: every numbered sentence must point at a marked element in the drawings,
  and every marked element must have a sentence. Where they do not agree, the rung says "the report and the
  drawing disagree here; read the rung text", both are still shown, the top of the page counts those rungs, and
  the command's exit code is the usual one for a change found;
- networks shown as text and text changes carry the same numbers beside the rows they refer to;
- at the top, a list of every changed rung and network linking down to it, and each attention item links to
  its numbered sentence beside its rung;
- what needs the engineer's attention and everything that could not be read or compared, before the changes
  and in full;
- changed Structured Text (and other textual logic) as a line diff;
- the full Markdown report at the end, for tags, data types, tasks, I/O, reach, questions and inputs.

What is drawn, and how faithfully:

| Source | Drawn | How |
|---|---|---|
| Rockwell L5X ladder rungs | yes | From the rung text, in the editor's order: series left to right, branches as stacked legs. Spacing is Rungstone's own. Operand names in boxes (Timer, Preset, Accum...) for common instructions; other instructions show their operands in order |
| PLCopen XML ladder (CODESYS, OpenPLC, Beremiz) | yes | At the element positions and sizes the export stores, wires along the routes it stores. Where an export stores no wire route (or no pin positions on a block), the page says so under the drawing and draws those connections as right-angle lines; which element connects to which is still exact. Execution order: compared as positions among the elements both versions have when the export stores an `executionOrderId` for every executable element. When only some elements store one, an order given, removed or moved ("changed block ADD: execution order (none) -> 5") is said, with a question under what needs the engineer's attention; order 0 on more than one element counts as no order, as Beremiz writes it (see the safety net above). Without any, the order a vendor runs the elements in is not in the export; when elements that run (coils, blocks, jumps, returns) moved into another top-to-bottom, left-to-right order, the network is not called "layout only", and a question asks whether any of them writes what another reads or writes in the same scan and whether the new order is intended. A change of the run order that keeps the elements' order on the page is not seen |
| FBD, SFC, CFC, Siemens LAD/FBD/GRAPH, other ladder text, TwinCAT native graphics | no | Shown as the text description (and the change list) with a note saying it is not drawn |
| PLCopen bodies whose stored positions put two elements on top of each other | no | Shown as text, with a note naming the two elements: a drawing at those positions would hide one under the other |
| Any network with a part Rungstone did not read | no | Shown as text, with what was not read |

The page is one self-contained file: no scripts, no fonts, images or anything else loaded from the network, and a
Content-Security-Policy that blocks scripts. Every name, comment and operand taken from the exports is escaped,
so an export cannot put markup or script into the page. It is written only where `--html` says, never inside an
input folder (except its top-level `.rungstone/`).

The page needs Rungstone's scripts, so it comes with the command line and the full plugin (`/rungstone:what-changed`
writes it next to the Markdown report). The plugin directory's skills-only edition does not include it: that
edition ships no scripts and does the work by reading, and a rung drawn by reading instead of by the script's
exact reader would be an approximation, which this page never draws.

To review changes commit by commit when the exports are kept in git, see [exports-in-git.md](exports-in-git.md).

## What it is not

- Not a sign-off. The report records what changed and what could not be checked; it does not record that
  anyone accepted the change. Rungstone Pro adds engineer sign-off records.
- Not a simulation or a test. Everything in it is traced by reading, not simulated or hardware-tested.
- Not a safety review. Safety-rated logic Rungstone detects is left out and listed for the safety team, and detection, by structural marking or name, can miss a block.
- Not a judgement. "Needs attention" is a sorting rule over names and changes, not a risk assessment. It can
  miss a change, and an empty attention list says nothing about the machine: read every change in the report.
