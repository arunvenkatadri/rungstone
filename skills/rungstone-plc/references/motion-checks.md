# Motion review: checks, block table and sources

> **No scripts here.** Where this page names a script (`graph_model`, `motion_check`), it describes a Rungstone script that is not part of these skills. Do that step by reading the files yourself, as the skill's workflow says, and never say the tool ran.

Read-only checks for standard control code that commands servo axes through motion blocks.
`motion_check` runs them; this page says what each check looks for, what the motion blocks mean and
where that meaning comes from, how each part was checked, and what is not seen. Use it to present the
results and, when no script can run, to do the same review by reading (the scripts and fixtures named
here are then not present either).

There are two checks: motion block errors that nothing reads, and hard-coded motion values. Six more
were drafted and removed after an independent review ran them on real projects and found them wrong
more often than right (see "Verification").

## Scope and wording (always)

- **Standard control code only.** Safety-rated logic Rungstone detects is excluded before these checks
  run (`safety-exclusion.md`): GuardLogix safety tasks, Siemens F-blocks, PLCopen `SF_*`, TwinSAFE.
  Detection, by structural marking or name, can miss a block. Safety motion functions (STO, SS1, SS2, SOS, SLS, SBC, SDI and the like
  in a safety program or drive) are not reviewed. If one shows up in standard code, list it under
  "not reviewed" and say the safety team owns it. Say this in every motion review.
- **Traced by reading.** Nothing is simulated, run on a controller or tried on a drive. Write
  "traced by reading, not simulated or hardware-tested" on every result.
- **Things to look at, not verdicts.** Every finding is headed "Look at:" and shows the reasoning
  (what was found, where, what was searched for and not found). Never call code or a machine safe,
  correct, ready to run or fine. The engineer who owns the machine decides every item.
- **No all-clear.** If the checks find nothing, say only that these checks found nothing to point
  at in the files supplied. It does not mean the code or the machine is free of motion problems,
  and these two checks say nothing about power-on, homing, stopping, sequencing or limits.
- **Experimental and unsure where the documentation is unconfirmed.** A finding that rests on a
  block row whose documentation was not confirmed by an independent reader carries
  `experimental: true` and `confidence: unsure`, is headed "Look at (experimental):" and says why.
  Every Rockwell instruction is in this group. Say so when presenting them.

## The checks

| Check | Raised when | Severity |
|---|---|---|
| `ignored_errors` | a motion block's Error or ErrorID (Logix `.ER`, `.ERR`, `.EXERR`) is not read or bound to a variable anywhere in the files read (an output bound to nothing, `Error =>,`, is not a read) | medium; low and unsure when an axis-level error is read or bound to a variable on the same axis by name (the power block's Error, MC_ReadAxisError's AxisErrorID, MC_ReadStatus's ErrorStop, or an axis member in the list below); medium and unsure when the axis is passed in or held by reference, when such an error is used on an axis that may be this one, or when an unrecognised axis member with an error-like name (such as HasError) is read |
| `hardcoded_motion_values` | a move, jog or Logix MAM/MAJ that is not in dead code has a numeric literal for Position, Distance, Velocity, Acceleration, Deceleration or Jerk (MAM/MAJ: Position, Speed, AccelRate, DecelRate) | low; 0 for Acceleration, Deceleration or Jerk and negative dynamics are listed in the reasoning but not counted |

PLCopen Version 2.0 (section 2.2.2) says that when a block reports an error, what happens next
depends on the application program; that is the premise of `ignored_errors`. Whether a command error
also puts the axis into an error state is vendor-specific, which is why an axis-level error read only
softens the finding.

## How the code is read

- **Structured Text and SCL:** each call of a motion block instance (`fbMove(Axis := ..., Execute :=
  ...)`, Siemens `#MoveAbs(...)` or `"MC_Halt_DB"(...)`), inputs set by assignment
  (`fbMove.Execute := TRUE;`), and Logix ST calls with positional operands (`MAM(Axis1, MAM_1, 0,
  ...)`). A call inside `IF FALSE` is dead code.
