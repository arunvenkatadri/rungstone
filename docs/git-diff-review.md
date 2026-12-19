# Git diff and review for CODESYS and TwinCAT projects

Rungstone's PLC skill can show what changed in a PLC project between two files, two project folders or two
git revisions, and help an engineer review that change the way a software team reviews code. Rungstone's scripts
run on your machine on the files you give it and make no network calls (what the assistant reads is still
sent to your model provider; see the README's "Where your data goes"), and nothing is written to the repository unless you agree to the textconv
setup below.

## What is compared

| Object | TwinCAT | CODESYS (PLCopen XML export) |
|---|---|---|
| POUs: programs, function blocks, functions, methods, actions, properties | `.TcPOU` | `<pou>` |
| ST code, line by line | yes | yes |
| Declarations, initial values and comments included | yes | yes |
| Global variables (name, type, address, RETAIN/PERSISTENT/CONSTANT) | `.TcGVL` | `<globalVars>` |
| Data types: members and their types, enum values, attribute pragmas | `.TcDUT` | `<dataType>` |
| Interfaces: each method's parameters and return type, each property's type and accessors (Get, Set) | `.TcIO` | not compared (held in vendor data Rungstone does not read; listed under Not compared) |
| Tasks: cycle time, priority, called POUs | `.TcTTO` and the `.tsproj` real-time tasks | `<task>` |
| Which files are part of the project, and libraries with their versions | `.plcproj` (folder mode reads only the files it lists; files in the folder it does not list are reported) | not in a PLCopen export |
| I/O mapping: which PLC variable is linked to which device channel | `.tsproj` / `.xti` | AT addresses only (the device tree is not in a PLCopen export) |
| Safety-related POUs | never compared; a fingerprint shows whether they changed | same |
| Graphical implementations (LD, FBD, IL, SFC, CFC) | native TwinCAT graphical bodies are not read (SFC step actions and transitions kept as their own objects are read when written in ST): a digest of the graphical content shows that it changed, and the review asks for a comparison in the vendor tool (export them as PLCopen XML to get a graph diff) | exact graph diff: elements, parameters, steps, transitions and wires added, removed or changed, with side-by-side SVG redrawings (`--svg-dir`) and review questions per change |

IEC ST, SCL and CODESYS `.EXP` source files get the same Declarations comparison: every type a `TYPE` block
declares (a block may declare several) and each block's declaration part, line by line, so initial values,
member order and enum base types or defaults that changed show up. A block's declaration part is its header
line, the lines between it and the first `VAR` section or `BEGIN` (SCL attributes such as
`{ S7_Optimized_Access := 'TRUE' }`, `TITLE`, `VERSION`, `AUTHOR`, attribute pragmas) and its `VAR` sections;
a data block's start values after `BEGIN` are compared with it.
A declaration that never reaches its `;` (or leaves a bracket open) is read by name and type only; the parse
warnings say so, and diff and review list it under Not compared for the version it is in.

GUIDs, line-id tables and timestamps are ignored: they change on every save and mean nothing.

## Diff

`/rungstone:diff <old> <new>` with two files or two project folders, or `/rungstone:diff git <rev> [<rev>]`
for git revisions (one revision compares it with the working tree; add a folder to look only there). The
script behind it is `skills/rungstone-plc/scripts/diff_exports.py`; with `--git` it uses `git ls-tree`,
`git ls-files`, `git cat-file blob` and, between two commits, `git diff --name-status` only, reads working-tree
files as plain files, copies the files it needs to a temporary folder outside the repository and removes them
afterwards. Every git call goes through `git_safe.py`: no command the repository configures (fsmonitor,
filters, diff drivers, external diff, pager, hooks) runs, git gets an environment built by the script (no
inherited git settings, no user or system git config, every transport refused), and a repository that is a
partial clone, whose config includes other files or sets `core.worktree`, or that borrows objects from
elsewhere is refused. A submodule is read on its own (`--repo` set to its folder); a superproject's diff
skips submodule entries. See
[no-ai-mode.md](no-ai-mode.md#what-no-network-connections-covers).

The result is a Markdown report and a JSON file (`.rungstone/diff.json`) with: POUs added, removed and changed
(with the tags each change reads and writes), declarations, tags and global variables, data types, tasks, I/O
mapping links, the physical and function block outputs the changed logic writes, and "what the changes
reach": other places that read the tags the changed logic writes.

## Readable `git diff`

git can run a "textconv" filter on chosen files before it diffs them. `/rungstone:git-diff` (script
`git_setup.py`) sets that up for one repository:

```
.gitattributes                 *.TcPOU diff=rungstone   (and .TcGVL .TcDUT .TcTTO .TcIO .tsproj .xti .plcproj)
.git/config (this repo only)   [diff "rungstone"] textconv = '<python>' '<path>/plc_text.py'
```

It prints these changes first and makes them only with `--write`. Patterns for CODESYS PLCopen exports are
added by name (for example `--pattern "plc/*.xml"`), because a bare `*.xml` would catch unrelated files.
`--check` reports whether the repository is ready. `--remove` shows what it would undo, and `--remove --write`
undoes it: the lines in `.gitattributes` (the file itself if it is left empty and git does not track it) and the
config section. The command is written with forward slashes and single quotes, because git runs it through a
POSIX shell, also on Windows; text views are not cached, so an updated `plc_text.py` takes effect at once.

The filter changes only what diffs display. The files in the repository stay as they are, and
`git diff --no-textconv` shows the raw XML. Each person sets it up in their own clone (git config is not
shared through the repository), and runs it again after Rungstone is updated, since the setting names the
script's path. In working-tree mode (`git <rev>` with no second revision), new files that git does not
track yet are included. Pull request pages on hosted git services do not run textconv filters; use
`/rungstone:diff` with the two branches for those.

Example, a jam-timer and permissive change in a TwinCAT function block:

```diff
 ---- implementation (ST) ----
-tJam(IN := bMotorRun AND bJamSensor, PT := T#3S);
+tJam(IN := bMotorRun AND bJamSensor, PT := T#5S);
...
-bMotorRun := bRunCmd AND NOT bJam AND NOT bDownstreamFull;
+bMotorRun := bRunCmd AND NOT bJam;
```

## Review

`/rungstone:review` (script `review_change.py`) reads the diff and asks the questions a reviewer would usually
ask, for example:

- **Q2** (FB_Conveyor line 9-10): `bDownstreamFull` no longer appears in the logic that writes `bMotorRun`.
  Was removing it as a condition intended, and what now stops `bMotorRun` when that condition is not met?
- **Q8** (GVL_IO.bStartButton): `GVL_IO.bStartButton` is now linked to .../Channel 3/Input (was
  .../Channel 1/Input). Has the field wiring, and the drawings, changed to match?

Questions are grouped as safety-related items and signals, conditions that no longer gate something, what
drives outputs, I/O mapping and addresses, timers and time values, tasks and cycle times, types, sizes and
retained data, and removed items something may still use. They are questions, not findings: the review never
says a change is right, and the engineer who owns the change decides. Safety-related items go to the safety
team.

The rules are simple and textual: they see the files you give them, not HMI or comms writes, indirect
addressing or how the machine behaves. Use the Verify workflow (simulated, not hardware-tested) and the site's
own test procedure for behaviour.
