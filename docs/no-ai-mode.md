# No-AI mode: the `rungstone` command line

Some sites have a rule that PLC logic may not leave the site, so an AI assistant cannot read it. Most of what
Rungstone produces does not need one: the diffs, checks, review questions, dependency maps, simulations, unit
tests, lock-in reports and the CODESYS migration all come from deterministic Python scripts. The `rungstone`
command line runs those scripts directly.

- It runs on your machine, on the export files you name.
- It makes no network connections of its own. Every command runs with its Python process's network calls
  refused, and the `git` it starts for `--git` reads can use no transport and runs no command a repository
  configures. What that covers, and what it does not, is under
  [What "no network connections" covers](#what-no-network-connections-covers).
- It needs no AI model, no account and no API key.
- It needs Python 3.9 or later and nothing else: the scripts use Python's standard library (and `defusedxml`
  for XML when it happens to be installed).

It is the same code the assistant runs, so the results are the same exact results.

## What it does not give you

The command line has no AI model, so it gives no plain-English explanations of what the logic does, no
troubleshooting narratives, no translations written by a model, and no answers to questions. Those come from
the assistant. What you get is the exact output of the scripts: diffs, findings, questions, maps, simulation
results, generated tests and migration drafts, as Markdown or JSON.

Safety-rated logic Rungstone detects is left out here as in its other workflows: it is not shown, compared,
analysed, simulated or migrated. Detection is by structural marking first and by name second, and a safety block
with an unrelated name and no structural marking can be missed. Reports list what was excluded (by name and reason) so the safety team can review it in
the vendor's tools. Vendor-flagged safety logic cannot be released; a name-based exclusion can be released with
`--allow-suspected NAME` after an engineer confirms the item is not safety-rated.

## Getting it

Use a clone of the repository, or the "Source code (zip)" of a release on GitHub, unpacked anywhere. Then
either run it from that folder as a module, or run the `rungstone` folder from anywhere:

```
cd rungstone-main
python3 -m rungstone --help

python3 /path/to/rungstone-main/rungstone check Line3.L5X
```

On Windows use `py -3` in place of `python3`. A shell alias (`alias rungstone='python3 /path/to/rungstone-main/rungstone'`)
gives you a plain `rungstone` command. Nothing is installed and no package is fetched.

The command line is in the repository and its source zip only. The skills-only directory listing, the `.skill`
packages and the Codex and Grok packages do not include it.

Check a copy before relying on it:

```
python3 -m rungstone doctor
```

`doctor` checks the Python version, that the scripts are present, that the workbench binds to 127.0.0.1 and
refuses any other address, and runs every command once on the repository's sample files with network calls
refused. It reports any network call that was attempted (there should be none) and exits 0 when everything passes.

## Commands

Every command has `--help`. Report commands print Markdown by default; `--json` prints the full JSON result
instead, and `-o FILE` writes either to a file.

