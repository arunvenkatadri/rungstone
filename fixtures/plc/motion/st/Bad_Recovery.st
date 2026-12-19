(* Authored for Rungstone's motion review tests. Expected: fault_recovery for AxisR (homed once, the flag is never
   cleared, and the reset does not lead back to homing). *)
PROGRAM Bad_Recovery
  VAR_INPUT
    bGo : BOOL;
    bStopReq : BOOL;
    bResetReq : BOOL;
    bLimOk : BOOL;
    lrPos : LREAL;
    lrVel : LREAL;
  END_VAR
  VAR
    AxisR : AXIS_REF;
    fbPower : MC_Power;
    fbHome : MC_Home;
    fbMove : MC_MoveAbsolute;
    fbHalt : MC_Halt;
    fbReset : MC_Reset;
    bHomed : BOOL;
    bAlarm : BOOL;
    bDone : BOOL;
  END_VAR

  fbPower(Axis := AxisR, Enable := TRUE, Enable_Positive := bLimOk, Enable_Negative := bLimOk);
  fbHome(Axis := AxisR, Execute := fbPower.Status AND NOT bHomed);
  IF fbHome.Done THEN
    bHomed := TRUE;
  END_IF
  fbMove(Axis := AxisR, Execute := bGo AND bHomed, Position := lrPos, Velocity := lrVel);
  fbHalt(Axis := AxisR, Execute := bStopReq);
  fbReset(Axis := AxisR, Execute := bResetReq);
  bDone := fbMove.Done;
  bAlarm := fbPower.Error OR fbHome.Error OR fbMove.Error OR fbHalt.Error OR fbReset.Error;
END_PROGRAM
