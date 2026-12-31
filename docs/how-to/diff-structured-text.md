# How do I diff Structured Text between two versions of a PLC program?

## Answer

Give Rungstone the older and the newer file or folder: `.st` or `.scl` source, TwinCAT `.TcPOU` files, or a PLCopen
XML export from CODESYS. It lists the changed lines and declarations of each program unit without the GUIDs and layout
data around them, and which other logic reads the variables the changed lines write.

In Claude Code:

```
/plugin marketplace add arunvenkatadri/rungstone
/plugin install rungstone@rungstone
/rungstone:diff before.st after.st
```

In a terminal, for Codex; then ask Codex "Use Rungstone to diff before.st and after.st":

```
codex plugin marketplace add arunvenkatadri/rungstone
codex plugin add rungstone@rungstone
```

With either assistant, the AI provider processes the files the assistant reads.

Without an AI model, get a copy of the repository and run the command line from its top folder (Python 3.9 or later,
nothing else to add): `python3 -m rungstone diff before.st after.st`.

```
git clone https://github.com/arunvenkatadri/rungstone
cd rungstone
```

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The two files are versions of one TwinCAT function block written for
Rungstone.

```sh
python3 -m rungstone diff fixtures/plc/twincat_diff/v1/FB_Conveyor.TcPOU fixtures/plc/twincat_diff/v2/FB_Conveyor.TcPOU
```

Output (exit code 1: there are changes; 0 means no differences in what Rungstone reads and compares; the "Not
compared" list is trimmed):

````text
# Changes: `FB_Conveyor.TcPOU` -> `FB_Conveyor.TcPOU`

1 routine(s) changed (2 rung/line changes), 0 added, 0 removed; 0 tag(s) added, 0 removed, 0 changed; 0 data type change(s); 1 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s); 0 AOI definition change(s).

## What the changes reach

| Tag written by changed logic | Changed in | Also read by |
|---|---|---|
| `bHorn` | `FB_Conveyor line 9,10` | nothing else |
| `bMotorRun` | `FB_Conveyor line 9,10` | `FB_Conveyor line 2` |
| `tJam` | `FB_Conveyor line 2` | `FB_Conveyor line 3 (.q)` |

## Logic changes

### `FB_Conveyor`
- Declaration `bHorn`: (none) -> `VAR_OUTPUT BOOL`

**Changed line 2** (writes: `tJam`)
```diff
- 2: tJam(IN := bMotorRun AND bJamSensor, PT := T#3S);
+ 2: tJam(IN := bMotorRun AND bJamSensor, PT := T#5S);
```
- line 2: `T#3S` -> `T#5S`

**Changed line 9-10** (writes: `bHorn`, `bMotorRun`)
```diff
- 9: bMotorRun := bRunCmd AND NOT bJam AND NOT bDownstreamFull;
+ 9: bMotorRun := bRunCmd AND NOT bJam;
+ 10: bHorn := bJam;
```

## Declarations

Line-level changes in POU, GVL, DUT and TYPE declarations, initial values, member order and comments included.

### `POU` `FB_Conveyor`
```diff
+ 10: 	bHorn : BOOL; // Jam horn
```

[... 10 lines trimmed ...]
````

`review` with the same two files lists questions about the change.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:diff fixtures/plc/twincat_diff/v1/FB_Conveyor.TcPOU fixtures/plc/twincat_diff/v2/FB_Conveyor.TcPOU
```

In Codex, ask in plain words, for example "Use Rungstone to diff the two versions of FB_Conveyor.TcPOU".

## What Rungstone does not read or do here

- CODESYS `.project` files are binary and cannot be read: export the project as PLCopen XML first.
- Lines are compared with runs of spaces and tabs folded to one, so a change of spacing alone is not shown.
- A text body that Rungstone's Structured Text reader cannot read, such as Instruction List, is listed as not read and
  never compared as something else.
- Safety-rated logic Rungstone detects is left out and named in the report; detection can miss a block.
- A diff says what changed, not whether the change is right. See the README's [Limits](../../README.md#limits).

## Next

[How do I make git diff readable for TwinCAT or PLCopen files?](make-git-diff-readable-for-twincat-or-plcopen.md)
