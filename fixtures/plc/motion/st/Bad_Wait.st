(* Authored for Rungstone's motion review tests. Expected: no_wait_for_done (step 10 starts fbMove1 and moves on
   at once; step 20 starts fbMove2 on the same axis without checking fbMove1). *)
PROGRAM Bad_Wait
  VAR_INPUT
    bGo : BOOL;
    bStopReq : BOOL;
    bLimOk : BOOL;
    lrPick : LREAL;
    lrPlace : LREAL;
    lrVel : LREAL;
  END_VAR
  VAR
    AxisY : AXIS_REF;
    fbPower : MC_Power;
    fbMove1 : MC_MoveRelative;
    fbMove2 : MC_MoveRelative;
    fbHalt : MC_Halt;
    nStep : INT;
    bAlarm : BOOL;
  END_VAR

  fbPower(Axis := AxisY, Enable := TRUE, Enable_Positive := bLimOk, Enable_Negative := bLimOk);
  CASE nStep OF
    0:  IF bGo AND fbPower.Status THEN
          nStep := 10;
        END_IF
    10: fbMove1.Execute := TRUE;
        nStep := 20;
    20: fbMove1.Execute := FALSE;
        fbMove2.Execute := TRUE;
        IF fbMove2.Done THEN
          fbMove2.Execute := FALSE;
          nStep := 0;
        END_IF
  END_CASE
  fbMove1(Axis := AxisY, Distance := lrPick, Velocity := lrVel);
  fbMove2(Axis := AxisY, Distance := lrPlace, Velocity := lrVel);
  fbHalt(Axis := AxisY, Execute := bStopReq);
  bAlarm := fbPower.Error OR fbMove1.Error OR fbMove2.Error OR fbHalt.Error;
END_PROGRAM