- **Graphical (LD, FBD, CFC):** the exact graph text from `graph_model`, one statement per block
  (see `graphical-logic.md`). An axis passed from block to block (`Axis := fbPower.Axis`) is followed
  back to the axis variable. SFC transition conditions and action bodies are read as code.
- **Logix ladder:** a motion instruction's operands, and the instructions before it on its rung.
- **Arrays.** An array index is part of the name: `ax[1]` and `ax[2]` are different axes. Arrays of
  motion blocks (`ARRAY[1..3] OF MC_Power`) are recognised, element by element. Where a variable index
  could be any element (`pw[i]` next to `ax[1]`), it is treated as possibly that element: a read of
  `mv[i].Error` counts as a read for every `mv[...]`, and an axis error read on `ax[i]` softens a
  finding on `ax[1]`. Both can only hide or soften a finding.
- **Axes passed in or held by reference.** An axis that is a VAR_INPUT or VAR_IN_OUT, or declared
  `REFERENCE TO` or `POINTER TO` an axis type, belongs to the caller, which is not traced. An
  `ignored_errors` finding on it says so and is unsure.
- **Type of an instance** comes from its declaration. A Siemens global instance DB with no
  declaration in the files is typed from its name (`MC_Halt_DB`) and every finding on it is unsure.
- **Several projects in one run.** Instances and axes with the same name in different files are read
  as one, so a read in one project can hide a finding in another. When the same POU name is defined
  in more than one file, the report lists it under "not assessed" and says to review each project on
  its own.
- **Files with no program code.** A file from which no POU, program or routine was read is listed
  under "not assessed"; the report does not say its motion code was looked at.

## What unrecognised code does

Unrecognised code mostly hides findings, but not always. Precisely:

- A block whose type is not in the table (a vendor block not listed, a block reached through a
  pointer, a type alias) is not checked at all: its errors and literals are not reported. This hides
  findings.
- A read of an axis-level error under a name not in the axis member list leaves an `ignored_errors`
  finding at medium where it would be low. This makes a finding more severe than it should be; it does
  not create one. The reasoning line says which names were looked for, not that the axis error is
  read nowhere. When the code reads a member of the same axis whose name contains "err" or "fault" but
  is not in the list (for example TwinCAT MC3 `Axis.McToPlc.Std.HasError`), the finding stays medium,
  is marked **unsure**, and names that member: the review cannot tell whether it covers the block's
  errors. Such names are not added to the list until checked against the vendor's documentation.
- An output bound to nothing (`Error =>,` in a call) is not a read: it neither hides a finding nor
  counts as axis-level error handling. An output bound to a variable (`Error => bErr`) counts as used,
  even if that variable is never read; this can only hide a finding. An assignment to an axis member
  (`ax.Status.Error := FALSE`) is a write, not a read.
- A read of one literal element of an array of blocks (`pw[1].Error`) does not count for another
  (`pw[2]`); a read through a variable index (`pw[i].Error`) counts for every element.
- Only an axis-level error used on the same axis by name (`Axes[MASTER]` and `Axes[MASTER]`) lowers a
  finding to low. For an axis local to a block or passed in (VAR, VAR_IN_OUT, VAR_INPUT, by
  reference), the read must also be in that block. One used on an axis that may be the same (`ax[i]`
  against `ax[2]`, two different named-constant indices, or a VAR_IN_OUT of the same name in another
  block, none of which the review resolves) is named in the reasoning as "may be this axis"; the
  finding stays medium and is marked unsure.
- A read of a block's Error that this reader does not see (through a pointer, an HMI, a comms
  mapping, another controller, or a file not supplied) produces an `ignored_errors` finding that is
  wrong. The finding says the HMI or comms may read it; the engineer decides.
