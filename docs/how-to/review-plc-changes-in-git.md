# How do I review PLC changes in git?

## Answer

Keep the text exports of the PLC project in a git repository, and give Rungstone two revisions: `diff --git`
lists what changed between them and `review --git` lists the questions an engineer should answer about it. Git
is only read: nothing is checked out, and the working tree, the index and the repository are left as they are.

## Command line (no AI model)

Run from the top folder of the repository. The example compares two commits of Rungstone's own repository,
`14eca2f~1` and `14eca2f`, looking only under `fixtures/plc` (that commit reworded two tag descriptions,
two declaration comments and an I/O module comment, and changed three CSV files of a simulation).

```sh
python3 -m rungstone diff --git 14eca2f~1 14eca2f --path fixtures/plc
```

Output (exit code 1: there are changes; 0 means no differences in what Rungstone reads and compares; the
"Not read" and "Not compared" lists are trimmed; the CSV files are named there, as Rungstone does not read them):

````text
# Changes: `14eca2f~1` -> `14eca2f`

**Not everything was analysed.** 6 file(s) or object(s) were not read (listed under Not read); nothing in this report covers them.

0 routine(s) changed (0 rung/line changes), 0 added, 0 removed; 0 tag(s) added, 0 removed, 2 changed; 0 data type change(s); 2 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s); 0 AOI definition change(s).

Parts of the export Rungstone does not read: 1 changed, listed under Changed, not read by Rungstone.

Files compared: changed `fixtures/plc/estop/Conveyor_Cell.L5X`; changed `fixtures/plc/timers_hmi/Fill_Station.L5X`; changed `fixtures/plc/timers_hmi/sim/Fill_Station.st`; changed `fixtures/plc/two_tank/sim/FB_TwoTank.scl`

**Safety logic is not compared.** `MainProgram/R20_EStop_Chain`: unchanged (content not compared); `SafetyProgram`: unchanged (content not compared). If it may have changed, the safety team reviews it.

## Tags and global variables

| Change | Tag | Scope | Detail |
|---|---|---|---|
| changed | `Conv_Stop` | `controller` | `description`: `Conveyor stop PB (NC)` -> `Conveyor stop PB, normally closed` |
| changed | `Stop_PB` | `controller` | `description`: `Stop pushbutton, wired NC` -> `Stop pushbutton, wired normally closed` |

## Changed, not read by Rungstone (1 part(s))

These parts of the export differ between the two versions, and Rungstone does not read them (or reads them without finding the difference), so what changed in them is not shown here. Open both versions in the vendor tool to see the change. Each path is the part's place in the file.

- `Fill_Station.L5X`: `Controller/Modules/Module[DI_Card]/Communications/Connections/Connection[InputData]/InputTag/Comments` (`element`): `changed`; module configuration or connection

## Declarations

Line-level changes in POU, GVL, DUT and TYPE declarations, initial values, member order and comments included.

### `POU` `FB_TwoTank`
```diff
- 8:       Stop_PB : Bool;       // was I:1/15 stop pushbutton (NC: TRUE = not pressed)
+ 8:       Stop_PB : Bool;       // was I:1/15 stop pushbutton, normally closed: TRUE = not pressed
```

### `POU` `Fill_Station`
```diff
- 4:     Stop_PB AT %IX0.1 : BOOL;      (* was Stop_PB, NC *)
+ 4:     Stop_PB AT %IX0.1 : BOOL;      (* was Stop_PB, normally closed *)
```
[... 19 lines trimmed ...]
````

```sh
python3 -m rungstone review --git 14eca2f~1 14eca2f --path fixtures/plc
```

Output (exit code 1: there is a question, about the module comment Rungstone does not read; trimmed):

````text
# Review questions: `14eca2f~1` -> `14eca2f`

**Not everything was analysed.** 6 file(s) or object(s) were not read (listed under Not read); nothing in this report covers them.

