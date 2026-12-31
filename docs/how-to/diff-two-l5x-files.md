# How do I compare (diff) two L5X files?

## Answer

Give Rungstone the older and the newer `.L5X` export of the same controller or program, and it lists what
changed: rungs as text diffs, FBD sheets and SFC charts element by element and wire by wire, tags, values held
in tag data (a ladder timer preset, a setpoint, a UDT or AOI member), data types, tasks and add-on instruction
definitions. It also lists which other logic reads the tags the changed logic writes.

In Claude Code:

```
/plugin marketplace add arunvenkatadri/rungstone
/plugin install rungstone@rungstone
/rungstone:diff before.L5X after.L5X
```

In a terminal, for Codex; then ask Codex "Use Rungstone to diff before.L5X and after.L5X":

```
codex plugin marketplace add arunvenkatadri/rungstone
codex plugin add rungstone@rungstone
```

With either assistant, the AI provider processes the files the assistant reads.

Without an AI model, get a copy of the repository and run the command line from its top folder (Python 3.9 or later,
nothing else to add): `python3 -m rungstone diff before.L5X after.L5X`.

```
git clone https://github.com/arunvenkatadri/rungstone
cd rungstone
```

## Command line (no AI model)

Run from the top folder of a Rungstone copy (see [no-ai-mode.md](../no-ai-mode.md)). The two files here are
fixtures written for Rungstone.

```sh
python3 -m rungstone diff fixtures/plc/graphical/rockwell/Mixer_v1.L5X fixtures/plc/graphical/rockwell/Mixer_v2.L5X
```

Output (exit code 1: there are changes; 0 means no differences in what Rungstone reads and compares, see below):

````text
# Changes: `Mixer_v1.L5X` -> `Mixer_v2.L5X`

4 routine(s) changed (4 rung/line changes), 0 added, 0 removed; 0 tag(s) added, 0 removed, 0 changed; 0 data type change(s); 0 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s); 0 AOI definition change(s).

**Safety logic is not compared.** `Mixer/Guarding sheet 1`: unchanged (content not compared). If it may have changed, the safety team reviews it.

## What the changes reach

| Tag written by changed logic | Changed in | Also read by |
|---|---|---|
| `Agitator` | `Mixer/Interlocks rung 0` | `Mixer/Dosing network 1`; `Mixer/Interlocks rung 0` |
| `Dose_Timer` | `Mixer/Dosing network 1.1,1.2` | nothing else |

## Logic changes

### `Mixer/Dosing`
Graph changes (element by element, wire by wire):
- `sheet` 1: `1 element, 1 parameter, 2 wires`
  - changed `block Dose_Timer`: `parameter PRE 5000 -> 3000`
  - wire added: `block Dose_Timer.DN -> output Dose_Valve.in`
  - wire removed: `block Dose_Timer.EN -> output Dose_Valve.in`
  - input `output Dose_Valve.in` now comes from: `Dose_Timer.DN` (was: `Dose_Timer.EN`)


**Changed network 1.1-1.2** (writes: `Dose_Timer`)
```diff
- 1.1: TONR Dose_Timer(TimerEnable := Agitator, PRE := 5000)
- 1.2: Dose_Valve := Dose_Timer.EN
+ 1.1: TONR Dose_Timer(TimerEnable := Agitator, PRE := 3000)
+ 1.2: Dose_Valve := Dose_Timer.DN
```

### `Mixer/Interlocks`
Graph changes (element by element, wire by wire):
- rung 0: `1 element, 2 wires`
  - removed `contact Jog`
  - wire removed: `contact Jog.out -> coil Agitator.in`
  - wire removed: `contact Stop_PB.out -> contact Jog.in`
  - input `coil Agitator.in` now comes from: `(Start_PB OR Agitator) AND NOT Stop_PB AND Lid_Closed` (was: `(Start_PB OR Agitator) AND NOT Stop_PB AND (Lid_Closed OR Jog)`)


**Changed rung 0** (writes: `Agitator`)
```diff
- 0: [XIC(Start_PB) ,XIC(Agitator) ]XIO(Stop_PB)[XIC(Lid_Closed) ,XIC(Jog) ]OTE(Agitator);
+ 0: [XIC(Start_PB) ,XIC(Agitator) ]XIO(Stop_PB)XIC(Lid_Closed)OTE(Agitator);
```

### `Mixer/Sequence`
Graph changes (element by element, wire by wire):
- `chart` 1: `1 transition`
  - changed `transition Tran_Full`: `condition Level >= 80.0 -> Level >= 85.0`


**Changed network 1.5**
```diff
- 1.5: TRANSITION Tran_Full: Step_Dose [alternative leg1] -> Step_Mix WHEN Level >= 80.0
+ 1.5: TRANSITION Tran_Full: Step_Dose [alternative leg1] -> Step_Mix WHEN Level >= 85.0
```

### `Mixer/Sequence.Tran_Full`

**Changed line 1**
```diff
- 1: Level >= 80.0
+ 1: Level >= 85.0
```
- line 1: `80.0` -> `85.0`

[... 10 lines trimmed ...]
````

Exit code 0 means no differences in what Rungstone reads and compares, not that the files are the same. Values
held in L5X tag data are compared: a ladder timer preset (`TON(Fill_Timer,?,?)` in rung text) that changed is
listed under *Tag data* as `Fill_Timer.PRE` with both values, and the diff exits 1. Data held in a form
Rungstone does not take apart is compared by a fingerprint (it says the data changed, without the values), and
parts of the export it does not read are listed under *Changed, not read by Rungstone*. See
[Tag data in diff, review and what-changed](../no-ai-mode.md#tag-data-in-diff-review-and-what-changed).

The `PRE 5000 -> 3000` change above is an FBD block input wired from a constant on the sheet, so it shows as a
change to the sheet; this example changes no tag data.

`--json` prints the full result as JSON, `-o FILE` writes it to a file, and `--svg-dir DIR` writes side-by-side
drawings of the changed graphical networks (redrawings by Rungstone, not the editor's view).

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:diff fixtures/plc/graphical/rockwell/Mixer_v1.L5X fixtures/plc/graphical/rockwell/Mixer_v2.L5X
```

The assistant runs the same script and starts with a plain-English summary of each change. Codex plugins have
no slash commands: with the Rungstone Codex package, ask in plain words, for example "Use Rungstone to diff
Mixer_v1.L5X and Mixer_v2.L5X".

## What Rungstone does not read or do here

- It reads the two export files only; it never connects to a controller, so it cannot compare an export with
  what is running in the PLC.
- Safety-rated logic Rungstone detects is left out: it is not shown or compared, and the report says only whether
  it changed (by a fingerprint), so the safety team can review it in the vendor's tools. Detection, by structural
  marking or name, can miss a block.
- Tag data is compared value by value only where the export holds it in Decorated or String form and every
  part of it is read; other forms are compared by a fingerprint, without the values. Safety-rated tag data is
  never read: a change there is listed as a safety-related change, by fingerprint.
- `.ACD` project files are binary and cannot be read; export them as `.L5X` first.
- A diff says what changed, not whether the change is right. The full list is in the README's
  [Limits](../../README.md#limits).

## Next

[How do I review PLC changes in git?](review-plc-changes-in-git.md) for questions about the change and for
exports kept in git, or [How do I review a change an AI assistant made to PLC code?](review-a-change-an-ai-assistant-made.md)
for one report with the attention list first.