- Before the array and reference handling above, arrays of blocks and axes held by reference made the
  removed checks raise false findings. The two remaining checks do not depend on finding a power-on or
  stop command, so a missing block cannot produce a finding about one.

## Block and instruction table

The data lives in `scripts/motion_blocks.json` (one row per block; add a vendor by adding rows).
Each row keeps only what the two checks use. Library prefixes such as `Tc2_MC2.` or `SM3_Basic.` are
ignored. "Checked against" names the document the row's input and output names were checked against.

**Named blocks** (PLCopen and the libraries that follow it: Beckhoff Tc2_MC2, CODESYS SM3_Basic,
Siemens technology object instructions):

| Block | Kind | Starts on | Error outputs | Literal inputs checked | Checked against |
|---|---|---|---|---|---|
| MC_Power | power | Enable | Error, ErrorID |  | PLCopen V2.0 section 3.1 |
| MC_Home | home | Execute | Error, ErrorID |  | PLCopen V2.0 section 3.2 |
| MC_MoveAbsolute | move_abs | Execute | Error, ErrorID | Position, Velocity, Acceleration, Deceleration, Jerk | PLCopen V2.0 section 3.5 |
| MC_MoveRelative | move_rel | Execute | Error, ErrorID | Distance, Velocity, Acceleration, Deceleration, Jerk | PLCopen V2.0 section 3.6 |
| MC_MoveAdditive | move_rel | Execute | Error, ErrorID | Distance, Velocity, Acceleration, Deceleration, Jerk | PLCopen V2.0 section 3.7 |
| MC_MoveSuperimposed | move_rel | Execute | Error, ErrorID | Distance, VelocityDiff, Acceleration, Deceleration, Jerk | PLCopen V2.0 section 3.8 |
| MC_MoveModulo | move_abs | Execute | Error, ErrorID | Position, Velocity, Acceleration, Deceleration, Jerk | **experimental** |
| MC_MoveContinuousAbsolute | move_abs | Execute | Error, ErrorID | Position, Velocity, EndVelocity, Acceleration, Deceleration, Jerk | PLCopen V2.0 section 3.11 |
| MC_MoveContinuousRelative | move_rel | Execute | Error, ErrorID | Distance, Velocity, EndVelocity, Acceleration, Deceleration, Jerk | PLCopen V2.0 section 3.12 |
| MC_MoveVelocity | move_vel | Execute | Error, ErrorID | Velocity, Acceleration, Deceleration, Jerk | PLCopen V2.0 section 3.10 |
| MC_Jog | jog | JogForward, JogBackwards, JogBackward | Error, ErrorID | Velocity, Acceleration, Deceleration, Jerk | Beckhoff Tc2_MC2, CODESYS SM3_Basic |
| MC_MoveJog | jog | JogForward, JogBackward | Error, ErrorID | Velocity, Acceleration, Deceleration, Jerk | Siemens S7-1200 |
| MC_GearIn | sync (axis input Slave) | Execute | Error, ErrorID |  | PLCopen V2.0 section 4.5 |
| MC_GearInPos | sync (axis input Slave) | Execute | Error, ErrorID |  | PLCopen V2.0 section 4.7 |
| MC_CamIn | sync (axis input Slave) | Execute | Error, ErrorID |  | PLCopen V2.0 section 4.3 |
| MC_Stop | stop | Execute | Error, ErrorID |  | PLCopen V2.0 section 3.3 |
| MC_Halt | halt | Execute | Error, ErrorID |  | PLCopen V2.0 section 3.4 |
| MC_Reset | reset | Execute | Error, ErrorID |  | PLCopen V2.0 section 3.31 |
| MC_ReadStatus | status | Enable | Error, ErrorID; axis error: ErrorStop |  | PLCopen V2.0 section 3.27 |
| MC_ReadAxisError | status | Enable | Error, ErrorID; axis error: AxisErrorID |  | PLCopen V2.0 section 3.30 |
| MC_ReadActualPosition | status | Enable | Error, ErrorID |  | PLCopen V2.0 section 3.24 |
| MC_ReadParameter | status | Enable | Error, ErrorID |  | PLCopen V2.0 section 3.19 |
| MC_ReadBoolParameter | status | Enable | Error, ErrorID |  | PLCopen V2.0 section 3.19 |
| MC_WriteParameter | other | Execute | Error, ErrorID |  | PLCopen V2.0 section 3.20 |
| MC_WriteBoolParameter | other | Execute | Error, ErrorID |  | PLCopen V2.0 section 3.20 |

