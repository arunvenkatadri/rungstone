(* Authored for Rungstone's motion tests. Pattern: Beckhoff Tc2_MC2 MC_Jog, whose backward input is
   JogBackwards. jogA is wired to buttons; jogB has both inputs held FALSE and so never moves. *)
PROGRAM PRG_Jog
  VAR
    AxisJ : AXIS_REF;
    fbPower : MC_Power;
    jogA : MC_Jog;
    jogB : MC_Jog;
    bFwd : BOOL;
    bBwd : BOOL;
    bAlarm : BOOL;
  END_VAR
  fbPower(Axis := AxisJ, Enable := TRUE);
  jogA(Axis := AxisJ, JogForward := bFwd, JogBackwards := bBwd, Velocity := 25.0);
  jogB(Axis := AxisJ, JogForward := FALSE, JogBackwards := FALSE, Velocity := 40.0);
  bAlarm := fbPower.Error OR jogA.Error OR jogB.Error;
END_PROGRAM
