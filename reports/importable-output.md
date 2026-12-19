# Importable ladder and function block output: findings and verification

Date: 2026-12-18 (sixth revision, after the third review of `5922b63` on the real-file corpus). Scope: should Rungstone write ladder (LD/RLL) and function block (FBD) logic as
files a vendor editor can import, as drafts for an engineer to review? What can we check without the vendor
editors, and what can ship?

How to read the status column:

- **Manual p.N**: Rockwell's *Logix 5000 Controllers Import/Export Reference Manual*, 1756-RM014E-EN-P, November
  2026 (the owner's copy, read in place). Printed page numbers, which match the PDF page numbers. Quotes are short.
- **Real export**: compared with files written by the vendor's own editor and published in open-licence
  repositories (links in the tables below). The files were read in memory for the comparison and are not saved in
  this repository.
- **TC6 schema**: checked with `xmllint` against PLCopen's own `tc6_xml_v201.xsd` (SHA-256 `591b92ba…c51e20f`, the
  file in PLCopen's download "PLCopen XML version 2.01 xsd file").
- **Unproven**: nothing we have settles it. Only an import in the vendor editor would.

No vendor software was installed or run. Nothing here has been imported into Studio 5000, CODESYS, OpenPLC Editor
or Beremiz. Every file the writers produce says so.

## Summary and recommendation

| | Rockwell L5X rungs | PLCopen TC6 2.01 LD/FBD | Siemens SimaticML |
|---|---|---|---|
| Built | Yes: `experimental-l5x-rungs` | Yes: `experimental-plcopen` | No |
| Checked against the format's own reference | Manual, plus 5 real Studio 5000 rung exports and 3 real routine exports | PLCopen's TC6 2.01 schema, plus 38 LD/FBD POUs from 14 public PLCopen files, most written by OpenPLC Editor or Beremiz | — |
| Result | Round-trip output matches the real rung exports field by field: same root, same rung text, the same referenced definitions byte for byte | Every output passes the schema check. All 32 editor-written POUs that read completely (34 written in all) come back field by field identical; the writer now refuses any POU whose content it would not carry | — |
| Still unproven | That Logix Designer imports the file; how it treats tags that already exist or are missing | That any editor imports it; whether CODESYS takes TC6 2.01 (it exports 2.00) | Everything |
| **Recommendation** | **`roundtrip`: ship as experimental** (review findings M1 to M3, N1 of the re-review and N1b of the third review, fixed). **`new`: draft-only** until a Studio 5000 import trial | **`roundtrip`: ship as experimental** (B1 and M4 fixed). **`new`: draft-only** until an editor has opened its generated layout | Not started; needs a partner with TIA Portal |

"Ship as experimental" means: a command whose every output says it is an untested draft for an engineer to
review, reached only through `python3 -m rungstone experimental-...`, and only after the owner agrees. The writers
live in `rungstone/experimental/`, outside `skills/`, so no packaged skill edition carries them
(`tests/test_packages.py` fails if one does). The draft-only `new` modes are separate files
(`l5x_rungs_new.py`, `plcopen_new.py`): a release leaves them out and the command line then has no `new` mode. The
pull request stays a draft until the owner says otherwise.

Why L5X `new` stays draft-only: every real rung export carries full definitions of the tags, data types and add-on
instructions its rungs use, and a model has no definitions to copy. A `new` file is therefore shaped like no real
export we have seen, and only an import shows what Logix Designer does with it. PLCopen `new` now refuses every
model key it does not write (the review found pin storage dropped), but its generated layout has never been opened
in an editor, so it stays draft-only too.

## Independent review of `cd5cf3b`, and what changed

An independent reviewer rebuilt the verification from scratch. It held: L5X rung text exact on every real Studio
5000 rung, including a v36 project not used here, and 33 of 33 PLCopen round trips schema-valid and field-identical.
The findings, and what was done, each with a test that failed before the fix:

| Finding | Fix |
|---|---|
| **B1** PLCopen copied a dependency POU the reader excludes as safety-related (a `SAFEBOOL` variable) | Every copied POU and data type is refused if the reader excludes it, if it holds a safety block or type (the reader's own test, now `parse_project.text_safety_match`), or if its name suggests a safety function. Both writers also re-read the finished draft and refuse it if the reader would exclude anything in it. L5X audit: copied add-on instructions, data types and tags are refused when the reader excludes or flags them, when their name suggests safety, when they hold a safety instruction or `Class="Safety"`, or when they belong to safety I/O modules |
| **M4** PLCopen dropped schema-valid content (set/reset storage on variables and block pins, `edgeIn`, `storageOut`, actions, a second body) and still said "graph identical" | Round trip now compares the whole written POU with the export's, element by element and attribute by attribute (schema defaults aside), and refuses naming the first thing it would not carry. Element documentation in a body is refused the same way. Real files are unaffected: all 34 that were written before are still written |
| **M4b** PLCopen `new` dropped a model pin's storage | Every model key the writer does not write is refused by name |
| **M1** L5X did not refuse an instruction or AOI call whose name suggests a safety function | Refused, in both modes |
| **M2** The CLI's `-o` report overwrote any file, including the source export, and followed links | For these commands `-o` refuses an existing path (a link counts), any input and the draft itself, and opens only new files |
| **M3** The writers shipped inside the `.skill`, Codex and Grok packages | Moved to `rungstone/experimental/`; test added |
| m1 Tag lookup was case-sensitive and a not-found name was silent | Lookup ignores case, as Logix does; every name without a definition in the export is listed |
| m2 A very long series rung exceeds the search budget | Refused as before; now stated in `docs/no-ai-mode.md` |
| m4 A dangling symlink as `--out` gave a misleading message | Refused as an existing name |
| m5 A safety type in a PLCopen `new` interface was refused with a read-back message | Refused as safety |
| m6 Without `--schema` the result said only "not run" | It now says the file may not match the TC6 2.01 schema |
| m7 The result printed the absolute output path | It prints the path as given |
| m3 The draft notice does not survive import | Not changed at `80849b9`; decided since, and done after the re-review (below) |
| m8 Namespace-less "PLCopen" files are refused | No change needed |

## Re-review of `80849b9`, and what changed

The reviewer re-ran every finding above and found each fix closes its whole class, with the real files still
round-tripping exactly. What remained, and what was done, each with a test that failed before the fix:

| Finding | Fix |
|---|---|
| **N1** An L5X rung that writes to a safety I/O module (catalog `1734-OB8S` in the export's Modules section) was written when the module's tag was not in the export | Every module I/O reference the rungs make, directly or through a copied alias (`Name:I`, `Local:3:O`, `Rack:2:I`), is resolved against the export's Modules section: by module name, or by parent module and slot. A rung that reads or writes a module marked as safety in any way the export carries (a safety catalog number, `SafetyEnabled="true"`, `Class="Safety"`, or a safety catalog named anywhere in the module's definition) is refused. When the export cannot settle it (a rung export has no Modules section, or the section holds no such module, and no copied tag's module data type names the catalog), the reference is named in the output as **not determined**, with the reason. `new` has no export, so every module reference it writes is named that way |
| **N2** The not-defined list mixed in `ATAN`, `MOD`, a JSR routine name and a module tag | Expression operators and functions, the arguments of JSR, JMP, LBL, GSV and SSV that name routines, labels or object classes, and routine, program and task names are left out; module references are listed apart (N1). On L5Sharp's `Test.L5X` the list for `MainProgram/Main` is now empty |
| **m3** (decided by the owner) A draft marker that survives import | Every written rung comment opens with the line "UNTESTED DRAFT produced by Rungstone. It has not been imported or tested. For an engineer to review." (the whole comment when the rung had none). The written PLCopen POU's documentation opens with the same line, as the first line of its one XHTML element, the only form the TC6 2.01 schema allows, or as a new `<xhtml:p>` when the POU had none. Copied data types and POUs are copied unchanged, without a marker. The logic is not touched. The identity checks remove exactly that line and nothing else before comparing, and a draft without it is refused. A source comment or documentation that already holds the marker is refused, so the marker cannot be confused with an engineer's own text; a comment that only resembles it is kept whole after it |
| Residual: the Claude Code plugin installs from the repository root, so its copy holds `rungstone/experimental/` | Stated in `docs/no-ai-mode.md`. A new test fails if any skill, command, reference or manifest text in any edition (the plugin, the directory edition, the `.skill`, Codex and Grok packages) mentions the experimental writers |

Real files after these changes (read in memory, deleted afterwards):
- PLCopen: 34 POUs written, every one schema-valid against the official XSD, with the whole-POU identity check
  passing once the marker is removed; the same 4 defective sources are refused.
- L5X: rung text is exact on the 5 real rung exports; Watchdog 3 of 3, NTP 2 of 2, `ex1` 4 of 5 ignoring spaces,
  and L5Sharp's `Test.L5X` 19 of 19 across its 5 ladder routines; no module reference was left undetermined in
  these files.

## Third review of `5922b63` (real-file corpus), and what changed

The reviewer ran both round trips over a corpus of 120 L5X and 187 PLCopen public files. PLCopen `roundtrip` was
approved as experimental: 124 of 124 written POUs identical once the marker is removed, and all 55 refusals safe.
L5X `roundtrip` kept rung count and numbers in every routine written, and no rung differed in behaviour. One major
finding remained. Each fix below has a test that failed first; the tests marked "class" passed on arrival because an
earlier fix already covered them, and are kept so the class stays closed.

| Finding | Fix |
|---|---|
| **N1b** A program input parameter connected to a safety module through `ParameterConnections` was written with no refusal and no note | The writer now follows every path the export shows from a rung's names to an I/O module, and refuses when one reaches a safety module. If the export cannot settle a path, it is named as not determined. Each path is tested: module I/O tags (name, `Local:slot`, adapter slot; class), aliases and alias chains (class), program parameters (input, output, in-out) connected in either order, through another program, or to a controller alias; `\Program.Tag` references; modules named by `IOT` and by `GSV`/`SSV` of the Module class; message paths; indexed and indirect use (`[ ]`, `COP`; class); add-on instruction arguments (class). Data that reaches a tag through logic elsewhere is not followed, and the docs say so |
| **N1c** A consumed tag from a safety controller was written with no note | Named as not determined, with the producer. So are a consumed tag whose producer the export does not hold and every produced tag. A consumed tag from a standard controller gets no note |
| Parameters in an export that does not carry their connections | Named as not determined. In a whole-controller export, an unconnected parameter is a fact and gets no note |
| `S:FS` (found by the corpus run) | Controller status flags are no longer taken for a module named `S` |
| `RecursionError` on very deep branches | The reader reads branches nested more than 100 deep as a gap. The writer then refuses the rung as not read completely, saying why |
| `BST`/`NXB`/`BND` passed through | Refused as RSLogix 500 keywords, not Logix rung text |
| `LocalizedComment` flattened | A routine with rung comments in several languages is refused |
| The marker is a label, not a seal | The result and the report give the draft's sha256, so a reviewer can confirm the file in hand is the one that was checked |
| Control characters in names reached the terminal | Error messages and reports write control and format characters as escapes |
| `F_TRIG0` refused as a Siemens F-block | `F_TRIG`, the IEC standard falling-edge block, and its instance names are no longer taken for safety blocks. `F_TRIG_SAFE` and other `F_` names still are |
| `diff` listed the marker under "Logic changes" | A routine whose only changes are comments is listed under "Comment-only changes (no logic changed)" |

L5X corpus run after these changes (`/tmp/rungstone-corpus.EoYxlj`, read in place; this run tries every ladder
routine, including add-on instruction logic, so its counts differ from the reviewer's per-file run):

| | Count |
|---|---|
| Files | 120: 78 with ladder routines, 38 with none, 4 not read as L5X |
| Routines written | 213 (157 program routines, 56 add-on instruction logic routines), 1,520 rungs |
| Routines refused | 11: 5 safety names, 2 with no instructions, 2 not read completely (one the 100-deep nesting fixture), 1 with localized comments, 1 in RSLogix 500 branch keywords |
| Crashes | 0 |
| Refused for safety I/O | 0. The corpus holds no rung that reaches a safety module |
| Not determined | 91 references in 41 written routines: 64 module references whose module the export's Modules section does not hold (62 are aliases to slots of Ethernet adapters whose modules are not listed, 2 are mangled operands in a tool-generated file), 25 message paths given as numeric CIP paths or `THIS`, 2 module parameters of an add-on instruction |

## Fourth review of `788f30c`: a safety gate and positive evidence

The fourth review found four major gaps in the L5X tracing. The approach changed rather than adding another patch:
the writer now needs positive evidence before it writes a rung with no note, and it refuses whole exports that show
any safety content. The PLCopen round trip was approved as experimental and moved to its own pull request (#41), with
no L5X writer and no new-logic mode in it. Each fix below has a test that failed first.

**Gate.** Before any tracing, an export that shows safety content anywhere is refused, and nothing is written. The
message says Rungstone does not write drafts from projects that contain safety content and names what it found.
Markers: a safety controller type, a `Class="Safety"` task, program, routine or tag, `SafetyEnabled="true"`, a safety
controller's `SafetyInfo` settings (`SafetyLevel`, `SafetyLocked`, `SignatureRunModeProtect`,
`ConfigureSafetyIOAlways`), a non-zero `SafetySignature`, a safety catalog number on any module (a safety partner
included), a safety module tag data type (`AB:...S`), a safety instruction in rung text, and anything the reader flags
as vendor safety content. Standard exports carry `SafetyEnabled="false"`, a zero signature and `SafetyNetwork` port
numbers; these are not markers. Each marker has its own test.

**Positive evidence.** For an export that passes the gate, a rung is written with no note only when every name it uses
resolves to a tag defined in the export with standard class, or to the I/O of a module present with a catalog
Rungstone knows as standard. Everything else is listed under "Not established". The report ends with one paragraph
saying what the check does and does not establish, and that a routine with nothing listed has not been shown to be
free of safety data.

| Finding | Fix |
|---|---|
| **M1** Real exports put `ParameterConnections` under the Controller, which was never read | Read wherever they are; tests with a Controller-level connection to a safety module (refused) and to a standard one. A connection is read from both ends without walking back the way it came |
| **M2** A `Use="Reference"` module with no catalog counted as standard | A module with no catalog, or a catalog Rungstone does not know as standard, is not established |
| **M3** JSR parameters were never checked | `JSR`, `SBR` and `RET` operands are followed; `SBR`/`RET` parameters are always listed, since the callers are not followed. The routine name in `JSR`, `JMP`/`LBL` labels and `GSV`/`SSV` class names are not taken for tags |
| **M4** Message paths judged by their first hop | Every hop is walked from `Local` (or the named module): port and address must match a child module in the export. An empty path is listed; `THIS` is the controller itself |
| Axis-to-drive link | An axis is established only when its `MotionModule` is a module present with a standard catalog; drives are not on the standard list |
| Catalog gaps | 1734-IE4S, 1756-OBV8S, 5094-IB16S/OB16S, 2198-...-ERS2/3/4 and 1756-L7SP/L8SP are known as safety catalogs |
| Wording | Notes say "slot N of X" and name the alias chain. "names module Module_In" no longer arises: it came from add-on instruction logic, which is now refused |
| `AB:` tag skip comment was wrong | No skip: a module tag held in `Tags` whose module the export does not hold is listed, and a safety `AB:` data type is caught by the gate |
| AOI logic drafted as program "AOI:x" | Refused: a rung-level draft cannot carry an add-on instruction's own logic back |
| PLCopen action or transition body (found by the corpus run of #41) | Refused as not a POU, instead of crashing |

L5X corpus run after these changes (`/tmp/rungstone-corpus.EoYxlj`, read in place, every ladder routine tried):

| | Count |
|---|---|
| Files | 120: 87 with ladder routines, 29 with none, 4 not read as L5X |
| Refused by the gate | 2 files (a 5069-L330ERMS2 project and a 1756-L83ES fixture), holding 45 ladder routines |
| Routines written | 117: 75 with no note, 42 with notes |
| Not established | 254 references in those 42 routines: 152 names not defined in the export (151 in one tool-generated file), 70 module references (mostly aliases to adapter slots the Modules section does not hold), 23 message paths (most to a `Local` that a program export does not describe), 9 consumed tags |
| Routines refused | 91: 69 add-on instruction logic, 11 with no rungs, 5 safety names, 2 with no instructions, 2 not read completely, 1 with localized comments, 1 in RSLogix 500 branch keywords |
| Crashes | 0 |

## Fifth review of `59d5733`: known standard as positive evidence

The fifth review confirmed the round-4 counts and fixes and found one major gap. Each fix below has a test that failed
first.

| Finding | Fix |
|---|---|
| **P1** "Known standard" was 13 family prefixes, so 1756-L73SXT, 1768-L43S and 1768-L45S counted as standard and passed the gate's controller check | A catalog counts as a known standard part only when all of these hold: it is in one of 12 Rockwell families seen in the real exports Rungstone was checked against; the safety pattern does not match it; it has no S after its first digit (Rockwell's safety suffix position: 1734-IB8S, 1756-L73SXT, 1768-L43S, 5069-L330ERMS2); and, for a controller, it has no S at all (partners 1756-LSP, L7SP, L8SP). Anything else is not established. 1715 redundant I/O (sold for SIL-rated systems) was dropped from the families. The list is incomplete by design, and the docs and the report paragraph say where it comes from. The gate's safety pattern now also catches 1756-L…S with a suffix (L73SXT, L84ESK), 1756-LSP and 1768-L4xS |
| `SafetyEnabled="True"`, `Class="safety"` | Compared in any letter case, in the gate and in the module check |
| A lowercase safety instruction in another routine | The gate matches safety instruction names in any letter case |
| `SafetyTagMap` | A safety marker |
| `EncodedData` | A safety-class one is refused by the gate. A real Rockwell library export in the corpus (raC_Tec_* add-on instructions) and two others carry protected add-on instructions with no `Class`, so refusing all protected content would refuse ordinary standard projects. Instead, a rung that calls a protected add-on instruction, or uses an instance of one, not marked `Class="Standard"` is listed as not established |
| "has no module slot 1 of X" when X is listed | "the source export does not say which module is in slot 1 of X"; when X itself is missing, "has no module X (the rungs use its slot 1)" |
| `EVENT(Task)` noted as an undefined tag | `EVENT`'s argument is a task name |
| Refusals counted per file for gated exports | Counted per routine below |

L5X corpus run after these changes (same corpus, every RLL routine of every program and add-on instruction, counted
per routine; the reviewer's count of routines in gated files differs because it left out routines with no rungs):

| | Count |
|---|---|
| Files | 120: 87 with ladder routines, 29 with none, 4 not read as L5X |
| Refused by the gate | 2 files, the same two GuardLogix exports, holding 45 routines |
| Routines written | 117: 75 with no note, 42 with notes |
| Not established | 254 references: 150 names not defined in the export, 62 slots of adapters the export does not describe, 23 message paths, 9 consumed tags, 8 other module references, 2 instances of protected add-on instructions |
| Catalogs no longer counted as standard | 0 in the corpus: no module a written rung reaches lost its standard status, and the 75/42 split is unchanged |
| Routines refused | 136: 69 add-on instruction logic, 45 by the gate, 11 with no rungs, 5 safety names, 2 with no instructions, 2 not read completely, 1 with localized comments, 1 in RSLogix 500 branch keywords |
| Crashes | 0 |

## Rockwell L5X rungs: verification table

Real exports compared (all MIT-licensed):

| File | Kind | Version |
|---|---|---|
| [L5Sharp Rung0_from_Main](https://github.com/tnunnink/L5Sharp/blob/main/tests/L5Sharp.Tests.Samples/Rungs/Rung0_from_Main.L5X) | rung export | 32.02 |
| [L5Sharp Rung1_from_Main](https://github.com/tnunnink/L5Sharp/blob/main/tests/L5Sharp.Tests.Samples/Rungs/Rung1_from_Main.L5X) | rung export (AOI, UDTs, module I/O tag) | 33.01 |
| [L5Sharp Rung2_from_Main](https://github.com/tnunnink/L5Sharp/blob/main/tests/L5Sharp.Tests.Samples/Rungs/Rung2_from_Main.L5X) | rung export (AOI) | 32.02 |
| [L5Sharp Message_Rung](https://github.com/tnunnink/L5Sharp/blob/main/tests/L5Sharp.Tests.Samples/Rungs/Message_Rung.L5X) | rung export (MSG) | 32.02 |
| [py_l5x Rung2_from_SequenceRoutine](https://github.com/zwood16/py_l5x/blob/main/tests/fixtures/Rung2_from_SequenceRoutine.L5X) | rung export (AOI) | 37.00 |
| [plc-common-objects Watchdog](https://github.com/patrickjmcd/plc-common-objects/blob/master/Watchdog.L5X) | routine export | 31.00 |
| [plc-common-objects NTP](https://github.com/patrickjmcd/plc-common-objects/blob/master/NTP.L5X) | routine export (3 AOIs, 10 UDTs) | 31.00 |
| [l5x2c ex1](https://github.com/alairjunior/l5x2c/blob/master/examples/ex1.L5X) | routine export | 20.01 |

Each rung export was read with our reader, written back by the round trip, and compared with the original element
by element. Files from code generators (no ExportDate, or ISO dates Studio 5000 does not write) were left out.

| Point | Status | What the writer does |
|---|---|---|
| XML declaration, root `RSLogix5000Content`, `SchemaRevision="1.0"` | Manual p.38, p.117; real export (all) | Same |
| `TargetType="Rung"`, `TargetCount`, no `TargetName`, `ContainsContext="true"` | Real export (5 of 5). Not in the manual | Same; root start tag identical apart from `Owner` and `ExportDate` |
| `ExportOptions="References NoRawData L5KData DecoratedData Context RoutineLabels AliasExtras IOTags NoStringData ForceProtectedEncoding AllProjDocTrans"` | Real export (5 of 5, v32.02 to v37.00). The manual's AOI example (p.117) shows `Context` only | Same string (`References` dropped when nothing is copied) |
| `Owner` | Real export carries the exporting user | Left out on purpose (a person's name). Effect: unproven |
| `ExportDate` | Real export | Written, in the same format |
| `Use="Context"` on Controller, DataTypes, AOI definitions, Tags, Programs, Program, Routines, Routine, RLLContent; `Use="Target"` on each rung | Manual p.57 (meaning of Use); real export (5 of 5) | Same |
| `<DataTypes Use="Context">` present even when empty | Real export | Same |
| Routine element with no `Type` in a rung export | Real export (5 of 5). Routine exports carry `Type="RLL"` | Same |
| Referenced controller tags, program tags, UDTs and AOIs included in full, with their data | Real export (5 of 5) | Copied byte for byte from the source export: **identical to the real export's own copies in all 5** |
| Module I/O tags (`Rack:5:I`, `IO="true"`) carried as controller tags | Real export (Rung1_from_Main) | Copied when the source holds them as tags; otherwise listed as "must already exist" |
| Order of data types | Manual pp.77–78: a UDT comes before a UDT that uses it. Real export: alphabetical (one file has a user before its dependency) | Dependency order, which satisfies the manual. Whether import cares: unproven |
| Rung text: no spaces in top-level series, a space between instructions inside a branch leg, `" ,"` and `" ]"` | Real export (exact text, every rung of the 5 rung exports and of the 2 v31 routine exports). Manual p.40: whitespace is ignored | Same, character for character |
| AOI call spelled as its definition (`aoi_Test(...)`, `SeqCtrl(...)`) | Real export | Same |
| `?` as an operand (`TON(Watchdog_Timer,?,?)`) | Real export (Watchdog, v31). Manual silent | Written as the export had it; those rungs are listed |
| `<Comment>` and `<Text>` as CDATA on their own lines | Manual p.208 (CDATA); real export (layout) | Same |
| Rung `Type="N"`; other types are online edits | Manual p.209; real export | Only N is written; others refused |
| UTF-8 byte order mark; CRLF line ends | Real export (4 of 5 carry a BOM; CRLF where git kept it). Manual p.40 | BOM written; the source's line ends kept |
| Logix Designer accepts the file through Import Rung | **Unproven** | — |
| What import does with tags that already exist or are missing | **Unproven** (a third-party page says it prompts) | — |
| A file from one `SoftwareRevision` into another version | **Unproven** | — |
| A rung file with no tag definitions (`new` mode) | **Unproven**, and unlike every real export | Hence `new` stays draft-only |

### Our reader on the real exports

The 9 real files (the 8 above plus one SFC routine export from an MIT-licensed repository) were read with
`parse_project`. All 9 read without graph gaps. Rung comment counts match the XML, and AOI logic routines read as
`AOI:name/Logic`. **No misreads found.** One limitation: the reader does not mark which content in a partial export
is context, so a rung export's routine is reported with only its target rungs.

### What changed in the L5X writer (commit `51a7ff9`)

- Root, ExportOptions and `Use` layout now match the real rung exports (they had followed the manual's AOI example).
- The round trip copies the referenced tags, data types and AOIs unchanged from the source, dependencies first, and
  refuses any definition marked `Class="Safety"`.
- AOI calls keep the definition's spelling. Module I/O tags are picked up.
- A space is written between instructions inside a branch leg, as real exports do.
- `?` operands are allowed and listed (the previous revision refused them in new rungs; real exports use them).
- The output carries a UTF-8 BOM and keeps the source's line ends, so copied definitions stay byte for byte the same.

The import trial sheet is `reports/l5x-import-trial.md`, with regenerated files in `reports/l5x-import-trial/`.

## PLCopen TC6 XML: verification table

### The schema and its licence

PLCopen publishes `tc6_xml_v201.xsd` as a free download ("PLCopen XML version 2.01 xsd file", plcopen.org,
Downloads). The file has no licence header, and the site's legal notice grants no right to redistribute it. **So
it is not in this repository.** The tests check against it when a developer downloads it and sets
`RUNGSTONE_TC6_XSD`, and are skipped otherwise. The test also checks the file's SHA-256, so it only runs against
PLCopen's own file. The command takes `--schema XSD` and runs the system's `xmllint` against a schema the user
supplies. If xmllint reports an error, nothing is written. PLCopen publishes no 2.00 schema; the only XML schema
on its download page is 2.01.

### Real projects compared

| Project (licence) | POUs with LD/FBD bodies | Body identical | Notes |
|---|---|---|---|
| [beremiz first_steps](https://github.com/beremiz/beremiz/blob/master/exemples/first_steps/plc.xml) (GPL-3.0) | 3 | 3 | FBD and LD; dependent POUs copied |
| [sarincr OpenPLC 01.Start, 02.AND](https://github.com/sarincr/PLC-Programming-using-OpenPLC) (MIT) | 2 | 2 | |
| [SDC-UIUC FactoryIO-PLC](https://github.com/SDC-UIUC/FactoryIO-PLC/tree/master/examples) Scene1, FT_con01 to FT_con04 (MIT) | 5 | 5 | 44-element LD; FT_con01 and FT_con04 added after the review |
| [roniksa Filling_Station](https://github.com/roniksa/ladder-plc/blob/main/Filling_Station.xml) (MIT) | 1 | 1 | |
| [GRFICSv2 simplified_te](https://github.com/Fortiphyd/GRFICSv2/blob/master/workstation_vm/simplified_te.xml), [attack](https://github.com/Fortiphyd/GRFICSv2/blob/master/workstation_vm/attack.xml), [GRFICSv3 simplified_te](https://github.com/Fortiphyd/GRFICSv3/blob/main/workstation/simplified_te.xml) (GPL-3.0) | 24 | 21 | 3 refused: `flow_control` refers to localIds 13 and 14, which are not in the body (a defect in the source files) |
| [OpenPLC_Simulink-Interface Hello_World](https://github.com/thiagoralves/OpenPLC_Simulink-Interface/blob/master/Example/Hello_World.xml) (GPL-3.0) | 1 | — | A pre-2.01 file. Converted: comment text written in the 2.01 form (`xhtml:p`) |
| [plcopen-xml-xcore minimal](https://github.com/mattsse/plcopen-xml-xcore/blob/master/examples/minimal.xml) (EPL-2.0) | 2 | — | Hand-written example the schema rejects. One POU refused (a connection names no pin); one converted as above |

"Body identical" compares every element, attribute, position, relPosition, connection, wire point and text of the
body, ignoring only attributes set to their schema default (`negated="false"` and similar). The comparison counts
the real bodies' element documentation and addData that the writer would drop: there were none in these projects.

| Point | Status |
|---|---|
| Every written file passes the TC6 2.01 schema check | **TC6 schema**: 34 of 34 round-trip outputs from real projects, both fixture POUs, both new-POU models |
| Body comes back field by field identical to an editor-written original | **Real export**: 32 of 32 OpenPLC Editor and Beremiz POUs that read completely, with the whole-POU comparison the writer itself now runs |
| Interface comes back identical | **Real export**: 34 of 34 |
| Re-read by our reader gives the same graph | Every output; checked before anything is written |
| User POUs and data types the POU uses are copied with it | Real export (e.g. GRFICS `main` copies its 8 called POUs) |
| New POUs: generated layout, straight two-point wires | TC6 schema and our reader only. How an editor draws it: **unproven** |
| OpenPLC Editor, Beremiz or CODESYS imports the file | **Unproven** |
| CODESYS imports a TC6 **2.01** document (CODESYS exports 2.00) | **Unproven**. Our CODESYS-shaped fixtures (original content, not real CODESYS exports) are 2.00. Five of six pass the 2.01 schema when only the namespace is changed; the sixth uses `LTIME` and `union`, which 2.01 lacks |
| CODESYS LD networks (kept in vendor `addData`) | Not written. A CODESYS LD/LD2 import issue is in its release notes (below) |

### Our reader on the real projects: one misread, fixed

OpenPLC Editor and Beremiz give a left power rail one unnamed connection point per rung
(`<connectionPointOut formalParameter="">`), and connections from it name no pin. The reader counted each point as
a separate pin, so every connection from such a rail was dropped as ambiguous (GRFICSv2 `attack.xml`, 3 POUs).
It now treats them as the one pin `out`, as the format intends. A test covers it. The writer writes the rail's
points back as the export had them.

### What the PLCopen writer does

- `roundtrip EXPORT --pou NAME`: reads one LD or FBD POU as a graph and writes it back in TC6 2.01. Positions,
  sizes, execution order and wire points come from the graph; connection point positions come from the export's
  own elements. The POU's interface and documentation, and the user data types and POUs it uses, are copied
  unchanged into the 2.01 namespace. Global variables and configurations are not copied.
- `new MODEL.json`: one POU from a model (name, pouType, language, interface, nodes, wires) with a generated
  left-to-right layout.
- Both re-read the written file. A round trip must give the identical graph and interface; a new POU must give the
  same elements, pins and wires. Otherwise nothing is written.
- Refused: SFC, CFC and text bodies; a body not read completely; PLCopen safety blocks (`SF_…`) anywhere in what
  would be written; names that suggest a safety function; feedback loops in a new POU (the layout cannot place
  them); overwriting any file.

### What vendors document publicly (unchanged from the first revision)

- CODESYS: **Project > Import PLCopenXML** with a project open. A dialog lists the objects that can be inserted,
  and name conflicts are resolved per object (replace, rename, skip).
  [CODESYS help](https://content.helpme-codesys.com/en/CODESYS%20Development%20System/_cds_cmd_import_plcopenxml.html).
- CODESYS LD/FBD 4.6.0.0 release notes: "LDFBD-345 … PLCopenXML import is not able to distinguish between LD and
  LD2" (marked fixed).
  [Release notes](https://api-it.codesys.com/fileadmin/user_upload/CODESYS_Group/Ecosystem/Up-to-Date/Releases-Lifecycle/Release-Updates/Release-Notes/Release-Notes-CODESYS-LD-FBD-4600.html).
- OpenPLC Editor and Beremiz open a TC6 2.01 project file directly; that is the format of every real project above.

## Siemens SimaticML (TIA Portal Openness): not started

SimaticML blocks are imported only through the Openness API, from a program the engineer runs
([TIA Portal V20 Openness: Importing block](https://docs.tia.siemens.cloud/r/en-us/v20/tia-portal-openness-api-for-automation-of-engineering-workflows/export/import/importing/exporting-data-of-a-plc-device/blocks/importing-block)).
Our graph model holds only the FlgNet logic, not the interface, block attributes or multilingual texts, and no
public schema was found. This stays last, and needs a partner with TIA Portal and Openness.

## Rockwell FBD sheets (not built)

The manual's FBD rules (pp.223–255) are strict. Sheet elements "must appear in the exported order" with wires last
(p.228), IDs are unique per sheet (p.228), and "Wires that are not correctly specified are not imported" (p.242), so
a bad wire is dropped without an error. Not built in this round. The estimate stays at 1 to 2 weeks, and it needs
real FBD routine exports to compare, as the rung work had.

## What remains for an engineer with the vendor editor

1. **Studio 5000** (half a day): the trial in `reports/l5x-import-trial.md`. This settles whether Import Rung takes
   the round-trip file and how it treats tags that already exist. It also decides whether L5X `new` can ship.
2. **OpenPLC Editor** (free): open a round-trip draft and a new-POU draft. Check that each opens, draws, and
   compiles.
3. **CODESYS**: Import PLCopenXML of the same drafts. This settles whether TC6 2.01 is accepted.
