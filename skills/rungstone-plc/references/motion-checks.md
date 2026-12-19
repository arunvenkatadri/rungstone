# Motion review: checks, block table and sources

Read-only checks for code that commands servo axes through standard motion blocks. `motion_check.py`
runs them; this page says what each check looks for, what makes it stand down, what the motion
blocks mean, and where that meaning comes from. Use it to present the results and, when no script
can run, to do the same review by reading.

## Scope and wording (always)

- **Standard control code only.** Safety-rated logic is excluded before these checks run, as
  everywhere in Rungstone (`safety-exclusion.md`): GuardLogix safety tasks, Siemens F-blocks,
  PLCopen `SF_*`, TwinSAFE. Safety motion functions (STO, SS1, SS2, SOS, SLS, SBC, SDI and the like
  in a safety program or drive) are not reviewed. If one shows up in standard code, list it under
  "not reviewed" and say the safety team owns it. Say this in every motion review.
- **Traced by reading.** Nothing is simulated, run on a controller or tried on a drive. Write
  "traced by reading, not simulated or hardware-tested" on every result.
- **Things to look at, not verdicts.** Every finding is headed "Look at:" and shows the reasoning
  (what was found, where, what was searched for and not found). Never call code or a machine safe,
  correct, ready to run or fine. The engineer who owns the machine decides every item.
- **No all-clear.** If the checks find nothing, say only that these checks found nothing to point
  at in the files supplied. It does not mean the code or the machine is free of motion problems.
- **Experimental when not checked against documentation.** Two checks (`no_travel_limit_handling`,
  `fault_recovery`) and the block rows marked experimental below could not be checked against
  vendor or standard documentation. Their findings carry `experimental: true`, are headed "Look at
  (experimental):" and say why. Say so when presenting them. See "Verification".
- **Unsure when unsure.** Where vendors differ, or a semantic could not be confirmed (marked
  "not confirmed" below), the finding carries `confidence: unsure` and says why. Prefer leaving a
  finding out to stating a wrong one: evidence lists are generous, triggers are strict.

## How the code is read

- **Structured Text and SCL:** each call of a motion block instance (`fbMove(Axis := ..., Execute :=
  ...)`, Siemens `#MoveAbs(...)` or `"MC_Halt_DB"(...)`), inputs set by assignment
  (`fbMove.Execute := TRUE;`), and Logix ST calls with positional operands (`MAM(Axis1, MAM_1, 0,
  ...)`). Each call keeps the IF and CASE branches around it.
- **Graphical (LD, FBD, CFC):** the exact graph text from `graph_model.py`, one statement per block
  in the order the export defines (see `graphical-logic.md`). An axis passed from block to block
  (`Axis := fbPower.Axis`) is followed back to the axis variable.
- **SFC:** actions are tied to their steps and transitions to their conditions. A step-time
  condition (`MoveOut.T > T#2S`) is not a completion signal.
- **Logix ladder:** the instructions before a motion instruction on its rung are its enabling
  conditions (branches are read as if every leg applied, which can only hide a finding). Integer
  sequences written as `EQU(Step, N)` ... `MOV(M, Step)` are read as steps.
- **Data flow:** a variable assigned from homing, error or completion outputs (or inside an IF on
  them) carries that meaning, followed up to 8 assignments back. Sequence step variables are not
  followed (they would tie everything to everything).
- **Type of an instance** comes from its declaration. A Siemens global instance DB with no
  declaration in the files is typed from its name (`MC_Halt_DB`) and every finding on it is unsure.

## The checks

