# Importable ladder and function block output: findings

Date: 2026-12-18. Scope: should Rungstone write ladder (LD/RLL) and function block (FBD) logic as files a vendor
editor can import, as drafts for an engineer to review? Today Rungstone only reads exports.

How to read this: **Confirmed** means a source I read says it, and the source is cited. **From our code** means
it is a property of Rungstone's reader (`skills/rungstone-plc/scripts/graph_model.py`) or of tests in this
repository. **Not confirmed** means I believe it from general knowledge of these formats but could not read a
source that says so. No vendor software was installed or run, and nothing was downloaded. Rockwell's own
documentation site refused automated reading (HTTP 403). The Rockwell section was then revised on 2026-12-18 from
the owner's copy of the import/export manual (1756-RM014E-EN-P), with page numbers. Points the manual does not
settle stay marked as not confirmed, with the reason.

One caveat applies to everything below. **Every fixture in this repository is original content written for it, not
a real vendor export.** Our readers were built to the published formats and checked against those fixtures. So
"our reader reads it" does not prove "a real export looks like this", and "our writer writes what our reader
reads" proves even less about what the vendor editor accepts.

## Summary

| | Rockwell L5X (ladder rungs) | PLCopen XML (CODESYS and others) | Siemens SimaticML (TIA Openness) |
|---|---|---|---|
| How an engineer imports it | Right-click in a ladder routine, then Import Rung (third-party source: v20.01 and later; the Rockwell manual documents only full-project File > Open, pp.26–28) | Project, then Import PLCopenXML, with a conflict dialog | Only through the TIA Portal Openness API, from a program the engineer runs (no UI path confirmed) |
| What the file needs | Root element and context/target structure as in the manual's partial-export example (p.117), rungs per pp.208–209. Whether referenced tags must be in the file: not in the manual | A full TC6 project document. Every graphical element needs a position, connection points and ids | A full block document: interface sections, compile units, UIds, multilingual texts, all for a specific TIA version |
| Does our model hold enough to write it back? | Yes for rung logic. Rung text is a linear grammar our reader models completely | Partly: positions, ids and wires yes. Connection-point offsets, vendor addData and element documentation no | No. Only the FlgNet logic; the interface and block attributes are not in the graph model |
| Round trip realistic? | **Yes. Prototyped** (see Part 2) | Possible for FBD; LD in CODESYS has a known LD/LD2 import issue | Not from our model; it would need the source document copied around the logic |
| Testable here | Our reader only | Our reader. The TC6 XSD is public but was not downloaded | Our reader only; no public schema confirmed |
| Recommendation | **First** | Second (FBD), after one Rockwell import trial | Last; needs a partner with TIA Portal and Openness |

## Rockwell L5X

