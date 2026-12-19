(* Authored for Rungstone's motion review tests. Expected: no_stop_path for AxisS (no MC_Stop or MC_Halt, and the
   power-on enable is a constant). *)
PROGRAM Bad_Stop
  VAR_INPUT
    bGo : BOOL;
    bLimOk : BOOL;
    lrVel : LREAL;
  END_VAR
  VAR
    AxisS : AXIS_REF;
    fbPower : MC_Power;
    fbVel : MC_MoveVelocity;
    bAlarm : BOOL;
    bAtSpeed : BOOL;
  END_VAR

  fbPower(Axis := AxisS, Enable := TRUE, Enable_Positive := bLimOk, Enable_Negative := bLimOk);
  fbVel(Axis := AxisS, Execute := bGo AND fbPower.Status, Velocity := lrVel);
  bAtSpeed := fbVel.InVelocity;
  bAlarm := fbPower.Error OR fbVel.Error;
END_PROGRAM