| Check | Raised when | Stands down when | Severity |
|---|---|---|---|
| `move_before_ready` | an axis with moves has no power-on command (MC_Power, MSO) in the files read, or every power-on's enable is FALSE or in dead code; or an absolute move's enabling logic (its trigger, the IF/CASE around it, the sequence advances into its step, the SFC transitions) has no homing evidence | the axis is a parameter of the block (the caller may power it: listed as not assessed); the enabling logic reads an axis member the table doesn't know; the MAM move type is not a literal | medium; absolute move with no homing command at all: low. Homing parts are always unsure |
| `ignored_errors` | a command block's Error/ErrorID (Logix `.ER`, `.ERR`, `.EXERR`) is not read or bound anywhere in the files | it is read anywhere, as a condition, an assignment or an output binding | medium; low and unsure when an axis-level error (power block error, MC_ReadAxisError, axis error members) is read |
| `no_wait_for_done` | a step that starts a move or homing advances, unconditionally or on unrelated signals, to a step that starts another command on the same axis; or a sequenced command's completion and busy outputs are never read; or an SFC step's transitions don't use the block's outputs; or a Logix `.DN` of MAM, MAH, MAS, MAPC or MATC is read (these have a separate completion bit, PC) | a condition on the way (or the next step) uses the block's completion, busy, aborted or error outputs, or a variable computed from them | medium; SFC transitions gated on another signal (a sensor may confirm the motion): low |
| `no_stop_path` | an axis with moves has no stop, halt or disable command (MC_Stop, MC_Halt, MAS, MCS, MGS, MSF, MASD, MGSD), or every one is triggered by FALSE or sits in dead code | a group stop exists in the same file (Logix MGS, MCS); the axis is a block parameter (not assessed) | high; low and unsure when the power-on has a variable enable (a power-off also ends motion, in a vendor-specific way) |
| `competing_commands` | two motion commands (moves, jog, homing, gearing) on one axis, or one instance called twice, can both be active in the same scan | different branches of one IF/CASE; different steps of one sequence or SFC chart; a condition TRUE in one and FALSE in the other (`X`/`NOT X`, `XIC`/`XIO`, `Mode = 1`/`Mode = 2`); one waits on the other's outputs | high, always unsure about what happens when they meet |
| `hardcoded_motion_values` | numeric literals for Position, Distance, Velocity, Acceleration, Deceleration, Jerk (Logix MAM/MAJ: Position, Speed, Accel and Decel rates) | the literal is 0 for acceleration, deceleration or jerk, or negative for dynamics or velocity: listed in the reasoning, not counted, because some vendors use these for "the configured value" | low |
| `no_travel_limit_handling` | an axis with moves shows none of: non-constant limit enables on the power block (Enable_Positive, Enable_Negative), axis limit or overtravel members read, parameter blocks (MC_ReadParameter, MC_WriteParameter and the Bool variants), target positions through LIMIT/MIN/MAX or compared (`<`, `>`, LIM, GRT, LES ...) | any of those is found | low, **experimental**; always says limits normally live in the axis and drive configuration |
| `fault_recovery` | an axis has a reset (MC_Reset, MAFR, MASR, MGSR) and a homing command, and none of: the homing trigger or power-on enable depends on the reset or an error output; the moves rely on the axis's own homed status; a homed flag is cleared in the code; a sequence path from the reset's step reaches a homing step | any of those is found | low, always unsure, **experimental** |

## Block and instruction table

The data lives in `scripts/motion_blocks.json` (one row per block; add a vendor by adding rows).
Kinds: power, home, move_abs, move_rel, move_vel, move (Logix MAM: absolute or relative by its
MoveType operand), jog, sync, stop, halt, reset, disable, status, other.

**Named blocks** (PLCopen Motion Control Part 1 and the libraries that follow it: Beckhoff Tc2_MC2,
CODESYS SoftMotion SM3_Basic, Siemens S7-1200/1500 technology object instructions). Library prefixes
such as `Tc2_MC2.` or `SM3_Basic.` are ignored.