Primary source, read 2026-12-18: *Logix 5000 Controllers Import/Export Reference Manual*, publication
1756-RM014E-EN-P, November 2026 (the owner's copy). Page numbers below are the manual's printed pages, which
match the PDF page numbers. Several examples in it are images; I read those pages as images. Earlier search-snippet
and third-party points are kept only where the manual is silent.

### What the manual settles (confirmed, with page)

- **File and root.** An .L5X has "an optional XML declaration and a required root element tag
  (RSLogix5000Content)" carrying the application version information (p.38). Its full-controller example root
  carries `SchemaRevision="1.0"`, `SoftwareRevision`, `TargetName`, `TargetType="Controller"`,
  `ContainsContext="false"`, `Owner`, `ExportDate` and `ExportOptions="DecoratedData ForceProtectedEncoding
  AllProjDocTrans"` (p.38, image).
- **Partial exports.** The manual's one partial-export example is an Add-On Instruction (p.117, image).
  - Its root carries `SchemaRevision="1.0"`, `SoftwareRevision="26.00"`, `TargetType="AddOnInstructionDefinition"`,
    `ContainsContext="true"`, `Owner`, `ExportDate` and `ExportOptions="Context"`. It has **no `TargetName`**.
  - Inside, `<Controller Use="Context" …>` and `<AddOnInstructionDefinitions Use="Context">` wrap
    `<AddOnInstructionDefinition Use="Target" …>`.
  - The attribute `Use` is "L5X only. Specify context or target" (p.57).
  - The example also lists a `<Dependencies>` element that names another AOI by name without including its
    definition.
- **Rungs.** The rung structure is `<Rung Number Type>` with an optional `<Comment>` CDATA and a `<Text>` CDATA of
  "rung_neutral_text" (p.208).
  - Rung types: `N` is Normal. `I`, `D`, `IR`, `rR`, `R`, `rI`, `rN`, `e`, `er` and `d` are insert, delete,
    replace and pending-edit types (p.209).
  - Rungs use neutral text, and "Each rung ends with a semicolon" (p.209).
  - The manual's L5X ladder example shows rungs with `Type="N"`, an empty comment, `NOP();`, and an empty operand
    position as in `GSV(WALLCLOCKTIME,,DateTime,…)` (pp.204 and 210, images).
- **Neutral text.** Each instruction has a neutral text format (pp.211–222). Examples: `TON(timer,preset,accum);`
  (p.221), `CTU(counter,preset,accum);` (p.213), `OTE(data_bit);`, `ONS(storage_bit);` and `NOP();` (p.219).
  - Branch examples are written `XIC(conveyor_a)[,XIC(input_1) XIO(input_2) ]OTE(light_1);`, that is legs
    separated by commas, an empty leg allowed, and series inside a leg separated by a space (p.211, L5K form).
  - White space "can occur anywhere in an import/export file, except in keywords or names" and is ignored outside
    descriptions (p.40). The spacing our writer uses (` ,` and ` ]`) is therefore immaterial.
- **XML comments** are ignored by import and may sit anywhere except inside a tag, and `--` may not appear in
  one (p.40). Our draft notice is an XML comment after the declaration and contains no `--`.
- **Localized documentation.** Rung comments can be held per language and "are exported in all formats" (p.52).
  Our reader keeps only the plain `<Comment>`.
- **Full-project import changes the project.** Importing an .L5X project gives a new creation stamp. A project
  changed offline, including by an .L5X import, clears the download stamp, after which you must download or
  upload before going online (pp.36–37). This matters for the trial: use a scratch project only.
- **Menus.** The manual documents only full-project import through File > Open (pp.26–28), and component export
  by right-clicking a component and choosing Export Routine (p.35). **It does not document importing rungs or
  routines into an open project.** The Import Rung steps come only from the third-party page below.
- **Ordering rules for complete files.** Data types are defined first, and a UDT that another uses comes before
  it (pp.77–78). Tags come after modules and AOIs (p.175). An AOI referenced by another AOI in the same file comes
  first (p.101).

### What the manual does not settle (still not confirmed, and why)

- **`TargetType="Rung"` and `TargetCount`.** The manual never shows a rung or routine export, never lists
  TargetType values and never mentions TargetCount. The prototype keeps `TargetType="Rung"` with `TargetCount`.
  Only an import trial, or a real rung export to compare, settles it.
- **Must referenced tags, data types and AOIs be in the file?** The manual gives ordering rules for complete
  files, and the p.117 partial example names a dependency without including it. It says nothing about what a rung
  import does with a tag the file does not define. The third-party page says same-named tags prompt to overwrite
  or rename ([Industrial Monitor Direct](https://industrialmonitordirect.com/blogs/knowledgebase/importing-l5x-rungs-in-studio-5000-logix-designer)).
- **Which ExportOptions an import needs.** Only two example values appear: the full export's list (p.38) and
  `Context` for the partial export (p.117). Nothing states that import reads or requires any of them. The writer
  now uses `Context`, as in the partial example.
- **How SoftwareRevision and SchemaRevision are checked.** The manual says the root carries version
  information (p.38) and shows `SchemaRevision="1.0"` in both examples. It states no rule for files from other
  versions.
- **The `?` operand.** The manual never mentions it, and every neutral-text format names a real operand (for
  example `TON(timer,preset,accum)`, p.221). Logix exports are known to show `?` for an unset timer or counter
  preset and accum, and our fixtures copy that, but this is not from the manual. The writer now refuses `?` in new
  rungs. In a round trip it writes `?` as the export had it and lists those rungs.
- **What makes a rung import fail.** The manual lists no failure cases for rung import. The failure statements it
  does make are for FBD (see below) and for complete files (the ordering rules above).
- **The Import Rung menu path and version.** Third-party only: v20.01 and later, right-click a rung, choose
  Import Rung ([Industrial Monitor Direct](https://industrialmonitordirect.com/blogs/knowledgebase/importing-l5x-rungs-in-studio-5000-logix-designer)).

### What the writer had wrong, and what changed (head `7a6a75d`)

- **ExportOptions.** It wrote `NoRawData L5KData DecoratedData Context ForceProtectedEncoding AllProjDocTrans`.
  Those are data-format and documentation options for content the file does not hold. It now writes `Context`, as
  in the p.117 partial example.
- **`?` operands.** New rungs could contain `?` (the example model had `TON(Run_Timer,?,?)`). New rungs with `?`
  are now refused, and the example model uses `TON(Run_Timer,5000,0)`, which matches `TON(timer,preset,accum)`
  (p.221). Round trips keep `?` as exported and report those rung numbers.
- **Matched the manual already, now tested:**
  - the XML declaration
  - `SchemaRevision="1.0"`
  - `ContainsContext="true"` with no `TargetName`
  - `Use="Context"` on the controller, program, routine and their collections, and `Use="Target"` on each rung
  - `Type="N"` only (other rung types are online-edit types, p.209, and the writer refuses them)
  - each rung ending in `;`
  - the draft notice as an XML comment without `--`

### Round trip from our model: realistic (unchanged)

- Rung text is neutral text with series and branches. The manual's grammar (pp.209–222) is what `rll_graph`
  reads, and the prototype writes back only text that re-reads to the identical graph.
- What the model does not keep:
  - whitespace, which has no meaning (p.40)
  - localized rung comments (p.52)
  - tag definitions and data
  - online-edit rungs, which the writer refuses

### FBD sheets (affects step 3)

The manual documents FBD in detail (pp.223–255), and the rules are strict.

- **Order.** On L5X import, sheet elements "must appear in the exported order", and wires come after all other
  components (p.228).
- **Identifiers.** Each element needs an ID that is unique within its sheet (p.228).
- **Positions.** X and Y are grid positions from the sheet's upper-left corner (pp.231–234).
- **Blocks and references.** Blocks carry `VisiblePins` as a space-separated list (p.233). A block whose operand
  is not a qualified tag of the right type does not pass Logix Designer's check of the logic (p.233), and the same
  goes for a reference whose operand is not a qualified tag or literal (p.231).
- **Wires.** "Wires that are not correctly specified are not imported" (p.242). A bad wire is dropped silently, so
  any FBD trial must count wires after import.
- **Sheets.** Sheet numbers are assigned on import from file order, not from the `Number` attribute (p.228).

Our FBD reader keeps IDs, positions and wires, but it does not keep the element order rule or `VisiblePins`. The
step 3 estimate stays at **1 to 2 weeks**: about a week for a round trip that respects the order and pin rules,
and another for placing new blocks. The silent dropping of bad wires argues for doing the FBD round trip first
and placing new blocks second.

## PLCopen XML (CODESYS, and other tools that import it)

### What vendors document publicly

- CODESYS: **Project > Import PLCopenXML** with a project open. A dialog lists the objects in the file that can be
  inserted at the current point. Name conflicts are resolved per object: replace the existing object, rename the
  new one (`_<no>` appended), or skip it. The restriction stated is that VAR_GLOBAL and VAR_GLOBAL CONSTANT cannot
  share one variable list.
  [CODESYS help: Import PLCopenXML](https://content.helpme-codesys.com/en/CODESYS%20Development%20System/_cds_cmd_import_plcopenxml.html),
  [ABB-hosted CODESYS help: import dialog](https://help.plc.abb.com/_cds_cmd_import_plcopenxml_dlg.html),
  [options](https://help.plc.abb.com/AB270_en/_cds_dlg_options_plcopenXML.html) (import folder structure on or off).
- CODESYS release notes, LD/FBD 4.6.0.0: "LDFBD-345 … PLCopenXML import is not able to distinguish between LD and
  LD2" (marked fixed; the expected behaviour is not described).
  [Release notes](https://api-it.codesys.com/fileadmin/user_upload/CODESYS_Group/Ecosystem/Up-to-Date/Releases-Lifecycle/Release-Updates/Release-Notes/Release-Notes-CODESYS-LD-FBD-4600.html).
- CODESYS V2.3 project reuse notes say LD with parallel branches is imported with "the part before the branch …
  repeated for each branch", FBD has "No restrictions", and for CFC "The layout of large boxes can lose quality" and
  "Macros cannot be imported". These notes cover V2.3 reuse, not PLCopen XML in general.
  [ABB-hosted CODESYS help](https://help.plc.abb.com/_cds_Restrictions%20reusing%20project.html).
- A CODESYS forum user reports that "not ALL data is stored in the PLCopen xml files" and that re-importing may lose
  information. [CODESYS Forge](https://forge.codesys.com/forge/talk/CODESYS-V2/thread/e148e37817/).
- **Not confirmed:**
  - Which TC6 schema version (2.0 or 2.01) CODESYS reads. None of the pages say.
  - What Beckhoff TwinCAT, Beremiz/OpenPLC Editor and others accept.
  - The PLCopen TC6 XML specification ([plcopen.org PDF](https://www.plcopen.org/sites/default/files/downloads/plcopen_xml_exchange.pdf))
    was not read.

### What an import file must contain

- A full `project` document: `fileHeader`, `contentHeader` (with coordinate information for the graphical
  languages), `types`/`pous` with each POU's `interface` and `body`.
- In a graphical body, every element has a `localId` and a `position`, and every connection names its source with
  `refLocalId` (plus `formalParameter` for block outputs). This is from our reader and the TC6 structure it
  implements; it was not checked against the PDF.
- CODESYS-specific content (CFC, its LD networks) lives in `addData`, which is vendor data.

### Round trip from our model: partial

- Kept: localIds, positions, sizes, executionOrderId, wire routing points, negation, edge and storage flags, and
  block pins that are wired or declared.
- Not kept:
  - `relPosition` of connection points, which a graphical editor needs to attach a wire to a pin.
  - `addData`, the vendor data, including CODESYS's own LD/CFC structure.
  - Element documentation.
  - The POU interface. parse_project reads declarations separately, not as part of the graph.
- An FBD writer is plausible: copy what the graph lacks from the source document and add a layout for new elements.
  CODESYS LD is riskier because of the LD/LD2 issue above. Without CODESYS, the only extra check available is
  validation against the public TC6 XSD, and that file was not downloaded here.

## Siemens SimaticML (TIA Portal Openness)

### What Siemens documents publicly

- SimaticML blocks are imported through the Openness API: `blockGroup.Blocks.Import(new FileInfo(...),
  ImportOptions.Override)`. The requirements are that "The TIA Portal Openness application is connected to the TIA
  Portal", that a project is open, and that the "PLC is not online". FB, FC, OB and global DB are supported, in
  LAD, FBD, GRAPH, SCL or STL. "Missing instance DBs are not created automatically." Attributes marked ReadOnly or
  Informative are not imported, and a file with no block version gets version 0.1.
  [TIA Portal V20 Openness: Importing block](https://docs.tia.siemens.cloud/r/en-us/v20/tia-portal-openness-api-for-automation-of-engineering-workflows/export/import/importing/exporting-data-of-a-plc-device/blocks/importing-block).
- The same manual has pages titled "Installing TIA Portal Openness", "Adding users to the 'Siemens TIA Openness'
  user group", "XML structure of the block interface section" and "Version Specific Simatic ML Import".
  [Openness overview](https://docs.tia.siemens.cloud/r/en-us/v20/tia-portal-openness-api-for-automation-of-engineering-workflows).
  **Their bodies were not read**, so the exact XML requirements and the user-group requirement are not confirmed.
- Third-party: the errors "Cannot create object 'SW.Blocks.FB' with SimaticML ID '0'" and "The enabler file is
  invalid" are attributed to a missing enabler file.
  [Industrial Monitor Direct](https://industrialmonitordirect.com/blogs/knowledgebase/resolving-tia-openness-import-error-with-enabler-files)
  (not a Siemens source). Two Siemens forum threads on import errors refused automated reading (HTTP 403).
- **Not confirmed:**
  - Any way to import SimaticML from the TIA Portal user interface without writing an Openness program, for
    example through the Version Control Interface or a workspace. I did not find or read a source on this.
  - Only V20 documentation was read.

### What an import file must contain, and why round trip is not realistic from our model

- **Not confirmed in detail** (the XML-structure page was not read). From our reader and the fixtures, a block
  document has a `Document`/`Engineering version`, a block element with an `AttributeList` (including the full
  `Interface` sections), and an `ObjectList` of compile units, each holding a `NetworkSource`/`FlgNet` of `Parts`
  and `Wires` keyed by UIds, plus multilingual title and comment objects.
- Our graph model holds only the FlgNet logic (parts, calls, operands, wires, with the export's UIds as ids). The
  interface, block attributes and multilingual texts are not in it. A writer would have to copy most of the source
  document around regenerated networks, and an engineer would still need an Openness program to import the result.
  That is a large adoption step for a draft.

## What we can and cannot test without the vendor editors

What we can test here, and the prototype does:

- The written file is well-formed XML and Rungstone's own reader identifies it as an L5X.
- Every rung read back from the written file gives the identical graph: number, comment, every node with its pins,
  every wire, in order. Tested on the two ladder routines in our fixtures and on twelve hand-written rung shapes,
  including nested branches, empty legs and output branches.
- For the round trip, the rung text matches the export's text character for character, ignoring spaces (7 of 7 and
  2 of 2 rungs).
- A graph with no series/branch text is refused. So are safety content, rungs with an online edit in progress,
  overwriting a file, and writing over the input.

What stays unproven until someone with Studio 5000 tries an import:

1. Whether Logix Designer accepts the file at all. The structure follows the manual's partial-export example
   (p.117), but `TargetType="Rung"` and `TargetCount` are not in the manual, and neither are context elements with
   no `Tags` or `DataTypes` sections.
2. What happens when the rungs use tags that are not in the file. We write no tag definitions, so the tags must
   already exist in the project, and nobody has seen how the import configuration dialog treats this.
3. Whether a file written with one `SoftwareRevision` imports into another version.
4. Whether rung comments import as written. The `<Comment>` CDATA form is the manual's (p.208), but nothing in
   the manual says how a rung import treats it.
5. Whether round-trip rungs that keep a `?` operand (rungs 1 and 5 of the Fill_Station trial file) import. The
   manual does not describe `?` (see above). Also whether the rungs then pass Logix Designer's own check of the
   routine.
6. ~~Whether the ` ,` / ` ]` spacing matters.~~ Settled by the manual: white space is ignored outside keywords and
   names (p.40).
7. That real exports look like our fixtures at all. See the caveat at the top: our fixtures are not real exports.
   The trial also opens our Fill_Station fixture as a whole project (File > Open, pp.26–28), which tests that.

The trial steps are in `reports/l5x-import-trial.md`.

## Recommendation

**Do Rockwell L5X ladder rungs first.** The rung text is a complete, linear grammar that our model already reads
without gaps, so writing it back is exact and checkable here. The vendor-supported entry point (Import Rung) works
at the granularity a draft should have: a few rungs into an existing routine, reviewed by the engineer in the editor.

**Smallest useful slice** (built as the Part 2 prototype): an experimental command that writes rungs for one routine
into a new rung-level .L5X, either read back from an export or from a graph model. Every rung is re-read before
anything is written, safety content is refused, and every output says it is an untested draft.

**Next steps and size:**

1. **Gate: one import trial by an engineer with Studio 5000** (about half a day of their time). Import the two
   prototype outputs (a round trip of `Fill_Station.L5X` and the new-rung model), and send back a real rung export of
   their own. Nothing below should start before this.
2. If the trial works, or fails on fixable structure: match the real rung export's root attributes and
   `ExportOptions`, and add referenced tag, UDT and AOI definitions (`Use="Reference"`), copied from the source
   export or declared in the model. Then wire the command into the skill, so that Claude drafts a graph model from
   the engineer's description and the command writes it. About **3 to 5 days**.
3. L5X FBD sheets (the function block editor the VP of Engineering mentioned): still **1 to 2 weeks**, plus
   another import trial. The manual's strict rules (pp.228–242) mean about a week for a round trip that respects
   element order, unique IDs and `VisiblePins`, then about a week for placing new blocks. Bad wires are dropped on
   import without an error (p.242), so that trial must count wires.
4. PLCopen XML FBD for CODESYS: **about 2 weeks**, plus a trial in CODESYS. SimaticML: only with a partner who has
   TIA Portal and Openness, **3 weeks or more**.

**Open question for the customer:** which editor the motion company's engineers use. If they are on Siemens or a
CODESYS-based platform rather than Rockwell, this order changes. The Rockwell prototype still shows the approach,
but it would not be what they import.