Rungstone read this change and lists what an engineer would usually ask about it. These are questions, not findings: nothing here says the change is right or wrong. The engineer who owns the change answers them and decides.

## The change

- 2 tag(s) changed
- 2 declaration(s) changed

## Not read: changes in these are not shown

These were not read, so nothing below covers them:

- **`fixtures/plc/timers_hmi/sim/mapping.csv` (old)**: `taken as a table no reader recognises, which Rungstone does not read; compare it in another tool (changed between the revisions).`
- **`fixtures/plc/two_tank/sim/mapping.csv` (old)**: `taken as an I/O list in a form no reader takes, which Rungstone does not read; compare it in another tool (changed between the revisions).`
- **`fixtures/plc/two_tank/sim/mapping_scaled.csv` (old)**: `taken as an I/O list in a form no reader takes, which Rungstone does not read; compare it in another tool (changed between the revisions).`
- **`fixtures/plc/timers_hmi/sim/mapping.csv` (new)**: `taken as a table no reader recognises, which Rungstone does not read; compare it in another tool (changed between the revisions).`
- **`fixtures/plc/two_tank/sim/mapping.csv` (new)**: `taken as an I/O list in a form no reader takes, which Rungstone does not read; compare it in another tool (changed between the revisions).`
- **`fixtures/plc/two_tank/sim/mapping_scaled.csv` (new)**: `taken as an I/O list in a form no reader takes, which Rungstone does not read; compare it in another tool (changed between the revisions).`

## Parts of the export Rungstone does not read

**Q1** (`Fill_Station.L5X: Controller/Modules/Module[DI_Card]`): 1 part(s) of `Controller/Modules/Module[DI_Card]` that Rungstone does not read changed: `Controller/Modules/Module[DI_Card]/Communications/Connections/Connection[InputData]/InputTag/Comments` (`changed`). What changed in them, and was it on purpose? Compare them in the vendor tool.

## Not looked at
[... 18 lines trimmed ...]
````

For your own project, the same commands take any two commits, tags or branches (`--git main feature`), or one
revision to compare with the working tree (`--git HEAD`); `--path` limits them to the folder that holds the
exports, and `--repo` points at a repository other than the current folder.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:review git 14eca2f~1 14eca2f fixtures/plc
```

`/rungstone:diff git <rev> [<rev>] [folder]` gives the diff. Codex plugins have no slash commands: ask in plain
words, for example "Use Rungstone to review the PLC changes between 14eca2f~1 and 14eca2f under fixtures/plc".

## What Rungstone does not read or do here

- It reads only what is committed (or, with one revision, the files in the folder); binary projects (`.ACD`,
  `.ap*`, `.project`) in the repository are listed as not read.
- A changed `.txt` or `.csv` file that holds ladder text or an I/O list is listed as not compared, and the exit code is
  then at least 1: give its two versions as files, or leave it out with `--exclude`. One that is a document, like a
  README, never changes the exit code. The rule is in [no-ai-mode.md](../no-ai-mode.md#which-files-count).
- A repository that is a partial clone, whose config includes other files or sets `core.worktree`, or that
  borrows objects from elsewhere is refused. Git runs with every network transport refused and no command the
  repository configures. See [no-ai-mode.md](../no-ai-mode.md#what-no-network-connections-covers).
- No differences means none in what Rungstone reads and compares. Rockwell tag data is compared (value by
  value, or by a fingerprint where it is not taken apart); the start values of data blocks in a SimaticML
  export are not, so a change only there gives no difference and exit code 0. See the README's
  [Limits](../../README.md#limits) and [Tag data in diff, review and what-changed](../no-ai-mode.md#tag-data-in-diff-review-and-what-changed).
- No questions does not mean the change is right: the rules are textual and see only the files given. Safety
  logic is excluded. See [git-diff-review.md](../git-diff-review.md) and
  [exports-in-git.md](../exports-in-git.md).

## Next

[How do I make git diff readable for TwinCAT or PLCopen files?](make-git-diff-readable-for-twincat-or-plcopen.md)
