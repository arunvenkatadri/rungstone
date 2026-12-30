# How do I see whether a timer preset or setpoint changed?

## Answer

A Rockwell export keeps each tag's values next to its declaration (a timer preset, a setpoint, a recipe member,
an AOI setting, a module's configuration), and `diff`, `review` and `what-changed` compare them under *Tag data*,
with the logic that uses the tag and, where Rungstone can read the values, the old and new value (otherwise it
says only that the data changed). Values that also change while the controller runs
(accumulators, status bits, values the logic writes, input images) are listed in a group of their own, so an
edit stands out from an export taken from a running controller.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The three files are fixtures written for Rungstone: one batch mixer
`.L5X` as written (`v1`), with values edited in tag data only (`v2`), and as exported from a running controller
(`running`).

```sh
python3 -m rungstone diff fixtures/plc/tag_data/v1/Mixer.L5X fixtures/plc/tag_data/v2/Mixer.L5X
```

Output (exit code 1: there are changes; the "Not compared" list is trimmed):

````text
# Changes: `Mixer.L5X` -> `Mixer.L5X`

0 routine(s) changed (0 rung/line changes), 0 added, 0 removed; 0 tag(s) added, 0 removed, 0 changed; 0 data type change(s); 0 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s); 0 AOI definition change(s).

Tag data: 8 tag(s) with changed data, 0 with only values that also change while the controller runs.

## Safety-related content changed (excluded: not read, not compared)

Rungstone does not read safety logic; it compares the files' bytes only, to say that they changed. The safety team reviews these changes in the vendor's safety tools.

- `Safety-rated tag data (controller)`: changed (content not compared)

**Safety logic is not compared.** `Safety-rated tag data (controller)`: changed (content not compared). If it may have changed, the safety team reviews it.

## Tag data (values held in the export)

Values written in the export's tag data, compared tag by tag. Values that also change while the controller runs are listed apart, below, so the edits stand out; how a value is put in that group is in docs/no-ai-mode.md.

Values changed:

- `Open_Time` (`aoi:Valve_Ctl`, `DINT`). Used by: `AOI:Valve_Ctl/Logic line 1`.
  - `Open_Time` (`DINT`): `2000` -> `2500`
- `AI_Card:C` (`controller`). No use found in the logic that was read.
  - `AI_Card:C.Ch0Range` (`INT`): `4` -> `3`
- `Batch_Name` (`controller`, `STRING`). No use found in the logic that was read.
  - `Batch_Name` (`STRING`): `'Batch A'` -> `'Batch B'`
- `Mixer_Timer` (`controller`, `TIMER`). Used by: `MainProgram/MainRoutine rung 0 (TON)`; `MainProgram/MainRoutine rung 1 (XIC)`.
  - `Mixer_Timer.PRE` (`timer preset`): `5000` -> `3000`
- `Recipe_1` (`controller`, `Recipe`). Used by: `MainProgram/MainRoutine rung 6 (LES)`; `MainProgram/MainRoutine rung 6 (XIC)`.
  - `Recipe_1.Mix_Time` (`DINT`): `60000` -> `90000`
- `Speed_SP` (`controller`, `REAL`). Used by: `MainProgram/MainRoutine rung 2 (GRT)`.
  - `Speed_SP` (`REAL`): `45.5` -> `50.0`
- `Valve_1` (`controller`, `Valve_Ctl`). Used by: `MainProgram/MainRoutine rung 4 (VALVE_CTL)`.
  - `Valve_1.Open_Time` (`DINT`): `2000` -> `2500`

Data changed, values not compared in detail:

- `Report_Msg` (`controller`, `MESSAGE`): ``only the `Message` form of the data changed, and its values are not read``. No use found in the logic that was read.
[... 11 lines trimmed ...]
````

`Mixer_Timer.PRE` is the ladder timer's preset, held in tag data (`TON(Mixer_Timer,?,?)` in rung text).
`Report_Msg` is held in a form Rungstone does not take apart, so it is compared by a fingerprint: the report
says the data changed, without the values. The safety-rated tag is never read: it is listed as a safety-related
change only.

The same mixer, exported from a running controller with no edits:

```sh
python3 -m rungstone diff fixtures/plc/tag_data/v1/Mixer.L5X fixtures/plc/tag_data/running/Mixer.L5X
```

Output (exit code 1: there are changes; the "Not compared" list is trimmed):

````text
# Changes: `Mixer.L5X` -> `Mixer.L5X`

0 routine(s) changed (0 rung/line changes), 0 added, 0 removed; 0 tag(s) added, 0 removed, 0 changed; 0 data type change(s); 0 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s); 0 AOI definition change(s).

Tag data: 0 tag(s) with changed data, 5 with only values that also change while the controller runs.

## Tag data (values held in the export)

