# Experimental L5X rung round trip: verification

Date: 2026-12-18. Scope: `python3 -m rungstone experimental-l5x-rungs roundtrip EXPORT.L5X --routine P/R --out
NEW.L5X`, which reads a routine's ladder rungs from a Rockwell `.L5X` export and writes them back into a new
rung-level `.L5X` file as an untested draft for an engineer to review.

**No file written by this command has been imported into Studio 5000 Logix Designer.** No Rockwell software was
installed or run. Every file it writes says so, and every rung comment opens with the draft marker line "UNTESTED
DRAFT produced by Rungstone. It has not been imported or tested. For an engineer to review."

How to read the status column:

- **Manual p.N**: Rockwell's *Logix 5000 Controllers Import/Export Reference Manual*, 1756-RM014E-EN-P, November
  2026 (the owner's copy, read in place). Printed page numbers, which match the PDF page numbers. Quotes are short.
- **Real export**: compared with files written by Studio 5000 and published in MIT-licensed repositories (links
  below). The files were read in memory for the comparison and are not saved in this repository.
- **Unproven**: nothing we have settles it. Only an import in Logix Designer would.

## What the command does

- Reads the routine's rungs as graphs with Rungstone's own reader, writes each graph back as Logix rung text, and
  re-reads the written file: every rung must give the same graph again, or nothing is written.
- Copies the tag, data type and add-on instruction definitions the rungs use from the export, unchanged, as real
  rung exports do, and lists every name it found no definition for.
- Writes only a new file: an existing file, the input, a link, or the draft itself is never overwritten, including
  the `-o` report. The input is only read. Nothing connects to a controller.
- Lives in `rungstone/experimental/`, reached only through `python3 -m rungstone`. No packaged skill edition holds
  it, and no skill, command or reference text mentions it (`tests/test_packages.py`).

## Safety

Rungstone does not write drafts from projects that contain safety content.

1. **Whole-export gate**, before any tracing. An export that shows any of these anywhere is refused, and nothing
   is written:
   - a safety controller type or safety partner;
   - a `Class="Safety"` task, program, routine, tag, data type or add-on instruction (any letter case);
   - `SafetyEnabled="true"` (any letter case);
   - a safety controller's `SafetyInfo` settings, or a non-zero safety signature;
   - a `SafetyTagMap`;
   - a safety module catalog number, or a safety module tag data type (`AB:1734_IB8S:I:0`);
   - a safety instruction in any logic (any letter case);
   - anything the reader flags as vendor safety content.
   Standard exports carry `SafetyEnabled="false"`, a zero signature and `SafetyNetwork` port numbers; these are not
   markers.
2. **Positive evidence.** For an export that passes, a rung is written with no note only when every name it uses
   resolves, in the export, to a tag of standard class or to the I/O of a module whose catalog number Rungstone
   positively recognises as a standard part. Everything else is listed under "Not established": names the export
   does not define, modules it does not describe or lists with no catalog, unknown catalogs, parameters with no
   connection, consumed and produced tags, `SBR`/`RET` parameters, message paths that leave the described modules,
   axes whose drive is not established, and protected content (`EncodedData`) not marked `Class="Standard"` that a
   rung uses: an instance, a call, a `JSR` into a protected routine, or a visible add-on instruction that calls
   protected content at any depth.
3. **The standard list is incomplete by design.** A catalog counts as standard only when it is in one of 12 Rockwell
   families seen in the real exports Rungstone was checked against (1756, 1734, 1769, 1794, 5069, 5094, 5032, 1732E,
   1738, 1719, 1783, 1768), the safety pattern does not match it, and it has no S in Rockwell's safety suffix
   position: no S after its first digit, no S at all when it has no digit, and no S at all in a controller (the
   GuardLogix partners 1756-LSP, L7SP, L8SP included). Drives, third-party modules, 1715 redundant I/O and every
   other family are not on it.
4. **Second line.** The tracing behind the notes follows module I/O tags, aliases, program parameters and their
   `ParameterConnections` (under the Controller or a program), other programs' tags, `JSR` parameters, modules
   named by `IOT` or `GSV`/`SSV`, message paths hop by hop and axis-to-drive links, and still refuses a rung that
   reaches a safety module. Add-on instruction logic is not drafted.
5. **What the check does not establish**, as the report says in one paragraph: it is a reading of the export. It does
   not follow data that reaches a tag through other logic, another controller, or anything the export does not
   describe, so a routine with nothing listed has not been shown to be free of safety data. The engineer decides.

## Verification table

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

### Our reader on the real exports

The 9 real files (the 8 above plus one SFC routine export from an MIT-licensed repository) were read with
`parse_project`. All 9 read without graph gaps. Rung comment counts match the XML, and AOI logic routines read as
`AOI:name/Logic`. **No misreads found.** One limitation: the reader does not mark which content in a partial export
is context, so a rung export's routine is reported with only its target rungs.

## Corpus run

120 public `.L5X` files (the reviewer's manifest), read in place and not modified or saved. Every ladder (RLL)
routine of every program and add-on instruction was run through the round trip, counted per routine.

| | Count |
|---|---|
| Files | 120: 87 with ladder routines, 29 with none, 4 not read as L5X |
| Ladder routines | 253: 224 with rungs, 29 with no rungs |
| Refused by the gate | 2 files (`Plc_emulator.L5X`, a 5069-L330ERMS2 project, and a 1756-L83ES fixture), holding 45 of the routines |
| Written | 117: 75 with no note, 42 with notes |
| Not established | 254 references in those 42 routines: 150 names the export does not define (all but one in one tool-generated file), 62 slots of adapters the export does not describe, 23 message paths, 9 consumed tags, 8 other module references, 2 instances of a protected add-on instruction |
| Refused | 136, of which 29 are ladder routines with no rungs (14 add-on instruction routines, 11 program routines, 4 in the gated files). The 107 refused routines with rungs: 55 add-on instruction logic, 41 by the gate, 5 safety names, 2 with no instructions, 2 not read completely, 1 with rung comments in several languages, 1 in RSLogix 500 branch keywords |
| Crashes | 0 |

The reviewer compared every written routine with its source: all 117 keep their rung count, rung numbers and
comments (once the marker line is removed), and every rung carries the marker. Rung text differs in 10 rungs of 4
routines, all of the kinds accepted earlier: upper-cased add-on instruction names, flattened nested parallel
branches, and `[,]` removed. None changes behaviour.

## Review history

Six independent reviews (draft pull request #29). The fixes, each from a failing test, are in `tests/test_l5x_rung_draft.py`, one test class per review round:

- Rounds 1 to 3: the layout of real rung exports; safety I/O modules resolved through every path the export shows;
  deep branches, RSLogix 500 branch keywords and localized comments refused; the draft's sha256 recorded; names
  escaped in messages.
- Round 4: the whole-export gate and positive evidence; `ParameterConnections` under the Controller, modules listed
  only by reference, `JSR` parameters, message paths hop by hop, axis-to-drive links; add-on instruction logic
  refused.
- Round 5: known standard as a positive match, not a family prefix; the gate in any letter case, `SafetyTagMap`,
  safety-class `EncodedData`.
- Round 6 (this pull request): a `JSR` into a protected routine and protected content nested in a visible add-on
  instruction are listed; a catalog with no digit and an S is not known standard.

## Still unproven

- That Logix Designer imports these files through Import Rung.
- What import does with tags that already exist or are missing.
- A file from one `SoftwareRevision` into another version.