Vendor notes: Beckhoff Tc2_MC2's MC_Jog inputs are JogForward and JogBackwards; CODESYS SM3_Basic's
are JogForward and JogBackward (and it has no Done output). PLCopen Version 2.0 spells the power
block's direction enables EnablePositive and EnableNegative; Beckhoff writes Enable_Positive and
Enable_Negative. Not every block exists in every library or firmware version.

**Rockwell Logix motion instructions** (operands by position; the second is the MOTION_INSTRUCTION
control tag). Every row is **experimental and unconfirmed**: an independent reader could not open
the Rockwell documentation (the vendor site refuses automated reading), and the author saw only
search-engine excerpts of the Logix Designer help. Every Rockwell finding is labelled experimental
and unsure.

| Instruction | Kind | Operands read | Error | Literal operands checked | Checked against |
|---|---|---|---|---|---|
| MSO | power | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MSF | disable | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MASD | disable | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MASR | reset | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MAFR | reset | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MAH | home | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MAM | move | Axis, MotionControl, MoveType, Position, ... | ER, ERR, EXERR | Position, Speed, AccelRate, DecelRate | **experimental**, unconfirmed |
| MAJ | move_vel | Axis, MotionControl, Direction, Speed, ... | ER, ERR, EXERR | Speed, AccelRate, DecelRate | **experimental**, unconfirmed |
| MAS | stop | Axis, MotionControl, StopType, ChangeDecel, ... | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MCS | stop (group) | CoordinateSystem, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MGS | stop (group) | Group, MotionControl, StopMode | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MGSD | disable (group) | Group, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MGSR | reset (group) | Group, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MAG | sync | SlaveAxis, MasterAxis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MAPC | sync | SlaveAxis, MasterAxis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MATC | sync | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MCD | other | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |
| MRP | other | Axis, MotionControl | ER, ERR, EXERR |  | **experimental**, unconfirmed |

**Axis members** whose read counts as axis-level error handling (last name of the path, case
ignored): Error, ErrorID, ErrorStop, bError, nErrorID, dwErrorID, AxisFault, AxisFaultStatus,
ModuleFault, MotionFault, ErrorBits, ErrorDetail, ErrorWord. bError is from the CODESYS AXIS_REF_SM3
help; the others are common vendor names not each checked against documentation. They only soften a
finding. Axis types recognised: AXIS_REF, AXIS_REF_SM3, TO_PositioningAxis, TO_SpeedAxis,
TO_SynchronousAxis, AXIS_CIP_DRIVE, AXIS_VIRTUAL, AXIS_SERVO, AXIS_SERVO_DRIVE, AXIS_GENERIC and the
drive variants.

**Zero and negative dynamics.** PLCopen Version 2.0 describes Acceleration, Deceleration and Jerk as
always positive. Beckhoff documents 0 as "use the axis configuration"; the Siemens S7-1500 manual
documents negative values as "use the configured dynamics" (assumed for every version). Such literals
are listed in the reasoning and not counted, which can only hide a finding.

## Sources relied on

Cited by title so they can be looked up; nothing was copied from them.

