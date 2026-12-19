(* Authored for Rungstone's motion review tests. Expected: ignored_errors for fbMove only. *)
PROGRAM Bad_Errors
  VAR_INPUT
    bGo : BOOL;
    bStopReq : BOOL;
    bLimOk : BOOL;
    lrDist : LREAL;
    lrVel : LREAL;
  END_VAR
  VAR
    Axis1 : AXIS_REF;
    fbPower : MC_Power;
    fbMove : MC_MoveRelative;
    fbHalt : MC_Halt;
    bAlarm : BOOL;
    bMoved : BOOL;
  END_VAR

  fbPower(Axis := Axis1, Enable := TRUE, Enable_Positive := bLimOk, Enable_Negative := bLimOk);
  fbMove(Axis := Axis1, Execute := bGo AND fbPower.Status, Distance := lrDist, Velocity := lrVel);
  fbHalt(Axis := Axis1, Execute := bStopReq);
  bMoved := fbMove.Done;
  bAlarm := fbPower.Error OR fbHalt.Error;
END_PROGRAM
