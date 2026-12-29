# How do I see what changed between two versions of a PLC program?

## Answer

Give Rungstone the two versions as files or as project folders (here, two copies of a TwinCAT 3 project), and
`diff` lists the changed code, declarations, data types, tasks and I/O mapping links. `review` then turns the
same change into questions for the engineer who owns it.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The two folders are fixtures written for Rungstone.

```sh
python3 -m rungstone diff fixtures/plc/twincat_diff/v1 fixtures/plc/twincat_diff/v2
```

Output (exit code 1: there are changes; 0 means no differences in what Rungstone reads and compares; the "Not
compared" list at the end is trimmed here):

````text
# Changes: `v1` -> `v2`

2 routine(s) changed (4 rung/line changes), 1 added, 0 removed; 1 tag(s) added, 0 removed, 1 changed; 1 data type change(s); 5 declaration(s) changed; 2 task change(s); 2 I/O mapping change(s); 0 AOI definition change(s).

## Safety-related content changed (excluded: not read, not compared)

Rungstone does not read safety logic; it compares the files' bytes only, to say that they changed. The safety team reviews these changes in the vendor's safety tools.

- `FB_EStopMonitor`: changed (content not compared)

**Safety logic is not compared.** `FB_EStopMonitor`: changed (content not compared). If it may have changed, the safety team reviews it.

## What the changes reach

| Tag written by changed logic | Changed in | Also read by |
|---|---|---|
| `bGreen` | `FB_StackLight` | nothing else |
| `bHorn` | `FB_Conveyor line 9,10` | `MAIN line 5 (as fbConveyor.bHorn)`; `MAIN line 9 (as fbConveyor.bHorn)` |
| `bMotorRun` | `FB_Conveyor line 9,10` | `FB_Conveyor line 2`; `MAIN line 10 (as fbConveyor.bMotorRun)`; `MAIN line 4 (as fbConveyor.bMotorRun)`; `MAIN line 6 (as fbConveyor.bMotorRun)`; `MAIN line 7 (as fbConveyor.bMotorRun)` |
| `bRed` | `FB_StackLight` | nothing else |
| `fbLight` | `MAIN line 5,6` | nothing else |
| `GVL_IO.bHorn` | `MAIN line 5,6` | nothing else |
| `stStatus.bHornOn` | `MAIN line 9` | nothing else |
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

### `MAIN`
- Declaration `fbLight`: (none) -> `VAR FB_StackLight`

**Added line 5-6** (writes: `GVL_IO.bHorn`, `fbLight`)
```diff
+ 5: GVL_IO.bHorn := fbConveyor.bHorn;
+ 6: fbLight(bRunning := fbConveyor.bMotorRun, bFault := fbConveyor.bJam);
```

**Added line 9** (writes: `stStatus.bHornOn`)
```diff
+ 9: stStatus.bHornOn := fbConveyor.bHorn;
```

## Added routines / POUs

- `FB_StackLight` (`function_block`, 2 items): writes `bGreen`, `bRed`

## Tags and global variables

| Change | Tag | Scope | Detail |
|---|---|---|---|
| added | `bHorn` | `global:GVL_IO` | `BOOL` AT `%Q*` |
| changed | `nPartCount` | `global:GVL_IO` | `data_type`: `INT` -> `DINT` |

## Data types

- `ST_ConveyorStatus`: `bHornOn` (none) -> `BOOL`; `nParts` `INT` -> `DINT`

## Tasks

- `PlcTask (PLC task object)`: `interval` `10 ms` -> `5 ms`
- `PlcTask (real-time task)`: `interval` `10 ms` -> `5 ms`

## I/O mapping

| Change | PLC variable | Device channel |
|---|---|---|
| linked | `GVL_IO.bHorn` | `Device 1 (EtherCAT)/Term 1 (EK1100)/Term 3 (EL2008)/Channel 2/Output` |
| moved | `GVL_IO.bStartButton` | `Device 1 (EtherCAT)/Term 1 (EK1100)/Term 2 (EL1008)/Channel 1/Input` -> `Device 1 (EtherCAT)/Term 1 (EK1100)/Term 2 (EL1008)/Channel 3/Input` |

## Declarations

Line-level changes in POU, GVL, DUT and TYPE declarations, initial values, member order and comments included.

### `DUT` `ST_ConveyorStatus`
```diff
- 5: 	nParts : INT;
+ 5: 	bHornOn : BOOL;
+ 6: 	nParts : DINT;
```

### `GVL` `GVL_IO`
```diff
- 9: 	nPartCount : INT; // Parts conveyed this shift
+ 9: 	bHorn AT %Q* : BOOL; // Jam horn
+ 10: 	nPartCount : DINT; // Parts conveyed this shift
```

### `GVL` `GVL_Param`
```diff
- 3: 	tJamClear : TIME := T#5S; // Time the eye must be clear before a restart
+ 3: 	tJamClear : TIME := T#8S; // Time the eye must be clear before a restart
```

### `POU` `FB_Conveyor`
```diff
+ 10: 	bHorn : BOOL; // Jam horn
```

### `POU` `MAIN`
```diff
+ 4: 	fbLight : FB_StackLight;
```

[... 10 lines trimmed ...]
````

The questions about the same change:

```sh
python3 -m rungstone review fixtures/plc/twincat_diff/v1 fixtures/plc/twincat_diff/v2
```

Output (exit code 1: there are questions; trimmed):

````text
# Review questions: `fixtures/plc/twincat_diff/v1` -> `fixtures/plc/twincat_diff/v2`

Rungstone read this change and lists what an engineer would usually ask about it. These are questions, not findings: nothing here says the change is right or wrong. The engineer who owns the change answers them and decides.

## The change

- `FB_Conveyor`: 2 change(s) and its declarations
- `MAIN`: 2 change(s) and its declarations
- `FB_StackLight` added
- 2 tag(s) changed
- 1 data type change(s)
- 5 declaration(s) changed
- 2 task change(s)
- 2 I/O mapping change(s)
- safety-related content changed: `FB_EStopMonitor` changed (content not compared) (not read; its bytes differ)

## Safety-related items and signals

**Q1** (`FB_EStopMonitor`): ``Safety-related `FB_EStopMonitor` changed in this commit (its fingerprint differs; Rungstone does not read its content). Has the safety team reviewed the change in the vendor tool?``

## Conditions that no longer gate something

**Q2** (`FB_Conveyor line 9-10`): `` `bDownstreamFull` no longer appears in the logic that writes `bMotorRun`. Was removing it as a condition intended, and what now stops `bMotorRun` when that condition is not met? ``
```diff
- bMotorRun := bRunCmd AND NOT bJam AND NOT bDownstreamFull;
+ bMotorRun := bRunCmd AND NOT bJam;
+ bHorn := bJam;
```

## What drives outputs

**Q3** (`FB_StackLight`): ``New `FB_StackLight` writes `bGreen`, `bRed`. Does anything else already write those, and which task calls it?``

**Q4** (`FB_Conveyor line 9-10`): ``Function block output `bHorn` is now written here. What should it do in every mode (auto, manual, fault, restart), and does anything else write it too?``
```diff
- bMotorRun := bRunCmd AND NOT bJam AND NOT bDownstreamFull;
+ bMotorRun := bRunCmd AND NOT bJam;
+ bHorn := bJam;
```

[... 58 lines trimmed ...]
````

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:diff fixtures/plc/twincat_diff/v1 fixtures/plc/twincat_diff/v2
```

`/rungstone:review` takes the same two folders. Codex plugins have no slash commands: ask in plain words, for
example "Use Rungstone to show what changed between twincat_diff/v1 and twincat_diff/v2".

## What Rungstone does not read or do here

- Native TwinCAT graphical bodies (LD, FBD, IL, CFC, UML, SFC charts) are not read: the diff says only that
  they changed. Export those POUs as PLCopen XML for an element-by-element comparison.
- Safety-related content (here `FB_EStopMonitor`) is never read or compared; the report says only that its
  bytes changed.
- Initial values written in declarations are compared. Of the values held outside declarations, Rockwell tag
  data is compared and the start values of data blocks in a SimaticML export are not: a change only there gives
  no difference and exit code 0.
- HMI/SCADA files, device configuration other than TwinCAT I/O mapping links, and values written by the HMI,
  comms or other controllers are not compared.
- The review asks questions; it never says a change is right. See [git-diff-review.md](../git-diff-review.md),
  [twincat-projects.md](../twincat-projects.md) and the README's [Limits](../../README.md#limits).

## Next

[How do I review PLC changes in git?](review-plc-changes-in-git.md)
