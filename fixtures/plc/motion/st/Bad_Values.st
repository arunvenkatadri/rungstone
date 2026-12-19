(* Authored for Rungstone's motion review tests. Expected: hardcoded_motion_values for fbMove and
   no_travel_limit_handling for AxisV. Acceleration := 0 is not counted (Beckhoff: use the configured value). *)
PROGRAM Bad_Values
  VAR_INPUT
    bGo : BOOL;
    bStopReq : BOOL;
  END_VAR
  VAR
    AxisV : AXIS_REF;
    fbPower : MC_Power;
    fbMove : MC_MoveRelative;
    fbHalt : MC_Halt;
    bAlarm : BOOL;
    bDone : BOOL;
  END_VAR

  fbPower(Axis := AxisV, Enable := TRUE);
  fbMove(Axis := AxisV, Execute := bGo AND fbPower.Status, Distance := 250.0, Velocity := 1200.0, Acceleration := 0);
  fbHalt(Axis := AxisV, Execute := bStopReq);
  bDone := fbMove.Done;
  bAlarm := fbPower.Error OR fbMove.Error OR fbHalt.Error;
END_PROGRAM
