(* Authored for Rungstone's motion review tests. Expected: move_before_ready twice.
   AxisA: moves, but no power-on anywhere. AxisB: an absolute move whose Execute does not depend on homing. *)
PROGRAM Bad_Ready
  VAR_INPUT
    bGo : BOOL;
    bStopReq : BOOL;
    bLimOk : BOOL;
    lrPos : LREAL;
    lrVel : LREAL;
  END_VAR
  VAR
    AxisA : AXIS_REF;
    AxisB : AXIS_REF;
    fbMoveA : MC_MoveRelative;
    fbHaltA : MC_Halt;
    fbPowerB : MC_Power;
    fbHomeB : MC_Home;
    fbMoveB : MC_MoveAbsolute;
    fbHaltB : MC_Halt;
    bAlarm : BOOL;
  END_VAR

  fbMoveA(Axis := AxisA, Execute := bGo, Distance := lrPos, Velocity := lrVel);
  fbHaltA(Axis := AxisA, Execute := bStopReq);

  fbPowerB(Axis := AxisB, Enable := TRUE, Enable_Positive := bLimOk, Enable_Negative := bLimOk);
  fbHomeB(Axis := AxisB, Execute := fbPowerB.Status AND NOT fbHomeB.Done);
  fbMoveB(Axis := AxisB, Execute := bGo AND fbPowerB.Status, Position := lrPos, Velocity := lrVel);
  fbHaltB(Axis := AxisB, Execute := bStopReq);

  bAlarm := fbMoveA.Error OR fbHaltA.Error OR fbPowerB.Error OR fbHomeB.Error OR fbMoveB.Error OR fbHaltB.Error;
END_PROGRAM