| Block | Kind | Starts on | Completion | Busy / aborted | Error | Checked against |
|---|---|---|---|---|---|---|
| MC_Power | power | Enable (level) | Status, Valid | Busy | Error, ErrorID | Beckhoff Tc2_MC2, CODESYS SM3_Basic |
| MC_Home | home | Execute (edge) | Done | Busy, Active, CommandAborted | Error, ErrorID | Beckhoff PLCopen statement, Siemens S7-1200 help |
| MC_MoveAbsolute | move_abs | Execute | Done | Busy, Active, CommandAborted | Error, ErrorID | vendor PLCopen help, Siemens S7-1200 help, Siemens S7-1500 manual |
| MC_MoveRelative | move_rel | Execute | Done | Busy, Active, CommandAborted | Error, ErrorID | Beckhoff Tc2_MC2, Siemens S7-1500 manual |
| MC_MoveAdditive | move_rel | Execute | Done | Busy, Active, CommandAborted | Error, ErrorID | **experimental** |
| MC_MoveSuperimposed | move_rel | Execute | Done | Busy, Active, CommandAborted | Error, ErrorID | **experimental** |
| MC_MoveModulo | move_abs | Execute | Done | Busy, Active, CommandAborted | Error, ErrorID | **experimental** |
| MC_MoveContinuousAbsolute | move_abs | Execute | InEndVelocity | Busy, Active, CommandAborted | Error, ErrorID | **experimental** |
| MC_MoveContinuousRelative | move_rel | Execute | InEndVelocity | Busy, Active, CommandAborted | Error, ErrorID | **experimental** |
| MC_MoveVelocity | move_vel | Execute | InVelocity | Busy, Active, CommandAborted | Error, ErrorID | Beckhoff Tc2_MC2 |
| MC_Jog | jog | JogForward, JogBackward (CODESYS), JogForw, JogBackw (Beckhoff) | Done | Busy, Active, CommandAborted | Error, ErrorID | CODESYS SM3_Basic, Beckhoff Tc2_MC2 |
| MC_MoveJog | jog | JogForward, JogBackward | InVelocity | Busy, CommandAborted | Error, ErrorID | **experimental** |
| MC_GearIn | sync (axis input Slave) | Execute | InGear | Busy, Active, CommandAborted | Error, ErrorID | vendor PLCopen help |
| MC_GearInPos | sync (Slave) | Execute | InSync | Busy, Active, CommandAborted | Error, ErrorID | vendor PLCopen help |
| MC_CamIn | sync (Slave) | Execute | InSync | Busy, Active, CommandAborted | Error, ErrorID | vendor PLCopen help, Beckhoff Tc2_MC2 |
| MC_Stop | stop | Execute | Done | Busy, Active, CommandAborted | Error, ErrorID | vendor PLCopen help, Beckhoff Tc2_MC2 |
| MC_Halt | halt | Execute | Done | Busy, Active, CommandAborted | Error, ErrorID | vendor PLCopen help, Siemens S7-1200 help |
| MC_Reset | reset | Execute | Done | Busy | Error, ErrorID | Beckhoff Tc2_MC2 |
| MC_ReadStatus | status | Enable | Valid | | Error, ErrorID | **experimental** |
| MC_ReadAxisError | status | Enable | Valid | | Error, ErrorID, AxisErrorID | CODESYS SM3_Basic, vendor PLCopen help |
| MC_ReadActualPosition | status | Enable | Valid | | Error, ErrorID | **experimental** |
| MC_ReadParameter, MC_ReadBoolParameter | status (counts as limit handling) | Enable | Valid | | Error, ErrorID | MC_ReadParameter: vendor PLCopen help; MC_ReadBoolParameter: **experimental** |
| MC_WriteParameter, MC_WriteBoolParameter | other (counts as limit handling) | Execute | Done | | Error, ErrorID | **experimental** |

"Checked against" names the documentation the row's names and meanings were checked against (see
"Verification" below). Rows marked **experimental** were not checked against vendor or standard
documentation: findings that rest on them are labelled experimental in the output. Not every block
exists in every library or firmware version. A block that is not in the table is not recognised,
which can only hide a finding.

**Rockwell Logix motion instructions** (operands by position; the second operand is a
MOTION_INSTRUCTION control tag with status bits EN, DN, ER, PC, IP, AC and the error codes ERR and
EXERR):