Values written in the export's tag data, compared tag by tag. Values that also change while the controller runs are listed apart, below, so the edits stand out; how a value is put in that group is in docs/no-ai-mode.md.

Values that also change while the controller runs (no preset or setting of these tags changed):

- `AI_Card:I` (`controller`). No use found in the logic that was read.
  - `AI_Card:I.Ch0Data` (`INT`): `0` -> `2048`; `the module's input image: it changes while the controller runs`
- `Batch_Counter` (`controller`, `COUNTER`). Used by: `MainProgram/MainRoutine rung 1 (CTU)`; `MainProgram/MainRoutine rung 5 (XIC)`.
  - `Batch_Counter.ACC` (`counter accumulated count`): `0` -> `3`; `` `ACC` is a status or accumulated value of the COUNTER structure `batch_counter`, which logic that was read runs (CTU, `MainProgram/MainRoutine rung 1`) ``
- `Mixer_Timer` (`controller`, `TIMER`). Used by: `MainProgram/MainRoutine rung 0 (TON)`; `MainProgram/MainRoutine rung 1 (XIC)`.
  - `Mixer_Timer.ACC` (`timer accumulated time`): `0` -> `1234`; `` `ACC` is a status or accumulated value of the TIMER structure `mixer_timer`, which logic that was read runs (TON, `MainProgram/MainRoutine rung 0`) ``
  - `Mixer_Timer.EN` (`BOOL`): `0` -> `1`; `` `EN` is a status or accumulated value of the TIMER structure `mixer_timer`, which logic that was read runs (TON, `MainProgram/MainRoutine rung 0`) ``
  - `Mixer_Timer.TT` (`BOOL`): `0` -> `1`; `` `TT` is a status or accumulated value of the TIMER structure `mixer_timer`, which logic that was read runs (TON, `MainProgram/MainRoutine rung 0`) ``
- `Mode` (`controller`, `DINT`). Used by: `MainProgram/MainRoutine rung 3 (MOV)`.
  - `Mode` (`DINT`): `1` -> `2`; ``written by logic that was read (`MainProgram/MainRoutine rung 3`)``
- `Valve_1` (`controller`, `Valve_Ctl`). Used by: `MainProgram/MainRoutine rung 4 (VALVE_CTL)`.
  - `Valve_1.EnableOut` (`BOOL`): `0` -> `1`; `` `EnableOut` of `valve_1` is set by the `Valve_Ctl` instruction on each call, and logic that was read calls this instance (`MainProgram/MainRoutine rung 4`) ``
  - `Valve_1.Cmd` (`BOOL`): `0` -> `1`; `` `Cmd` of `valve_1` is set by the `Valve_Ctl` instruction on each call, and logic that was read calls this instance (`MainProgram/MainRoutine rung 4`) ``

[... 10 lines trimmed ...]
````

Each value in that group says why it is there: an accumulated value or status bit of a timer or counter that
the logic runs, a value the logic writes, an AOI output, or a module's input image. When a preset or setting
of the same tag also changed, the tag is an edit: the preset change is the attention item in `what-changed`, and
the tag's running values are listed with it under *Tag data*. Otherwise `what-changed` raises no attention item
for them and asks one question, whether one of the exports was taken from a running controller.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:diff fixtures/plc/tag_data/v1/Mixer.L5X fixtures/plc/tag_data/v2/Mixer.L5X
```

`/rungstone:what-changed` and `/rungstone:review` take the same two files. Codex plugins have no slash commands:
ask in plain words, for example "Use Rungstone to show which presets and setpoints changed between
tag_data/v1/Mixer.L5X and tag_data/v2/Mixer.L5X".

## What Rungstone does not read or do here

- Values are compared one by one only where an `.L5X` holds them in Decorated or String form and every part is
  read. Other forms (`Message`, `Alarm` and other parameter forms) and every `.L5K` tag value are compared by a
  fingerprint: data changed, values not shown. Parts no reader takes apart (module `ConfigData`, connection
  `RPI`, tag `Radix`, `ForceData` and others) are listed under *Changed, not read by Rungstone*.
- The start values of data blocks in a SimaticML export are compared by member; what logic reads a
  start value is not traced.
- Safety-rated tag data is never read: no value, member or use is shown, and a change is listed as a
  safety-related change, by fingerprint, for the safety team.
- The export says what was saved in the file, not what is in the controller now; Rungstone never connects to a
  PLC. The grouping of running values follows rules (a write through a computed index is not recognised). See
  [Tag data in diff, review and what-changed](../no-ai-mode.md#tag-data-in-diff-review-and-what-changed) and the
  README's [Limits](../../README.md#limits).

## Next

[How do I review a change an AI assistant made to PLC code?](review-a-change-an-ai-assistant-made.md)
