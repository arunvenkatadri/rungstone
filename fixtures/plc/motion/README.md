# Motion review fixtures

Original files written for Rungstone's motion review tests (`motion_check.py`, `tests/test_motion.py`). They
are small, made-up programs: not taken from a machine, a customer project or a vendor sample, and never run
on a controller or a drive. Some rebuild patterns an independent review found in real open-licence TwinCAT
and CODESYS projects (arrays of axes and of motion blocks, axes held by reference, Beckhoff's `JogBackwards`);
none copies third-party code. Expected findings are what the tests hold the two checks to
(`ignored_errors`, `hardcoded_motion_values`).

| File | Language | Expected |
|---|---|---|
| `st/Axis_Good.st` | PLCopen ST (Beckhoff / CODESYS style) | no findings: every block's error is read, recipe values only |
| `st/Bad_Errors.st` | PLCopen ST | `ignored_errors` for fbMove (low and unsure: the power block's error is read) |
| `st/Bad_Values.st` | PLCopen ST | `hardcoded_motion_values` (Distance, Velocity; `Acceleration := 0` not counted) |
| `st/Array_Axes.st` | PLCopen ST | `ax[1]` and `ax[2]` stay separate axes; `ignored_errors` for mvB on `ax[2]` only (medium and unsure: `pw[i].Error` is read and `pw[i]` may drive `ax[2]`, which the review does not resolve) |
| `st/Array_Blocks.st` | PLCopen ST | arrays of MC_Power and MC_MoveAbsolute indexed by named constants are recognised; `ignored_errors` for `Move[MASTER]`, whose Error is never read while the sequence moves on when Busy drops |
| `st/Ref_Axis.st` | PLCopen ST | an axis held by `REFERENCE TO AXIS_REF`: `ignored_errors` for fbVel, unsure because the caller is not traced; nothing about power or stop |
| `st/Jog_Backwards.st` | PLCopen ST (Beckhoff Tc2_MC2) | `JogBackwards` is read as a jog input: `hardcoded_motion_values` for jogA only (jogB's jog inputs are both FALSE) |
| `st/Empty_Binding.st` | PLCopen ST (TwinCAT pattern) | power blocks bind `Error =>,` to nothing: `ignored_errors` at medium for both McPower elements, with no "axis-level error used elsewhere" line; McMove (Error bound to a variable) and McHalt (ErrorID bound) have none |
| `st/Has_Error.st` | PLCopen ST (TwinCAT MC3 pattern) | the axis error is read as `Axis1.McToPlc.Std.HasError`, a member this review does not recognise: `ignored_errors` for fbPower and fbMove at medium, marked unsure, naming that member |
| `st/InOut_Same_Name.st` | PLCopen ST (TwinCAT pattern) | two blocks take an axis by VAR_IN_OUT under the same name; one reads its error member: `ignored_errors` for mcPower stays medium and unsure, with the other block's read named as "may be this axis" |
| `siemens/FB_Feeder.scl` | Siemens SCL, technology object instructions | `ignored_errors` (unsure), `hardcoded_motion_values` (`Acceleration := -1.0` not counted); the halt's type comes from its instance DB name only and is listed as not fully assessed |
| `graphical/Gantry_PLCopen.xml` | PLCopen XML: FBD and SFC (CODESYS SoftMotion style) | the axis passes from MC_Power to MC_MoveAbsolute; `ignored_errors` for fbMove on AxisX (low and unsure) |
| `rockwell/Lift_Good.L5X` | Logix ladder (RLL) | no findings |
| `rockwell/Lift_Bad.L5X` | Logix ladder (RLL) | `ignored_errors` for the four control tags and `hardcoded_motion_values` for MAM_Lift1, all experimental and unsure (Rockwell documentation not confirmed) |