| Instruction | Kind | Operands read | Completion | Started (not finished) | Busy | Error | Checked against |
|---|---|---|---|---|---|---|---|
| MSO | power | Axis, MotionControl | DN | | | ER, ERR, EXERR | Logix Designer help |
| MSF | disable | Axis, MotionControl | DN | | | ER, ERR, EXERR | **experimental** |
| MASD | disable | Axis, MotionControl | DN | | | ER, ERR, EXERR | Logix Designer help |
| MASR | reset | Axis, MotionControl | DN | | | ER, ERR, EXERR | **experimental** |
| MAFR | reset | Axis, MotionControl | DN | | | ER, ERR, EXERR | Logix Designer help |
| MAH | home | Axis, MotionControl | PC, DN | | IP | ER, ERR, EXERR | Logix Designer help |
| MAM | move (MoveType 0 absolute, 1 incremental) | Axis, MotionControl, MoveType, Position, Speed, SpeedUnits, AccelRate, AccelUnits, DecelRate, DecelUnits, then profile, jerk, merge and lock operands | PC | DN | IP, AC | ER, ERR, EXERR | Logix Designer help |
| MAJ | move_vel (jog) | Axis, MotionControl, Direction, Speed, SpeedUnits, AccelRate, AccelUnits, DecelRate, DecelUnits, ... | (none: runs until stopped) | DN | IP, AC | ER, ERR, EXERR | Logix Designer help |
| MAS | stop | Axis, MotionControl, StopType, ChangeDecel, DecelRate, ... | PC | (DN, meaning not confirmed) | IP | ER, ERR, EXERR | Logix Designer help |
| MCS | stop (coordinate system) | CoordinateSystem, MotionControl | PC | (DN, meaning not confirmed) | IP | ER, ERR, EXERR | **experimental** |
| MGS | stop (motion group) | Group, MotionControl, StopMode | PC | (DN, meaning not confirmed) | IP | ER, ERR, EXERR | Logix Designer help |
| MGSD | disable (motion group) | Group, MotionControl | DN | | | ER, ERR, EXERR | **experimental** |
| MGSR | reset (motion group) | Group, MotionControl | DN | | | ER, ERR, EXERR | **experimental** |
| MAG | sync | SlaveAxis, MasterAxis, MotionControl | | (DN, meaning not confirmed) | IP | ER, ERR, EXERR | **experimental** |
| MAPC | sync | SlaveAxis, MasterAxis, MotionControl | PC | (DN, meaning not confirmed) | IP | ER, ERR, EXERR | **experimental** |
| MATC | sync | Axis, MotionControl | PC | (DN, meaning not confirmed) | IP | ER, ERR, EXERR | **experimental** |
| MCD | other | Axis, MotionControl | DN | | | ER, ERR, EXERR | **experimental** |
| MRP | other | Axis, MotionControl | DN | | | ER, ERR, EXERR | **experimental** |

"Started (not finished)" is documented for MAM and MAJ only (DN: "successfully initiated"); the
finding for a sequence that advances on DN is raised for MAM alone, the only one of these with a
documented separate completion bit (PC). MAH's DN is documented (Logix Designer 38) as set when
homing completes or is aborted, so it is read as completion; version 37 also documents a PC bit.

Logix motion instructions such as MAM are transitional: they act on a false-to-true change of the
rung condition (in ST, when the statement is reached after being skipped).

**Axis members** read as evidence (last name of the path, any vendor): power ServoActionStatus,
DriveEnableStatus, Operational, ControlLoopClosed, bRegulatorOn, Enable; homed AxisHomedStatus,
Homed, HomingDone, IsHomed; error Error, ErrorID, ErrorStop, bError, AxisFault, ModuleFault,
ErrorBits, ErrorDetail; limits SoftLimitMinExceeded, SoftLimitMaxExceeded, overtravel members.
Axis types recognised: AXIS_REF, AXIS_REF_SM3, TO_PositioningAxis, TO_SpeedAxis,
TO_SynchronousAxis, AXIS_CIP_DRIVE, AXIS_VIRTUAL, AXIS_SERVO, AXIS_SERVO_DRIVE, AXIS_GENERIC and
the drive variants.

## Vendor differences and what is not confirmed

- **Homing before an absolute move.** Siemens documents a homed axis as a requirement for
  MC_MoveAbsolute on S7-1200. Rockwell's Micro800 help says the same for its MC_MoveAbsolute. For
  Logix MAM, Beckhoff, CODESYS and S7-1500 it depends on configuration and encoder (an absolute
  encoder may keep its reference); not confirmed. Always unsure.
- **What clears the reference.** Siemens documents `StatusBits.HomingDone` being reset by a new
  homing run, a restart, an encoder error and (absolute encoders) a power cycle; Logix documents
  AxisHomedStatus clearing at power-up and on axis shutdown. Whether a fault reset loses it on
  any given axis: not confirmed. Always unsure.
- **Logix DN on MAM.** Documented as "the move was successfully initiated"; PC is set when the move
  reaches its end position and stays clear if another action stops the move. Advancing on DN is a
  finding with normal confidence. MSO's DN is documented as set once servo action is enabled and the
  drive enable and servo active status bits are set. MAH's DN is documented (version 38) as set
  when homing completes or is aborted, so DN alone does not show the axis homed; the homed status
  (AxisHomedStatus) does. What DN means on MAS, MCS, MGS, MAG, MAPC and MATC was not confirmed.
