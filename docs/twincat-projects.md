# TwinCAT 3 project folders

Rungstone reads a TwinCAT 3 PLC project folder (the folder that holds the `.plcproj`), or the `.plcproj` itself,
the same way it reads an export: understand, check, dependency map, diff, review and the lock-in report all
take it. Everything is read from the files; nothing is written to them.

## What is read

| Part | Read |
|---|---|
| `.plcproj` | The files listed for compilation, library placeholders and libraries, the versions they are pinned to and the parameters set on them, and the compiler defines. Only listed files are read, in folder mode and in git mode, and a folder given inside a project uses the project's list. Files in the folder it does not list, listed files that are missing, paths outside the folder (links that lead outside included), wildcards, `Condition`, `Exclude` and `Remove` (not evaluated), and listed objects of a type Rungstone does not read are all reported. Other project settings (`ProjectExtensions`, other `PropertyGroup` values) are fingerprinted: diff and review name a change, they do not show it. Listed TwinSAFE files are excluded. |
| `.TcPOU` | Declarations and ST bodies of programs, function blocks and functions, with their methods, property get and set accessors, actions and transitions. |
| `.TcGVL`, `.TcDUT`, `.TcIO`, `.TcTTO` | Global variables, data types (struct, union, enumeration with its values, alias), interfaces, tasks. |
| ST | full |
| SFC | partly: step actions and transitions that TwinCAT keeps as their own objects below the POU are read when written in ST. The chart itself (steps, their order, branches, action qualifiers) is not read. |
| LD, FBD, IL, CFC, UML | not read. TwinCAT stores these bodies as a serialized object archive whose element meaning is not published. Each one is listed as a gap on its POU, method or action in every command, with a fingerprint that shows when it changed. Export the POU as PLCopen XML to read its graph. |
| `.TcVis`, `.TcVMO`, `.TcGTLO`, `.TcTLO`, `.TcIPO`, `.TcTLEO`, `.TcCD` | not read: reported as not read. |
| TwinSAFE | never read. A folder holding a `.splcproj` (and no PLC or system project) is the TwinSAFE project's own folder, all safety logic: the `.splcproj` is reported as excluded and nothing else in that folder is read, in folder mode and in git mode. A change to it is never reported as no differences: diff and review compare the bytes of each file in the folder (a fingerprint, no analysis, as the what-changed report does for excluded safety content), name every file whose bytes differ or that was added or removed (`.sal`, `.sds`, configuration, the `.splcproj` itself), ask the safety team's question, and exit 1 (or 3, the command line's "nothing analysed", when the input on both sides held only excluded safety content, such as a commit that changed only the `.splcproj`); never 0. A `.tsproj` that references a TwinSAFE project names it as excluded too. |

Nothing that is not read is skipped silently: `check` lists it under "Not assessed (not read)", the dependency
map under "Not read", and diff and review under "Not compared" and as questions.

## Verification

How each part was checked. Rungstone's tests run on files written for Rungstone (`fixtures/plc/twincat_project`,
`fixtures/plc/twincat_patterns`, and edited copies made in the tests), following what the documentation below
says. In addition, the reader has now been run on 16 real public TwinCAT 3 projects by an independent reviewer
(open-licence repositories, TwinCAT builds 4018 to 4026, 2,798 `.TcPOU` files, plus three real git histories).
That run is described under "Run on real projects" below; no real project file is in this repository.

