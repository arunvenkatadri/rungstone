# Motion review fixtures

Original files written for Rungstone's motion review tests (`motion_check.py`, `tests/test_motion.py`). They
are small, made-up programs: not taken from a machine, a customer project or a vendor sample, and never run
on a controller or a drive. Expected findings are what the tests hold the checks to.

| File | Language | Expected |
|---|---|---|
| `st/Axis_Good.st` | PLCopen ST (Beckhoff / CODESYS style) | no findings: power, homing, waiting on Done, errors read, halt on request or fault, reset back to homing, recipe values passed through LIMIT, limit switches on the power block |
| `st/Bad_Ready.st` | PLCopen ST | `move_before_ready` for AxisA (no power-on) and AxisB (absolute move not tied to homing, unsure); also `competing_commands` (homing and the move can run together on AxisB) and `no_travel_limit_handling` (experimental) for AxisA |
| `st/Bad_Errors.st` | PLCopen ST | `ignored_errors` for fbMove (low and unsure: the power block's error is read) |
| `st/Bad_Wait.st` | PLCopen ST | `no_wait_for_done`: step 10 starts fbMove1 and moves on at once; step 20 starts fbMove2 on the same axis |
| `st/Bad_Stop.st` | PLCopen ST | `no_stop_path` (high: no stop or halt, and the power-on enable is a constant) |
| `st/Bad_Competing.st` | PLCopen ST | `competing_commands`: a jog and an automatic move from separate inputs |
| `st/Bad_Values.st` | PLCopen ST | `hardcoded_motion_values` (Distance, Velocity; `Acceleration := 0` not counted) and `no_travel_limit_handling` (experimental) |
| `st/Bad_Recovery.st` | PLCopen ST | `fault_recovery` (experimental, unsure): homed once, flag never cleared, reset does not lead back to homing |
| `siemens/FB_Feeder.scl` | Siemens SCL, technology object instructions | `move_before_ready` (unsure), `ignored_errors` (unsure), `hardcoded_motion_values` (`Acceleration := -1.0` not counted), `no_travel_limit_handling` (experimental); the halt's type comes from its instance DB name only and is listed as not fully assessed |
| `graphical/Gantry_PLCopen.xml` | PLCopen XML: FBD and SFC (CODESYS SoftMotion style) | FBD: the axis passes from MC_Power to MC_MoveAbsolute; `move_before_ready` (unsure), `ignored_errors`, `no_stop_path` (low), `no_travel_limit_handling` (experimental). SFC: `no_wait_for_done` for step MoveOut (leaves on step time only); step MoveBack waits on fbBack.Done and is not reported |
| `rockwell/Lift_Good.L5X` | Logix ladder (RLL) | no findings: MSO, MAH, MAM gated on the homed status and LIM, steps advance on .PC, errors latched, MAS on request or fault, MAFR back to the enable and homing steps |
| `rockwell/Lift_Bad.L5X` | Logix ladder (RLL) | `no_wait_for_done` (advances on MAM .DN), `competing_commands` (MAJ jog from a button against both MAMs), `ignored_errors` (every control tag), `move_before_ready` (absolute MAM with no homing, unsure), `no_stop_path` (low), `hardcoded_motion_values`, `no_travel_limit_handling` (experimental) |