- **Zero and negative dynamics.** Beckhoff's TcMC2 help documents 0 for Acceleration, Deceleration
  and Jerk as "use the axis configuration". The Siemens S7-1500 function manual (parameter table
  for MC_MoveRelative) documents a negative Velocity or Jerk as "use the configured default
  dynamics" and 0.0 velocity as not permitted; the same for acceleration and deceleration, and for
  other blocks and versions, is assumed, not confirmed. ABB uses 0 differently and Schneider
  requires a positive value. These literals are left out of `hardcoded_motion_values` on every
  platform, which can only hide a finding.
- **Two commands on one axis.** PLCopen buffer mode Aborting (the default) lets the later command
  abort the earlier one. Buffered and blending modes, and what non-PLCopen platforms do, are not
  modelled: competing-command findings are always unsure.
- **Command errors versus axis errors.** A rejected command (bad parameter, wrong state) is reported
  on the block's Error and does not always put the axis into an error state; vendor-specific, not
  confirmed. That is why an axis-level error read only lowers `ignored_errors` to low and unsure.
- **Power-off while moving.** What dropping MC_Power Enable or MSF does to a moving axis (ramp,
  coast, brake) is drive- and vendor-specific: not confirmed.
- **CODESYS axis members.** AXIS_REF_SM3 members other than `bRegulatorOn`, `bError` and
  `nAxisState` were not confirmed; `bIsHomed`/`IsHomed` are accepted as homing evidence anyway,
  which can only hide a finding.

## Sources relied on

Cited by title so they can be looked up; nothing was copied from them. They were read as the
excerpts a web search returned from each vendor's online help or manual, not end to end. The PLCopen
specification itself (Technical Committee 2, "Function Blocks for Motion Control") was not read:
PLCopen behaviour was checked through the vendor implementations below.

- Rockwell Automation, Studio 5000 Logix Designer instruction help, versions 37 and 38: MAM
  (operands, MoveType 0 absolute and 1 incremental, DN "successfully initiated", PC complete,
  transitional), MSO (DN once servo action is enabled), MAFR (DN once the resets complete; clears
  faults only), MASD (DN at shutdown), MAH (DN at completion or abort in 38; PC in 37), MAJ
  (operands, DN initiated, IP), MAS (operands, PC), MGS (operands, PC once all axes stopped), and
  the AXIS_CIP_DRIVE and AXIS_SERVO_DRIVE structures (ServoActionStatus, DriveEnableStatus,
  AxisHomedStatus and when it clears).
- Rockwell Automation, FactoryTalk Design Workbench help for Micro800: MC_MoveAbsolute (outputs;
  error on an axis that is not homed), MC_Power, MC_ReadParameter, MC_ReadAxisError.
- Beckhoff Information System, Tc2_MC2 and TcMC2 library help: MC_Power (Enable, Enable_Positive,
  Enable_Negative, Status, Busy, Active, Error, ErrorID), MC_MoveRelative, MC_MoveVelocity
  (InVelocity), "General rules for MC function blocks" (Done, Busy, Error, CommandAborted), 0 meaning
  the configured dynamics; and the PLCopen conformance statement for TwinCAT (MC_Home outputs).
- CODESYS online help, SM3_Basic: AXIS_REF_SM3 (bRegulatorOn, bError, nAxisState), MC_Jog
  (JogForward, JogBackward, Busy, CommandAborted, Error), MC_ReadAxisError.
- Siemens, S7-1200 Motion Control (TIA Portal V20 help): MC_MoveAbsolute requirements (enabled,
  homed), MC_Home and what resets StatusBits.HomingDone, MC_Halt (Done at zero velocity,
  CommandAborted), MC_MoveJog (Busy, CommandAborted, Error; aborts other commands). S7-1500 Motion
  Control function manual: Error and ErrorID, negative dynamics values.
- ABB AC500, Schneider Electric Machine Expert and Kollmorgen KAS PLCopen block help: Done, Busy,
  Active, CommandAborted, Error and ErrorID on the move blocks, InGear and InSync, MC_Halt versus
  MC_Stop.

Where these disagree or are silent, the check says unsure. Re-check the manual for the firmware
and library version in use before acting on a finding.

## Verification: how each part was checked

Three levels: **docs** (checked against the vendor's or standard's own documentation listed in
"Sources relied on"), **authored files** (run on the made-up fixtures in `fixtures/plc/motion/`
and the test snippets in the test suite) and **real files** (a real project export). Nothing here
was checked on real files. Anything not checked against at least the documentation is labelled
**experimental**, in this page and in the output.