- PLCopen Technical Committee 2, "Function blocks for motion control" (formerly Part 1 and Part 2),
  Version 2.0, 17 March 2011. Read directly for this pull request: sections 2.2 (error handling),
  3.1 to 3.8, 3.10 to 3.12, 3.19, 3.20, 3.24, 3.27, 3.30, 3.31, 4.3, 4.5 and 4.7 (inputs and outputs
  of every PLCopen row above).
- Beckhoff Information System, TwinCAT 3 Tc2_MC2 library: MC_Jog (JogForward, JogBackwards; outputs
  Done, Busy, CommandAborted, Error, ErrorID), MC_Power. Read as search excerpts by the author and in
  full by the independent reviewer.
- CODESYS online help, SM3_Basic library: MC_Jog (JogForward, JogBackward; Busy, CommandAborted,
  Error, ErrorID; no Done), AXIS_REF_SM3 (bError). Read as search excerpts by the author and in full
  by the independent reviewer.
- Siemens S7-1200 Motion Control function manual and TIA Portal V20 help: MC_MoveJog (JogForward,
  JogBackward, InVelocity, Busy, CommandAborted, Error, ErrorID); S7-1500 Motion Control function
  manual: negative dynamics values. The independent reviewer read the S7-1200 Motion Control
  function manual (PDF); the author saw search excerpts.
- Rockwell Automation, Studio 5000 Logix Designer instruction help: **not confirmed** (see above).

Re-check the manual for the firmware and library version in use before acting on a finding.

## Verification: how each part was checked

Three levels: **docs** (checked against the vendor's or standard's own documentation listed above),
**authored files** (the made-up fixtures in `fixtures/plc/motion/` and the test snippets) and **real
files** (real project exports). Anything not checked against at least the documentation is labelled
**experimental** in this page and in the output.

| Part | Docs | Authored files | Real files |
|---|---|---|---|
| PLCopen block rows (22 rows citing a PLCopen section above) | yes, PLCopen Version 2.0 (9 rows spot-checked again by the independent reviewer: 9 match) | yes | Beckhoff TwinCAT and CODESYS projects only, by the independent review; no Siemens project was run |
| MC_Jog row | yes, Beckhoff Tc2_MC2 and CODESYS SM3_Basic help (corrected after the review: JogBackwards) | yes (`Jog_Backwards.st`) | the corrected row: no |
| MC_MoveJog row (Siemens) | yes, S7-1200 manual (read by the reviewer) | yes | no |
| MC_MoveModulo row | no: **experimental** | no | no |
| Rockwell rows (all 18) | no: **experimental**, unconfirmed | yes (`Lift_Good.L5X`, `Lift_Bad.L5X`) | no (no open-licence Logix project with motion instructions was found) |
| Axis error member names | bError (CODESYS) yes; the rest no; they only soften a finding | yes | not measured |
| `ignored_errors` | premise: PLCopen 2.2.2 | yes | yes: first run 19 right, 0 wrong of 21; second run 63 findings, 0 wrong; third run 70 findings, 0 wrong (65 right, 5 arguable HasError cases, marked unsure) |
| `hardcoded_motion_values` | input names: PLCopen and vendor help | yes | yes: first run 11 of 11, second and third runs 24 of 24 right |
| Array indices, arrays of blocks, axes held by reference, several projects in one run, files with no program code | not a documentation question | yes, rebuilt from the patterns the review found | yes, in the second run on the same 8 projects |
| Outputs bound to nothing, writes to axis members, reads of another array element, unrecognised axis error members (HasError) | not a documentation question | yes (`Empty_Binding.st`, `Has_Error.st`, test snippets) | yes, in the third run (the empty-binding fix confirmed on the TF5500 Gearing sample) |
| Same name in another block not taken as the same axis; declarations that were not read listed under not assessed | not a documentation question | yes (`InOut_Same_Name.st`, test snippets) | no: fixed after the third run (it changes 2 findings in that run from low to medium) |
| Siemens SCL and technology objects | MC_MoveJog only | yes (`FB_Feeder.scl`) | no (no open-licence project found) |
| Safety exclusion | reuses Rungstone's exclusion (`safety-exclusion.md`) | yes | not measured separately |

