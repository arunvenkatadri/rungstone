(* Authored for Rungstone's motion review tests. Expected: competing_commands (a jog and an automatic move on
   AxisC, each from its own input, nothing keeping them apart). *)
PROGRAM Bad_Competing
  VAR_INPUT
    bAutoGo : BOOL;
    bJogFwd : BOOL;
    bJogBwd : BOOL;
    bStopReq : BOOL;
    bLimOk : BOOL;
    lrDist : LREAL;
    lrVel : LREAL;
  END_VAR
  VAR
    AxisC : AXIS_REF;
    fbPower : MC_Power;
    fbJog : MC_Jog;
    fbMove : MC_MoveRelative;
    fbHalt : MC_Halt;
    bAlarm : BOOL;
    bDone : BOOL;
  END_VAR

  fbPower(Axis := AxisC, Enable := TRUE, Enable_Positive := bLimOk, Enable_Negative := bLimOk);
  fbJog(Axis := AxisC, JogForward := bJogFwd, JogBackward := bJogBwd, Velocity := lrVel);
  fbMove(Axis := AxisC, Execute := bAutoGo AND fbPower.Status, Distance := lrDist, Velocity := lrVel);
  fbHalt(Axis := AxisC, Execute := bStopReq);
  bDone := fbMove.Done;
  bAlarm := fbPower.Error OR fbJog.Error OR fbMove.Error OR fbHalt.Error;
END_PROGRAM
