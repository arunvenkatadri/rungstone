# TwinCAT 3 project folders

Rungstone reads a TwinCAT 3 PLC project folder (the folder that holds the `.plcproj`), or the `.plcproj` itself,
the same way it reads an export: understand, check, dependency map, diff, review and the lock-in report all
take it. Everything is read from the files; nothing is written to them.

## What is read

| Part | Read |
|---|---|
| `.plcproj` | The files listed for compilation, library placeholders and libraries, and the versions they are pinned to. Only listed files are read, in folder mode and in git mode. Files in the folder it does not list, listed files that are missing, paths outside the folder, wildcards, and listed objects of a type Rungstone does not read are all reported. Listed TwinSAFE files are excluded. |
| `.TcPOU` | Declarations and ST bodies of programs, function blocks and functions, with their methods, property get and set accessors, actions and transitions. |
| `.TcGVL`, `.TcDUT`, `.TcIO`, `.TcTTO` | Global variables, data types (struct, union, enumeration with its values, alias), interfaces, tasks. |
| ST | full |
| SFC | partly: step actions and transitions that TwinCAT keeps as their own objects below the POU are read when written in ST. The chart itself (steps, their order, branches, action qualifiers) is not read. |
| LD, FBD, IL, CFC, UML | not read. TwinCAT stores these bodies as a serialized object archive whose element meaning is not published. Each one is listed as a gap on its POU, method or action in every command, with a fingerprint that shows when it changed. Export the POU as PLCopen XML to read its graph. |
| `.TcVis`, `.TcVMO`, `.TcGTLO` | not read: reported as not read. |

Nothing that is not read is skipped silently: `check` lists it under "Not assessed (not read)", the dependency
map under "Not read", and diff and review under "Not compared" and as questions.

## Verification

How each part was checked. No part has been checked against real TwinCAT projects: every test runs on files
written for Rungstone (`fixtures/plc/twincat_project`, and edited copies made in the tests), following what the
documentation below says. Where the documentation is silent, the row says the check is on authored files only.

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
| Diff and review of the project file (files, libraries, versions), and the git-mode file list | Authored files, in temporary git repositories made by the tests. |

## Known gaps

- LD, FBD, IL, CFC and UML bodies and SFC charts are not read (above). Reading them would need a set of real,
  non-customer POUs saved by TwinCAT to build and check a reader against.
- Wildcards and MSBuild properties in `.plcproj` paths are reported, not expanded.
- Library content is not read: calls into a library are seen as calls, and what the library block does is not.
- Tested on authored files only, not on real projects.