| Part | Docs | Authored files | Real files |
|---|---|---|---|
| Block rows with a "Checked against" entry above | yes, the sources named in the row | yes | no |
| Block rows marked experimental (MC_MoveAdditive, MC_MoveSuperimposed, MC_MoveModulo, MC_MoveContinuous*, MC_MoveJog, MC_ReadStatus, MC_ReadActualPosition, MC_ReadBoolParameter, MC_Write(Bool)Parameter, MSF, MASR, MCS, MGSD, MGSR, MAG, MAPC, MATC, MCD, MRP) | no: **experimental**, findings on them say so | some | no |
| MAM DN versus PC, MoveType 0 and 1 | yes, Logix Designer help | yes (`Lift_Bad.L5X`, `Lift_Good.L5X`) | no |
| Axis members ServoActionStatus, DriveEnableStatus, AxisHomedStatus (Logix), bRegulatorOn, bError (CODESYS), HomingDone (Siemens) | yes | yes | no |
| Other axis member names (evidence lists) | no: **experimental**; they only make a check stand down, never raise a finding | some | no |
| Zero and negative dynamics left out of `hardcoded_motion_values` | Beckhoff zero, Siemens negative Velocity and Jerk: yes; the rest assumed | yes | no |
| `move_before_ready` | power-on before moves: S7-1200 requirements, MSO; homing before absolute moves: Siemens S7-1200 and Micro800 only, so always unsure | yes | no |
| `ignored_errors` | Error, ErrorID, Logix ER: yes; command error versus axis error: no, so that case is unsure | yes | no |
| `no_wait_for_done` | completion outputs and MAM DN/PC: yes | yes | no |
| `no_stop_path` | which blocks stop an axis (MC_Halt, MC_Stop, MAS, MGS): yes; what a power-off does while moving: no, so that case is unsure | yes | no |
| `competing_commands` | a new command aborting the running one (CommandAborted, MC_MoveJog, MAJ): yes; what each vendor does: no, so always unsure | yes | no |
| `hardcoded_motion_values` | the input and operand names: yes | yes | no |
| `no_travel_limit_handling` | Enable_Positive and Enable_Negative, MC_ReadParameter: yes; the limit member names and the premise: no, so **experimental** | yes | no |
| `fault_recovery` | MAFR clears faults only, AxisHomedStatus and HomingDone clearing: yes; whether a reset loses the reference: no, so **experimental** | yes | no |
| Reading the code (ST and SCL scanner, ladder rungs, FBD, CFC and LD graph text, SFC steps and transitions, data flow, sequences) | not a documentation question | yes | no |
| Safety exclusion | reuses Rungstone's exclusion (`safety-exclusion.md`); the list of safety function names (STO, SS1 ...) only adds "not reviewed" notices and was not checked against a standard | yes | no |
| Command, no-AI command line, report and JSON | not a documentation question | yes (test suite) | no |

## Tested on

Only on the authored fixtures in `fixtures/plc/motion/` (PLCopen ST, Siemens SCL, PLCopen XML FBD
and SFC, Logix ladder) and the existing Rungstone fixtures. Not on real machines, drives or
customer projects.

## Known gaps

- Bit-based ladder sequences (a step per BOOL with OTL/OTU), Siemens GRAPH steps, and sequences
  driven by a non-literal step value are not followed as sequences; their commands are still
  checked one by one.
- Buffered and blending motion, superimposed and synchronised motion between axes, cams, tables
  and coordinated (multi-axis) motion are not judged beyond the basic checks.
- Axes passed into a block as parameters are checked inside that block; the caller's power-on or
  stop is not tied to them.
- Pointer and reference access to axes or blocks, arrays of axes or blocks indexed at run time,
  and anything in the HMI, comms, drive parameters or axis configuration are not visible.
- Logix ladder branches are read as if every leg applied.
- TwinCAT native graphical POUs are not read (see `graphical-logic.md`).

## Presenting a motion review

1. Safety notice first (excluded items and any safety motion function seen in standard code).
2. One line: "Motion review, traced by reading, not simulated or hardware-tested. Standard control
   code only; safety-rated logic and safety motion functions are excluded."
3. The axes and the commands found on each.
4. The findings, high first, as "Look at:" items: where (file, routine, line, rung, network or
   step), the axis and block, what was traced, why it is worth a look, "unsure" with the reason
   when marked, and the question for the engineer.
5. Not assessed, then the limits, including that no findings does not mean the code or machine is
   free of motion problems.