**Real-file results.** A third run on the same 8 projects with motion code gave `ignored_errors` 70
findings with 0 wrong (5 arguable: an unrecognised HasError read on the same axis, marked unsure) and
`hardcoded_motion_values` 24 of 24 right; it found 2 findings softened to low from a VAR_IN_OUT of the
same name in another block, which is fixed since (they stay medium). A second run, before the
empty-binding fix, gave `ignored_errors` 63 findings with 0 wrong and `hardcoded_motion_values` 24 of
24; in it an output bound to nothing (`Error =>,`) counted as a read, hiding 2 findings and putting an
untrue "axis-level error is read" line on 5. The first run is below.

An independent reviewer ran the first version of this review on twelve
open-licence projects (eight with motion code the parser read: TwinCAT, TwinCAT MC3 and CODESYS
SoftMotion; four Rockwell projects had no motion instructions) and classified 126 findings by reading
the code:

| Check | Decided | Right | Wrong | Outcome |
|---|---|---|---|---|
| `ignored_errors` | 19 | 19 | 0 | kept |
| `hardcoded_motion_values` | 11 | 11 | 0 | kept |
| `competing_commands` | 28 | 1 | 27 | removed |
| `move_before_ready`, power-on part | 8 | 0 | 8 | removed |
| `move_before_ready`, homing part | 0 (10 arguable) | | | removed |
| `no_stop_path` | 10 | 4 | 6 | removed |
| `no_wait_for_done` | none raised | | | removed: false-alarm rate unmeasured |
| `no_travel_limit_handling`, `fault_recovery` | 0 (6 arguable) | | | removed: error rate unmeasurable |

The wrong findings came from how axes and blocks were identified (array indices dropped, arrays of
blocks and axes held by reference not recognised) and from exclusion the reader could not see
(mutually exclusive variables computed elsewhere, exclusion done by the caller). The identification
is fixed; the removed checks are not part of Rungstone until they can be shown right far more often
than wrong on real code.

## Known gaps

- The fixes made after the third real-file run (same name in another block, declarations listed as
  not read) and the corrected MC_Jog row are tested on authored files built from the real patterns,
  not yet re-run on the real projects.
- A motion block declared in a comma list (`mvA, mvB : MC_MoveAbsolute;`) has no known type and is not
  reviewed. Each such declaration found in the file's text is listed under "Not assessed" with its file
  and line. A declaration on the same line as `VAR` or as another declaration (`VAR pw : MC_Power;
  END_VAR`) is read like one on its own line (the shared parser reads one-line declaration blocks since
  PR #38).
  None of the 460 motion declarations in the 8 real projects used these forms.
- No Siemens or Rockwell real project with motion code was present; those paths are tested on
  authored files only, and every Rockwell row is unconfirmed.
- Pointer access to blocks (`POINTER TO MC_MoveAbsolute`, `p^`), arrays indexed through other
  arrays, and anything in the HMI, comms, drive parameters or axis configuration are not visible.
- CODESYS plain-text method exports and TwinCAT native graphical POUs are not read by the parser
  (see `graphical-logic.md`); files with no program code are listed under "not assessed".

## Presenting a motion review

1. Safety notice first (excluded items and any safety motion function seen in standard code).
2. One line: "Motion review, traced by reading, not simulated or hardware-tested. Standard control
   code only; safety-rated logic and safety motion functions are excluded. Two checks: unread motion
   errors and hard-coded motion values."
3. The axes and the commands found on each.
4. The findings as "Look at:" items: where (file, routine, line, rung, network or step), the axis and
   block, what was traced, "unsure" with the reason when marked, "experimental" with the reason when
   marked, and the question for the engineer.
5. Not assessed, then the limits, including that no findings does not mean the code or machine is
   free of motion problems and that power-on, stopping and sequencing were not checked.