| What was added | How it was checked |
|---|---|
| Which file types make up a TwinCAT project: `.plcproj` is the PLC project file; `.TcPOU`, `.TcDUT`, `.TcGVL` and `.TcTTO` are POUs, data types, global variable lists and task objects; `.TcVis`, `.TcVMO` and `.TcGTLO` are visualizations, the visualization manager and global text lists | Beckhoff's own documentation: [Project Files](https://infosys.beckhoff.com/content/1033/tc3_sourcecontrol/406303499.html) (TE1000 Source Control). `.TcIO` (interfaces) is not on that page: authored files only. |
| A POU file holds its methods, actions and the like | Beckhoff: [Best Practice](https://infosys.beckhoff.com/content/1033/tc3_sourcecontrol/1242407947.html) ("all methods, actions, etc. of a POU are also stored in it"). The XML element names (`Method`, `Action`, `Transition`, `Property` with `Get` and `Set`, `LineIds`, `Folder`) are not documented by Beckhoff: authored files only. |
| SFC step actions and transitions are separate objects below the POU, and actions can be written in ST | Beckhoff: [Programming in SFC](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/2526785419.html) and [Object Transition](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/9007201785087115.html). How they appear in the `.TcPOU` file: authored files only. |
| `.plcproj` items: `Include` paths are relative to the project folder, one `Include` can list several paths separated by `;`, wildcards are allowed, special characters are `%xx` escapes | Microsoft's MSBuild documentation: [MSBuild items](https://learn.microsoft.com/en-us/visualstudio/msbuild/msbuild-items) and [special characters](https://learn.microsoft.com/en-us/visualstudio/msbuild/msbuild-special-characters). That a `.plcproj` is an MSBuild file with `Compile` items is not stated by Beckhoff: authored files only. |
| Library placeholders, resolved to a fixed version or to the newest one (`*`) | Beckhoff: [Library placeholders](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/4189525515.html) and [Changing the placeholder resolution](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/4189546379.html). The `.plcproj` element names (`PlaceholderReference`, `DefaultResolution`, `PlaceholderResolution`, `Resolution`, `LibraryReference`) are not documented by Beckhoff: authored files only. |
| Graphical bodies listed as gaps, never read | No documentation of the archive format was found (searched 2026-12-18). Nothing is read from it, so nothing about its content can be wrong; that every one is reported is tested on authored placeholder archives. |
| Folders never read (`_Boot`, `_CompileInfo`, `_Libraries`) | Not in the Beckhoff pages above: authored files only. |
| Dependency map and check fixes: qualified global references (`GVL_IO.bX`), enumeration values, method and property return values, `AT %I*` inputs, variables used or cleared in a POU's methods and actions | IEC 61131-3 Structured Text rules, tested on authored files only. |
| Diff and review of the project file (files, libraries, versions), and the git-mode file list | Authored files, in temporary git repositories made by the tests. The file list in git mode was also run on three real git histories (below). |
| Library parameters, compiler defines, other project settings; TwinSAFE sibling folders; `.TcTLO`, `.TcIPO`, `.TcTLEO`, `.TcCD` | Patterns the independent run found in real projects, reproduced in authored files (`fixtures/plc/twincat_patterns`). The element names are not documented by Beckhoff. The fixes have not yet been run again on the real projects. |

### Run on real projects

An independent reviewer ran the reader (pull request #30 at 1671399) over 16 real, open-licence TwinCAT 3
projects and three real git histories.

Confirmed there:

- Every POU, method, property, action and transition was read or named in a warning.
- Every Structured Text body Rungstone read matched its source.
- All 806 graphical bodies were reported as gaps.
- The `.plcproj` file list matched the files TwinCAT would compile; git mode applied it on the three histories.

Not confirmed there: UML bodies (no samples), a folder-mode diff of two real copies of a project, file names
that differ only in case, Python 3.12, and limits on very large projects.

Found there and fixed since (each with a test on authored files that failed before the fix):

| Finding | Fix | Before and after, on the authored fixture that reproduces it |
|---|---|---|
| Library parameters and compiler defines in the `.plcproj` were not compared | Compared in diff and review; other project settings are named when they change; "Not compared" says what is not | changes shown: 0 before, 3 parameter and define changes plus 1 settings change after |
| A TwinSAFE project in a sibling folder was skipped without being reported; its `TargetSystemConfig.xml` was read as unknown XML | The folder is reported as excluded and none of it is read (folder and git mode); the `.tsproj` reference names it too | exclusions reported: 0 before, 2 after |
| (re-run) In git mode, a commit that changed only TwinSAFE `.sal` or `.sds` files gave no differences and exit 0 | Every changed file in the TwinSAFE folder is named with whether its bytes differ, in git and folder mode; diff and review exit 1 (3 when both sides held only excluded safety content) and ask the safety team's question; nothing is read | on an authored git history: `.sal` only, `.sds` added, `.splcproj` only: exit 0 with no differences before, exit 1 naming the file after |
| A method's own variables were judged against the whole POU, hiding real findings | The POU-wide view applies only to variables the POU itself declares | real findings hidden: 2 before, 0 after |
| `wStatus.0 := x` was read as a read of `wStatus`, a new false finding for CODESYS too | Bit access is a write of the word | false `read_never_written`: 1 before (and 1 in the CODESYS fixture), 0 after |
| `F_` names were excluded as safety logic: in TwinCAT and CODESYS `F_` is the ordinary prefix for functions | The `F_` / `F-` name rule is no longer applied to TwinCAT files, PLCopen XML or IEC text that is not Siemens SCL. It still applies to Siemens (SimaticML, SCL) and, as before, to Rockwell L5X, IEC 61499 and ladder text, where it errs toward excluding; other safety names apply everywhere | functions excluded: 4 before, 0 after; a Siemens `F_` block is still excluded |
| `overwritten_assignment` flagged a default result set before an early `RETURN` | Not reported when a `RETURN` lies between the two assignments | high findings: 2 before (1 false), 1 after (the real one), on the authored fixture only. On the 16 real projects this removed 146 of 5,682, measured before the rule was reworked in main (#38; see Known gaps) |

The same check run over every other fixture (13 sets, all vendors) gave the same findings and exclusions
before and after these fixes, apart from the CODESYS false finding above.

## Known gaps

- LD, FBD, IL, CFC and UML bodies and SFC charts are not read (above). Reading them would need a set of real,
  non-customer POUs saved by TwinCAT to build and check a reader against.
- Wildcards and MSBuild properties in `.plcproj` paths are reported, not expanded.
- Library content is not read: calls into a library are seen as calls, and what the library block does is not.
- Real SFC charts often keep actions and transitions inside the chart archive rather than as their own objects,
  so "partly" usually adds little beyond the gap.
- Not evaluated in `.plcproj` files: `Condition`, `Exclude` and `Remove` (reported), escaped wildcards.
- `overwritten_assignment` (high) was mostly wrong on real code, in every vendor's ST and SCL, not only TwinCAT,
  when the independent re-run measured it (at c404555, before main's rework of the rule in #38). It counted
  5,536 findings on the 16 real projects; 5,249 of them (94.8%) are named
  arguments of calls written over several lines (`Message := '...'` inside a call), read as assignments. A
  hand-check of 30 random findings found 0 right; of 10 among the 287 plain statements, 1 was right (the
  others: `__TRY`/`__CATCH` branches, a property setter called twice, values read through a reference,
  pointer or union in between). #38 has since changed the rule in main (named call arguments, TRY/CATCH,
  RETURN and jumps, calls that may read a value); it has not been re-measured on these 16 projects.
- Line numbers after blank leading lines: in 225 of 8,660 TwinCAT ST bodies (2.6%, in 128 of 2,798 POU files)
  finding line numbers point 1 to 3 lines earlier than the editor (185 by 1, 37 by 2, 3 by 3). It affects every
  format and is left for a separate change.
- Function calls shown as writes: in `review` ("it wrote TO_STRING, ...") and in the dependency map's tag table,
  the name of a function called in an expression (`TO_STRING`, `Tc2_Standard.CONCAT`) can be listed as a
  written name. No conflicts result, but the wording misleads.
- File names that differ only in case are not told apart (they cannot exist in a TwinCAT project made on
  Windows).
- Enumerations declared inline in a variable and `WSTRING` literals are handled as before (minor; seen in 1 of
  the 16 projects each).
- The re-run at c404555 confirmed on the real projects the library-parameter, method-local, bit-write and `F_`
  fixes and the five minor ones; reading was unchanged (10,558 routines expected, none missing without notice).
  The git-mode TwinSAFE fix above was checked on an authored git history.
