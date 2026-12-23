# How do I find what writes a tag across PLC and HMI?

## Answer

`deps` builds a cross-reference of every tag from the PLC export and the HMI/SCADA files you give it: who reads
it, who writes it (rung and instruction, or HMI file and row), and conflicts such as an HMI reference to a tag
the PLC does not have. It also asks about tags the PLC reads that only the HMI writes.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The files are fixtures written for Rungstone: an `.L5X` export and
an HMI tag CSV.

```sh
python3 -m rungstone deps --plc fixtures/plc/timers_hmi/Fill_Station.L5X --hmi fixtures/plc/timers_hmi/FTView_Fill_tags.csv
```

Output (exit code 0):

````text
# Dependency map

11 tags, 28 references, 6 conflicts (broken_link 1, label_mismatch 1, translation_watch 4), 1 open questions. Target: not specified.

## Conflicts

| Severity | Type | Tag | Detail | Evidence |
|---|---|---|---|---|
| high | broken_link | `Tank_Ful` | `HMI references 'Tank_Ful' but no PLC tag or address with that name exists in the supplied PLC files.` | `FTView_Fill_tags.csv row 9 (Fill\\TankFull)` (escaped) |
| high | label_mismatch | `Batch_Count` | `Descriptions contradict (rejected/completed): 'Rejected batches' (plc tag description) vs 'Batches completed today' (hmi FTView_Fill_tags.csv)` | `hmi FTView_Fill_tags.csv`; `plc tag description` |
| high | translation_watch | `Fill_Timer.ACC` | `Logix/SLC .ACC is a DINT/INT count of milliseconds (or time-base ticks) that the HMI reads as a number. An IEC/S7 timer exposes ET as a TIME value; it is not the same type and resets differently (TON ET resets when IN goes false; RTO-style retention has no IEC TON equivalent). No direct equivalent: add an explicit DINT tag (e.g. TIME_TO_DINT(ET)) for the HMI or re-point and rescale the HMI object.` | `FTView_Fill_tags.csv row 3 (Fill\\TimeElapsed)` (escaped) |
| high | translation_watch | `Fill_Timer.TT` | `.TT (timing) has no IEC equivalent; compute IN AND NOT Q into a new BOOL for the HMI.` | `FTView_Fill_tags.csv row 5 (Fill\\Timing)` (escaped) |
| medium | translation_watch | `Batch_Count.ACC` | `.ACC maps to CV (INT/DINT). Check width: S7 CTU CV is INT unless CTU_DINT is used.` | `FTView_Fill_tags.csv row 7 (Fill\\BatchCount)` (escaped) |
| medium | translation_watch | `Fill_Timer.PRE` | `.PRE is a DINT ms (or ticks) preset; IEC PT is TIME. An HMI numeric entry writing .PRE needs a new DINT setpoint tag converted to TIME in logic, and SLC time-base scaling must be applied.` | `FTView_Fill_tags.csv row 4 (Fill\\TimePreset)` (escaped) |

## Open questions

1. `'HMI_Reset_Count' is read by the PLC but only the HMI can write it (FTView_Fill_tags.csv row 8 (Fill\\ResetCount)). Confirm it is an operator setpoint/command and what its default is after a power cycle.` (escaped)

## Cross-reference

