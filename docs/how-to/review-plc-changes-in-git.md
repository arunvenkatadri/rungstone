# How do I review PLC changes in git?

## Answer

Keep the text exports of the PLC project in a git repository, and give Rungstone two revisions: `diff --git`
lists what changed between them and `review --git` lists the questions an engineer should answer about it. Git
is only read: nothing is checked out, and the working tree, the index and the repository are left as they are.

## Command line (no AI model)

Run from the top folder of the repository. The example compares two commits of Rungstone's own repository,
`14eca2f~1` and `14eca2f`, looking only under `fixtures/plc` (that commit reworded two tag descriptions and
two declaration comments).

```sh
python3 -m rungstone diff --git 14eca2f~1 14eca2f --path fixtures/plc
```

Output (exit code 1: there are changes; 0 means no differences in what Rungstone reads, and values
held outside declarations, such as L5X tag data, are not compared; the "Not compared" list is trimmed):

````text
# Changes: 14eca2f~1 -> 14eca2f

0 routine(s) changed (0 rung/line changes), 0 added, 0 removed; 0 tag(s) added, 0 removed, 2 changed; 0 data type change(s); 2 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s); 0 AOI definition change(s).

Files compared: changed fixtures/plc/estop/Conveyor_Cell.L5X; changed fixtures/plc/timers_hmi/Fill_Station.L5X; changed fixtures/plc/timers_hmi/sim/Fill_Station.st; changed fixtures/plc/two_tank/sim/FB_TwoTank.scl

**Safety logic is not compared.** MainProgram/R20_EStop_Chain: unchanged (content not compared); SafetyProgram: unchanged (content not compared). If it may have changed, the safety team reviews it.

## Tags and global variables

| Change | Tag | Scope | Detail |
|---|---|---|---|
| changed | Conv_Stop | controller | description: Conveyor stop PB (NC) -> Conveyor stop PB, normally closed |
| changed | Stop_PB | controller | description: Stop pushbutton, wired NC -> Stop pushbutton, wired normally closed |

## Declarations

Line-level changes in POU, GVL, DUT and TYPE declarations, initial values, member order and comments included.

### POU FB_TwoTank
```diff
- 8:       Stop_PB : Bool;       // was I:1/15 stop pushbutton (NC: TRUE = not pressed)
+ 8:       Stop_PB : Bool;       // was I:1/15 stop pushbutton, normally closed: TRUE = not pressed
```

### POU Fill_Station
```diff
- 4:     Stop_PB AT %IX0.1 : BOOL;      (* was Stop_PB, NC *)
+ 4:     Stop_PB AT %IX0.1 : BOOL;      (* was Stop_PB, normally closed *)
```

[... 10 lines trimmed ...]
````

```sh
python3 -m rungstone review --git 14eca2f~1 14eca2f --path fixtures/plc
```

Output (exit code 0: no questions came up from the rules; trimmed):

````text
# Review questions: 14eca2f~1 -> 14eca2f

Rungstone read this change and lists what an engineer would usually ask about it. These are questions, not findings: nothing here says the change is right or wrong. The engineer who owns the change answers them and decides.

## The change

- 2 tag(s) changed
- 2 declaration(s) changed

No questions came up from the rules Rungstone applies. That says nothing about whether the change does what it should; read the diff.

## Not looked at
[... 10 lines trimmed ...]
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
- A repository that is a partial clone, whose config includes other files or sets `core.worktree`, or that
  borrows objects from elsewhere is refused. Git runs with every network transport refused and no command the
  repository configures. See [no-ai-mode.md](../no-ai-mode.md#what-no-network-connections-covers).
- No differences means none in what Rungstone reads: tag values held outside declarations (L5X tag data,
  including ladder timer presets, and DB start values in a SimaticML export) are not compared, so a change
  there gives exit code 0. See the README's [Limits](../../README.md#limits).
- No questions does not mean the change is right: the rules are textual and see only the files given. Safety
  logic is excluded. See [git-diff-review.md](../git-diff-review.md) and
  [exports-in-git.md](../exports-in-git.md).

## Next

[How do I make git diff readable for TwinCAT or PLCopen files?](make-git-diff-readable-for-twincat-or-plcopen.md)