| Command | What it gives | Script |
|---|---|---|
| `parse FILES` | What an export contains: format, controller, counts of routines, rungs, ST lines, networks, tags and data types, and what was excluded as safety-related. `--json` is the full parse, without tag data values | `parse_project.py` |
| `check FILES` | Static analysis: likely bugs and risky patterns (timers called conditionally, double writers, unguarded division, latches never cleared...) with where, why and a fix | `lint.py` |
| `motion FILES` | Motion review of standard control code that commands servo axes: unread motion block errors and hard-coded motion values (Rockwell findings are experimental). Each is a thing to look at with its reasoning, traced by reading, not simulated or hardware-tested; safety motion functions are excluded, and no findings does not mean the code is free of motion problems. `--fail-on` defaults to medium here (the review raises no high findings), so an unread motion error fails a CI step and a hard-coded value alone does not | `motion_check.py` |
| `diff OLD NEW` | What changed between two files or two project folders: POUs, rungs and ST lines, graphical networks element by element and wire by wire, declarations, data types, tasks, I/O links, values held in Rockwell tag data (see [Tag data](#tag-data-in-diff-review-and-what-changed)), and what else reads the changed tags. `--svg-dir DIR` writes side-by-side SVG redrawings of changed graphical networks. `--ladder-html FILE` (experimental) also writes one self-contained page that draws every changed ladder routine whole, before and after (see [The ladder page](#the-ladder-page)) | `diff_exports.py` |
| `diff --git REV [REV]` | The same for two git revisions, or one revision against the working tree (`--repo`, `--path`). Git is only read | `diff_exports.py` |
| `review OLD NEW` | The questions an engineer should answer about the change; also `--git REV [REV]`, or `--diff FILE` for a saved `diff --json` result. It never says a change is fine | `review_change.py` |
| `what-changed BEFORE AFTER` | One review report of a change, for example one an AI assistant made in the vendor editor: what needs the engineer's attention first (interlocks, permissives, stops, guards, safety-related items), textual and graphical logic changes with before/after drawings, tags and data, what else the change can reach, the review questions, and a separate list of everything that could not be read or compared. Files, folders, or `--git REV [REV]`. `--html FILE` adds the visual page (experimental) with changed ladder rungs drawn before and after. See [review-ai-changes.md](review-ai-changes.md) and [exports-in-git.md](exports-in-git.md) | `change_report.py` |
| `changelog-draft BEFORE AFTER` | A short dated changelog entry in Markdown for the engineer to edit, made from the same comparison as `what-changed` (same inputs, or `--report` with a saved `what-changed --json`): what changed per POU or routine and in tag data in plain words, every attention item as a question, and everything not read or not compared. Writes only to a new file named with `-o` (an existing file or a symbolic link is refused) or the screen; never inside an input folder (with `--git`, the repository's working tree) except its top-level `.rungstone/` folder, never inside a `.git` folder or a bare repository, never appends. Text from the exports is shown as code spans, line breaks escaped (see *Text from the exports in the Markdown reports* below). See [review-every-commit.md](review-every-commit.md) | `changelog_draft.py` |
| `deps --plc FILES [--hmi FILES]` | Dependency map: readers, writers and conflicts for every tag across PLC code and HMI/SCADA files (an Ignition project export, `.zip` or folder, is one HMI/SCADA input; AVEVA InTouch DBDump and Galaxy dump CSV included) | `dependency_map.py` |
| `simulate run` | Run scenarios against a program on the scan-cycle simulator (simulated, not hardware-tested) | `simulate.py` |
| `simulate compare` | Run the same scenarios on a source and its translation and compare outputs | `simulate.py` |
| `tests` | Generate unit tests for a function block: CfUnit, TcUnit `.TcPOU` or plain IEC ST, with expected values from the simulator | `make_tests.py` |
| `lockin FILES` | Lock-in report: what ties a project to its platform and what moving costs, per target | `portability.py` |
| `experimental-l5x-rungs roundtrip EXPORT --routine P/R --out FILE` | EXPERIMENTAL. Write Logix ladder rungs into a new rung-level `.L5X` file: read back from an export. Each rung is re-read from the written text and must give the same graph, or nothing is written. The file is an untested draft for an engineer to review: it has not been imported into Studio 5000 Logix Designer. A round trip copies the tag, data type and add-on instruction definitions the rungs use from the export, unchanged, and lists every name it found no definition for (instruction keywords, expression operators and routine names left out). Rungstone does not write drafts from projects that contain safety content: before any tracing, an export that shows safety content anywhere is refused whole (a safety controller type or safety partner, a `Class="Safety"` task, program, routine or tag, `SafetyEnabled="true"`, a safety controller's `SafetyInfo` settings, a non-zero safety signature, a `SafetyTagMap`, a safety module catalog number, a safety module tag data type, a safety instruction, or anything the reader flags as safety-related; attribute values and instruction names in any letter case). Source-protected content (`EncodedData`) marked safety-class is refused by the gate; real Rockwell library exports carry protected add-on instructions with no `Class` at all, so a rung that uses protected content not marked `Class="Standard"` (an instance, a call, a `JSR` into a protected routine, or a visible add-on instruction whose logic calls protected content, at any depth) is listed as not established instead. For an export that passes, a rung is written with no note only when every name it uses resolves, in the export, to a tag of standard class or to the I/O of a module whose catalog number Rungstone positively recognises as a standard part. That list is incomplete by design: it holds the Rockwell families seen in the real exports Rungstone was checked against (1756, 1734, 1769, 1794, 5069, 5094, 5032, 1732E, 1738, 1719, 1783, 1768), and within them leaves out every catalog with an S after its first digit (Rockwell's safety suffix: 1734-IB8S, 1756-L73SXT, 1768-L43S, 5069-L330ERMS2) and every controller with an S anywhere (the GuardLogix partners 1756-LSP, L7SP, L8SP). Drives, third-party modules, 1715 redundant I/O and every other family are not on it. Every other name is listed in the output as not established: a name the export does not define, a module the Modules section does not hold or holds with no catalog (`Use="Reference"`) or an unknown catalog, a program parameter with no connection in the export, consumed and produced tags, `SBR`/`RET` subroutine parameters, a message path that is empty or names a hop the export does not describe, and an axis whose drive is not established. The tracing behind this follows module I/O tags, aliases, program parameters and their `ParameterConnections` (under the Controller or a program), other programs' tags (`\Program.Tag`), modules named by `IOT` or `GSV`/`SSV`, message paths hop by hop, and axis-to-drive links, and still refuses a rung that reaches a safety module. The report ends with one paragraph saying what the check does and does not establish: it is a reading of the export, and data that reaches a tag through other logic (a `COP` in another routine), another controller, or anything the export does not describe is not followed, so a routine with nothing listed has not been shown to be free of safety data. Add-on instruction logic is refused; only program routines are written. Rungs written in RSLogix 500 branch keywords (`BST`, `NXB`, `BND`) and routines with rung comments in several languages are refused. The result and report give the draft's sha256. Every rung comment opens with the draft marker line "UNTESTED DRAFT produced by Rungstone. It has not been imported or tested. For an engineer to review.", which travels with the rungs into the project; the rung logic is unchanged, and the identity check removes exactly that line before comparing. A source rung comment that already holds the marker is refused. No file is ever overwritten, including the `-o` report. A rung of more than about 150 instructions in one series can exceed the writer's search budget; it is refused, not written | `rungstone/experimental/l5x_rungs.py` |
| `migrate FILES --out DIR` | Draft a CODESYS PLCopen XML project as plain IEC 61131-3 in a new folder, with a report, TODO markers and simulator harnesses | `migrate_codesys.py` |
| `experimental-plcopen roundtrip EXPORT --pou NAME --out FILE` | EXPERIMENTAL. Write one ladder (LD) or function block (FBD) POU into a new PLCopen TC6 2.01 XML file: read back from a PLCopen export (with its interface and the data types and POUs it uses, copied unchanged). The written POU must carry every element and attribute of the export's POU and re-read as the same graph, or nothing is written: content it does not write (set/reset storage, edges on in-out variables, actions, a second body, element documentation) is refused by name. `--schema XSD` also checks the file with `xmllint` against a TC6 schema you supply (Rungstone does not ship it). The file is an untested draft for an engineer to review: it has not been imported into any PLC editor. Safety-related logic is refused, including any copied data type or POU. The result and report give the draft's sha256, and names from the export are printed with control characters escaped. The written POU's documentation opens with the draft marker line "UNTESTED DRAFT produced by Rungstone. It has not been imported or tested. For an engineer to review." (copied data types and POUs carry none), which editors show as the POU's description; the logic is unchanged, and the identity check removes exactly that line before comparing. No file is ever overwritten, including the `-o` report | `rungstone/experimental/plcopen.py` |
| `git-setup` | Plan, make (`--write`), check (`--check`) or undo (`--remove`) a git textconv filter so plain `git diff` shows TwinCAT and CODESYS files as readable text | `git_setup.py` |
| `workbench [FOLDER]` | Serve the review workbench for a project folder on 127.0.0.1 and print its URL (`--init` creates `.rungstone/`; `--static FILE` writes a single page instead) | `server.py` |
| `doctor` | Self-check, as above | |

The `experimental-plcopen` command is reached only through this command line. No skill, command or reference text in any edition mentions it (`tests/test_packages.py` checks every edition), and the `.skill`, Codex, Grok and directory editions do not contain it. The Claude Code plugin installs from the repository root, so its installed copy holds `rungstone/experimental/`, although nothing in the plugin's skills or commands points there.

The scripts are in `skills/rungstone-plc/scripts/` (the workbench in its `_shared/workbench/` folder). The
command line calls each script's own entry point with the arguments you give it; it adds no analysis of its own.

The `experimental-l5x-rungs` command is reached only through this command line; how it was checked is in [reports/l5x-roundtrip.md](../reports/l5x-roundtrip.md). No skill, command or reference text in any edition mentions it (`tests/test_packages.py` checks every edition), and the `.skill`, Codex, Grok and directory editions do not contain it. The Claude Code plugin installs from the repository root, so its installed copy holds `rungstone/experimental/`, although nothing in the plugin's skills or commands points there.

Examples:

```
python3 -m rungstone check plc/Line3.L5X --fail-on medium
python3 -m rungstone motion plc/Line3.L5X -o out/motion.md
python3 -m rungstone diff --git main HEAD --path plc --svg-dir out/svg -o out/diff.md
python3 -m rungstone review --git main HEAD --path plc --json -o out/review.json
python3 -m rungstone what-changed exports/before exports/after -o out/what-changed.md
python3 -m rungstone what-changed --git HEAD~1 HEAD --path plc --html .rungstone/reports/what-changed.html -o .rungstone/reports/what-changed.md
python3 -m rungstone deps --plc plc/Line3.L5X --hmi hmi/tags.csv
python3 -m rungstone simulate run --program FB_Fill.st --scenarios scenarios.json
python3 -m rungstone tests --program Project.xml --entry FB_Fill --scenarios scenarios.json --framework cfunit --out tests
python3 -m rungstone migrate Project.xml --out migrated
python3 -m rungstone workbench . --init
```

## Exit codes

The same for every command, so scripts and CI jobs can rely on them:

| Code | Meaning |
|---|---|
| 0 | Ran; everything given was analysed and there is nothing to flag |
| 1 | Ran; the result needs attention (table below), or some of the input was not read. `--exit-zero` turns the first into 0 where offered; it never hides input that was not read |
| 2 | Usage error: unknown command or option, missing argument |
| 3 | Input error: a file is missing or unreadable, is not a supported PLC file (by extension, or because the parser cannot identify it), a folder holds no PLC files, a revision does not exist, a repository was refused (see below), or the script refused the input (for example a migration into a folder that is not empty). Also: nothing given could be read, so nothing was analysed |
| 4 | A network call was attempted and refused. This should never happen; please report it |
| 5 | Internal error (a bug); `--debug` shows the traceback. Also: the page of `--ladder-html` or `what-changed --html` could not be made or could not be written; the comparison itself is still printed in full |

When a command returns 1:

| Command | Returns 1 when |
|---|---|
| `check` | there is a finding at or above `--fail-on` (`high` by default; `medium`, `low`, or `none` for never) |
| `diff` | there are changes, as `diff` itself does |
| `review` | there are questions |
| `what-changed` | anything changed, anything needs the engineer's attention, or anything could not be read or compared ([which files count](#which-files-count)) |
| `changelog-draft` | as `what-changed` |
| `experimental-l5x-rungs` | never (0 when written, 3 when refused) |
| `simulate run` | a scenario did not run |
| `simulate compare` | a scenario differs or did not run |
| `migrate` | a harness comparison differs, or the OpenPLC check finds errors in the output |
| `git-setup --check` | the repository is not set up |
| `parse`, `deps`, `lockin`, `tests`, `workbench` | only when some input was not read (as every command) |
| `experimental-plcopen` | never (0 when written, 3 when refused) |

A file Rungstone recognises but has no reader for (an S7-200 statement list, a vendor mnemonic list, an
alarm or event log saved as CSV) and a routine or block it cannot read (an
IL body, textual SFC, a body Rungstone's Structured Text reader cannot read) are never analysed as something else. Every
command, named file or folder alike, lists them under "Not read" (`not_read` in `--json`, with `coverage` saying
`complete`, `partial` or `none`) and says so at the top of its report:

- nothing given could be read, so nothing was analysed: the report starts with **Nothing was analysed** and the
  exit code is 3, whatever the command found or did not find;
- some of it was not read: the report starts with **Not everything was analysed** and the exit code is at least
  1, also with `--exit-zero` or `--fail-on none`. A CI gate never passes green on input it did not analyse.

**What `complete` means.** Coverage is `complete` when every part of the input was either compared (or, for a command
on one version, analysed) or named as not compared. A part named as not compared whose content differs between the two
versions, as far as Rungstone can tell, makes coverage `partial`.

### Which files count

`diff`, `review`, `what-changed` and `changelog-draft` put every file of a folder or a repository in one of three
classes, by the same rule for two folders and for two git revisions:

| Class | Examples | In the report | Coverage and exit code |
|---|---|---|---|
| 1. Not a control project file | README and other `.md`, `.pdf`, images, dot files such as `.gitignore` and `.DS_Store`, archives, backups (`.bak`), scripts, an event or trend log, a `.txt` that no reader recognises | at most a short list of the files that differ; a `.txt` that differs is always named as changed and not compared | never changed by it |
| 2. A project file these commands do not take from a folder | ladder text in a `.txt`, any other `.csv` (an I/O list, a PLC tag table, a table no reader recognises), a binary project (`.ACD`, `.project`), a file type Rungstone does not know, PLC source in a folder that is not searched (`_Libraries`, `.rungstone`) | when it was added, removed or changed: listed as not compared, with what it was taken as | `partial`, exit code at least 1 |
| 3. Read and compared | `.L5X`, `.st`, `.scl`, `.TcPOU`, PLCopen XML and the other formats Rungstone reads | its changes | by what was found |

A `.txt`, `.csv` or Excel file, or one without an extension, can be class 1 or 2. Its content decides, with the
readers that are used when such a file is given by name, and the report says what it was taken as. Tag tables and I/O
lists in a form no reader takes, and ladder text without `SOR` and `EOR`, are recognised by their look. When nothing
recognises the content, a `.csv` is class 2, because a table beside a PLC project is nearly always data, and a `.txt`
is a document. To compare a file of class 2 that Rungstone can read, give its two versions as files.

When neither side holds a file of class 3, nothing was compared: the report says **Nothing was analysed** and the exit
code is 3, in every mode.

With two git revisions only the files that changed between them are read. A file that did not change and cannot be read
is therefore listed for two folders, with exit code 1, and not for two revisions.

`--exclude GLOB` (repeatable) leaves paths out of all three classes: `--exclude docs`, `--exclude '*.txt'`, `--exclude
'archive/*'`. A pattern without a slash matches a file or folder of that name at any depth; one with a slash is
matched from the top of the folder, or of the repository. The report names what was left out and says when a pattern
matched nothing.

`--exit-zero` turns the 1 for a change or a question into 0. It never hides input that was not read: a file of class 2
that differs still gives 1, and nothing analysed still gives 3.

### Scripts and saved parses

Use `python3 -m rungstone` for any pass or fail gate. The skill scripts behind it (`parse_project.py`,
`lint.py`, `logic_trace.py` and the rest) put the same `coverage` and "Not read" list in their output, but they
return 0 whenever they ran, so a gate built on a script's exit code passes on input that was not analysed.

A saved parse (`parse --json` output given to `diff`, `review`, `what-changed` or `changelog-draft` in place of
an export) holds less than the export: no declaration text, no Rockwell tag data and no SimaticML start values.
What a side read from one lacks is not read, and is treated as any other input not read: each such side is listed
under *Not read* (in `--json`, `not_read`, with `coverage` `partial` and `items_not_read` counting it; in
`what-changed`, under *Read in part*), the report starts with **Not everything was analysed**, and the exit code is
at least 1, also with `--exit-zero`. Compare the exports themselves to see changes to initial values, comments,
pragmas, tag values and start values.

The table above can be read two ways for a saved parse: the file itself is read in full, yet part of what the
export held is not in it. Rungstone takes the reading that fails closed: "everything given was analysed" (exit 0)
means everything the comparison covers was there to compare, so a side that lacks part of it counts as input
not read. `what-changed` and `changelog-draft` follow the same rule: anything listed as not read or read in part
gives at least 1, also with `--exit-zero`.

Errors go to standard error as `rungstone COMMAND: error: ...`; results go to standard output (or the `-o`
file), so `--json` output can be piped straight into another program.

A CI step that fails a merge request when a PLC change adds a high-severity finding:

```
python3 -m rungstone check plc/ --fail-on high -o check.md
```

## Where diff, review and what-changed place a change

- **A changed ST line** (ST and SCL sources, ST routines and POUs) is shown whole, before and after, and under it
  each changed part of it is named, token by token: `NOT Stop removed (with the AND joining it)`,
  `100.0 -> 105.0`, `NOT Run_Prev -> Run_Prev`. A `NOT` added or removed is told with the operand it applies to,
  and a term added or removed whole without the operator that joins it, which is named apart. Changes a few
  tokens apart are one change. A line changed in more than half of its tokens is said as rewritten. Lines are
  paired in order only when a change holds as many old lines as new ones; otherwise only the whole lines are
  shown.
- **A change in a PLCopen LD body** names the network it is in: `added contact Guard (network 2)`,
  `wire removed (network 3): ...`, and `network 2 added: every element in it is new`. A network is a connected
  group of elements and wires, numbered from 1 in the export's document order of its first element. The body's
  statements in the text part are numbered by network (`network 1.2` is body 1, network 2; `1.2.1` and `1.2.2`
  when the network writes two outputs). The JSON gives each changed element's `network` (and `network_before`
  when it moved to another one) and `network_ids`, the export's `localId`s of each network a change touches.
- **An execution order change** in a PLCopen FBD, LD or CFC body is reported with the `executionOrderId` values
  the export stores (`execution order 80 -> 90`). The order is compared as positions among the elements both
  versions have, so renumbering every element alike is not a change. An element whose stored value is the same
  but which now stands at another position because others moved is reported by its position, counted from 1,
  with its stored value named.
- **A global variable** of a PLCopen export is named with where it is declared: a nameless `globalVars` list of
  a resource with its configuration and resource (`global:Plant/CPU1`), one of a configuration with the
  configuration (`global:Plant`), a named list (a CODESYS GVL) with its name (`global:GVL_IO`). An IEC text
  `CONFIGURATION` gives a resource's `VAR_GLOBAL` the same `Plant/CPU1` scope. The same name declared in two
  resources is two variables. A list name used in more than one place of the file is named with its place too
  (`global:Plant/CPU1/GVL_Cell`, `global:Plant/CPU2/GVL_Cell`). Across two versions a list is matched by where
  it is in full (configuration, resource and name), so when a version adds or removes the second list of a name,
  the first keeps its identity: its own changes are reported, shown with the scope the new version gives it (a
  declaration the two versions name differently is shown with its full place). When one file states a name twice where Rungstone cannot tell the two apart (two lists of one name
  in one resource), the second is compared as `GVL_Cell (2)`, in document order, and never replaces the first.

## The ladder page

`diff OLD NEW --ladder-html FILE` (also with `--git`) writes, next to the usual comparison, one HTML page with no
scripts and no network references. It is **experimental**: a redrawing of what the export holds, not compared with
the vendor editor's view. The comparison itself, its text and its `--json` result are the same with and without it
(`--json` gains one field, `ladder_page`, with the page's counts).

- Every ladder routine that was changed, added or removed is shown from its first rung to its last, old on the left
  and new on the right, with what changed marked. Runs of unchanged rungs are folded.
- **Limits, so that the page still opens:** at most 200 folded unchanged rungs are drawn on a page. A run that does
  not fit is listed instead, one line of rung text per rung with its number and comment, and the page says how many.
  At most 400 rungs are drawn of added and removed routines and of rungs where only the comment or the spelling
  differs; the rest are shown as text with that reason. A rung with a change is always shown on its own and never
  capped, so a page with thousands of changed rungs is still large: about 12 MB for each 1,000 of them.
- The questions `review` asks stand beside the rung they are about, under the routine when they are about no single
  rung, or in a list at the end when they are about something else. None is left out.
- **Drawn:** rung text from Rockwell `.L5X`, `.L5K` and rung text files, and PLCopen XML ladder. XIC and XIO are drawn
  as contacts, OTE, OTL and OTU as coils, and every other instruction, timers, counters and add-on instructions
  included, as a box. The operands of common instructions are named; those of the others are numbered.
- **Not drawn, shown as text and counted:** a rung whose text could not be read, a rung nested too deep to draw,
  SLC 500 ASCII rungs and Siemens LAD. The table at the top of the page counts them on each side.
- **Withheld:** a rung with a safety instruction is named and counted, and its content is not shown.
- **Not on the page as drawings, and named at its end:** changed routines in other languages, tags, data types and
  the rest of the comparison, whose full text is printed there. A rung's type in the export (an online edit that is
  still pending, for example) is shown and not compared.

The page counts its rungs against the parsed routines. If one would be missing, no page is written, the comparison is
still printed, and the exit code is 5. The same goes for a page that cannot be written to `FILE`.

### What was not read, on this page and on the `what-changed --html` page

When part of the input was not read, the page starts by saying so, in the words the report has for it, above its
title. When nothing was analysed (exit code 3), the page says that nothing could be read, lists what was not read and
why, and draws nothing, also when one of the two versions could be read. It does not say whether anything changed.

### Names and old pages, on this page and on the `what-changed --html` page

- **A name is shown as it is stored.** A character that shows nothing, or that changes the direction of the text
  after it, is written as its code in a box, for example `U+202E`. A name with any character outside plain ASCII has
  a small number after it, one for each different name, so that a Latin and a Cyrillic `Motor` cannot look the same.
  The top of the page lists these names with their characters. A page with plain ASCII names has none of this.
- **An old page is not left behind.** A page already at `FILE` is replaced, before the comparison starts, by one that
  says there is no result. If the run then fails, that is what is there. If the old page cannot be overwritten, the
  message says that it is from an earlier run.
- The text outputs (Markdown and `--json`) write such characters as escapes (`\u202e`). They do not mark letters of
  other scripts that look alike, and a viewer that reorders right-to-left letters may show two Hebrew or Arabic
  operands of one instruction in swapped places there; the pages keep them in order.

## .ACD input (experimental: logic only)

`rungstone diff OLD NEW` and `rungstone review OLD NEW` take a Studio 5000 `.ACD` project given by name, on one side or
both. From it they read ladder rungs and structured text, with the names of their routines, programs and add-on
instructions, and nothing else. This is not support for `.ACD` projects: for a full comparison, save both versions as
`.L5X` in Studio 5000.

- **Every report on an `.ACD` says what was not read**: tag values and tag declarations (data types, alias targets, scope, external access, produced and consumed tags); data types and their members; add-on instruction parameters, local tags, default values and revisions; comments and descriptions (of rungs, tags, routines, programs and modules; a comment inside structured text is part of its lines and is read); function block diagrams (FBD); sequential function charts (SFC), with their actions and transitions; source-protected (encrypted) routines; tasks, their order, rates and priorities, and which routine is a program's main or fault routine; modules, I/O configuration and network settings; motion axes, alarms, trends and data logs; safety marking (a project in which Rungstone sees safety content is refused as a whole); whether a rung belongs to an online edit that is still pending; controller properties, security settings and the change log.
- **The coverage is always `partial`** and the exit code at least 1, also when no logic differs. An `.L5X` given on the
  other side is cut down to its rungs and structured text too, and the report says so.
- **Versions.** The reader was compared with `.L5X` exports of the same projects from Studio 5000 versions 32.02, 34.01, 35.03, 36.03 and 37.00.
  Another version, or a controller Rungstone does not know, is refused. `--acd-untested` reads it all the same, and the
  report then names it as untested. Safety content is refused with the flag too.
- **It refuses rather than guesses.** Anything that does not add up refuses the whole file, with the reason: a part that
  does not unpack, a declared count or length that does not match, a number that names no object, a rung or
  structured text that is not in exactly one routine of its kind, structured text with an edit still pending, a mark on a
  rung that no known file has, a version that differs between the three places the file gives it, any sign of safety
  content, more logic than the size caps (a rung of more than 16,000 characters is one). Then nothing is compared and the
  exit code is 3.
- **Other commands do not read it.** An `.ACD` in a folder or a git revision, or given to any other command, is listed as
  not read, as before.

Rockwell publishes no description of the format. How it was worked out, what it was checked on and the projects whose
documentation helped are in [fixtures/plc/acd](../fixtures/plc/acd/README.md).

## Tag data in diff, review and what-changed

A Rockwell export keeps each tag's values next to its declaration: a timer's preset, a counter's preset, a
setpoint, a recipe, an AOI instance's settings, a module's configuration. A change to one of them, and nothing
else, changes what the machine does, so `diff`, `review` and `what-changed` compare them, in three layers:

1. **Every form of the data is fingerprinted.** For each tag of an `.L5X` or `.L5K` (controller and program
   scope, AOI and UDT instances, arrays), each AOI parameter and local tag default, and each module's
   configuration, input and output tag, every form the export holds the data in (`L5K`, `Decorated`, `String`,
   `Message`, `Alarm` and the rest) gets a fingerprint of what is written there, exactly as written: a space moved
   inside a string of the same length changes it (see [what the fingerprint folds](#what-the-fingerprint-folds)).
   When a form both versions hold
   differs, the tag's data changed. If the values below do not explain the change, the report lists the tag under
   **Data changed, values not compared in detail**, with the reason (a form the reader does not take apart, an
   element it does not know, a change only in the L5K form, a change only in a value's radix, or the two versions
   holding the data in different forms). It counts as a change (`diff` exits 1), and it is an attention item in
   `what-changed` when logic that was read uses the tag.
2. **Values are compared where they can be read.** Decorated data (and the String form of a STRING tag) is read
   member by member: atomic values (BOOL, SINT, INT, DINT, LINT, REAL ...), TIMER, COUNTER and CONTROL members,
   strings, array elements, and the members of UDT and AOI instances by path. The report gives each changed value
   before and after (`Mixer_Timer.PRE` (timer preset): 5000 -> 3000) and where the tag is used (the rungs, ST
   lines and networks of the logic that was read, with the instruction). A data element the reader does not know
   in full is not read in part: the whole tag goes to layer 1. A value is never guessed.
3. **Values that also change while the controller runs are listed apart.** An export taken from a running
   controller differs in accumulated values and status bits without anyone editing anything. Those changes are
   reported, under **Values that also change while the controller runs**, so the edits stand out. They are not
   attention items, unless a preset or setting of the same tag also changed (then the tag is an edit, and its
   running values are listed with it). A value is put in this group by what holds it, never by the tag's name:
   - the status and accumulator members of the built-in TIMER (`ACC`, `EN`, `TT`, `DN`), COUNTER (`ACC`, `CU`,
     `CD`, `DN`, `OV`, `UN`) and CONTROL (`POS`, `EN`, `EU`, `DN`, `EM`, `ER`, `UL`, `IN`, `FD`) structures, and of
     the ST/FBD timer and counter blocks FBD_TIMER (`EnableIn`, `EnableOut`, `ACC`, `EN`, `TT`, `DN`, `Status`,
     `InstructFault`, `PresetInv`) and FBD_COUNTER (`EnableIn`, `EnableOut`, `ACC`, `CU`, `CD`, `DN`, `OV`, `UN`),
     in a tag, a UDT member or an array element, only where the logic that was read runs that exact structure with
     an instruction that updates them (`TON`, `TOF`, `RTO`, `RES` for a timer; `CTU`, `CTD`, `RES` for a counter;
     the file and shift instructions for a control; the block's call or a graphical routine for FBD_TIMER and
     FBD_COUNTER). A timer inside a UDT that no instruction runs is an edit;
   - `EnableIn` and `EnableOut` of an AOI instance, its Output parameters and its required Input parameters (the
     call copies the argument in on every scan), as above;
   - a value the logic that was read writes (a coil, a `MOV` destination, an ST assignment, a bit of a DINT), only
     where the write names the same tag path, member, array index and bit as the changed value. A write to
     `Timers[3].ACC` does not cover `Timers[4].ACC`; `OTE(Word.3)` does not cover bit 5 of `Word`; a write through a
     computed or unknown index (`Rcps[i].Speed`) covers nothing, so the change stays an edit. A whole structure an
     instruction writes (a TON's timer, a PID's block) does not put its other members in the group, so a changed
     preset stays an edit. The status members of a TIMER, COUNTER or CONTROL are in the group only when an
     instruction that runs that structure (`TON`, `TOF`, `RTO`, `RES` for a timer; `CTU`, `CTD`, `RES` for a counter;
     the file and shift instructions for a control) names that exact tag path in the logic that was read;
   - for an AOI instance, its fixed members and the members its own logic writes are in the group only when the
     logic that was read calls that AOI on that exact instance;
   - consumed tags (`TagType="Consumed"`: the producing controller writes them), and the input and output tags of
     a module (the I/O image).

   A value an HMI, another controller or logic that was not read writes cannot be told from an edit: it is
   reported as an edit. A PID block's process value and output, and other members of instruction structures
   not named above, are reported as edits too. The Decorated form of an AOI instance holds its parameters, not its
   local tags: a change only in an instance's local values (common in an export from a running controller) shows
   as data changed, values not compared in detail.

   Where a changed value is used is stated only as far as it was established. "Used by" lists the places in the
   logic that was read (for an AOI default, the AOI's own logic; for any other tag, also through an alias). When no
   use was found, the report says so and names how many places of logic were not read or were excluded, since a use
   there is not ruled out. When the logic that would use it was not read (an AOI whose logic is protected or was not
   read), the report says "Usage not determined" and the value is an attention item.

Values are shown in Markdown as code spans sized to the value, with line breaks and control characters written as
escapes (see *Text from the exports in the Markdown reports*), so a value read from the file cannot add headings,
links or lines to a report.

Safety-rated tag data (a `Class="Safety"` tag, the tags of a program excluded as safety logic, by its class, its
task or its name, the defaults of an excluded safety AOI, a safety module's tags, every tag of a possible
GuardLogix `.L5K`) is never read: only its fingerprint is compared, and a change is listed as a safety-related
change for the safety team, like safety logic. The same holds for every instance of an excluded type: an AOI
excluded by its class or its name, an AOI that is not read (source-protected) whose name looks safety-related, a
UDT whose name looks safety-related, and any UDT or AOI that holds one of these. Their instances' values, member
names and uses are not shown in any output (Markdown, JSON or the page); a change is listed by the tag's name only,
as "changed, excluded".

The definition of such a data type is withheld the same way, in every format and every command (`parse`, `diff`,
`review`, `what-changed`, `changelog-draft`, the page, `deps`, `migrate` and the text view `git-setup` installs).
Its name stays, as an excluded AOI's or program's does; its members' names, types, values and descriptions are never
shown.

What is withheld:

- In a Rockwell export: the UDTs whose instances are excluded (above).
- In other formats: a data type (struct, union, enum, alias) whose name suggests a safety function (an `F_` name in
  Siemens only, as for blocks).
- A data type that names a safety type or block anywhere in its definition: a member's type through `ARRAY .. OF`
  (nested too), `REF_TO`, `POINTER TO` or `REFERENCE TO`, a nested `STRUCT`, what it `EXTENDS`, or the type an
  alias stands for (alias chains followed). A safety type here is `SAFEBOOL` or another `SAFE` type, a PLCopen
  `SF_` block, a Siemens safety instruction, a type or block withheld or excluded in any file read in the same run
  (one TwinCAT `.TcDUT` per type is covered), or a type defined in no file read whose name suggests a safety
  function. Names inside array bounds, string lengths and initial values are not types and are not followed.
- Every definition of a name that is defined more than once in what was read, when any of those definitions is
  withheld or excluded: a name defined twice, once as a safety type, is ambiguous, and ambiguity resolves to
  withheld.
- In folder and file mode too, a file given that carries a not-read note for the file itself counts as part of the
  project not read. The note can cover the whole file (a parse error such as a cut-short `.TcDUT`, a format not
  recognised, a binary project archive) or only part of a file that was otherwise read (text before the first
  block header, for one). The file is named under *Not compared* ("not read by its reader", with the note), and
  a type that names a type nothing read defines is withheld, as below (in `--git` mode the same holds for every
  file read). So an ordinary type that holds a library type (`AXIS_REF`, a vendor struct) defined in no file read
  is then withheld too: its change is listed as "changed (content not compared)" by member place, not member by
  member, and the run still exits 1.
- In `--git` mode (`diff`, `review`, `what-changed`, `changelog-draft`), where only the changed files are compared,
  this is decided on the whole project at each revision: every other PLC file of the tree is read too, for this
  decision only (`--path` narrows what is compared and reported, not what is read for it). So a type that holds a
  safety type of an unchanged file is withheld. Only plain files are read: no link is followed or resolved, no
  submodule entered and no Git LFS content fetched, whether the entry is one of the changed files or not. Every
  tree entry git lists that is not a plain readable file with PLC content counts as part of the tree not read: a
  link (inside or out of the repository), a submodule, an LFS pointer, an entry of any other kind, a file the
  repository does not have (a partial clone), a file that cannot be parsed or that its reader reports as not read,
  and a file over the caps of this read. A changed file that is a link, a submodule or another such entry on
  either side (a link retargeted, a file replaced by a link or back) is compared on neither side: it is listed as
  skipped and named under *Not read*, and the run exits 1. The output names each under *Not compared*, and a type
  that names a type nothing read defines (other than the standard IEC types and function blocks) is withheld.
- The read is bounded: text sources are read for their declarations only (about 1.1 MB/s), each content once for
  both revisions, sizes are checked before anything is read, and a file over 16 MiB, or past 64 MiB or 5000 files
  in all, is not read (and so named, as above). At that rate the caps hold the added time near a minute at worst,
  and memory near that of one 16 MiB file (210 MB measured). Measured on 2026-12-22: on a repository of 368 files
  (295 PLC files on each side) a run took 11.4 to 12.1 s, against 9.7 to 10.9 s before the whole-tree read; on one
  with six unchanged 64 MB ST files, 321 s and 1.31 GB peak, against 298 s and 1.27 GB before (the time is the
  context read of the newer revision, which was there before).

**What is listed.** The type is listed under the safety-related items as "data type". It is compared by a
fingerprint of everything the definition owns, and one fingerprint of each member by its place. Everything it
owns is:

- its whole text: initial values, comments, an SCL `TITLE`, and everything between the end of the definition
  before it (its `END_` keyword, text after it on that line included) and its `TYPE`, blank lines or not (an
  `{attribute}` pragma applies to the next declaration, however far below it is). A comment there has no certain
  owner, so it also counts for the definition before it: a change in it is listed on whichever of the two is
  withheld or excluded. The same holds above an excluded program, function block or function, and above the first
  block of a file;
- or, in an XML export, its whole element.

**When it changes.** Any change in it is listed as a safety-related change and exits 1, for example
`EStop_Data: changed (content not compared): the definition changed; 1 member place(s) differ: Member[1] (2 before,
2 after). Member names, types, values and descriptions are withheld because the data type is excluded as
safety-related`, and `review` asks whether the safety team reviewed it. In a Rockwell export the places count every
`Member` element, hidden ones included; in other formats they count the members as read (`Value[2]` for an
enumeration). A change no member place shows (a start value in a TIA export, a comment line, a pragma) is said as
"no member place differs, so the change is elsewhere in the definition". A type withheld in one version only is
listed as changed, with its definition withheld from both.

**The fingerprints.** They are keyed with a random value made for each run and never printed (`parse --json` and
`deps --json` show them with the run's `run` id). So a printed fingerprint cannot confirm a guessed member name or
definition. Both versions of a comparison are read in one run. Two `parse --json` results saved by different runs
cannot be compared for these types, and `diff` says "changed or not, not known" for each of them, which counts as a
change. The text view `git-setup` installs runs once per version, so it needs a value that stays the same across
runs: for a TwinCAT DUT or a PLCopen `dataType` it fingerprints the whole element exactly, and the element's object
GUID, which the view never prints, is part of it. A PLCopen export without object ids has no such value, so the view
prints no fingerprint for such a type (a guess of a small type could otherwise be confirmed); `diff`, which reads
both versions in one run, says whether it changed.

**Checks still run.** Checks that need the member names run with keys of the run instead of the names. The HMI
binding check resolves or rejects a member of such a tag as for any other tag, and `deps` still takes a withheld
enumeration's values for constants. Where the keys are not available (a saved parse result of another run), the HMI
check says `not_checked`, never `resolved`.

**Not covered:**

- Standard logic that uses a member of such a type in its code (`Stops.Trip_Limit` in a rung or an ST line) still
  shows that code.
- A Siemens fail-safe (F-) data type is recognised by its name only: no F-marking in a TIA export is read.
- A type defined in a file that is not part of the run is judged by its name only.
- When part of the tree is not read, Rungstone says so under *Not compared*, and a type is judged by the
  definitions it could read. A type that names a type defined in what was read is judged by that definition: if
  the safety definition is in what was not read (a link, a file over the caps, a file past the budget) and an
  ordinary definition of the same name was read, the type is not withheld and its members can show.
- In `--git` mode, a link to a folder whose name has an extension (`plc/lib.d`), and PLC content in a file with an
  extension that is not a PLC file's (`defs/io.txt`), are not counted as part of the tree not read: they behave as
  in folder mode, where such a link or file is not read either.

In a possible GuardLogix `.L5K` (a safety controller type, or a safety marking in the file: see the L5K reader in
the skill's Rockwell reference), every program is excluded as safety logic and so are the controller tags: each
program, and the controller tags as one item, is compared by a fingerprint of its text and listed under
*Safety-related content changed* when it differs. As nothing else is read, such a run says **Nothing was analysed**
and exits 3, with the safety changes listed.

`parse --json` leaves tag data out, so a `diff` of two saved parse results cannot
compare it: each side is listed under *Not read* and the comparison exits at least 1 (see Exit codes). Forced values (`ForceData`) are not read: a change there is listed
under *Changed, not read by Rungstone* (below).

### Start values in a Siemens SimaticML export

A TIA Portal SimaticML export writes the start value of each member of a data block, of a block's interface and of
a PLC data type as a `<StartValue>` element. `diff`, `review` and `what-changed` compare them under *Tag data*, one
entry per block or type, member by member:

- every `<StartValue>` at any depth is read: plain members (`DB_Line.FillSetpoint`), members of structures and
  UDT members (`DB_Line.Conveyor.Speed`, `DB_Line.Pump.MinFlow`), array elements (`DB_Line.Steps[1]`,
  `DB_Line.Grid[1,0]`) and the elements of an array of structures (`DB_Line.Stations[2].Enabled`);
- a start value that appears or goes is a change, shown as `(none)` on the side that has none;
- the value is the element's text as written together with its attributes (`120 [ConstantName=LINE_SPEED]`), so
  a change to a start value's constant or `Informative` marking is a change too. A `<StartValue>` that holds
  elements is not read, and their fingerprint is part of the value, so a change there still shows;
- an index whose place in the path is not certain (arrays nested in arrays) is written as it is in the export,
  `(element path 1,2)`, rather than placed on a member;
- what logic reads a start value is not traced, so each one's use is said as not determined, and each changed
  block or type is an attention item in `what-changed` and a question in `review`. Each counts as a change
  (`diff` exits 1);
- start values under a member whose data type is withheld or excluded as safety-related (or whose name suggests a
  safety function), and those of such a PLC data type, are compared by fingerprint only and listed as a
  safety-related change. F-blocks and blocks excluded by name are not read at all.

`parse --json` leaves start values out, as it leaves out Rockwell tag data; in a `diff` of two saved parse results
each side is listed under *Not read* and the comparison exits at least 1 (see Exit codes).

### What the fingerprint folds

A fingerprint is a sha256 of the data exactly as the export writes it: element and attribute names, attribute
values, text and the order of each. It leaves out only what the format defines as carrying no meaning:

- whitespace-only text between elements (the export's indentation; XML element content), and
- in the L5K form of data, whitespace outside quoted strings (L5K separates its values with it).

Text inside a quoted string, in either form, is kept exactly. Comments and processing instructions in the XML are
not part of the data and are left out.

## Parts of a Rockwell export Rungstone does not read

An `.L5X` holds more than the readers above take apart: module configuration (`ConfigData`, `ConfigScript`), a
safety module's `SafetyScript`, connection settings (`RPI` and the rest), a tag's radix, forced values, and
elements a later Logix version adds. So that a change in any of them is never reported as "no differences", `diff`,
`review` and `what-changed` account for every element, attribute and piece of text in the file, as one of:

1. **read** by a named reader (tags, tag data, descriptions, routines, graphical logic, data types, AOIs, tasks),
   which reports its change. A reader may compare a part in a folded form (rung text with runs of spaces folded, a
   description without its surrounding spaces, `Required="False"` read as false, `Radix="NullType"` or a missing
   `Dimensions="0"`), so every read part is also fingerprinted exactly, and when it differs while its reader found
   no change in that routine, tag, AOI, data type or task, it is listed below as "changed, and the reader found no
   difference in what it compares". A part counts as read only as the readers take it: the first of a container
   or description (the readers take `Tags`, `Programs`, `Description` and the like as the first child of that
   name, so a second one is not read), and an attribute by its plain name (a namespaced `x:Name` is not the
   `Name` the readers look up). An element a reader reads that is in one version only (a tag's `Data` form, a
   rung, a member) is listed when that reader reported no change in its routine, tag, AOI, data type or task:
   `Format="L5K"` in one version and `Format="l5k"` in the other is listed, for example;
2. **left out on purpose**, for the reason given here; only these attributes are:

   | Element | Attribute | Why it is left out |
   |---|---|---|
   | `RSLogix5000Content` | `ExportDate` | when the file was exported |
   | `RSLogix5000Content` | `ExportOptions` | which forms the export was asked to write; data written in another form is compared as tag data, and a part left out is seen as gone |
   | `RSLogix5000Content` | `Owner` | the person and company the software is registered to |
   | `RSLogix5000Content` | `TargetLastEdited` | when the project was last edited |
   | `Controller` | `LastModifiedDate` | when the project was last edited |
   | `Controller` | `ProjectCreationDate` | when the project was created |
   | `AddOnInstructionDefinition` | `CreatedDate` | when the AOI was created |
   | `AddOnInstructionDefinition` | `CreatedBy` | who created the AOI |
   | `AddOnInstructionDefinition` | `EditedDate` | when the AOI was last edited |
   | `AddOnInstructionDefinition` | `EditedBy` | who last edited the AOI |

3. **not read**: everything else, including any element or attribute Rungstone does not know. Each is fingerprinted
   (as above), and when one differs between the versions, or is in one version only, it is listed under **Changed,
   not read by Rungstone** with its path in the file (for example
   `Controller/Modules/Module[AI]/Communications/ConfigData`). `diff` and `what-changed` exit 1; `review` asks
   about it; `what-changed` makes a change in a module an attention item. A part that is safety-related (a safety
   module, a part with "safety" in its name, a `Class="Safety"` element) is listed as a safety-related change for
   the safety team. Parts inside excluded safety logic are covered by that exclusion and are not listed again. Under a
   safety-related part, a part no reader knows is named by its place (`Odd`, or `Odd[2]` among several), never by
   its own attributes, and a part with a name is named by its place too. The definition of a UDT excluded as
   safety-related is excluded whole, as an excluded AOI is: it is compared by its own fingerprints, and a change
   is listed once, under the safety-related items, by member place (`Member[1]`), never by member name (see
   [Tag data](#tag-data-in-diff-review-and-what-changed)).

The routine comparison folds runs of spaces inside a rung or line (see *Not compared*); the backstop compares rung
and line text exactly, so a rung that differs only in its spaces is listed here.

The add-on instruction comparison also lists local tags that are in a different order in the definition, and
`review` asks whether the new order was intended. It says nothing about what the order changes.

In an `.L5K` the same applies as far as its structure allows: attributes and statements the L5K reader does not
map (message attributes, which an `.L5K` keeps in the tag statement, a module's configuration, components it does
not read) are kept and compared as parts that are not read.

## Text from the exports in the Markdown reports

Names, comments, descriptions, values, rung and code lines, file paths and the reasons a reader gives are text
from the exports, and a report cannot trust them. Every Markdown report puts each such value in as a code span
or a line of a fenced code block, at the one place it is inserted, through one helper (`shared/py/mdtext.py`,
copied into each skill as `_shared/mdtext.py`). Headings, lists, tables, links and emphasis are written only by
Rungstone's own code.

The rule: the escaped form is one to one. Two different values give different text, and no value gives text
that looks like one of the helper's own marks.

- A backslash is always written as two backslashes, so any other backslash in the shown text starts an escape.
- A character is written as it is only when it can be seen. These are written as escapes (`\n`, `\r`, `\t`,
  `\xHH`, `\uHHHH`, `\UHHHHHHHH`), by rule rather than by a list of characters:
  - Unicode general category C (control, format, surrogate, private use, unassigned) and Z (line, paragraph and
    space separators other than the plain space).
  - Every Default_Ignorable_Code_Point: the characters Unicode says to draw as nothing, such as variation
    selectors, the combining grapheme joiner, the Hangul fillers, tag characters, the soft hyphen and the bidi
    controls.
  - Symbols drawn as an empty cell: the Braille blank (U+2800) and the object replacement character (U+FFFC).
- In a code span, a space at the start or end is written `\x20`. In a code block a tab and the spaces that
  indent a line are kept (code is indented with them), and a space at the end of a line is written `\x20`.
- The helper's marks are never inside a code span or block. "(escaped)" follows a span whose text was escaped.
  After a code block, a line in Rungstone's words names the lines of the block that were escaped or cut. The
  sign, line number or indentation Rungstone puts in front of a line of code is its own text, kept apart from
  the export's text.
- The span's backtick fence is one longer than the longest run of backticks in the value, with a space of padding
  where CommonMark needs it. A code block's fence is longer than any run of backticks in its lines, so a line of
  the export that is itself a fence (of backticks or tildes, of any length) does not end the block.
- In a table cell a `|` in the value is written `\|`, because GitHub splits table rows at a pipe even inside a
  code span; GitHub shows it as `|` again.
- A value longer than 2,000 characters is cut, and the words after it give its full length and the first 12 hex
  digits of its SHA-256: "(cut: first 2000 of 5120 characters shown; SHA-256 ...)". Code lines in a block are
  cut at 4,000 characters, with the same note after the block.
- No value is reworded, merged or left out to make it fit. An absent value is shown as Rungstone's word
  "(none)" and an empty one as "(empty)", outside any span, so neither reads as a value written in the export.
- Rungstone's own sentences that quote export text (review questions, the reasons on the attention list, notes
  on parts not read) are written with Rungstone's words as text and only the values as code, where the report
  has the sentence's parts: the questions and attention items about tag data, parts not read and module
  configuration, and the graph changes. Other sentences, whose parts the report no longer has, are shown whole
  as one code span.

Rungstone's own sentences in the JSON output show the values they quote in the same escaped form, as code spans
(they used to write a line break as `<U+000A>`, which a value could also hold). Other JSON fields carry the text
as read.

This covers the Markdown of `parse`, `check`, `lockin`, `motion`, `diff`, `review`, `what-changed`,
`changelog-draft`, `deps`, `tests`, `simulate`, `migrate` (and its `PORTABILITY.md`), `git-setup`,
`experimental-l5x-rungs`, `experimental-plcopen`, the drawing index of `graphics.py`, and the HMI and operations
reports (`alarm_analysis.py`, `verify_bindings.py`, `retarget.py`, `migrate_tags.py`, `pid_loop.py`).

How it is tested (`tests/test_markdown_sweep.py`):

- Unit tests of the helper. Values that differ only in an escape-looking literal (`a\nb` and a line break, the
  text `<U+000A>`, the text `[escaped] ...`, a trailing `\x20` and a trailing space), and each invisible
  character named above, give different text, in spans, table cells and code blocks. Fence lines of several
  lengths, of backticks and tildes, stay inside their block.
- The sweep. A payload is put around every string the readers return, for every fixture format, and every
  command above is run on it. The payload holds Markdown and HTML markup, backtick runs, fence lines of their
  own, pipes, line breaks, a tab, control, direction, zero-width and blank-looking characters, the helper's own
  marks, automatic links, mentions and emoji shortcodes, with a marker between every two pieces. A small reader
  of CommonMark's and GitHub's rules (`tests/md_structure.py`) finds every place in each report where a renderer
  would read markup. The test fails if the marker is in any of them, or if any line of a report holds a
  character a reader cannot see; that checker's rule is its own, not the helper's. It runs twice: once keeping the
  fields that hold Rungstone's own words for a kind of thing (a format, a language, a kind) as read, so the
  reports take their usual paths, and once changing those too. For the commands that write code or XML drafts,
  and for `check`, `motion`, `lockin` and the HMI and operations reports, the payload also goes into every
  string of the result the report is written from, because their readers refuse such names or cut names out of a
  rung's text.
- Pairs of exports made from the fixtures when the test runs give the changes no fixture pair has: a rung
  comment changed and nothing else, a data type and an Add-On Instruction removed, a module's configuration and a
  safety-named setting changed, and a file a TwinCAT project does not list. Each command is also run once with
  its result filled with the entries no fixture gives (a graph change of every kind, a moved rung, tag data used
  and not determined, a migration item that needs an answer).
- Every place the skills and the command line call the helper is found by reading the source
  (`tests/md_sites.py`). The test fails when the sweep never runs one of them. The test also fails when a
  command's reports show no marker at all.
- The visual page of `what-changed --html` keeps its own HTML escaping. The same payloads are run through it.
  An HTML parser finds none of them in a tag, an attribute name, a link, a style, a class, an id, a script or a
  comment. The page holds no tag name and no comment that the same pair's page without the payload does not
  hold. And none of the payload's markup pieces is in the page's text unescaped, a check that needs no parser,
  so its result does not depend on the parser's version.

What this does not cover:

- Letters that look alike (Latin and Cyrillic, or a letter and the same letter built from a combining mark),
  combining marks on their own (drawn on the character before them), runs of spaces inside a value, and a tab
  against spaces inside a code block are shown as they are. How they look depends on the viewer.
- The sweep reaches what the readers return, the results named above, and the entries the filled runs add. A
  value the code takes out of an export in another way, and puts in a report without the helper, is found only
  if it carries the marker in one of those runs.
- `tests/md_sites.py` sees only calls to the helper. A line that puts export text into a report without the
  helper (a raw `out.append`), in a branch no fixture and no filled run takes, passes both it and the sweep.
- A Markdown viewer that does not follow CommonMark or GitHub's rules can read the same text differently.

## What "no network connections" covers

**In the command's own Python process (enforced).** Every command runs under `rungstone/netguard.py`, which
uses Python's audit hooks. They fire inside the socket module for every connect, send-to, name lookup and bind,
whichever Python library makes the call. While a command runs, each of those is refused and recorded, and the
command exits with code 4, even if the code that tried hid the error. The only socket the command line opens is
the workbench's listening socket; a bind to any address other than 127.0.0.1 or ::1 is refused. Audit hooks do
not see code that calls the operating system directly (for example through `ctypes`); no Rungstone script does.

**In the `git` it starts (enforced by how git is called).** `diff --git`, `review --git` and `git-setup` run
`git`, a separate program the hook cannot see. A repository folder that arrives as a zip, on a USB stick or on
a share carries its own `.git/config`, and every clone carries `.gitattributes`; both can name commands for git
to run. Every git call goes through `skills/rungstone-plc/scripts/git_safe.py` (the plugin uses it too):

- git is found by absolute path on PATH; the current folder is never searched, so a planted `git.exe` there is
  not run.
- git gets an environment built by `git_safe.py`, not the caller's: `PATH`, `GIT_ALLOW_PROTOCOL` empty (git
  refuses every transport, web, remote shell, local file and remote helpers alike; this beats any
  `protocol.*.allow` a config sets), `GIT_NO_LAZY_FETCH=1`, `GIT_TERMINAL_PROMPT=0`, no system or user git
  config (`GIT_CONFIG_NOSYSTEM`, `GIT_CONFIG_GLOBAL` and `HOME` on the null device), and nothing inherited:
  no `GIT_DIR`, `GIT_WORK_TREE`, `GIT_CONFIG_*`, `GIT_ASKPASS` or similar from your shell. On Windows only
  `SYSTEMROOT` (the system folder git.exe needs to start) is passed through, when it is set.
- From your global git config (`~/.gitconfig`, `~/.config/git/config`), only the `safe.directory` entries are
  read, and passed to git as `-c safe.directory=...`. git refuses a repository another user owns (a share,
  another drive, another account's folder) unless it is listed there; when it refuses, Rungstone says so and
  how to list it (`git config --global --add safe.directory <path>`). Nothing else in that file is used.
- `-c` overrides that win over the repository's config for the same keys: `core.fsmonitor=false`,
  `core.hooksPath` set to the null device, `diff.external` and `core.pager` emptied, `protocol.allow=never` and
  `protocol.<name>.allow=never` for each of git's built-in transports (a config's own
  `protocol.ext.allow=always` would otherwise beat the plain `protocol.allow`), a second lock behind the empty
  `GIT_ALLOW_PROTOCOL`. `--no-pager` is always given.
- Only git commands that run no filter or driver are used (`rev-parse`, `ls-tree`, `ls-files`, `cat-file blob`,
  `config`, and `diff --name-status --no-ext-diff --no-textconv` between two commits). Working-tree files are
  read as plain files by Python and compared with the revision by object id, never through git, so clean and
  smudge filters, textconv and diff drivers, external diffs and fsmonitor commands never run. As with
  `git diff -M`, a staged new file that is at least half the same as a removed one is a rename, and a change of
  the executable bit alone is a change (unless `core.fileMode` is false); a file that differs only in CRLF line
  endings counts as unchanged. Files over 128 MiB, in the working tree or in a revision (git reports the size
  first), are listed as skipped, not read. Your global excludes file is not read, so untracked files it would
  hide are listed.
- Before any other git command, the repository's own config files are read with git's own parser (`git config
  --file`, includes off). A repository is refused (exit 3) when that config includes other config files
  (`include`, `includeIf`, also written on one line with another section), sets `core.worktree` (except a
  submodule's, which names the submodule's own folder; any other is refused as such), or makes it a
  partial clone (`extensions.partialClone`, a promisor remote), when its object store borrows from another
  (`objects/info/alternates`), or when its `.git` or `commondir` file names a network path.
- A partial clone is refused on every git version, so no read can start a lazy fetch. Behind that, the empty
  `GIT_ALLOW_PROTOCOL` and the per-transport overrides each stop a fetch on their own (tested separately, on a
  simulated git older than 2.44), and `GIT_NO_LAZY_FETCH` and `--no-lazy-fetch` (git 2.44 or later) turn lazy
  fetching off.

The command line's guard also sets `GIT_ALLOW_PROTOCOL` to an empty list in its own process; the plugin's
scripts do not depend on it.

**Not covered.**

- Files you name on a network share (a mapped drive, a UNC path, an NFS or SMB mount): reading them is network
  traffic you chose, done by the operating system.
- Other software on the machine, and changes you make to this code.

## How the claim is tested

`tests/test_cli.py` and `tests/test_git_safe.py` back it:

- `NetworkTests.test_every_command_with_an_independent_audit_hook` runs every command, `diff --git` and
  `review --git` on a repository that plants commands for each git hook point, and the workbench (a static
  page, and the live server answering a request), in a fresh Python process with its own audit hook (not the
  command line's guard). Socket events from the commands' own code must be none; the live workbench may only
  bind and accept on 127.0.0.1. The planted git commands would write a marker file and connect to a listener the
  test runs: no marker may appear and the listener must see no connection.
- `test_git_safe.HostileRepoTests` repeats that for the scripts and the command line in both modes (two
  revisions, and a revision against the working tree), with fsmonitor, clean, smudge and process filters,
  textconv and diff drivers, an external diff, pagers and hooks in the repository's config, filters in the
  user's own git config, and `GIT_*` variables in the caller's environment that would redirect git or name
  commands.
- `test_git_safe.LazyFetchTests` builds a partial clone whose promisor remote is an `ext::` command allowed by
  the repository's own `protocol.ext.allow=always`, with a blob missing. Plain git runs the command (the
  control). The scripts, run directly without the command line, refuse the repository; and on a simulated git
  older than 2.44, the environment alone and the `-c` overrides alone each stop the fetch.
- `test_git_safe.RefusedRepoTests` checks the refusals (includes, also on one line with another section,
  `core.worktree`, partial clones, alternates, a network gitdir); `WorkingTreeModeTests` checks renames with
  edits, mode-only changes, CRLF-only changes and the size cap; `GitBinaryTests` checks the overrides and the
  built environment on every call, the `--no-lazy-fetch` fallback, that git cannot use a transport, and that a
  planted `git` in the current folder is not run.
- `test_guard_refuses_connections_lookups_and_wide_binds` checks that the guard refuses a connection, a name
  lookup, a URL fetch and a bind to 0.0.0.0, and allows the loopback bind;
  `test_a_command_that_connects_exits_4` checks that a command that tries to connect, even one that hides the
  error, exits 4.
- `WorkbenchTests.test_serves_on_loopback_only` starts the workbench with `python3 -m rungstone` and checks that
  it listens on 127.0.0.1.