| Tag | Type | Address/alias | Descriptions | Readers | Writers | Notes |
|---|---|---|---|---|---|---|
| `Batch_Count` | `COUNTER` |  | `Rejected batches` (`plc tag description`); `Batches completed today` (`hmi FTView_Fill_tags.csv`) | `FTView_Fill_tags.csv row 7 (Fill\\BatchCount) (.acc)` (escaped) | `MainProgram/MainRoutine rung 5 [CTU]`; `MainProgram/MainRoutine rung 6 [RES]` |  |
| `Cycle_Done` | `BOOL` |  | `One-scan pulse at end of fill` (`plc tag description`) | `MainProgram/MainRoutine rung 5` | `MainProgram/MainRoutine rung 3 [OTE]` |  |
| `Fill_Active` | `BOOL` |  | `Fill cycle in progress` (`plc tag description`) | `MainProgram/MainRoutine rung 0`; `MainProgram/MainRoutine rung 1`; `MainProgram/MainRoutine rung 2`; `MainProgram/MainRoutine rung 3` | `MainProgram/MainRoutine rung 0 [OTL]`; `MainProgram/MainRoutine rung 3 [OTU]`; `MainProgram/MainRoutine rung 4 [OTU]` |  |
| `Fill_Timer` | `TIMER` |  | `Fill duration timer` (`plc tag description`); `Fill time elapsed (ms)` (`hmi FTView_Fill_tags.csv`); `Fill time setpoint (ms)` (`hmi FTView_Fill_tags.csv`); `Fill timer running` (`hmi FTView_Fill_tags.csv`) | `FTView_Fill_tags.csv row 3 (Fill\\TimeElapsed) (.acc)` (escaped); `FTView_Fill_tags.csv row 5 (Fill\\Timing) (.tt)` (escaped); `MainProgram/MainRoutine rung 2 (.dn)`; `MainProgram/MainRoutine rung 3 (.dn)` | `MainProgram/MainRoutine rung 1 [TON]` | HMI may write: `FTView_Fill_tags.csv row 4 (Fill\\TimePreset)` (escaped) |
| `Fill_Valve` |  | `Local:2:O.Data.0` | `Fill valve solenoid` (`plc tag description`); `Fill valve solenoid XV-301` (`io module comment`); `Fill valve open` (`hmi FTView_Fill_tags.csv`) | `FTView_Fill_tags.csv row 6 (Fill\\ValveOpen)` (escaped) | `MainProgram/MainRoutine rung 2 [OTE]` |  |
| `HMI_Reset_Count` | `BOOL` |  | `HMI reset batch counter` (`plc tag description`); `Reset batch counter` (`hmi FTView_Fill_tags.csv`) | `MainProgram/MainRoutine rung 6` |  | HMI may write: `FTView_Fill_tags.csv row 8 (Fill\\ResetCount)` (escaped) |
| `Start_OS` | `BOOL` |  |  |  | `MainProgram/MainRoutine rung 0 [ONS]` |  |
| `Start_PB` |  | `Local:1:I.Data.0` | `Start pushbutton` (`plc tag description`); `Start pushbutton (NO)` (`io module comment`) | `MainProgram/MainRoutine rung 0` |  | physical/block input |
| `Stop_PB` |  | `Local:1:I.Data.1` | `Stop pushbutton, wired normally closed` (`plc tag description`); `Stop pushbutton, normally closed` (`io module comment`) | `MainProgram/MainRoutine rung 4` |  | physical/block input |
| `Tank_Ful` |  |  | `Tank high level` (`hmi FTView_Fill_tags.csv`) | `FTView_Fill_tags.csv row 9 (Fill\\TankFull)` (escaped) |  |  |
| `Tank_Full` |  | `Local:1:I.Data.2` | `Tank high level switch` (`plc tag description`); `Tank high level switch LSH-301` (`io module comment`) | `MainProgram/MainRoutine rung 2`; `MainProgram/MainRoutine rung 3` |  | physical/block input |

_Static analysis of supplied files only. Access is derived statically from instruction semantics; indirect addressing, pointers and communications instructions can hide additional readers/writers. Safety-flagged tags are listed but not analysed; excluded safety logic was not read._
````

The Writers column answers the question: `Fill_Active` is written by rung 0 (`OTL`) and rungs 3 and 4 (`OTU`);
`Fill_Timer` can also be written from the HMI (the "HMI may write" note).

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:dependencies fixtures/plc/timers_hmi/Fill_Station.L5X --hmi fixtures/plc/timers_hmi/FTView_Fill_tags.csv
```

Codex plugins have no slash commands: ask in plain words, for example "Use Rungstone to show every reader and
writer of Fill_Active across Fill_Station.L5X and the HMI tag CSV".

## What Rungstone does not read or do here

- It sees only the files given: writes from other controllers, comms, SCADA scripts not supplied, indirect
  addressing and pointers can hide readers and writers, as the note under the output says.
- It reads exports, not the running PLC, so it cannot tell which writer last wrote a value.
- Safety-flagged tags are listed but not analysed. Ignition and AVEVA files are read as experimental; see
  [Supported formats](../../README.md#supported-formats) and the README's [Limits](../../README.md#limits).

## Next

[How do I check structured text for common mistakes?](check-structured-text-for-common-mistakes.md)
